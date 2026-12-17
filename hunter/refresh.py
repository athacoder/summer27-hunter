"""Fetch every source, score against the profile, store, then run the self-check.

    python -m hunter.refresh            # all sources
    python -m hunter.refresh simplify   # one source
"""
import asyncio
import json
import sys
import time

from . import db, rules, sources
from .profile import load_profile


def score(jobs: list[dict], profile: dict) -> None:
    for j in jobs:
        j["score"], j["matched"] = rules.match_score(j["title"], j.get("description", ""), profile["skills"])
        # Rank, don't hide: ineligible or out-of-region jobs sink instead of vanishing.
        hard = [f for f in j["flags"] if f.endswith("only")]  # PhD/Master's only: you can't apply at all
        if hard:
            j["score"] = min(j["score"], 10)
        elif j["flags"]:
            j["score"] = max(0, j["score"] - 20)
        if j["term"] == "2026 (past)":
            j["score"] = max(0, j["score"] - 30)


def run(include=None) -> dict:
    t0 = time.time()
    profile = load_profile()
    jobs, report = asyncio.run(sources.fetch_all(include) if include else sources.fetch_all())
    score(jobs, profile)
    con = db.connect()
    complete = {f"{r['source']}/{r['board']}" for r in report if r["ok"] and r.get("complete", True)}
    total, new = db.upsert_jobs(con, jobs, complete)
    (db.DATA / "merge_conflicts.json").write_text(json.dumps(db.LAST_CONFLICTS[:200], indent=1), encoding="utf-8")
    con.execute("INSERT INTO runs (started, finished, jobs, new_jobs, report) VALUES (?,?,?,?,?)",
                (t0, time.time(), total, new, json.dumps(report)))
    con.commit()
    summary = {"jobs": total, "new": new, "boards_ok": sum(r["ok"] for r in report),
               "boards_failed": [f"{r['source']}/{r['board']}: {r['error']}" for r in report if not r["ok"]],
               "secs": round(time.time() - t0, 1)}
    return summary


if __name__ == "__main__":
    s = run(tuple(sys.argv[1:]) or None)
    print(json.dumps(s, indent=1))
    from . import verify
    rep = verify.run_all(online=True)
    print(verify.format_report(rep))
    sys.exit(0 if rep["passed"] else 1)
