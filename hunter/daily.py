"""The daily "update": refresh every source, run the self-check, and write what changed since the last digest.

    python -m hunter.daily               # refresh + self-check + digest
    python -m hunter.daily --no-refresh  # digest from the data already stored

Writes data/digests/YYYY-MM-DD.md and prints it.
"""
import asyncio
import json
import sys
import time
from collections import Counter
from datetime import datetime

import httpx

from . import db, lists, rules, sources, verify
from .profile import load_profile

DIGESTS = db.DATA / "digests"
STATE = DIGESTS / "state.json"
TRACKED = ("shortlisted", "opened", "applied", "interview")


def _when(ts) -> str:
    return datetime.fromtimestamp(ts).strftime("%d %b %H:%M") if ts else "never"


def _row(j: dict) -> str:
    locs = json.loads(j["locations"] or "[]")
    loc = "; ".join(locs[:2]) + (f" +{len(locs) - 2}" if len(locs) > 2 else "")
    flags = json.loads(j["flags"] or "[]")
    matched = json.loads(j["matched"] or "[]")
    url = j["apply_url"] or j["url"]
    return (f"| {j['score']} | {j['company']} | [{j['title']}]({url}) | {loc} | {j['term']} | "
            f"{rules.resume_for(j['title'])} | {', '.join(matched[:5])}{' · ⚠ ' + ', '.join(flags) if flags else ''} | `{j['key']}` |")


HEAD = "| Match | Company | Role | Location | Term | Resume | Your matching skills | Key |\n|---|---|---|---|---|---|---|---|"


def build(con, since: float, commits: dict) -> tuple[str, dict]:
    q = lambda sql, *a: con.execute(sql, a).fetchall()
    new = q("""SELECT * FROM jobs WHERE active=1 AND first_seen > ? AND term != '2026 (past)' ORDER BY score DESC""", since)
    mine = [j for j in new if j["region"] in ("india", "remote")]
    abroad = [j for j in new if j["region"] == "abroad" and j["term"] in ("Summer 2027", "Unknown") and j["flags"] == "[]"]
    closed = q(f"""SELECT j.company, j.title, a.status FROM jobs j JOIN apps a ON a.key=j.key
                   WHERE j.active=0 AND j.last_seen > ? AND a.status IN ({','.join('?' * len(TRACKED))})""", since, *TRACKED)
    pipeline = Counter(r[0] for r in q("SELECT status FROM apps"))
    run = q("SELECT finished, report FROM runs ORDER BY id DESC LIMIT 1")
    report = json.loads(run[0]["report"]) if run else []
    new_by_board = Counter(r[0].split("/")[0] if not r[0].startswith("list/") else r[0]
                           for r in q("SELECT board FROM jobs WHERE first_seen > ? AND board IS NOT NULL", since))
    active = {r[0]: r[1] for r in q("SELECT region, COUNT(*) FROM jobs WHERE active=1 GROUP BY region")}

    L = [f"# Internship update, {datetime.now():%d %b %Y %H:%M}",
         f"Since the last update ({_when(since)}): **{len(mine)} new in India or remote**, {len(abroad)} new abroad that fit, "
         f"{len(closed)} of your tracked jobs closed.",
         f"Open now: {active.get('india', 0)} India, {active.get('remote', 0)} remote, {active.get('abroad', 0)} abroad. "
         f"Your pipeline: " + (", ".join(f"{v} {k}" for k, v in pipeline.items()) or "nothing tracked yet") + ".", ""]
    L += ["## New for you (India + remote), best match first", HEAD if mine else "None today.", *[_row(j) for j in mine[:40]], ""]
    if abroad:
        L += ["## New abroad (visa needed), top 10", HEAD, *[_row(j) for j in abroad[:10]], ""]
    if closed:
        L += ["## Tracked jobs that closed", *[f"- {c} · {t} (was {s})" for c, t, s in closed], ""]

    L += ["## Where the listings come from", "| Source | Last changed upstream | Answered | Jobs this run | New, first found here |", "|---|---|---|---|---|"]
    repo_of = {label: repo for label, (repo, _, _) in lists.LISTS.items()}
    repo_of["Summer2027-Internships"] = "SimplifyJobs/Summer2027-Internships"
    ats = Counter()
    ats_ok, ats_all = Counter(), Counter()
    for r in report:
        if r["source"] in ("simplify", "list"):
            repo = repo_of.get(r["board"], "")
            path = lists.LISTS.get(r["board"], ("", "", ""))[2]
            name = f"[{repo}](https://github.com/{repo})" + (f" `{path}`" if path.endswith(".md") else "") if repo else r["board"]
            key = "simplify" if r["source"] == "simplify" else f"list/{r['board']}"
            changed = (commits.get(repo) or "?")[:16].replace("T", " ")
            L.append(f"| {name} | {changed} | {'yes' if r['ok'] else 'FAILED: ' + r.get('error', '')[:60]} | {r.get('jobs', 0)} | {new_by_board.get(key, 0)} |")
        else:
            ats[r["source"]] += r.get("jobs", 0)
            ats_all[r["source"]] += 1
            ats_ok[r["source"]] += r["ok"]
    for kind in sorted(ats_all):
        L.append(f"| {kind} career APIs ({ats_ok[kind]}/{ats_all[kind]} boards) | live | "
                 f"{'yes' if ats_ok[kind] == ats_all[kind] else 'partly'} | {ats[kind]} | {new_by_board.get(kind, 0)} |")
    L.append("")
    if verify.REPORT_PATH.exists():
        v = json.loads(verify.REPORT_PATH.read_text(encoding="utf-8"))
        issues = "; ".join(f"{c['status'].upper()} {c['name']}: {c['detail']}" for c in v["checks"] if c["status"] != "pass")
        L += ["## Self-check", f"{'PASSED' if v['passed'] else 'FAILED'}. {issues or 'All checks pass.'}", ""]
    return "\n".join(L), {"new_mine": len(mine), "new_abroad": len(abroad), "closed": len(closed)}


async def _commits() -> dict:
    async with httpx.AsyncClient(timeout=20, headers=sources.UA) as c:
        return await lists.last_commits(c)


def picks_section(con, since: float) -> str:
    """Your pick list: what is new on it, and what the email drafts are waiting on."""
    try:
        rows = con.execute("""SELECT p.score, p.tier, p.picked, j.company, j.title, COALESCE(a.status,'new') AS status,
                                     o.status AS mail, o.to_addr FROM picks p JOIN jobs j ON j.key=p.key
                              LEFT JOIN apps a ON a.key=p.key LEFT JOIN outreach o ON o.company=j.company
                              ORDER BY p.score DESC""").fetchall()
    except Exception:  # picks or outreach never run yet
        return ""
    tier = Counter(r["tier"] for r in rows)
    applied = sum(r["status"] in ("applied", "interview", "offer") for r in rows)
    L = ["", "## Pick list", f"{len(rows)} picks: {tier['A']} tier A (90+), {tier['B']} tier B (60-89); {applied} applied.", "",
         "| Score | Company | Role | Status | Email |", "|---|---|---|---|---|"]
    for r in rows:
        new = " **new**" if r["picked"] > since else ""
        mail = f"{r['mail']}: {r['to_addr']}" if r["to_addr"] else ("no published address" if r["mail"] else "-")
        L.append(f"| {r['score']} {r['tier']}{new} | {r['company']} | {r['title']} | {r['status']} | {mail} |")
    return "\n".join(L) + "\n"


def main(refresh: bool = True) -> str:
    DIGESTS.mkdir(parents=True, exist_ok=True)
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    since = state.get("last", time.time() - 86400)
    started = time.time()
    if refresh:
        from . import refresh as refresh_mod
        print(json.dumps(refresh_mod.run(), indent=1), file=sys.stderr)
        verify.run_all(online=True)
        from . import outreach, picks
        log = lambda m: print(m, file=sys.stderr)
        picks.run(build_resumes=True, log=log)
        outreach.run(log=log)
    con = db.connect()
    text, counts = build(con, since, asyncio.run(_commits()))
    text += picks_section(con, since)
    path = DIGESTS / f"{datetime.now():%Y-%m-%d}.md"
    path.write_text(text, encoding="utf-8")
    STATE.write_text(json.dumps({"last": started, "path": str(path), **counts}), encoding="utf-8")
    return text


if __name__ == "__main__":
    load_profile()  # fail early if profile.json is missing
    sys.stdout.reconfigure(encoding="utf-8")
    print(main(refresh="--no-refresh" not in sys.argv))
