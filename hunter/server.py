"""Local server: dashboard + API for the autofill extension. Binds to 127.0.0.1 only.

    python -m hunter.server        # http://127.0.0.1:8777
"""
import json
import os
import threading
import time
import traceback
from contextlib import asynccontextmanager
from urllib.parse import urlparse

import httpx
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import db, refresh, rules, sources, tailor, verify
from .profile import load_profile, public_profile

PORT = 8777
REFRESH_HOURS = float(os.environ.get("HUNTER_REFRESH_HOURS", "6"))
OLLAMA = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
OLLAMA_MODEL = os.environ.get("HUNTER_MODEL", "qwen2.5:7b")

@asynccontextmanager
async def lifespan(_app):
    if os.environ.get("HUNTER_NO_LOOP") != "1":
        threading.Thread(target=_loop, daemon=True).start()
    yield


app = FastAPI(title="Summer27 Hunter", lifespan=lifespan)
# No CORS on purpose: any site you visit could otherwise read your profile from localhost.
# The extension reaches us from its background worker (host_permissions), which CORS does not gate.
# The Host check blocks DNS-rebinding pages that pretend to be 127.0.0.1.
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])


@app.middleware("http")
async def require_hunter_header(request, call_next):
    """Any website can fire a bodiless POST at localhost. A custom header forces a CORS preflight, which we never
    answer, so only the dashboard and the extension (which both send it) can change anything."""
    if request.method == "POST" and request.headers.get("x-hunter") != "1":
        return JSONResponse({"detail": "missing X-Hunter header"}, status_code=403)
    response = await call_next(request)
    if not request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-cache"  # revalidate the dashboard files, so an update shows on reload
    return response


con = db.connect()
lock = threading.Lock()
busy = threading.Lock()  # one refresh or self-check at a time
state = {"refreshing": False, "last_error": None}


def _refresh_and_verify():
    if not busy.acquire(blocking=False):
        return
    state["refreshing"] = True
    try:
        refresh.run()
        verify.run_all(online=True)
        state["last_error"] = None
    except Exception:
        state["last_error"] = traceback.format_exc()[-2000:]
    finally:
        state["refreshing"] = False
        busy.release()


def _loop():
    """Refresh on start if data is stale, then every REFRESH_HOURS; each refresh is followed by the self-check."""
    while True:
        with lock:
            last = con.execute("SELECT MAX(finished) FROM runs").fetchone()[0] or 0
        if time.time() - last > REFRESH_HOURS * 3600:
            _refresh_and_verify()
        time.sleep(600)


# ------------------------------------------------------------------ jobs
@app.get("/api/jobs")
def list_jobs(region: str = "india,remote", term: str = "", status: str = "", q: str = "", family: str = "",
              hide_flagged: bool = False, include_inactive: bool = False, limit: int = 500):
    where, args = [], []
    if not include_inactive:
        where.append("j.active=1")
    if region:
        rs = region.split(",")
        where.append(f"j.region IN ({','.join('?' * len(rs))})"); args += rs
    if term:
        ts = term.split(",")
        where.append(f"j.term IN ({','.join('?' * len(ts))})"); args += ts
    if family:
        fs = family.split(",")
        where.append(f"j.family IN ({','.join('?' * len(fs))})"); args += fs
    if status:
        ss = status.split(",")
        where.append(f"COALESCE(a.status,'new') IN ({','.join('?' * len(ss))})"); args += ss
    if q:
        where.append("(j.title LIKE ? OR j.company LIKE ? OR j.locations LIKE ?)"); args += [f"%{q}%"] * 3
    if hide_flagged:
        where.append("j.flags='[]'")
    sql = f"""SELECT j.*, COALESCE(a.status,'new') AS status, a.resume AS chosen_resume, a.notes, a.applied
              FROM jobs j LEFT JOIN apps a ON a.key=j.key {'WHERE ' + ' AND '.join(where) if where else ''}
              ORDER BY j.score DESC, j.first_seen DESC LIMIT ?"""
    with lock:
        rows = con.execute(sql, [*args, limit]).fetchall()
    out = []
    for r in rows:
        j = db.row_to_job(r)
        j["resume"] = j.pop("chosen_resume") or rules.resume_for(j["title"])
        out.append(j)
    return out


@app.get("/api/jobs/{key:path}/detail")
def job_detail(key: str):
    with lock:
        r = con.execute("""SELECT j.*, COALESCE(a.status,'new') AS status, a.resume AS chosen_resume, a.notes, a.applied
                           FROM jobs j LEFT JOIN apps a ON a.key=j.key WHERE j.key=?""", (key,)).fetchone()
    if not r:
        raise HTTPException(404)
    j = db.row_to_job(r, with_description=True)
    j["resume"] = j.pop("chosen_resume") or rules.resume_for(j["title"])
    return j


class StatusIn(BaseModel):
    key: str
    status: str
    resume: str | None = None
    notes: str | None = None
    only_from: list[str] | None = None  # automatic updates pass the statuses they may move from


@app.post("/api/status")
def set_status(body: StatusIn):
    with lock:
        if not con.execute("SELECT 1 FROM jobs WHERE key=?", (body.key,)).fetchone():
            raise HTTPException(404, "unknown job")
        if body.only_from is not None:
            cur = con.execute("SELECT status FROM apps WHERE key=?", (body.key,)).fetchone()
            if (cur["status"] if cur else "new") not in body.only_from:
                return {"ok": True, "changed": False}
        try:
            db.set_status(con, body.key, body.status, body.resume, body.notes)
        except ValueError as e:
            raise HTTPException(400, str(e))
    return {"ok": True}


@app.get("/api/match")
def match_url(url: str):
    """Find the tracked job for a career-site URL (the page the extension is on)."""
    # dedupe_key already strips /apply, /application and friends; shorter prefixes would match unrelated jobs.
    keys = {sources.dedupe_key(url)}
    # A gh_jid link on a company site knows the job id but not the board token.
    likes = [f"gh:%:{k[5:]}" for k in keys if k.startswith("gh:*:")]
    cond = " OR ".join([f"j.key IN ({','.join('?' * len(keys))})"] + ["j.key LIKE ?"] * len(likes))
    with lock:
        r = con.execute(f"""SELECT j.*, COALESCE(a.status,'new') AS status, a.resume AS chosen_resume FROM jobs j
                            LEFT JOIN apps a ON a.key=j.key WHERE j.active=1 AND ({cond})
                            LIMIT 1""", [*keys, *likes]).fetchone()
    if not r:
        return {"job": None}
    j = db.row_to_job(r)
    j["resume"] = j.pop("chosen_resume") or rules.resume_for(j["title"])
    return {"job": j}


@app.get("/api/stats")
def stats():
    with lock:
        by_status = dict(con.execute("SELECT status, COUNT(*) FROM apps GROUP BY status").fetchall())
        by_region = dict(con.execute("SELECT region, COUNT(*) FROM jobs WHERE active=1 GROUP BY region").fetchall())
        new24 = con.execute("SELECT COUNT(*) FROM jobs WHERE active=1 AND region IN ('india','remote') AND first_seen > ?",
                            (time.time() - 86400,)).fetchone()[0]
        last = con.execute("SELECT finished, jobs, new_jobs, report FROM runs ORDER BY id DESC LIMIT 1").fetchone()
        tiers = dict(con.execute("SELECT tier, COUNT(*) FROM picks GROUP BY tier").fetchall())
        mail = dict(con.execute("SELECT status, COUNT(*) FROM outreach GROUP BY status").fetchall())
    rep = json.loads(last["report"]) if last else []
    return {"by_status": by_status, "by_region": by_region, "new_24h_india_remote": new24,
            "last_refresh": last["finished"] if last else None, "boards": len(rep),
            "boards_failed": sum(not r["ok"] for r in rep), "picks": tiers, "mail": mail, "refreshing": state["refreshing"], "last_error": state["last_error"]}


@app.post("/api/refresh")
def trigger_refresh():
    if busy.locked():
        return {"started": False, "reason": "already running"}
    threading.Thread(target=_refresh_and_verify, daemon=True).start()
    return {"started": True}


@app.get("/api/verify")
def get_verify():
    if verify.REPORT_PATH.exists():
        return json.loads(verify.REPORT_PATH.read_text(encoding="utf-8"))
    return {"at": None, "passed": None, "checks": []}


@app.post("/api/verify")
def run_verify(online: bool = False):
    if not busy.acquire(blocking=False):
        raise HTTPException(409, "a refresh or self-check is already running")
    try:
        return verify.run_all(online=online)
    finally:
        busy.release()


# ------------------------------------------------------------------ profile + resumes (for the extension)
@app.get("/api/profile")
def profile():
    return public_profile(load_profile())


@app.get("/api/resume/{variant}")
def resume(variant: str):
    paths = load_profile()["resume_paths"]
    path = paths.get(variant) or paths.get("general")
    if variant.startswith("t-"):  # a resume made for one job by hunter.tailor
        try:
            path = tailor.slug_path(variant[2:], "pdf")
        except ValueError:
            raise HTTPException(400, "bad resume name")
    if not path or not path.exists():
        raise HTTPException(404, f"no resume for {variant}")
    return FileResponse(path, media_type="application/pdf", filename=path.name)


# ------------------------------------------------------------------ answer drafts via local Ollama ($0)
class DraftIn(BaseModel):
    key: str | None = None
    question: str
    company: str | None = None
    title: str | None = None
    page_text: str | None = None


@app.post("/api/draft")
def draft(body: DraftIn):
    p = load_profile()
    job_text, company, title = body.page_text or "", body.company or "", body.title or ""
    if body.key:
        with lock:
            r = con.execute("SELECT company, title, description FROM jobs WHERE key=?", (body.key,)).fetchone()
        if r:
            company, title, job_text = r["company"], r["title"], r["description"] or job_text
    facts = "\n".join("- " + f for f in p.get("facts", []))
    base = f"""You are helping a student answer one question on an internship application. Write the answer in first person.
Rules:
- Every claim about the student must come from STUDENT FACTS. Never invent numbers, employers, tools or tasks.
- The JOB DESCRIPTION describes the employer's work, not the student's. You may say why it interests the student,
  never that the student already did it.
- Plain and specific, no buzzwords or flattery. At most 120 words unless the question asks for more. No greeting or sign-off.

STUDENT FACTS:
{facts}

ROLE: {title} at {company}
JOB DESCRIPTION (may be empty):
{job_text[:3500]}

QUESTION: {body.question}
"""
    try:
        text = _ollama(base + "\nANSWER:")
        # Second pass, a separate call acting as checker: the drafting model tends to borrow tasks from the
        # job description and attribute them to the student.
        bad = _unsupported(text, facts)
        if bad:
            text = _ollama(base + "\nDo NOT claim any of these, they are not in the facts:\n" +
                           "\n".join(f"- {b}" for b in bad) + "\n\nANSWER:")
            bad = _unsupported(text, facts)
    except httpx.HTTPError as e:
        raise HTTPException(503, f"Ollama not reachable at {OLLAMA} ({type(e).__name__}). Start Ollama and pull {OLLAMA_MODEL}.")
    note = "Draft from a local model, fact-checked against your profile. Read and edit before submitting."
    if bad:
        note = "Could not remove these unsupported claims, edit them out: " + "; ".join(bad)
    return {"answer": text, "model": OLLAMA_MODEL, "unsupported": bad, "note": note}


def _ollama(prompt: str, fmt: str | None = None) -> str:
    body = {"model": OLLAMA_MODEL, "prompt": prompt, "stream": False, "options": {"temperature": 0.2, "num_ctx": 4096}}
    if fmt:
        body["format"] = fmt
    r = httpx.post(f"{OLLAMA}/api/generate", json=body, timeout=240)
    r.raise_for_status()
    return r.json().get("response", "").strip()


def _unsupported(answer: str, facts: str) -> list[str]:
    out = _ollama(f"""Check a job-application answer against the applicant's facts.
List every claim the answer makes about what the applicant HAS DONE, BUILT, USED or ACHIEVED that the facts do not support.
Interest, motivation and plans ("I want to learn X") are not claims; ignore them.
Return JSON: {{"unsupported": ["short quote of each unsupported claim"]}}. Use an empty list when everything is supported.

FACTS:
{facts}

ANSWER:
{answer}
""", fmt="json")
    try:
        items = json.loads(out).get("unsupported", [])
        return [str(i)[:160] for i in items if str(i).strip()][:6]
    except (ValueError, AttributeError):
        return []


# ------------------------------------------------------------------ picks + outreach drafts
@app.get("/api/picks")
def get_picks():
    with lock:
        rows = con.execute("""SELECT p.score, p.tier, p.reasons, p.skills, p.missing, p.resume, p.resume_note, j.*,
                                     COALESCE(a.status,'new') AS status, o.status AS mail_status, o.to_addr, o.kind AS mail_kind,
                                     o.source_url AS mail_source, o.note AS mail_note, o.gmail_url, o.eml,
                                     o.subject AS mail_subject, o.body AS mail_body, o.gmail_draft_url, o.sent_at
                              FROM picks p JOIN jobs j ON j.key=p.key LEFT JOIN apps a ON a.key=p.key
                              LEFT JOIN outreach o ON o.company=j.company ORDER BY p.score DESC, j.company""").fetchall()
    out = []
    for r in rows:
        j = db.row_to_job(r)
        j.update(score=r["score"], tier=r["tier"], reasons=json.loads(r["reasons"]), skills=json.loads(r["skills"]),
                 missing=json.loads(r["missing"]), resume=r["resume"], resume_note=r["resume_note"],
                 mail={"status": r["mail_status"], "to": r["to_addr"], "kind": r["mail_kind"], "source": r["mail_source"],
                       "note": r["mail_note"], "gmail": r["gmail_url"], "has_eml": bool(r["eml"]),
                       "subject": r["mail_subject"], "body": r["mail_body"], "gmail_draft": r["gmail_draft_url"], "sent_at": r["sent_at"]},
                 remote=any(rules.REMOTE_RE.search(loc) for loc in j["locations"]))
        out.append(j)
    return out


@app.get("/api/outreach")
def list_outreach():
    """Every pick company: drafted, sent, or why there is no email (no published address, address reserved for other use)."""
    with lock:
        rows = con.execute("""SELECT o.company, o.status, o.to_addr, o.kind, o.source_url, o.note, o.subject, o.gmail_draft_url,
                                     o.sent_at, o.created, j.title, p.score FROM outreach o LEFT JOIN jobs j ON j.key=o.key
                              LEFT JOIN picks p ON p.key=o.key ORDER BY o.status='sent' DESC, o.status='drafted' DESC, p.score DESC""").fetchall()
    return [dict(r) for r in rows]


@app.get("/api/outreach/{company}/eml")
def outreach_eml(company: str):
    with lock:
        r = con.execute("SELECT eml FROM outreach WHERE company=?", (company,)).fetchone()
    if not r or not r["eml"]:
        raise HTTPException(404, "no draft for this company")
    path = (db.DATA / "outreach" / os.path.basename(r["eml"])).resolve()
    if not path.exists():
        raise HTTPException(404, "draft file missing; run python -m hunter.outreach")
    return FileResponse(path, media_type="message/rfc822", filename=path.name)


class MailIn(BaseModel):
    company: str
    status: str


@app.post("/api/outreach/status")
def outreach_status(body: MailIn):
    """You send the email yourself; this only records that you did (or undoes it)."""
    if body.status not in ("drafted", "sent"):
        raise HTTPException(400, "status must be drafted or sent")
    with lock:
        now = time.time()
        n = con.execute("UPDATE outreach SET status=?, updated=?, sent_at=? WHERE company=? AND to_addr IS NOT NULL",
                        (body.status, now, now if body.status == "sent" else None, body.company)).rowcount
        con.commit()
    if not n:
        raise HTTPException(404, "no draft for this company")
    return {"ok": True}


@app.get("/api/remote-programs")
def remote_programs():
    return json.loads((db.DATA / "remote_programs.json").read_text(encoding="utf-8"))


# ------------------------------------------------------------------ more sources (no API, links only)
@app.get("/api/links")
def links():
    q = "data science intern"
    return [
        {"name": "Internshala: data science", "url": "https://internshala.com/internships/data-science-internship/"},
        {"name": "Internshala: machine learning", "url": "https://internshala.com/internships/machine-learning-internship/"},
        {"name": "Internshala: Python / Django", "url": "https://internshala.com/internships/python-django-internship/"},
        {"name": "Internshala: web development", "url": "https://internshala.com/internships/web-development-internship/"},
        {"name": "Internshala: front end", "url": "https://internshala.com/internships/front-end-development-internship/"},
        {"name": "Internshala: back end", "url": "https://internshala.com/internships/backend-development-internship/"},
        {"name": "Internshala: full stack", "url": "https://internshala.com/internships/full-stack-development-internship/"},
        {"name": "LinkedIn: DS/ML internships in India (past week)", "url": "https://www.linkedin.com/jobs/search/?keywords=data%20science%20OR%20machine%20learning%20intern&location=India&f_E=1&f_TPR=r604800"},
        {"name": "LinkedIn: software / web internships in India (past week)", "url": "https://www.linkedin.com/jobs/search/?keywords=software%20OR%20frontend%20OR%20backend%20OR%20full%20stack%20OR%20python%20intern&location=India&f_E=1&f_TPR=r604800"},
        # Its licence forbids reusing the data, so it is a link to read, not a source to import.
        {"name": "Sarthzk internship-tracker: tech internships in India, 160+ career pages", "url": "https://github.com/Sarthzk/internship-tracker"},
        {"name": "Unstop: internships", "url": "https://unstop.com/internships"},
        {"name": "Wellfound (AngelList) India", "url": "https://wellfound.com/role/l/data-scientist-intern/india"},
        {"name": "Microsoft: students and graduates", "url": "https://careers.microsoft.com/v2/global/en/students"},
        {"name": "Google: students", "url": "https://www.google.com/about/careers/applications/jobs/results/?location=India&target_level=INTERN_AND_APPRENTICE"},
        {"name": "Amazon: student programs India", "url": "https://www.amazon.jobs/en/business_categories/student-programs?country=IND"},
        {"name": "Simplify: Summer 2027 list", "url": "https://github.com/SimplifyJobs/Summer2027-Internships"},
        {"name": "Naukri: data science internships", "url": f"https://www.naukri.com/{q.replace(' ', '-')}-jobs-in-india"},
        {"name": "Cutshort", "url": "https://cutshort.io/jobs/data-science-jobs"},
    ]


# Extension code is public anyway; serving it lets the filler be tested on live pages without installing it.
app.mount("/ext", StaticFiles(directory=str(db.ROOT / "extension")), name="ext")
app.mount("/", StaticFiles(directory=str(db.ROOT / "web"), html=True), name="web")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=PORT)
