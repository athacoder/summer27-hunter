"""Self-check that runs after every refresh (and on demand from the dashboard).

Each check re-derives a fact a second way instead of trusting the first pass:
  - region and internship tags are re-checked with independent, simpler rules
  - a sample of top jobs is re-fetched one by one from the ATS to confirm it is still open
  - resume files are opened and checked to be real, current PDFs
  - the unit tests (Python rules + JS form filler) are run
Result: data/verify_report.json, shown on the dashboard. Any "fail" makes passed=False.
"""
import json
import re
import subprocess
import sys
import time
from pathlib import Path

import httpx

from . import db
from .profile import load_profile

REPORT_PATH = db.DATA / "verify_report.json"
CONFLICTS_PATH = db.DATA / "merge_conflicts.json"
# Workday requisitions (JR2024174, R-71005, REQ54344), Lever/Ashby UUIDs, Greenhouse/iCIMS numeric ids.
JOB_ID_RE = re.compile(r"(?<![A-Za-z0-9])((?:JR|REQ|R)[-_]?\d{4,}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|\d{6,})(?![0-9])")
# A separate gazetteer from rules.INDIA_PLACES (all states and union territories, plus country codes) so the
# cross-check can disagree with the tagger instead of repeating it.
INDIA_GAZETTEER = ["india", "andhra pradesh", "arunachal pradesh", "assam", "bihar", "chhattisgarh", "goa", "gujarat", "haryana",
                   "himachal pradesh", "jharkhand", "karnataka", "kerala", "madhya pradesh", "maharashtra", "manipur", "meghalaya",
                   "mizoram", "nagaland", "odisha", "punjab", "rajasthan", "sikkim", "tamil nadu", "telangana", "tripura",
                   "uttar pradesh", "uttarakhand", "west bengal", "andaman", "chandigarh", "dadra", "daman", "delhi", "jammu",
                   "kashmir", "ladakh", "lakshadweep", "puducherry", "bengaluru", "bangalore", "mumbai", "hyderabad", "chennai",
                   "kolkata", "pune", "ahmedabad", "jaipur", "lucknow", "noida", "gurugram", "gurgaon", "kochi", "indore", "nagpur",
                   "bhubaneswar", "visakhapatnam", "coimbatore", "thiruvananthapuram", "trivandrum", "mysuru", "mysore", "mangalore",
                   "manipal", "vadodara", "surat", "bhopal", "patna", "guwahati", "mohali", "gandhinagar", "nashik", "thane"]
# Country words in any case, or a trailing two-letter US/CA state code ("Austin, TX"), but not India's "IN".
FOREIGN_WORDS = re.compile(r"(?i:\b(united states|usa|us|canada|uk|united kingdom|germany|france|japan|pakistan|sindh|singapore|"
                           r"australia|brazil|mexico|ireland|netherlands|poland|spain|israel|china|serbia|armenia)\b)"
                           r"|,\s*(?!IN\b)[A-Z]{2}\s*$")
CLOSED_RE = re.compile(r"(no longer (accepting|available|open)|job (is )?(not found|closed|has been filled)|position has been filled|this job has expired|page you are looking for)", re.I)


def _check(name, status, detail, items=None):
    return {"name": name, "status": status, "detail": detail, "items": (items or [])[:15]}


def check_integrity(con):
    rows = [db.row_to_job(r) for r in con.execute("SELECT * FROM jobs WHERE active=1")]
    bad = [f"{r['company']} | {r['title']}" for r in rows
           if not (r["title"] and r["company"] and str(r["apply_url"]).startswith("https://"))]
    seen, dups = {}, []
    for r in rows:
        # Compare by the ATS's own job id pulled from either link, not by our dedupe key or the raw URL:
        # the same posting reached via Simplify and via the ATS has different URLs but the same id.
        ids = JOB_ID_RE.findall(f"{r['url']} {r['apply_url']}")
        title = " ".join(re.findall(r"[a-z0-9]+", r["title"].lower()))
        k = (r["company"].lower().strip(), ids[-1].lower(), title) if ids else (r["company"].lower(), title, r["apply_url"])
        if k in seen:
            dups.append(f"{r['company']} | {r['title']} (same id as {seen[k]})")
        seen[k] = r["key"]
    # Keys that collected two different titles during the last merge: a key format that loses information.
    conflicts = json.loads(CONFLICTS_PATH.read_text(encoding="utf-8")) if CONFLICTS_PATH.exists() else []
    status = "fail" if bad else ("warn" if dups or conflicts else "pass")
    return _check("Data integrity", status, f"{len(rows)} active jobs; {len(bad)} malformed; {len(dups)} duplicate rows; "
                  f"{len(conflicts)} keys with two titles", bad + dups + [f"merge conflict: {c}" for c in conflicts])


def check_region(con):
    """Second opinion on region using a plain country/city list instead of the tagger's regexes."""
    wrong = []
    for r in con.execute("SELECT company, title, locations, region FROM jobs WHERE active=1"):
        raw = json.loads(r["locations"])
        locs = [l.lower() for l in raw]
        says_india = any(re.search(r"\bIND\b", l) for l in raw) or any(  # not "IN": that is also Indiana
            any(re.search(rf"(^|[^a-z]){w}([^a-z]|$)", l) for w in INDIA_GAZETTEER) for l in locs if "indiana" not in l)
        foreign = any(FOREIGN_WORDS.search(l) for l in raw)
        if r["region"] == "india" and not says_india:
            wrong.append(f"tagged India but locations={locs[:3]}: {r['company']} | {r['title']}")
        if r["region"] != "india" and says_india and not foreign:
            wrong.append(f"India location missed ({r['region']}): {r['company']} | {r['title']} {locs[:3]}")
        if r["region"] == "remote" and foreign:
            wrong.append(f"tagged open-remote but locked to a country: {r['company']} | {r['title']} {raw[:3]}")
    return _check("Region tags (cross-check)", "fail" if wrong else "pass", f"{len(wrong)} disagreements", wrong)


def check_internship(con):
    wrong = [f"{r['company']} | {r['title']}" for r in con.execute("SELECT company, title, source FROM jobs WHERE active=1")
             if r["source"] != "simplify" and not re.search(r"intern|co-?op|apprentic|trainee|summer (analyst|associate)", r["title"], re.I)]
    return _check("Only internships stored", "fail" if wrong else "pass", f"{len(wrong)} non-internship titles", wrong)


def _verdict(code: int) -> bool | None:
    """Only 404/410 prove a job is gone; 403/429/5xx are bot walls or outages."""
    return True if code == 200 else False if code in (404, 410) else None


def _still_open(client, job) -> tuple[bool | None, str]:
    """Ask the ATS about this one job through a different endpoint than the board listing."""
    url, key = job["apply_url"], job["key"]
    try:
        if key.startswith("gh:") and not key.startswith("gh:*"):
            _, board, jid = key.split(":")
            r = client.get(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{jid}")
            return _verdict(r.status_code), f"greenhouse api {r.status_code}"
        if key.startswith("lever:"):
            _, co, jid = key.split(":")
            r = client.get(f"https://api.lever.co/v0/postings/{co}/{jid}")
            return _verdict(r.status_code), f"lever api {r.status_code}"
        if key.startswith("ashby:"):
            _, co, jid = key.split(":")
            r = client.get(f"https://api.ashbyhq.com/posting-api/job-board/{co}")
            if r.status_code != 200:
                return _verdict(r.status_code), f"ashby board {r.status_code}"
            ids = {j.get("id") for j in r.json().get("jobs", [])}
            return jid in ids, f"ashby board {'lists' if jid in ids else 'does not list'} it"
        if key.startswith("sr:"):
            _, co, jid = key.split(":")
            r = client.get(f"https://api.smartrecruiters.com/v1/companies/{co}/postings/{jid}")
            return _verdict(r.status_code), f"smartrecruiters api {r.status_code}"
        m = re.match(r"https://himalayas\.app/companies/([^/]+)/jobs/([^/?#]+)", job["url"])
        if m:  # the job page blocks bots; the API has a per-job endpoint meant for this check
            r = client.get(f"https://himalayas.app/jobs/api/companies/{m.group(1)}/jobs/{m.group(2)}")
            if r.status_code == 200:
                exp = r.json().get("job", {}).get("expiryDate") or 0
                return exp > time.time(), f"himalayas api, expires {time.strftime('%Y-%m-%d', time.gmtime(exp))}"
            return _verdict(r.status_code), f"himalayas api {r.status_code}"
        r = client.get(job["url"])
        if "myworkdayjobs.com" in str(r.url):
            # Workday serves a 200 shell page for closed jobs too; its config says whether the posting is live.
            m = re.search(r"postingAvailable:\s*(true|false)", r.text)
            if m:
                return m.group(1) == "true", f"workday postingAvailable {m.group(1)}"
        if r.status_code in (404, 410):
            return False, f"HTTP {r.status_code}"
        if r.status_code >= 400:  # 403/429/5xx = bot wall or outage, not proof the job closed
            return None, f"HTTP {r.status_code}"
        if CLOSED_RE.search(r.text[:200000]):
            return False, "page says closed"
        return True, f"HTTP {r.status_code}"
    except Exception as e:
        return None, f"{type(e).__name__}"


def check_live(con, n=20):
    rows = [db.row_to_job(r) for r in con.execute(
        "SELECT * FROM jobs WHERE active=1 AND region IN ('india','remote') ORDER BY score DESC LIMIT ?", (n,))]
    dead, unknown = [], []
    with httpx.Client(timeout=20, follow_redirects=True, headers={"User-Agent": "summer27-hunter/1.0"}) as c:
        for j in rows:
            ok, why = _still_open(c, j)
            if ok is False:
                dead.append((j["key"], f"{j['company']} | {j['title']} ({why})"))
            elif ok is None:
                unknown.append(f"{j['company']} | {j['title']} ({why})")
            time.sleep(0.3)
    # Write once, after the network calls, so the server is never locked out while we wait on HTTP.
    if dead:
        con.executemany("UPDATE jobs SET active=0 WHERE key=?", [(k,) for k, _ in dead])
        con.commit()
    dead = [d for _, d in dead]
    status = "warn" if dead or unknown else "pass"
    return _check("Top jobs still open (re-fetched)", status,
                  f"{len(rows) - len(dead) - len(unknown)}/{len(rows)} confirmed open; {len(dead)} closed and hidden; {len(unknown)} unreachable",
                  dead + unknown)


def check_resumes():
    p = load_profile()
    problems, warns = [], []
    for variant, path in p["resume_paths"].items():
        if not path.exists():
            problems.append(f"{variant}: missing {path}")
            continue
        if path.read_bytes()[:4] != b"%PDF":
            problems.append(f"{variant}: not a PDF")
        tex = path.with_suffix(".tex")
        if tex.exists() and tex.stat().st_mtime > path.stat().st_mtime + 60:
            warns.append(f"{variant}: {tex.name} is newer than the PDF; recompile before applying")
        if path.read_bytes()[:4] == b"%PDF" and (odd := unreadable_text(path)):
            warns.append(f"{variant}: resume parsers will misread {odd} (ligatures or unmapped glyphs)")
    status = "fail" if problems else ("warn" if warns else "pass")
    return _check("Resume files", status, f"{len(p['resume_paths'])} variants", problems + warns)


def unreadable_text(pdf) -> str:
    """Characters an applicant tracking system can't match as letters: fi/ff ligatures and raw control codes."""
    import pymupdf
    odd = odd_words("".join(page.get_text() for page in pymupdf.open(str(pdf))))
    return f"{len(odd)} words, e.g. {ascii(odd[0])}" if odd else ""


def odd_words(text: str) -> list[str]:
    return re.findall(r"\w*[ﬀ-ﬆ\x00-\x08\x0b\x0c\x0e-\x1f]\w*", text)


def check_profile():
    p = load_profile()
    errs = []
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", p.get("email", "")):
        errs.append("email looks wrong")
    if len(re.sub(r"\D", "", p.get("phone", ""))) < 10:
        errs.append("phone has fewer than 10 digits")
    for f in ("first_name", "last_name", "school", "degree", "grad_year", "linkedin"):
        if not p.get(f):
            errs.append(f"{f} is empty")
    # Cross-check contact details against the resume source, the document recruiters will compare them to.
    tex = p["resume_paths"]["general"].with_suffix(".tex")
    if tex.exists():
        t = tex.read_text(encoding="utf-8", errors="ignore")
        digits = re.sub(r"\D", "", t)
        for f in ("phone", "phone_national"):
            if re.sub(r"\D", "", p.get(f, ""))[-10:] not in digits:
                errs.append(f"{f} does not match the resume")
        for f in ("email", "linkedin", "github"):
            core = re.sub(r"^https?://(www\.)?", "", p.get(f, "")).rstrip("/")
            if core and core not in t:
                errs.append(f"{f} does not match the resume")
        if p.get("gpa") and p["gpa"] not in t:
            errs.append("gpa does not match the resume")
    unconf = p.get("_unconfirmed", [])
    status = "fail" if errs else ("warn" if unconf else "pass")
    return _check("Profile", status, f"{len(errs)} errors; {len(unconf)} fields still unconfirmed", errs + [f"unconfirmed: {u}" for u in unconf])


def check_freshness(con):
    r = con.execute("SELECT finished, report FROM runs ORDER BY id DESC LIMIT 1").fetchone()
    if not r:
        return _check("Last refresh", "fail", "never refreshed")
    age_h = (time.time() - r["finished"]) / 3600
    failed = [f"{x['source']}/{x['board']}: {x.get('error', '')}" for x in json.loads(r["report"]) if not x["ok"]]
    status = "fail" if age_h > 30 else ("warn" if failed else "pass")
    return _check("Last refresh", status, f"{age_h:.1f} h ago; {len(failed)} boards failed", failed)


def check_tests():
    root = db.ROOT
    py = subprocess.run([sys.executable, "-m", "pytest", "-q", "--no-header", "-p", "no:cacheprovider", "tests"],
                        cwd=root, capture_output=True, text=True, timeout=300)
    js = subprocess.run(["node", "--test", "--test-reporter=tap", "tests/filler.test.js", "tests/content.test.js"], cwd=root, capture_output=True, text=True, timeout=300, shell=sys.platform == "win32")
    py_tail = (py.stdout.strip().splitlines() or ["(no output)"])[-1]
    js_sum = " ".join(l.strip("# ") for l in js.stdout.splitlines() if re.match(r"# (pass|fail) ", l))
    ok = py.returncode == 0 and js.returncode == 0
    items = [] if ok else (py.stdout[-1500:].splitlines() + js.stdout[-1500:].splitlines())[-15:]
    return _check("Unit tests", "pass" if ok else "fail", f"python: {py_tail} | js: {js_sum or 'no summary'}", items)


def run_all(online=True) -> dict:
    con = db.connect()
    checks = [check_freshness(con), check_integrity(con), check_region(con), check_internship(con),
              check_resumes(), check_profile(), check_tests()]
    if online:
        checks.append(check_live(con))
    rep = {"at": time.time(), "passed": all(c["status"] != "fail" for c in checks), "checks": checks}
    REPORT_PATH.parent.mkdir(exist_ok=True)
    REPORT_PATH.write_text(json.dumps(rep, indent=1), encoding="utf-8")
    return rep


def format_report(rep: dict) -> str:
    icon = {"pass": "PASS", "warn": "WARN", "fail": "FAIL"}
    lines = [f"Self-check: {'PASSED' if rep['passed'] else 'FAILED'}"]
    for c in rep["checks"]:
        lines.append(f"  [{icon[c['status']]}] {c['name']}: {c['detail']}")
        lines += [f"         - {i}" for i in c["items"][:5]]
    return "\n".join(lines)


if __name__ == "__main__":
    r = run_all(online="--offline" not in sys.argv)
    print(format_report(r))
    sys.exit(0 if r["passed"] else 1)
