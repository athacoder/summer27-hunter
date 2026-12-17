"""Which internships to apply to: a fit score you can read, and a ready resume for each pick.

    python -m hunter.picks            # fetch posting text, score, pick, prepare resumes
    python -m hunter.picks --no-build # same, without compiling resumes

Fit starts at 100 and loses points for named reasons, so a score always explains itself:
  field      not your field -45, hardware/embedded -30, adjacent (security, QA, devops) -10
  skills     up to -35 for skills the posting names that none of your resumes show
  timing     6-month or January start -30, off-cycle term -30, term not stated -5
  batch      "2027 graduates" / final-year only -25, graduates or 2026 batch -30
  community  "membership of our community" required to be eligible -30
  place      remote with no country -25 (usually US-only), abroad with sponsorship -35
Ineligible (excluded, not scored): past term, PhD/Master's only, abroad without stated sponsorship,
campus hiring for another college ("BITS Pilani - Software Engineering Intern").
A 90+ pick is your field, India or India-remote, no timing clash, and your resumes cover most skills it names.
"""
import asyncio
import json
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

import httpx

from . import db, sources, tailor
from .profile import load_profile

TARGET = 50
PER_COMPANY = 3
TIER_A = 90
FLOOR = 60  # below this a role is not worth an application, even to reach the target count

HARDWARE = re.compile(r"\b(embedded|firmware|hardware|vlsi|asic|fpga|rtl|analog|mechanical|electrical|civil|chemical|"
                      r"manufacturing|process engineer|silicon|circuit|pcb|robotics hardware)\b", re.I)
ADJACENT = re.compile(r"\b(security|qa|quality assurance|test|testing|sdet|devops|sre|site reliability|sap|salesforce|"
                      r"network|it support|servicenow|mainframe|cobol)\b", re.I)
NOT_FIELD = re.compile(r"\bnon[- ]tech\b|\b(financ\w*|accounting|account(s|ant)|talent acquisition|recruit\w*|human resources|hr|marketing|sales|"
                       r"social media|content|legal|operations|supply chain|procurement|business development|graphic|"
                       r"copywrit\w*|customer success|customer support|community|events?|brand|public relations)\b", re.I)
ADVOCACY = re.compile(r"\b(developer (advocacy|relations|advocate)|devrel|technical writ\w*|solutions? (consultant|engineer)|pre-?sales)\b", re.I)
TECH = re.compile(r"\b(engineer\w*|developer|software|data|analy\w+|research\w*|scien\w+|machine learning|ai|ml|backend|"
                  r"front[- ]?end|back[- ]?end|full[- ]?stack|cloud|platform|product|technology|tech|programm\w+|sde|swe|it|"
                  r"web|python|java|javascript|typescript|django|flask|fastapi|react|node(\.?js)?|mern|mobile|android|ios|flutter|"
                  r"coding)\b", re.I)
LONG = re.compile(r"\b(5|five|6|six|11|eleven|12|twelve)[- ]?months?\b|\bduration:?\s*(1|one)[- ]?year\b|\bjan(uary)?\s*(-|–|to)\s*(jun|july)|\bimmediate(ly)? (joining|start)|"
                  r"\bfull[- ]time internship\b|\b(january|jan) 2027\b", re.I)
# A bare "summer" is often history ("2021 summer cohort"); only a 2027 summer or a summer-length window counts.
SUMMER = re.compile(r"\bsummer (of )?2027\b|\b2027 summer\b|\b(may|june)\s*(-|–|to)\s*(july|august|aug)\b|\b(8|10|12)[- ]?(to|-)?[- ]?(10|12)?[- ]?weeks\b", re.I)
FINAL_YEAR = re.compile(r"\b(2027 (graduates?|grads?|batch|pass ?outs?)|graduating,? (in |by )?2027|final year \(graduating 2027\)|class of 2027|final[- ]year students?( only)?)\b", re.I)
OLD_BATCH = re.compile(r"\b(2025|2026) (graduates?|batch|pass ?outs?)\b|\bgraduating (in|by) 2026\b|"
                       r"\b(fresh|recent) (engineering )?graduates\b|\bshould be a graduate\b|\bgraduate engineer(ing)? trainee\b|\beligibility\W+graduate\b", re.I)
MEMBERSHIP = re.compile(r"\bmembership of\b[^.\n]{0,60}\bcommunity\b", re.I)
OTHER_CAMPUS = re.compile(r"^\s*(IIT|IIIT|NIT|BITS|VIT|IISc)\b", re.I)  # "BITS Pilani - Software Engineering Intern"


def connect():
    return db.connect()


# ---------------------------------------------------------------- posting text
async def fetch_text(client, job: dict) -> tuple[str, str]:
    """(text, where it came from). Each ATS has a JSON endpoint with the full description; pages are the fallback."""
    if len(job.get("description") or "") > 400:
        return job["description"], "stored"
    key, url = job["key"], job["url"]
    try:
        if key.startswith("gh:") and not key.startswith("gh:*:"):
            _, board, jid = key.split(":")
            r = await client.get(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{jid}")
            if r.status_code == 200:
                return sources.strip_html(r.json().get("content", "")), "greenhouse api"
        if key.startswith("lever:"):
            _, co, jid = key.split(":")
            r = await client.get(f"https://api.lever.co/v0/postings/{co}/{jid}")
            if r.status_code == 200:
                d = r.json()
                parts = [d.get("descriptionPlain", "")] + [f"{l.get('text')}: {sources.strip_html(l.get('content', ''))}" for l in d.get("lists", [])]
                return "\n".join(parts + [d.get("additionalPlain", "")]), "lever api"
        if key.startswith("sr:"):
            _, co, jid = key.split(":")
            r = await client.get(f"https://api.smartrecruiters.com/v1/companies/{co}/postings/{jid}")
            if r.status_code == 200:
                sec = r.json().get("jobAd", {}).get("sections", {})
                return "\n".join(sources.strip_html(s.get("text", "")) for s in sec.values() if isinstance(s, dict)), "smartrecruiters api"
        if "myworkdayjobs.com" in url:
            u = urlparse(url)
            parts = [p for p in u.path.split("/") if p and p.lower() != "apply"]
            if parts and re.fullmatch(r"[a-z]{2}-[A-Z]{2}", parts[0]):
                parts = parts[1:]  # locale
            if len(parts) >= 2 and "job" in parts:
                site, rest = parts[0], "/".join(parts[parts.index("job"):])
                tenant = u.netloc.split(".")[0]
                r = await client.get(f"https://{u.netloc}/wday/cxs/{tenant}/{site}/{rest}")
                if r.status_code == 200:
                    return sources.strip_html(r.json().get("jobPostingInfo", {}).get("jobDescription", "")), "workday api"
        r = await client.get(url)
        text = sources.strip_html(re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", r.text))
        return (text[:20000], "page") if len(text) > 400 else (job.get("description") or "", "title only")
    except (httpx.HTTPError, ValueError, KeyError):
        return job.get("description") or "", "title only"


async def fill_texts(con, jobs: list[dict], max_age=7 * 86400) -> None:
    have = {r[0]: r[1] for r in con.execute("SELECT key, fetched FROM postings")}
    todo = [j for j in jobs if time.time() - have.get(j["key"], 0) > max_age]
    if not todo:
        return
    sem = asyncio.Semaphore(6)
    async with httpx.AsyncClient(timeout=25, headers=sources.UA, follow_redirects=True) as raw:
        client = sources.PoliteClient(raw)

        async def one(j):
            async with sem:
                return j["key"], *(await fetch_text(client, j))
        for key, text, src in await asyncio.gather(*map(one, todo)):
            con.execute("INSERT OR REPLACE INTO postings VALUES (?,?,?,?)", (key, text, src, time.time()))
    con.commit()


# ---------------------------------------------------------------- what you have
def corpus() -> str:
    """Everything true about you: every resume source and the profile's facts and skills."""
    p = load_profile()
    texts = [t.read_text(encoding="utf-8", errors="ignore") for t in tailor.resumes_dir().glob("Atharva_S_Resume_*.tex")]
    if not texts:  # sources moved away: the finished PDFs say the same things
        import pymupdf
        texts = ["".join(pg.get_text() for pg in pymupdf.open(str(p))) for p in tailor.resumes_dir().glob("Atharva_S_Resume_*.pdf")]
    texts += p.get("facts", []) + [w for ws in p["skills"].values() for w in ws]
    return re.sub(r"\\[a-zA-Z]+", " ", "\n".join(texts))


# ---------------------------------------------------------------- fit
def fit(job: dict, text: str, have: str, profile: dict) -> tuple[int | None, list[str], list[str], list[str]]:
    """(score or None if ineligible, reasons, posting skills you have, posting skills you lack)."""
    title, blob = job["title"], f"{job['title']}\n{text}"
    flags = job["flags"]
    if job["term"] == "2026 (past)":
        return None, ["term is in the past"], [], []
    if any(f.endswith("only") for f in flags):
        return None, [f for f in flags if f.endswith("only")], [], []
    if job["region"] == "abroad" and job.get("sponsorship") != "Offers Sponsorship":
        return None, ["abroad without stated visa sponsorship"], [], []
    if OTHER_CAMPUS.search(title):
        return None, ["campus hiring for another college"], [], []

    score, why = 100, []

    def lose(n, reason):
        nonlocal score
        score -= n
        why.append(f"-{n} {reason}")

    if NOT_FIELD.search(title):
        lose(45, "not your field")
    elif HARDWARE.search(title):
        lose(30, "hardware/embedded role")
    elif ADJACENT.search(title) or ADVOCACY.search(title):
        lose(10, "adjacent field")
    elif job["family"] == "general" and not TECH.search(title):
        lose(45, "not your field")

    words = tailor.keywords(blob, profile)
    have_l = have.lower()
    got = [w for w in words if re.search(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9+#])", have_l)]
    lack = [w for w in words if w not in got]
    if len(words) >= 3:
        n = round(35 * len(lack) / len(words))
        if n:
            lose(n, f"posting names {len(lack)} skill(s) your resumes don't show: {', '.join(lack[:6])}")
    else:
        lose(10, "posting text names few skills; judged mostly on title")

    if job["term"] == "Off-cycle 2027":
        lose(30, "off-cycle term (clashes with college)")
    elif LONG.search(blob) and not (job["term"] == "Summer 2027" or SUMMER.search(blob)):
        lose(30, "6-month or January start (clashes with college)")
    elif job["term"] != "Summer 2027" and not SUMMER.search(blob):
        lose(5, "term not stated")

    if OLD_BATCH.search(blob):
        lose(30, "asks for graduates or a 2025/2026 batch (you graduate 2028)")
    elif FINAL_YEAR.search(blob) or any("Final-year" in f for f in flags):
        lose(25, "asks for 2027 graduates / final-year students (you graduate 2028)")

    if MEMBERSHIP.search(blob):
        lose(30, "makes joining the company's own community a condition of eligibility")

    if "remote, country not stated" in flags:
        lose(25, "remote with no country stated (usually US-only)")
    elif job["region"] == "abroad":
        lose(35, "abroad: needs a work visa; US internships usually require enrolment at a US university")
    return max(0, score), why, got, lack


def run(build_resumes: bool = True, log=print) -> dict:
    con = connect()
    profile, have = load_profile(), corpus()
    rows = [db.row_to_job(r, with_description=True) for r in con.execute(
        "SELECT * FROM jobs WHERE active=1 AND (region IN ('india','remote') OR (region='abroad' AND sponsorship='Offers Sponsorship'))")]
    log(f"{len(rows)} candidates (India, remote, or abroad with sponsorship); fetching posting text")
    asyncio.run(fill_texts(con, rows))
    texts = {r[0]: r[1] for r in con.execute("SELECT key, text FROM postings")}
    scored = []
    for j in rows:
        s, why, got, lack = fit(j, texts.get(j["key"], ""), have, profile)
        if s is not None:
            scored.append((s, j, why, got, lack))
    scored.sort(key=lambda x: (-x[0], x[1]["company"]))
    # Community lists keep closed jobs for days: confirm each one is still open before it becomes a pick.
    closed, unsure = open_check(con, [x[1] for x in scored if x[0] >= FLOOR], log)
    # One pick per company and role: Honeywell lists one title five times, once per city.
    # At most PER_COMPANY per company: one recruiter posting ten near-identical roles must not crowd out everyone else.
    seen, per_co, unique = set(), {}, []
    for x in scored:
        co = x[1]["company"].lower()
        k = (co, db.role_words(x[1]["title"], x[1]["company"]))
        if x[1]["key"] not in closed and k not in seen and per_co.get(co, 0) < PER_COMPANY:
            seen.add(k)
            per_co[co] = per_co.get(co, 0) + 1
            unique.append(x)
    scored = unique
    for x in scored:
        if x[1]["key"] in unsure:
            x[2].append("could not confirm it is still open (site blocks checks)")
    a = [x for x in scored if x[0] >= TIER_A]
    b = [x for x in scored if FLOOR <= x[0] < TIER_A][:max(0, TARGET - len(a))]
    now = time.time()
    chosen = {x[1]["key"] for x in a + b}
    old = {r[0] for r in con.execute("SELECT key FROM picks")}
    con.executemany("DELETE FROM picks WHERE key=?", [(k,) for k in old - chosen])
    for tier, group in (("A", a), ("B", b)):
        for s, j, why, got, lack in group:
            con.execute("""INSERT INTO picks (key, score, tier, reasons, skills, missing, picked, updated) VALUES (?,?,?,?,?,?,?,?)
                ON CONFLICT(key) DO UPDATE SET score=excluded.score, tier=excluded.tier, reasons=excluded.reasons,
                skills=excluded.skills, missing=excluded.missing, updated=excluded.updated""",
                        (j["key"], s, tier, json.dumps(why), json.dumps(got), json.dumps(lack), now, now))
            cur = con.execute("SELECT status FROM apps WHERE key=?", (j["key"],)).fetchone()
            if not cur or cur[0] == "new":
                db.set_status(con, j["key"], "shortlisted")
    con.commit()
    summary = {"candidates": len(rows), "eligible": len(scored), "closed_now": len(closed), "tier_a": len(a), "tier_b": len(b),
               "below_floor": sum(1 for x in scored if x[0] < FLOOR)}
    log(json.dumps(summary))
    if build_resumes:
        prepare_resumes(con, log)
    return summary


def open_check(con, jobs: list[dict], log=print) -> tuple[set, set]:
    """(closed keys, unconfirmed keys). Closed jobs are marked inactive so the dashboard stops showing them."""
    from .verify import _still_open
    closed, unsure = set(), set()
    with httpx.Client(timeout=20, follow_redirects=True, headers=sources.UA) as c:
        for j in jobs:
            ok, why = _still_open(c, j)
            if ok is False:
                closed.add(j["key"])
                log(f"closed: {j['company']} | {j['title']} ({why})")
            elif ok is None:
                unsure.add(j["key"])
            time.sleep(0.2)
    con.executemany("UPDATE jobs SET active=0 WHERE key=?", [(k,) for k in closed])
    con.commit()
    return closed, unsure


# ---------------------------------------------------------------- resumes
SKILL_ROW = re.compile(r"^(\s*)((?:[^&\n%\\]|\\.)+?:)(\s*&\s*)(.+?)(\s*\\\\)\s*$", re.M)


def row_kind(label: str) -> str:
    """Rows are named differently in each resume ("AI/ML", "Data \\& Analytics"); this groups them."""
    l = label.lower()
    if re.search(r"core|coursework", l):
        return "core"
    if re.search(r"\b(data|analytics|ai|ml|genai|machine learning)\b", l):
        return "data"
    if re.search(r"language", l):
        return "lang"
    return "eng"


def _display(word: str, have: str) -> tuple[str, str] | None:
    """(row kind, whole item) as another resume of yours lists it in its Skills section, e.g. ("core", "Object-Oriented Design")."""
    pat = re.compile(rf"(?<![A-Za-z0-9]){re.escape(word)}s?(?![A-Za-z0-9+#])", re.I)
    for line in have.splitlines():
        kind, _, item = line.rpartition("\t")
        if pat.search(item):
            return kind or "eng", item
    return None


def tailor_skills(tex: str, wanted: list[str], have: str) -> tuple[str, list[str]]:
    """Put the posting's skills first in each Skills row; add a skill only if another resume of yours already shows it."""
    start = tex.find("section{Technical Skills}")
    if start < 0:
        return tex, []
    end = tex.find("\\end{tabularx}", start)
    head, block, tail = tex[:start], tex[start:end], tex[end:]
    want = [w.lower() for w in wanted]
    rank = lambda item: next((i for i, w in enumerate(want) if w in item.lower()), len(want))
    rows = list(SKILL_ROW.finditer(block))
    if not rows:
        return tex, []
    present = block.lower()
    added, out, last = [], [], 0
    # Each addition goes to the first row of the same kind it had in the resume it came from; no such row, no addition.
    first_of = {}
    for k, r in enumerate(rows):
        first_of.setdefault(row_kind(r.group(2)), k)
    extra = {}
    for w in wanted:
        d = _display(w, have) if w not in present else None
        if d and d[1].lower() not in present and d[0] in first_of and d[1] not in added:
            extra.setdefault(first_of[d[0]], []).append(d[1])
            added.append(d[1])
    for i, m in enumerate(rows):
        items = [x.strip() for x in re.split(r",(?![^()]*\))", m.group(4)) if x.strip()]
        items.sort(key=rank)  # stable: unmatched keep their order
        items += extra.get(i, [])
        out.append(block[last:m.start()] + f"{m.group(1)}{m.group(2)}{m.group(3)}{', '.join(items)}{m.group(5)}")
        last = m.end()
    out.append(block[last:])
    return head + "".join(out) + tail, added


def listed_skills() -> str:
    """Skills-section items from all your resumes, one per line: the only things that may be added to a Skills row.
    Bullet prose is left out, or "dashboards" and "natural language" would turn up as skills."""
    rows = []
    for t in tailor.resumes_dir().glob("Atharva_S_Resume_*.tex"):
        src = t.read_text(encoding="utf-8", errors="ignore")
        start = src.find("section{Technical Skills}")
        if start >= 0:
            for m in SKILL_ROW.finditer(src[start:src.find("\\end{tabularx}", start)]):
                rows += [f"{row_kind(m.group(2))}\t{x.strip()}" for x in re.split(r",(?![^()]*\))", m.group(4)) if x.strip()]
    return "\n".join(dict.fromkeys(rows))


def best_base(wanted: list[str]) -> Path:
    cands = [p for p in tailor.candidates() if p.stem != "Atharva_S_Resume_General"]  # superseded by General_Dec2026
    return max(cands, key=lambda p: (len(tailor.coverage(wanted, p.read_text(encoding="utf-8"))), p.stat().st_mtime))


def prepare_resumes(con, log=print, rebuild=False) -> None:
    picks = con.execute("SELECT p.key, p.skills, p.missing, p.resume, j.company, j.title, j.family FROM picks p JOIN jobs j ON j.key=p.key").fetchall()
    if not [p for p in tailor.candidates() if p.stem != "Atharva_S_Resume_General"]:
        # Without the .tex sources nothing can be tailored; hand out the matching ready-made PDF instead of failing the run.
        log(f"no resume .tex sources in {tailor.resumes_dir()}; new picks get your ready-made PDF for their field")
        paths = load_profile()["resume_paths"]
        for key, _, _, resume, company, title, family in picks:
            slug = tailor.slug_for(company, title)
            if tailor.slug_path(slug, "pdf").exists():  # built before the sources went
                if resume != f"t-{slug}":
                    con.execute("UPDATE picks SET resume=?, resume_note=? WHERE key=?", (f"t-{slug}", "tailored earlier for this posting", key))
            elif not resume or resume.startswith("t-"):
                variant = family if family in paths else "general"
                con.execute("UPDATE picks SET resume=?, resume_note=? WHERE key=?",
                            (variant, f"{paths[variant].stem.replace('Atharva_S_Resume_', '')} PDF as is (not tailored: .tex sources missing)", key))
        con.commit()
        return
    have = listed_skills()
    for key, skills, missing, resume, company, title, _ in picks:
        slug = tailor.slug_for(company, title)
        pdf = tailor.slug_path(slug, "pdf")
        if resume and pdf.exists() and not rebuild:
            continue
        wanted = json.loads(skills) + json.loads(missing)
        base = best_base(wanted)
        tex = tailor.slug_path(slug, "tex")
        src = re.sub(r"(?m)^(%\s*Atharva Shahagadkar - Resume for ).*$", lambda m: f"{m.group(1)}{company}: {title}", base.read_text(encoding="utf-8"), count=1)
        tailored, added = tailor_skills(src, json.loads(skills), have)
        tex.parent.mkdir(parents=True, exist_ok=True)
        tex.write_text(tailored, encoding="utf-8")
        tailor.ensure_no_ligatures(tex)
        try:
            out = tailor.compile_tex(tex)
            if tailor.pages(out) > 1 and added:  # the extra skills cost a line too many: keep the reordering only
                tex.write_text(tailor_skills(src, json.loads(skills), "")[0], encoding="utf-8")
                tailor.ensure_no_ligatures(tex)
                out, added = tailor.compile_tex(tex), []
            note = f"from {base.stem.replace('Atharva_S_Resume_', '')}; skills reordered for the posting" + \
                   (f"; added {', '.join(added)} (shown in your other resumes)" if added else "")
            if tailor.pages(out) > 1:
                note += "; WARNING: runs to 2 pages"
        except SystemExit as e:
            log(f"{company}: resume build failed: {str(e)[:200]}")
            continue
        variant = f"t-{slug}"
        con.execute("UPDATE picks SET resume=?, resume_note=? WHERE key=?", (variant, note, key))
        con.execute("UPDATE apps SET resume=? WHERE key=?", (variant, key))
        idx = json.loads(tailor.INDEX.read_text(encoding="utf-8")) if tailor.INDEX.exists() else {}
        tailor.TAILOR.mkdir(parents=True, exist_ok=True)
        tailor.INDEX.write_text(json.dumps({**idx, key: slug}, indent=1), encoding="utf-8")
        con.commit()
        log(f"resume ready: {pdf.name} ({note})")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    run(build_resumes="--no-build" not in sys.argv)
