import json
import re
import sqlite3
import time
from pathlib import Path

from .sources import dedupe_key, job_id

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
DB_PATH = DATA / "hunter.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  key TEXT PRIMARY KEY, source TEXT, ats TEXT, company TEXT, title TEXT, url TEXT, apply_url TEXT,
  locations TEXT, description TEXT, posted TEXT, region TEXT, term TEXT, flags TEXT, family TEXT,
  sponsorship TEXT, score INTEGER, matched TEXT, first_seen REAL, last_seen REAL, active INTEGER DEFAULT 1,
  board TEXT
);
CREATE TABLE IF NOT EXISTS apps (
  key TEXT PRIMARY KEY REFERENCES jobs(key), status TEXT, resume TEXT, notes TEXT DEFAULT '',
  updated REAL, applied REAL
);
CREATE TABLE IF NOT EXISTS runs (id INTEGER PRIMARY KEY, started REAL, finished REAL, jobs INTEGER, new_jobs INTEGER, report TEXT);
CREATE TABLE IF NOT EXISTS postings (key TEXT PRIMARY KEY, text TEXT, source TEXT, fetched REAL);
CREATE TABLE IF NOT EXISTS picks (key TEXT PRIMARY KEY, score INTEGER, tier TEXT, reasons TEXT, skills TEXT,
  missing TEXT, resume TEXT, resume_note TEXT, picked REAL, updated REAL);
CREATE TABLE IF NOT EXISTS outreach (company TEXT PRIMARY KEY, key TEXT, to_addr TEXT, kind TEXT, source_url TEXT,
  subject TEXT, body TEXT, resume TEXT, eml TEXT, gmail_url TEXT, status TEXT, note TEXT, created REAL, updated REAL);
"""
LAST_CONFLICTS: list[str] = []  # filled by upsert_jobs, saved in the run report, checked by verify
STATUSES = ("new", "shortlisted", "opened", "applied", "interview", "offer", "rejected", "skipped")
# Simplify only has titles; an ATS record of the same posting has the description, so it wins.
SOURCE_RANK = {"vanshb03": -1, "zapply": -1, "speedyapply": 0, "zshah101": 0, "simplify": 0, "workday": 1, "amazon": 1, "smartrecruiters": 1, "ashby": 2, "lever": 2, "greenhouse": 2}


def connect(path: Path = DB_PATH) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, check_same_thread=False, timeout=30)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    if "board" not in {r[1] for r in con.execute("PRAGMA table_info(jobs)")}:  # databases made before 2026-12-03 review
        con.execute("ALTER TABLE jobs ADD COLUMN board TEXT")
        con.commit()
    mail_cols = {r[1] for r in con.execute("PRAGMA table_info(outreach)")}
    for col in ("gmail_draft", "gmail_draft_url", "sent_at"):  # added 2026-12-07 with the Gmail connection
        if col not in mail_cols:
            con.execute(f"ALTER TABLE outreach ADD COLUMN {col} {'REAL' if col == 'sent_at' else 'TEXT'}")
            con.commit()
    return con


def _norm_title(t: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", (t or "").lower()))


TITLE_NOISE = {"summer", "fall", "winter", "spring", "autumn", "2026", "2027", "2028", "intern", "internship", "interns",
               "co", "op", "bs", "ms", "ba", "phd", "the", "of", "and", "in", "undergraduate", "graduate", "student"}


LIST_SOURCES = {"vanshb03", "zapply", "speedyapply", "zshah101"}


def role_words(title: str, company: str = "") -> frozenset:
    """A title as a set of words without punctuation, term, degree tags or the company's own name."""
    drop = TITLE_NOISE | set(_norm_title(company).split())
    return frozenset(re.sub(r"ing$", "", w) for w in _norm_title(title).split() if w not in drop)


def same_role(a: str, b: str) -> bool:
    """Simplify often adds the term, a degree tag or a city to the ATS title; those are still one role."""
    words = lambda t: {re.sub(r"ing$", "", w) for w in _norm_title(t).split()} - TITLE_NOISE
    x, y = words(a), words(b)
    return x <= y or y <= x


def upsert_jobs(con, jobs: list[dict], complete_boards: set[str] | None = None) -> tuple[int, int]:
    """Insert or refresh jobs. Returns (total, new).

    A job missing from this run goes inactive only if its own board answered in full;
    otherwise one network blip, or one dead board, would hide live postings."""
    now = time.time()
    best: dict[str, dict] = {}
    gh_full = {k.rsplit(":", 1)[1]: k for k in (j["key"] for j in jobs) if k.startswith("gh:") and not k.startswith("gh:*:")}
    # Same requisition behind two different URLs (a company careers page and its Workday page) is one job,
    # but only when the titles agree too: an id parsed from a URL is a guess, a matching title confirms it.
    by_req: dict[tuple, str] = {}
    for j in sorted(jobs, key=lambda x: -SOURCE_RANK.get(x["source"], 0)):
        jid = job_id(j.get("url") or j.get("apply_url"))
        if jid:
            by_req.setdefault((j["company"].lower().strip(), jid, _norm_title(j["title"])), j["key"])
    # Community lists retype titles ("Intern - Social Friending" vs "Intern, TikTok-Social-Friending") and some hide the
    # employer URL behind a redirect, so a list entry with no key of its own is matched by company and role words.
    by_role, own = {}, set()
    for j in jobs:
        if j["source"] not in LIST_SOURCES:
            by_role.setdefault((j["company"].lower().strip(), role_words(j["title"], j["company"])), j["key"])
            own.add(j["key"])
    LAST_CONFLICTS.clear()
    for j in jobs:
        if j["source"] in LIST_SOURCES and j["key"] not in own:
            j["key"] = by_role.get((j["company"].lower().strip(), role_words(j["title"], j["company"])), j["key"])
        if j["key"].startswith("gh:*:"):
            j["key"] = gh_full.get(j["key"][5:], j["key"])
        jid = job_id(j.get("url") or j.get("apply_url"))
        if jid:
            j["key"] = by_req.get((j["company"].lower().strip(), jid, _norm_title(j["title"])), j["key"])
        cur = best.get(j["key"])
        if cur is not None and not same_role(cur["title"], j["title"]):
            # Two different titles under one key means the key lost information: surface it in the self-check.
            LAST_CONFLICTS.append(f"{j['key']}: '{cur['title']}' vs '{j['title']}'")
        if cur is None or SOURCE_RANK.get(j["source"], 0) > SOURCE_RANK.get(cur["source"], 0):
            keep, drop = j, cur
        else:
            keep, drop = cur, j
        if drop:
            keep["sponsorship"] = keep.get("sponsorship") or drop.get("sponsorship")
        best[j["key"]] = keep
    existing = {r[0] for r in con.execute("SELECT key FROM jobs")}
    new = 0
    for k, j in best.items():
        row = dict(j)
        for f in ("locations", "flags", "matched"):
            row[f] = json.dumps(row.get(f, []))
        row["posted"] = str(row.get("posted") or "")
        row.setdefault("board", row.get("source"))
        if k in existing:
            con.execute("""UPDATE jobs SET source=:source, ats=:ats, company=:company, title=:title, url=:url, apply_url=:apply_url,
                locations=:locations, description=:description, posted=:posted, region=:region, term=:term, flags=:flags,
                family=:family, sponsorship=:sponsorship, score=:score, matched=:matched, board=:board, last_seen=:now, active=1 WHERE key=:key""",
                        {**row, "now": now})
        else:
            new += 1
            con.execute("""INSERT INTO jobs (key, source, ats, company, title, url, apply_url, locations, description, posted, region,
                term, flags, family, sponsorship, score, matched, board, first_seen, last_seen, active)
                VALUES (:key, :source, :ats, :company, :title, :url, :apply_url, :locations, :description, :posted, :region, :term,
                :flags, :family, :sponsorship, :score, :matched, :board, :now, :now, 1)""", {**row, "now": now})
    complete = sorted(complete_boards if complete_boards is not None else {j.get("board") for j in best.values()} - {None})
    if best and complete:
        con.execute(f"""UPDATE jobs SET active=0 WHERE board IN ({','.join('?' * len(complete))})
            AND key NOT IN ({','.join('?' * len(best))})""", [*complete, *best])
        # Rows stored before boards were recorded, or under a key format that has since changed, are stale
        # once this run didn't touch them, whatever their board's completeness.
        stale = [r[0] for r in con.execute("SELECT key, url, board FROM jobs WHERE active=1 AND last_seen < ?", (now,))
                 if r[2] is None or (not r[0].startswith("gh:") and dedupe_key(r[1]) != r[0] and r[0] not in by_req.values())]
        con.executemany("UPDATE jobs SET active=0 WHERE key=?", [(k,) for k in stale])
    carry_over(con)
    con.commit()
    return len(best), new


def carry_over(con) -> int:
    """When a key format changes, the job's new row inherits the old row's first-seen date and your tracker entry,
    so a dedupe fix neither shows old jobs as new nor loses an application status."""
    moved = 0
    for key, url, first in con.execute("SELECT key, url, first_seen FROM jobs WHERE active=0").fetchall():
        new_key = dedupe_key(url)
        if new_key == key or key.startswith("gh:"):
            continue
        row = con.execute("SELECT first_seen FROM jobs WHERE key=? AND active=1", (new_key,)).fetchone()
        if not row:
            continue
        if first < row[0]:
            con.execute("UPDATE jobs SET first_seen=? WHERE key=?", (first, new_key))
            moved += 1
        if con.execute("SELECT 1 FROM apps WHERE key=?", (key,)).fetchone() and \
                not con.execute("SELECT 1 FROM apps WHERE key=?", (new_key,)).fetchone():
            con.execute("UPDATE apps SET key=? WHERE key=?", (new_key, key))
            moved += 1
    return moved


def row_to_job(r: sqlite3.Row, with_description=False) -> dict:
    d = dict(r)
    for f in ("locations", "flags", "matched"):
        d[f] = json.loads(d.get(f) or "[]")
    if not with_description:
        d.pop("description", None)
    return d


def set_status(con, key: str, status: str, resume: str | None = None, notes: str | None = None):
    if status not in STATUSES:
        raise ValueError(f"status must be one of {STATUSES}")
    now = time.time()
    cur = con.execute("SELECT * FROM apps WHERE key=?", (key,)).fetchone()
    applied = (cur["applied"] if cur else None) or (now if status == "applied" else None)
    con.execute("""INSERT INTO apps (key, status, resume, notes, updated, applied) VALUES (?,?,?,?,?,?)
        ON CONFLICT(key) DO UPDATE SET status=excluded.status, resume=COALESCE(excluded.resume, apps.resume),
        notes=COALESCE(excluded.notes, apps.notes), updated=excluded.updated, applied=excluded.applied""",
                (key, status, resume, notes, now, applied))
    con.commit()
