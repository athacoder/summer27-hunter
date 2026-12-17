"""Community lists, the daily digest and tailored resumes (added 2026-12-03)."""
import json

import pytest

from hunter import daily, db, lists, sources, tailor

SPEEDY = """
| Company | Position | Location | Posting | Age |
|---|---|---|---|---|
| <a href="https://www.google.com"><strong>Google</strong></a> | SWE Intern - Summer 2027 | Bengaluru, India | <a href="https://boards.greenhouse.io/x/jobs/123456"><img src="https://i.imgur.com/a.png" alt="Apply"/></a> | 1d |
| <a href="https://acme.com"><strong>Acme</strong></a> | Data Intern | London, UK | <a href="https://jobs.lever.co/acme/1b2c3d4e-0000-0000-0000-000000000000"><img src="https://i.imgur.com/a.png"/></a> | 2d |
"""
ZAPPLY = """
| Company | Role | Location | Posted | Visa | **Apply** |
|---------|------|----------|--------|------|----------|
| **CIBC** | 2027 Summer Intern - Software Engineering | Chicago, IL | 41m | ✅ Sponsor | [<img src="images/apply.png" width="100" alt="Apply">](https://zapply.jobs/l/d/workday-cibc-2618322?s=gh) |
"""


def test_markdown_tables_parse_company_role_location_and_link():
    rows = lists.parse_md_tables(SPEEDY) + lists.parse_md_tables(ZAPPLY)
    assert [(r["company"], r["location"]) for r in rows] == [("Google", "Bengaluru, India"), ("Acme", "London, UK"), ("CIBC", "Chicago, IL")]
    assert rows[0]["url"] == "https://boards.greenhouse.io/x/jobs/123456"
    assert rows[2]["url"].startswith("https://zapply.jobs/")


def test_redirect_list_entry_folds_into_the_known_job(tmp_path):
    con = db.connect(tmp_path / "r.db")
    known = sources.make_job(source="greenhouse", company="Acme", title="Data Intern", url="https://boards.greenhouse.io/acme/jobs/555555",
                             locations=["Pune, India"])
    hop = sources.make_job(source="vanshb03", company="Acme", title="Data Intern", url="https://go.vansh.nyc/abc", locations=["Pune"])
    hop["via_redirect"] = True
    only_here = sources.make_job(source="vanshb03", company="Beta", title="ML Intern", url="https://go.vansh.nyc/xyz", locations=["Pune"])
    only_here["via_redirect"] = True
    for j in (known, hop, only_here):
        j["score"], j["matched"] = 1, []
    assert db.upsert_jobs(con, [hop, known, only_here])[0] == 2
    assert con.execute("SELECT source FROM jobs WHERE company='Acme'").fetchone()[0] == "greenhouse"


def test_digest_lists_new_india_jobs_and_sources(tmp_path, monkeypatch):
    con = db.connect(tmp_path / "d.db")
    j = sources.make_job(source="greenhouse", company="Acme", title="Data Science Intern", url="https://boards.greenhouse.io/acme/jobs/777777",
                         locations=["Bengaluru, India"], board="greenhouse/acme")
    j["score"], j["matched"] = 77, ["python", "sql"]
    db.upsert_jobs(con, [j])
    con.execute("INSERT INTO runs (started, finished, jobs, new_jobs, report) VALUES (0, 1, 1, 1, ?)", (json.dumps([
        {"source": "simplify", "board": "Summer2027-Internships", "ok": True, "jobs": 10},
        {"source": "greenhouse", "board": "acme", "ok": True, "jobs": 1}]),))
    monkeypatch.setattr(daily.verify, "REPORT_PATH", tmp_path / "none.json")
    text, counts = daily.build(con, 0, {"SimplifyJobs/Summer2027-Internships": "2026-12-03T18:02:11Z"})
    assert counts["new_mine"] == 1
    assert "Data Science Intern" in text and "data_science" in text and "python, sql" in text
    assert "SimplifyJobs/Summer2027-Internships" in text and "2026-12-03 18:02" in text


def test_tailor_slug_is_safe_and_readable():
    assert tailor.slug_for("Hevo Data", "Associate Software Development Engineer (SDE) Intern") == "Hevo_Data_Associate_Software_Development_Engineer_SDE_Intern"
    with pytest.raises(ValueError):
        tailor.slug_path("../../etc", "pdf")


def test_tailor_keywords_respect_word_edges():
    prof = {"skills": {"core": ["python", "sql"]}}
    found = tailor.keywords("Experience with Python, C++ and SQL; R is a plus. Go-getter attitude.", prof)
    assert {"python", "sql", "c++", "r"} <= set(found)
    assert "c" not in found  # the C in C++ is not C


def test_amazon_url_forms_share_one_key():
    keys = {sources.dedupe_key(u) for u in (
        "https://amazon.jobs/en/jobs/10606968/software-development-engineer-intern",
        "https://www.amazon.jobs/en/jobs/10606968/software-development-engineer-intern",
        "https://www.amazon.jobs/jobs/10606968/apply")}
    assert keys == {"amazon:10606968"}
    assert sources.job_id("https://www.amazon.jobs/jobs/10606968/apply") == "10606968"


def test_smartrecruiters_url_forms_share_one_key():
    assert {sources.dedupe_key(u) for u in (
        "https://jobs.smartrecruiters.com/Intuitive/744000164668929",
        "https://jobs.smartrecruiters.com/Intuitive/744000164668929-software-engineering-intern?oga=true")} == {"sr:intuitive:744000164668929"}


def test_list_retyped_title_folds_but_a_different_team_does_not(tmp_path):
    con = db.connect(tmp_path / "t.db")
    known = sources.make_job(source="simplify", company="TikTok", title="Software Engineer Intern - Social Friending",
                             url="https://lifeattiktok.com/search/7667338938890930437", locations=["San Jose, CA"])
    same = sources.make_job(source="vanshb03", company="TikTok", title="Software Engineer Intern, TikTok-Social-Friending",
                            url="https://go.vansh.nyc/6g", locations=["San Jose, CA"])
    other = sources.make_job(source="vanshb03", company="TikTok", title="Backend Software Engineer Intern, Social Friending",
                             url="https://go.vansh.nyc/6i", locations=["San Jose, CA"])
    for j in (known, same, other):
        j["score"], j["matched"] = 1, []
    assert db.upsert_jobs(con, [known, same, other])[0] == 2


def test_lists_keep_internships_only():
    assert all(lists.rules.is_internship(t) for t in ("Software Engineering Intern", "Data Co-op"))
    assert not any(lists.rules.is_internship(t) for t in ("Stage Devops - H/F", "Praktikum im Bereich Software", "Data Research Fellowship"))


def test_key_format_change_keeps_first_seen_and_tracker(tmp_path):
    con = db.connect(tmp_path / "k.db")
    url = "https://jobs.smartrecruiters.com/Intuitive/744000164668929-software-engineering-intern?oga=true"
    con.execute("""INSERT INTO jobs (key, url, company, title, first_seen, last_seen, active)
                   VALUES ('url:jobs.smartrecruiters.com/Intuitive/744000164668929-software-engineering-intern?oga=true', ?, 'Intuitive', 'SWE Intern', 100, 100, 0)""", (url,))
    con.execute("INSERT INTO apps (key, status) VALUES ('url:jobs.smartrecruiters.com/Intuitive/744000164668929-software-engineering-intern?oga=true', 'applied')")
    con.execute("INSERT INTO jobs (key, url, company, title, first_seen, last_seen, active) VALUES ('sr:intuitive:744000164668929', ?, 'Intuitive', 'SWE Intern', 999, 999, 1)", (url,))
    assert db.carry_over(con) == 2
    assert con.execute("SELECT first_seen FROM jobs WHERE key='sr:intuitive:744000164668929'").fetchone()[0] == 100
    assert con.execute("SELECT key FROM apps").fetchone()[0] == "sr:intuitive:744000164668929"


def test_underscored_senior_title_is_not_an_internship():
    from hunter import rules
    assert not rules.is_internship("IN_RBIC_Sr. Executive / Assistant Manager – Training Academy & Trainee Engagement")
    assert rules.is_internship("Product Manager Intern")
    assert rules.is_internship("Staffing Analyst Intern"), "'staff' inside a longer word is not seniority"


def test_bare_remote_is_flagged_but_india_remote_is_not():
    us = sources.make_job(source="simplify", company="Campbell", title="AI Engineer Co-Op", locations=["Remote"],
                          url="https://campbellsoup.wd5.myworkdayjobs.com/x/job/USA---Remote/AI-Co-Op_Req-66014")
    ind = sources.make_job(source="simplify", company="Assurant", title="SWE Intern", locations=["Remote - India"],
                           url="https://assurant.wd1.myworkdayjobs.com/x/job/India-Virtual/SWE-Intern_R-116408")
    assert "remote, country not stated" in us["flags"]
    assert ind["region"] == "india" and not ind["flags"]


def test_ligature_text_is_flagged_and_template_gets_the_fix(tmp_path):
    from hunter import verify
    # What MiKTeX's pdfLaTeX produced on 2026-12-05: a ligature glyph, and a raw slot code when mapped wrongly.
    assert verify.odd_words("Built a voice-\ufb01rst veri\ufb01er; veri\x1ced by 227 tests") == ["\ufb01rst", "veri\ufb01er", "veri\x1ced"]
    assert verify.odd_words("Built a voice-first verifier.\nVerified by 227 tests.\t") == []
    tex = tmp_path / "r.tex"
    tex.write_text(r"\documentclass{article}" "\n" r"\begin{document}" "\nx\n" r"\end{document}" "\n", encoding="utf-8")
    tailor.ensure_no_ligatures(tex)
    tailor.ensure_no_ligatures(tex)
    body = tex.read_text(encoding="utf-8")
    assert body.count("DisableLigatures") == 1 and body.index("DisableLigatures") < body.index(r"\begin{document}")
