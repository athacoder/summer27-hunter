"""API tests against a throwaway database, with the background refresh loop off."""
import os

import pytest

os.environ["HUNTER_NO_LOOP"] = "1"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from hunter import db, server, sources

    con = db.connect(tmp_path / "t.db")
    monkeypatch.setattr(server, "con", con)
    jobs = [
        sources.make_job(source="greenhouse", company="Acme", title="ML Intern", url="https://boards.greenhouse.io/acme/jobs/11",
                         locations=["Bengaluru, India"], description="Python LLM summer 2027"),
        sources.make_job(source="lever", company="Beta", title="SDE Intern", url="https://jobs.lever.co/beta/0c0f6a9e-1111-2222-3333-444455556666",
                         locations=["Remote in USA"], description="Java"),
        sources.make_job(source="simplify", company="Acme", title="ML Intern", url="https://job-boards.greenhouse.io/acme/jobs/11",
                         locations=["Bengaluru"], simplify_terms=["Summer 2027"], sponsorship="Offers Sponsorship"),
    ]
    for j in jobs:
        j["score"], j["matched"] = 50, []
    total, new = db.upsert_jobs(con, jobs)
    assert (total, new) == (2, 2), "Simplify copy of the Greenhouse job is merged"
    with TestClient(server.app, headers={"X-Hunter": "1"}) as c:
        yield c, con


def test_merge_keeps_ats_record_and_simplify_sponsorship(client):
    _, con = client
    r = con.execute("SELECT source, sponsorship FROM jobs WHERE key='gh:acme:11'").fetchone()
    assert (r["source"], r["sponsorship"]) == ("greenhouse", "Offers Sponsorship")


def test_jobs_default_filter_is_india_and_remote(client):
    c, _ = client
    titles = [j["title"] for j in c.get("/api/jobs").json()]
    assert titles == ["ML Intern"]
    assert len(c.get("/api/jobs?region=").json()) == 2


def test_status_flow_and_tracker(client):
    c, _ = client
    assert c.post("/api/status", json={"key": "gh:acme:11", "status": "applied", "resume": "ai_ml"}).status_code == 200
    j = c.get("/api/jobs?status=applied").json()[0]
    assert j["status"] == "applied" and j["resume"] == "ai_ml" and j["applied"]
    assert c.post("/api/status", json={"key": "gh:acme:11", "status": "bogus"}).status_code == 400
    assert c.post("/api/status", json={"key": "nope", "status": "applied"}).status_code == 404


def test_match_finds_job_from_apply_page_url(client):
    c, _ = client
    m = c.get("/api/match", params={"url": "https://job-boards.greenhouse.io/acme/jobs/11?gh_src=x"}).json()
    assert m["job"]["company"] == "Acme"
    m = c.get("/api/match", params={"url": "https://jobs.lever.co/beta/0c0f6a9e-1111-2222-3333-444455556666/apply"}).json()
    assert m["job"]["company"] == "Beta"
    assert c.get("/api/match", params={"url": "https://example.com/x"}).json()["job"] is None


def test_foreign_host_header_is_rejected(client):
    c, _ = client
    assert c.get("/api/profile", headers={"host": "evil.example"}).status_code == 400


def test_no_cors_headers_so_websites_cannot_read_profile(client):
    c, _ = client
    r = c.get("/api/profile", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in r.headers


def test_profile_hides_local_paths(client):
    c, _ = client
    p = c.get("/api/profile").json()
    assert "resume_paths" not in p and "resumes" not in p and p["first_name"]


def test_resume_served_as_pdf(client, tmp_path, monkeypatch):
    from hunter import server
    c, _ = client
    pdf = tmp_path / "r.pdf"
    pdf.write_bytes(b"%PDF-1.4 test")
    real = server.load_profile
    monkeypatch.setattr(server, "load_profile", lambda: real() | {"resume_paths": {"ai_ml": pdf}})
    r = c.get("/api/resume/ai_ml")
    assert r.status_code == 200 and r.content[:4] == b"%PDF"


def test_job_missing_from_failed_source_stays_active(tmp_path):
    from hunter import db, sources
    con = db.connect(tmp_path / "a.db")
    a = sources.make_job(source="lever", company="A", title="SDE Intern", url="https://jobs.lever.co/a/0c0f6a9e-1111-2222-3333-444455556666", locations=["Pune"])
    b = sources.make_job(source="ashby", company="B", title="SDE Intern", url="https://jobs.ashbyhq.com/b/0c0f6a9e-1111-2222-3333-444455556667", locations=["Pune"])
    for j in (a, b):
        j["score"], j["matched"] = 1, []
    db.upsert_jobs(con, [a, b])
    db.upsert_jobs(con, [b], complete_boards={"ashby"})  # lever failed this run
    assert con.execute("SELECT active FROM jobs WHERE source='lever'").fetchone()[0] == 1
    db.upsert_jobs(con, [b], complete_boards={"ashby", "lever"})  # lever answered and the job is gone
    assert con.execute("SELECT active FROM jobs WHERE source='lever'").fetchone()[0] == 0


def test_match_company_site_gh_jid(client):
    c, con = client
    from hunter import db, sources
    j = sources.make_job(source="greenhouse", company="Rubrik", title="SWE Intern",
                         url="https://www.rubrik.com/careers/job.77?gh_jid=77", locations=["Bangalore"])
    j["key"], j["score"], j["matched"] = "gh:rubrik:77", 1, []
    db.upsert_jobs(con, [j], complete_boards=set())
    m = c.get("/api/match", params={"url": "https://www.rubrik.com/careers/job.77?gh_jid=77"}).json()
    assert m["job"]["company"] == "Rubrik"


def test_post_without_hunter_header_is_refused(client):
    c, _ = client
    from fastapi.testclient import TestClient
    from hunter import server
    bare = TestClient(server.app)
    assert bare.post("/api/refresh").status_code == 403
    assert bare.post("/api/status", json={"key": "gh:acme:11", "status": "applied"}).status_code == 403
    assert bare.get("/api/stats").status_code == 200


def test_match_ignores_inactive_and_unrelated_paths(client):
    c, con = client
    con.execute("UPDATE jobs SET active=0 WHERE key='gh:acme:11'"); con.commit()
    assert c.get("/api/match", params={"url": "https://job-boards.greenhouse.io/acme/jobs/11"}).json()["job"] is None
    assert c.get("/api/match", params={"url": "https://jobs.lever.co/beta/some-other-page"}).json()["job"] is None


def test_automatic_status_never_moves_backwards(client):
    c, _ = client
    c.post("/api/status", json={"key": "gh:acme:11", "status": "interview"})
    r = c.post("/api/status", json={"key": "gh:acme:11", "status": "applied", "only_from": ["new", "shortlisted", "opened"]}).json()
    assert r["changed"] is False
    assert c.get("/api/jobs?status=interview").json()[0]["status"] == "interview"


def test_same_requisition_on_two_urls_is_one_job(tmp_path):
    from hunter import db, sources
    con = db.connect(tmp_path / "r.db")
    a = sources.make_job(source="simplify", company="ITW", title="SWE Intern", url="https://careers.itw.com/global/en/job/JR10261", locations=["Troy, MI"])
    b = sources.make_job(source="workday", company="ITW", title="SWE Intern",
                         url="https://itw.wd5.myworkdayjobs.com/external/job/MTS/Software-Engineering-Intern_JR10261", locations=["Troy, MI"])
    for j in (a, b):
        j["score"], j["matched"] = 1, []
    assert db.upsert_jobs(con, [a, b]) == (1, 1)
    assert con.execute("SELECT source FROM jobs").fetchone()[0] == "workday"


def test_picks_and_outreach_tally(client):
    c, con = client
    con.execute("INSERT INTO picks (key, score, tier, reasons, skills, missing) VALUES ('gh:acme:11', 92, 'A', '[]', '[]', '[]')")
    con.execute("""INSERT INTO outreach (company, key, to_addr, kind, source_url, subject, body, status)
                   VALUES ('Acme', 'gh:acme:11', 'careers@acme.io', 'hiring', 'https://acme.io/careers', 'S', 'B', 'drafted')""")
    con.execute("INSERT INTO outreach (company, key, status, note) VALUES ('Beta', NULL, 'no_address', 'no published hiring address')")
    con.commit()
    pick = c.get("/api/picks").json()[0]
    assert (pick["tier"], pick["mail"]["to"], pick["mail"]["body"]) == ("A", "careers@acme.io", "B")
    assert c.post("/api/outreach/status", json={"company": "Beta", "status": "sent"}).status_code == 404  # nothing to send
    assert c.post("/api/outreach/status", json={"company": "Acme", "status": "sent"}).json()["ok"]
    rows = {r["company"]: r for r in c.get("/api/outreach").json()}
    assert rows["Acme"]["status"] == "sent" and rows["Acme"]["sent_at"] and rows["Beta"]["status"] == "no_address"
    assert c.get("/api/stats").json()["mail"] == {"sent": 1, "no_address": 1}
