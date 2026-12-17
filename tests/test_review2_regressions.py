"""Cases from the second review pass (2026-12-03): regressions introduced by the first round of fixes."""
import pytest

from hunter import db, rules, sources


@pytest.mark.parametrize("url,key", [
    ("https://rockwellautomation.wd1.myworkdayjobs.com/E/job/X/Intern_R26-3473", "wd:rockwellautomation:R26-3473"),
    ("https://moog.wd5.myworkdayjobs.com/E/job/X/Intern_R-26-19827", "wd:moog:R-26-19827"),
    ("https://insulet.wd5.myworkdayjobs.com/E/job/X/Intern_REQ-2026-17966", "wd:insulet:REQ-2026-17966"),
    ("https://dimensional.wd5.myworkdayjobs.com/E/job/X/Intern_2026-9003", "wd:dimensional:2026-9003"),
    ("https://salesforce.wd12.myworkdayjobs.com/E/job/X/Intern_JR340771-1", "wd:salesforce:JR340771"),
    ("https://kla.wd1.myworkdayjobs.com/S/job/X/Intern_2642033-2/apply", "wd:kla:2642033"),
])
def test_workday_keys_keep_full_requisition(url, key):
    assert sources.dedupe_key(url) == key


def test_jazzhr_leading_apply_segment_is_kept():
    a = sources.dedupe_key("https://aerotech.applytojob.com/apply/AbC123/Software-Intern")
    b = sources.dedupe_key("https://aerotech.applytojob.com/apply/XyZ789/Data-Intern")
    assert a != b


def _job(company, title, url):
    j = sources.make_job(source="simplify", company=company, title=title, url=url, locations=["Pune"])
    j["score"], j["matched"] = 1, []
    return j


def test_requisition_merge_ignores_unrelated_numbers(tmp_path):
    con = db.connect(tmp_path / "m.db")
    jobs = [
        _job("ADP", "Data Intern", "https://workforcenow.adp.com/x?jobId=512345&ccId=19000101_000001"),
        _job("ADP", "SWE Intern", "https://workforcenow.adp.com/x?jobId=512399&ccId=19000101_000001"),
        _job("Acme", "ML Intern", "https://acme.example/jobs/ml?pincode=560001"),
        _job("Acme", "QA Intern", "https://acme.example/jobs/qa?pincode=560001"),
    ]
    assert db.upsert_jobs(con, jobs)[0] == 4


def test_requisition_merge_needs_matching_titles(tmp_path):
    con = db.connect(tmp_path / "t.db")
    jobs = [_job("Insulet", "Data Intern", "https://insulet.wd5.myworkdayjobs.com/E/job/X/Data-Intern_REQ-2026-17966"),
            _job("Insulet", "Quality Intern", "https://careers.insulet.com/job/REQ-2026-17966")]
    assert db.upsert_jobs(con, jobs)[0] == 2


def test_same_key_different_titles_is_reported(tmp_path):
    con = db.connect(tmp_path / "c.db")
    jobs = [_job("X", "Data Intern", "https://x.example/job/1"), _job("X", "Sales Intern", "https://x.example/job/1?utm_source=a")]
    db.upsert_jobs(con, jobs)
    assert db.LAST_CONFLICTS and "Data Intern" in db.LAST_CONFLICTS[0]


def test_body_year_that_is_not_the_term():
    assert rules.term("Data Intern", "We are a 2026 Great Place to Work company.") == "Unknown"
    assert rules.term("Data Intern", "This is our Summer 2026 internship programme.") == "2026 (past)"


def test_same_posting_on_icims_and_jibe_merges(tmp_path):
    con = db.connect(tmp_path / "p.db")
    jobs = [_job("Peraton", "Software Engineering Co-op", "https://careers-peraton.icims.com/jobs/171547/job?mobile=true"),
            _job("Peraton", "Software Engineering Co-op", "https://peraton.jibeapply.com/jobs/171547?icims=1")]
    assert db.upsert_jobs(con, jobs)[0] == 1


def test_term_or_city_suffix_is_not_a_title_conflict():
    assert db.same_role("Software Engineer Intern", "Software Engineering Intern (Summer 2027) - London, UK")
    assert db.same_role("Quantitative Research Intern", "Quantitative Research Intern (BS/MS) - Summer 2027")
    assert not db.same_role("Grid Foundational Models Intern - AGI", "Power System Intern")
