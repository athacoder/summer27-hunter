"""Cases from the independent review on 2026-12-03. Each failed before its fix."""
import pytest

from hunter import rules, sources


@pytest.mark.parametrize("locs,region", [
    (["United States", "Remote"], "abroad"),
    (["Bhubaneswar"], "india"), (["Visakhapatnam"], "india"), (["Nagpur"], "india"), (["Lucknow"], "india"),
    (["Gandhinagar"], "india"), (["Mohali"], "india"), (["Andhra Pradesh"], "india"), (["Odisha"], "india"), (["Punjab"], "india"),
    (["Kochi, Japan"], "abroad"), (["Hyderabad, Sindh, Pakistan"], "abroad"),
])
def test_region_review_cases(locs, region):
    assert rules.region(locs) == region


def test_lever_remote_flag_does_not_hide_the_country():
    assert rules.region(sources.remote_locations(["United States"], True)) == "abroad"
    assert rules.region(sources.remote_locations([], True)) == "remote"


@pytest.mark.parametrize("title,text,flags", [
    ("Research Intern", "You must be currently pursuing a PhD", ["PhD only"]),
    ("Machine Learning Intern (Bachelors/Masters/PhD)", "", []),
    ("ML Intern", "Open to BE/BTech students", []),
])
def test_degree_flags(title, text, flags):
    assert rules.eligibility(title, text) == flags


def test_term_title_year_wins_and_deadline_year_ignored():
    assert rules.term("Software Engineer Intern - Summer 2026", "graduating in June 2027") == "2026 (past)"
    assert rules.term("Data Science Intern", "6 month internship. Apply before 31 December 2026.") == "Unknown"


@pytest.mark.parametrize("title,ok", [
    ("Product Manager Intern", True), ("Technical Program Manager Intern", True),
    ("Data Science Intern - Lead Scoring", True), ("Apprenticeship - Software", True),
    ("Intern Program Manager", False), ("Senior Software Engineer", False),
])
def test_internship_titles(title, ok):
    assert rules.is_internship(title) is ok


@pytest.mark.parametrize("title,fam", [("Air India Operations Intern", "general"), ("Aircraft Maintenance Intern", "general"),
                                        ("Quantity Surveying Intern", "general"), ("AI Engineer Intern", "ai_ml"),
                                        ("Quant Research Intern", "data_science")])
def test_family_word_boundaries(title, fam):
    assert rules.family(title) == fam


def test_dedupe_keeps_query_ids_and_strips_workday_apply():
    a = sources.dedupe_key("https://textron.taleo.net/careersection/jobdetail.ftl?job=111")
    b = sources.dedupe_key("https://textron.taleo.net/careersection/jobdetail.ftl?job=222")
    assert a != b
    assert sources.dedupe_key("https://x.example/jobs?job=1&utm_source=li") == sources.dedupe_key("https://x.example/jobs?job=1")
    wd = "https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite/job/India-Bengaluru/X_JR2024174"
    assert sources.dedupe_key(wd + "/apply") == sources.dedupe_key(wd) == "wd:nvidia:JR2024174"
    assert sources.dedupe_key(wd + "/apply/applyManually") == sources.dedupe_key(wd)


def test_workday_job_key_uses_posting_url():
    j = sources.make_job(source="workday", company="nvidia", title="Intern",
                         url="https://nvidia.wd5.myworkdayjobs.com/S/job/India-Bengaluru/X_JR1",
                         apply_url="https://nvidia.wd5.myworkdayjobs.com/S/job/India-Bengaluru/X_JR1/apply", locations=[])
    assert j["key"] == "wd:nvidia:JR1"


def test_greenhouse_embed_iframe_resolves_to_the_job():
    assert sources.dedupe_key("https://boards.greenhouse.io/embed/job_app?for=rubrik&token=8224424") == "gh:rubrik:8224424"
    assert sources.dedupe_key("https://boards.greenhouse.io/embed/job_app?token=8224424") == "gh:*:8224424"


def test_workday_repost_suffix_is_the_same_requisition():
    a = sources.dedupe_key("https://salesforce.wd12.myworkdayjobs.com/Futureforce_Internships/job/SF/Summer-2027-Intern_JR340771")
    b = sources.dedupe_key("https://salesforce.wd12.myworkdayjobs.com/External_Career_Site/job/SF/Summer-2027-Intern_JR340771-1")
    assert a == b == "wd:salesforce:JR340771"
