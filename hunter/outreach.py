"""Cold-email drafts to the companies on your pick list. Drafts only: nothing here sends mail.

    python -m hunter.outreach          # find addresses, write drafts for picks that have none yet
    python -m hunter.outreach list     # what is drafted, and which companies have no published address

Only addresses the company publishes for hiring (careers@, jobs@, hr@, talent@...) on its own site or in its own job ad
are used, each with the page it came from; a general inbox (hello@, contact@, info@) is a fallback and is labelled so.
Personal addresses are never guessed or collected. Each draft becomes a .eml file (resume attached; opens as an unsent
draft in Outlook or Thunderbird) and a Gmail compose link (attach the resume yourself there).
"""
import html
import json
import re
import sys
import time
from email.message import EmailMessage
from pathlib import Path
from urllib.parse import quote, urljoin, urlparse
from urllib.robotparser import RobotFileParser

import httpx

from . import db, sources, tailor
from .profile import load_profile

OUT = db.DATA / "outreach"
DOMAINS = db.DATA / "company_domains.json"
HIRING = re.compile(r"^(careers?|jobs?|hr|hiring|recruit\w*|talent\w*|internships?|interns?|campus\w*|people|join\w*|"
                    r"work\w*|apply|resumes?|cv|university|grads?|graduates?|opportunit\w*)$", re.I)
GENERAL = re.compile(r"^(hello|hi|contact|info|connect|team|reach\w*)$", re.I)
# A general inbox the page itself labels as being for something else (CloudSEK's info@ is "customer service").
OTHER_USE = re.compile(r"customer (service|support|care)|support|sales|press|media|privacy|grievance|legal|security|billing|partner", re.I)
# Any address, hiring ones included, that the page reserves for one purpose (SambaNova's recruiting@ is
# "for accommodation requests only") must not get a cold application.
RESTRICTED = re.compile(r"accommodation|accessibility|disabilit|for [\w\s/-]{0,40} only|do not send|not accept (resumes|applications)", re.I)
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
PAGES = ["", "careers", "jobs", "join-us", "contact", "contact-us", "about", "about-us", "company"]
LINK_HINT = re.compile(r"career|jobs|join|contact|about|work-with-us|hiring", re.I)

# The storyline is the user's own (2026-12-07): drawn to what intimidates others, calm in how much is left to learn.
# Defaults only: your own wording goes in profile.json as "story_open" and "story_ask"
# ({availability} is filled from the profile), so personal text stays out of the code.
STORY_OPEN = ("I learn fastest on problems that look too big at first, and I build things end to end to find out "
              "what I don't know yet.")
STORY_ASK = ("I'd like to be considered for your summer intern team. I'm available {availability}, my resume is "
             "attached, and I'd be glad to do a take-home task or a short call whenever it suits you.")

# (tags, subject hook, "That instinct is what led me to ...", "It's also why I ..."). Every fact is from profile.json
# facts or the resumes. Each job gets the two whose tags fit it best: the first told in full, the second in one line.
HIGHLIGHTS = [
    ({"backend", "fastapi", "react", "full stack", "frontend", "python", "ci", "security", "sde", "software", "ai", "agent"},
     "built a 6-agent AI pipeline as an intern",
     "spend July 2026 at Adinova as an AI & Data Transformation intern, building a 6-agent AI content pipeline with FastAPI and "
     "React, finding and fixing a path-traversal flaw, and setting up test suites so nothing could merge without passing CI.",
     "spent July 2026 at Adinova as an AI & Data Transformation intern, building a 6-agent AI content pipeline with FastAPI and React."),
    ({"database", "databases", "sql", "systems", "backend", "c", "java", "data structures", "algorithms", "sde", "software", "storage"},
     "wrote a database engine from scratch",
     "write MiniDB, a relational database engine, from scratch: a SQL parser, B+Tree indexes, a buffer pool, two-phase locking "
     "and write-ahead-log crash recovery, all held together by 227 tests.",
     "wrote MiniDB, a relational database engine built from scratch and held together by 227 tests."),
    ({"llm", "llms", "rag", "ml", "ai", "machine learning", "observability", "platform", "python", "research", "data"},
     "built a root-cause tool for LLM pipelines",
     "build TraceLens, a Python SDK and dashboard that works out why a RAG or LLM pipeline failed. Its 8 detectors named the "
     "right root cause in 96 of 96 test cases, with no false alarms on 16 healthy runs.",
     "built TraceLens, a tool that pinpoints why an LLM pipeline failed (the right root cause in 96 of 96 test cases)."),
    ({"llm", "llms", "ml", "testing", "statistics", "research", "quality", "evaluation", "ci", "data"},
     "built a CI gate that catches LLM regressions",
     "build Tripwire, a CI gate that uses bootstrap and McNemar tests to tell whether a change made an LLM worse. It caught 99% "
     "of real regressions at a 3% false-alarm rate.",
     "built Tripwire, a CI gate that caught 99% of real LLM regressions at a 3% false-alarm rate."),
    ({"data", "analytics", "analyst", "pandas", "sql", "power bi", "etl", "dashboard", "dashboards", "reporting"},
     "built reporting pipelines over 15 years of sales data",
     "spend January 2026 as a data analyst intern at Future Interns, turning 10-15 years of sales data into reproducible Pandas "
     "reporting pipelines and Power BI dashboards.",
     "spent January 2026 as a data analyst intern at Future Interns, building reporting pipelines over 10-15 years of sales data."),
    ({"ml", "machine learning", "react", "fastapi", "full stack", "research", "physics", "optimization", "frontend"},
     "placed Top 20 of ~200 at the CPRI PowerNext-AI hackathon",
     "enter the CPRI PowerNext-AI hackathon, where my physics + ML optimiser placed in the Top 20 of about 200 finalists, cutting "
     "RMSE from 1.10 to 0.227 and catching all 134 test faults.",
     "placed in the Top 20 of about 200 finalists at the CPRI PowerNext-AI hackathon."),
]
NOTES = db.DATA / "company_notes.json"  # company -> one sentence on why this company, written from its own site


def connect():
    return db.connect()


def domains_for(company: str) -> list[str]:
    known = json.loads(DOMAINS.read_text(encoding="utf-8")) if DOMAINS.exists() else {}
    return known.get(company, [])


def on_domain(addr: str, domains: list[str]) -> bool:
    host = addr.rsplit("@", 1)[1].lower()
    return any(host == d or host.endswith("." + d) for d in domains)


def emails_in(page: str) -> set[str]:
    text = html.unescape(page)
    text = re.sub(r"\s*[\[(]\s*at\s*[\])]\s*", "@", text, flags=re.I)
    text = re.sub(r"\s*[\[(]\s*dot\s*[\])]\s*", ".", text, flags=re.I)
    found = {m.group(0).strip(".").lower() for m in EMAIL.finditer(text)}
    return {e for e in found if not re.search(r"\.(png|jpe?g|svg|webp|gif|css|js)$", e)}


def classify(addr: str) -> str | None:
    local = addr.split("@", 1)[0]
    if HIRING.match(local):
        return "hiring"
    if GENERAL.match(local):
        return "general"
    return None  # personal-looking or for something else (support@, sales@, privacy@): never used


def allowed(client, url: str, robots: dict) -> bool:
    u = urlparse(url)
    base = f"{u.scheme}://{u.netloc}"
    if base not in robots:
        rp = RobotFileParser()
        try:
            r = client.get(base + "/robots.txt")
            rp.parse(r.text.splitlines() if r.status_code == 200 else [])
        except httpx.HTTPError:
            rp.parse([])
        robots[base] = rp
    return robots[base].can_fetch(sources.UA["User-Agent"], url)


def off_limits(text: str, addr: str, general: bool = False) -> bool:
    """True if the text around any mention of addr reserves it for something other than applications."""
    for m in re.finditer(re.escape(addr), text, re.I):
        if RESTRICTED.search(text[max(0, m.start() - 200):m.end() + 120]):
            return True
        if general and OTHER_USE.search(text[max(0, m.start() - 80):m.start()]):
            return True
    return False


def find_address(client, company: str, posting_text: str) -> tuple[str | None, str | None, str | None, str]:
    """(address, kind, source url, note). The job ad itself is checked first: an address there is meant for applicants."""
    doms = domains_for(company)
    for e in sorted(emails_in(posting_text)):
        if classify(e) == "hiring" and (not doms or on_domain(e, doms)) and not off_limits(html.unescape(posting_text), e):
            return e, "hiring", "the job posting", ""
    if not doms:
        return None, None, None, "company website unknown"
    robots, seen, best = {}, set(), {}
    queue = [f"https://{doms[0]}/{p}" for p in PAGES]
    while queue and len(seen) < 14:
        url = queue.pop(0)
        if url in seen or not allowed(client, url, robots):
            continue
        seen.add(url)
        try:
            r = client.get(url)
        except httpx.HTTPError:
            continue
        if r.status_code != 200:
            continue
        page = html.unescape(r.text)
        for e in emails_in(r.text):
            kind = classify(e)
            if off_limits(page, e, general=kind == "general"):
                continue
            if kind and on_domain(e, doms) and kind not in best:
                best[kind] = (e, str(r.url))
        if "hiring" in best:
            break
        if url.endswith(f"{doms[0]}/"):  # homepage: follow its own careers/contact links too
            for href in re.findall(r'href="([^"#]+)"', r.text):
                link = urljoin(str(r.url), href)
                if LINK_HINT.search(href) and on_domain("x@" + urlparse(link).netloc.removeprefix("www."), doms):
                    queue.append(link.split("?")[0])
        time.sleep(0.3)
    for kind in ("hiring", "general"):
        if kind in best:
            return best[kind][0], kind, best[kind][1], ""
    return None, None, None, f"no published hiring address on {doms[0]} ({len(seen)} pages checked)"


def highlights(job: dict, words: list[str]) -> list[tuple]:
    want = {w.lower() for w in words} | set(re.findall(r"[a-z]+", job["title"].lower()))
    want |= {"full stack"} if re.search(r"full ?stack", job["title"], re.I) else set()
    return sorted(HIGHLIGHTS, key=lambda h: -len(h[0] & want))[:2]


def story_open(p: dict) -> str:
    return p.get("story_open") or STORY_OPEN


def story_ask(p: dict) -> str:
    return (p.get("story_ask") or STORY_ASK).format(availability=p.get("availability", "for the summer"))


def why_line(company: str) -> str:
    notes = json.loads(NOTES.read_text(encoding="utf-8")) if NOTES.exists() else {}
    return notes.get(company, "")


def draft(job: dict, words: list[str], profile: dict) -> tuple[str, str]:
    p = profile
    role = re.sub(r"\s+", " ", job["title"]).strip()
    first, second = highlights(job, words)
    subject = f"Summer 2027 internship: a student who {first[1]} | {p['first_name']}, MIT Bengaluru"
    why = why_line(job["company"])
    lines = [f"Hi {job['company']} team,", "",
             story_open(p), "",
             f"That instinct is what led me to {first[2]} It's also why I {second[3]}", "",
             f"When I came across your {role} opening, it felt like one of those challenges. {why}".strip(), "",
             story_ask(p), "",
             "Thank you for reading this far.", "",
             "Warm regards,",
             p["full_name"],
             f"Third-year BTech CSE (Data Science), {p['school']} · SGPA {p['gpa']} · graduating {p['grad_year']}",
             "",
             f"Role: {role} · {job['url']}",
             f"GitHub: {p['github']}",
             f"LinkedIn: {p['linkedin']}",
             f"Phone: {p['phone']}"]
    return subject, "\n".join(lines)


def write_eml(path: Path, to: str, subject: str, body: str, resume: Path | None, sender: str) -> None:
    m = EmailMessage()
    m["To"], m["From"], m["Subject"] = to, sender, subject
    m["X-Unsent"] = "1"  # Outlook opens it as a draft to edit and send, not as a received mail
    m.set_content(body)
    if resume and resume.exists():
        m.add_attachment(resume.read_bytes(), maintype="application", subtype="pdf", filename=resume.name)
    path.write_bytes(bytes(m))


def gmail_link(to: str, subject: str, body: str) -> str:
    return f"https://mail.google.com/mail/?view=cm&fs=1&to={quote(to)}&su={quote(subject)}&body={quote(body)}"


def run(log=print) -> dict:
    con, profile = connect(), load_profile()
    OUT.mkdir(parents=True, exist_ok=True)
    rows = con.execute("""SELECT p.key, p.score, p.skills, p.missing, p.resume, j.* FROM picks p JOIN jobs j ON j.key=p.key
                          ORDER BY p.score DESC""").fetchall()
    done = {r[0] for r in con.execute("SELECT company FROM outreach WHERE status IN ('drafted','sent','no_address')")}
    best = {}
    for r in rows:  # one email per company, about its best-scoring pick
        best.setdefault(r["company"], r)
    counts = {"drafted": 0, "no_address": 0, "kept": 0}
    with httpx.Client(timeout=20, follow_redirects=True, headers=sources.UA) as client:
        for company, r in best.items():
            if company in done:
                counts["kept"] += 1
                continue
            job = db.row_to_job(r, with_description=True)
            text = (con.execute("SELECT text FROM postings WHERE key=?", (r["key"],)).fetchone() or [""])[0]
            addr, kind, src, note = find_address(client, company, text or "")
            now = time.time()
            if not addr:
                con.execute("""INSERT OR REPLACE INTO outreach (company, key, status, note, created, updated)
                               VALUES (?,?,?,?,?,?)""", (company, r["key"], "no_address", note + "; apply through the posting", now, now))
                counts["no_address"] += 1
                log(f"{company}: {note}")
                continue
            words = json.loads(r["skills"] or "[]") + json.loads(r["missing"] or "[]")
            subject, body = draft(job, words, profile)
            resume = tailor.slug_path(r["resume"][2:], "pdf") if (r["resume"] or "").startswith("t-") else None
            eml = OUT / f"{tailor.slug_for(company, job['title'])}.eml"
            write_eml(eml, addr, subject, body, resume, profile["email"])
            note = "general inbox, not a hiring address" if kind == "general" else ""
            con.execute("""INSERT OR REPLACE INTO outreach VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (company, r["key"], addr, kind, src, subject, body, str(resume or ""), str(eml),
                         gmail_link(addr, subject, body), "drafted", note, now, now))
            counts["drafted"] += 1
            log(f"{company}: drafted to {addr} ({kind}, from {src})")
        con.commit()
    log(json.dumps(counts))
    return counts


def show(con) -> None:
    for r in con.execute("SELECT company, status, to_addr, kind, source_url, note FROM outreach ORDER BY status, company"):
        print(f"{r['status']:<10} {r['company']:<30} {r['to_addr'] or '-':<32} {r['kind'] or '':<8} {r['source_url'] or r['note']}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if sys.argv[1:] == ["list"]:
        show(connect())
    else:
        run()
