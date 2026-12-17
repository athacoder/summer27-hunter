import pytest

from hunter import rules, sources


@pytest.mark.parametrize("title,ok", [
    ("Software Engineer Intern", True),
    ("Data Science Internship - Summer 2027", True),
    ("Machine Learning Co-op", True),
    ("Summer Analyst", True),
    ("Intern Program Manager", False),
    ("Senior Data Scientist", False),
    ("Internal Audit Manager", False),
    ("International Sales Lead", False),
])
def test_is_internship(title, ok):
    assert rules.is_internship(title) is ok


@pytest.mark.parametrize("locs,region", [
    (["Bengaluru, Karnataka, India"], "india"),
    (["Bangalore"], "india"),
    (["Pune - Business Bay"], "india"),
    (["Noida, Uttar Pradesh"], "india"),
    (["Indianapolis, IN"], "abroad"),
    (["Indiana Remote Work"], "abroad"),
    (["US - Remote Zone 1 (Job Requisitions Only)"], "abroad"),
    (["UK, Remote"], "abroad"),
    (["Remote (Serbia)"], "abroad"),
    (["Remote in USA", "Remote in Canada"], "abroad"),
    (["Remote"], "remote"),
    (["Remote - Global"], "remote"),
    (["Anywhere"], "remote"),
    (["Remote - APAC"], "remote"),
    (["SF", "Bengaluru, Karnataka, India"], "india"),
    ([], "abroad"),
])
def test_region(locs, region):
    assert rules.region(locs) == region


def test_term_simplify_terms_win():
    assert rules.term("SWE Intern", "", ["Summer 2027"]) == "Summer 2027"
    assert rules.term("SWE Intern", "", ["Fall 2027"]) == "Off-cycle 2027"
    assert rules.term("SWE Intern", "", ["Summer 2026"]) == "2026 (past)"


def test_term_from_text():
    assert rules.term("Software Intern - Summer 2027", "") == "Summer 2027"
    assert rules.term("Software Engineer (UI) - Winter Intern", "Join us in 2027. You may apply.") == "Off-cycle 2027"
    assert rules.term("Data Intern", "Internship runs May 2027 to July") == "Summer 2027"
    assert rules.term("Data Intern", "Start in 2026") == "2026 (past)"
    assert rules.term("Data Intern", "no dates") == "Unknown"
    # "may" the verb must not make a role look like a summer role
    assert rules.term("Data Intern", "Candidates may join in 2027") == "Off-cycle 2027"


def test_eligibility_flags():
    assert rules.eligibility("PhD Research Intern", "") == ["PhD only"]
    assert rules.eligibility("ML Intern", "Open to Master's students") == ["Master's only"]
    assert rules.eligibility("ML Intern", "Bachelor's or Master's students") == []
    assert "Final-year (2027 grads) only?" in rules.eligibility("SDE Intern", "Open to the 2027 batch only")
    assert rules.eligibility("SDE Intern", "2027 and 2028 batch; pre-final year welcome") == []
    assert rules.eligibility("SWE Intern", "", ["Master's", "PhD"]) == ["Master's/PhD only"]
    assert rules.eligibility("SWE Intern", "", ["Bachelor's", "Master's"]) == []


def test_match_score_prefers_relevant_roles():
    skills = {"core": ["python", "sql", "machine learning"], "ai": ["llm"], "ds": [], "eng": ["react"]}
    ml, _ = rules.match_score("Machine Learning Intern", "Python, SQL and LLM work", skills)
    hr, _ = rules.match_score("HR Intern", "Excel", skills)
    assert ml > 50 > hr
    assert 0 <= hr <= 100


@pytest.mark.parametrize("title,fam", [
    ("AI/ML Intern", "ai_ml"), ("Applied Scientist Intern", "ai_ml"), ("Data Science Intern", "data_science"),
    ("Business Analyst Intern", "data_analyst"), ("SDE Intern", "swe"), ("Marketing Intern", "general"),
    ("Web Development Intern", "swe"), ("Django Trainee", "swe"), ("Intern – Java", "swe"), ("React Native Developer Intern", "swe"),
    ("Back-end Intern", "swe"), ("Automation Intern", "general"), ("Javelin Throw Coach Intern", "general"),
])
def test_family(title, fam):
    assert rules.family(title) == fam


@pytest.mark.parametrize("a,b", [
    ("https://job-boards.greenhouse.io/stripe/jobs/123", "https://boards.greenhouse.io/stripe/jobs/123"),
    ("https://jobs.ashbyhq.com/sarvam/0c0f6a9e-1111-2222-3333-444455556666/application?embed=true",
     "https://jobs.ashbyhq.com/sarvam/0c0f6a9e-1111-2222-3333-444455556666"),
    ("https://jobs.lever.co/meesho/0c0f6a9e-1111-2222-3333-444455556666/apply",
     "https://jobs.lever.co/meesho/0c0f6a9e-1111-2222-3333-444455556666"),
    ("https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite/job/India-Bengaluru/X_JR2024423",
     "https://nvidia.wd5.myworkdayjobs.com/en-US/NVIDIAExternalCareerSite/job/India-Bengaluru/X_JR2024423"),
])
def test_dedupe_key_collides_for_same_posting(a, b):
    assert sources.dedupe_key(a) == sources.dedupe_key(b)


def test_dedupe_key_separates_different_jobs():
    assert sources.dedupe_key("https://boards.greenhouse.io/stripe/jobs/1") != sources.dedupe_key("https://boards.greenhouse.io/stripe/jobs/2")


def test_strip_html_handles_double_escaping():
    assert sources.strip_html("&lt;p&gt;Python &amp;amp; SQL&lt;/p&gt;") == "Python & SQL"


def test_http_links_are_upgraded():
    j = sources.make_job(source="simplify", company="X", title="SDE Intern", url="http://x.example/jobs/1", locations=[])
    assert j["url"].startswith("https://") and j["apply_url"].startswith("https://")


def test_company_site_greenhouse_link_merges_with_board_record(tmp_path):
    from hunter import db
    con = db.connect(tmp_path / "m.db")
    ats = sources.make_job(source="greenhouse", company="Rubrik", title="SWE Intern",
                           url="https://www.rubrik.com/careers/job.8224424?gh_jid=8224424", locations=["Bangalore"])
    ats["key"] = "gh:rubrik:8224424"
    simp = sources.make_job(source="simplify", company="Rubrik", title="SWE Intern",
                            url="https://www.rubrik.com/careers/job.8224424?gh_jid=8224424", locations=["Bangalore"],
                            sponsorship="Other")
    for j in (ats, simp):
        j["score"], j["matched"] = 1, []
    assert db.upsert_jobs(con, [simp, ats]) == (1, 1)
    assert con.execute("SELECT key, source FROM jobs").fetchall()[0][:] == ("gh:rubrik:8224424", "greenhouse")


def test_region_state_names():
    assert rules.region(["Maharashtra"]) == "india"


def test_ineligible_jobs_sink_below_eligible_ones():
    from hunter import refresh
    prof = {"skills": {"core": ["python", "machine learning"], "ai": ["llm"], "ds": [], "eng": []}}
    a = sources.make_job(source="lever", company="A", title="PhD Research Intern, Machine Learning", url="https://x.example/1", locations=["Pune"], description="python llm")
    b = sources.make_job(source="lever", company="B", title="Data Science Intern", url="https://x.example/2", locations=["Pune"], description="python")
    refresh.score([a, b], prof)
    assert a["score"] <= 10 < b["score"]


def test_company_display_names():
    assert sources.make_job(source="workday", company="hpe", title="Intern", url="https://x.example", locations=[])["company"] == "HPE"
