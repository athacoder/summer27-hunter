import types

from hunter import outreach, picks
from hunter.profile import load_profile

PROFILE = load_profile()
HAVE = "python sql fastapi react postgresql docker git pandas"


def job(title="Software Engineer Intern", region="india", term="Unknown", flags=(), sponsorship=None, family="swe"):
    return {"title": title, "region": region, "term": term, "flags": list(flags), "sponsorship": sponsorship,
            "family": family, "company": "Acme", "url": "https://example.com/job/1", "key": "x"}


def reasons(j, text=""):
    return " | ".join(picks.fit(j, text, HAVE, PROFILE)[1])


def test_non_field_titles_lose_45():
    assert "-45 not your field" in reasons(job("Financial Analyst Intern", family="general"))
    assert "-45 not your field" in reasons(job("Talent Acquisition Intern"))
    assert "-10 adjacent field" in reasons(job("Developer Advocacy/Relations Intern"))


def test_web_and_language_titles_count_as_your_field():
    for title in ("Web Development Intern", "Django Trainee", "Intern – Java", "Python Intern"):
        assert "not your field" not in reasons(job(title, family="general"))
    # "Tech" inside "Non-Tech" is not a tech role; a graduate trainee scheme is not for a 2028 student.
    assert "-45 not your field" in reasons(job("Co-op/Apprentice (Non-Tech)", family="general"))
    assert "asks for graduates" in reasons(job("Graduate Engineer Trainee", family="swe"))


def test_six_month_term_wins_over_old_summer_mentions():
    text = "Our 2021 summer cohort was great. This is a 6-month full-time onsite internship (Jan - June 2027). python sql react"
    assert "6-month or January start" in reasons(job(), text)
    # A posting that really is for summer 2027 is not penalised for also naming a 6-month option.
    assert "6-month" not in reasons(job(term="Summer 2027"), text)


def test_batch_and_duration_rules():
    text = "Eligibility: Final year (graduating 2027) B.Tech. Duration: 1 year. python sql react"
    r = reasons(job(), text)
    assert "2027 graduates" in r and "6-month or January start" in r


def test_abroad_penalty_and_ineligible():
    assert picks.fit(job(region="abroad"), "", HAVE, PROFILE)[0] is None  # no sponsorship stated
    assert "-35 abroad" in reasons(job(region="abroad", sponsorship="Offers Sponsorship"))


TEX = r"""\section{Technical Skills}
\begin{tabularx}{\textwidth}{@{}>{\bfseries}l X@{}}
  Languages:         & Python, SQL, Java \\
  Data \& Analytics: & Polars, Power BI, scikit-learn \\
  Engineering:       & Git, FastAPI, React \\
\end{tabularx}"""


def test_tailor_skills_reorders_escaped_labels_and_adds_only_listed_items():
    have = "data\tPandas\neng\tDocker\ncore\tObject-Oriented Design"
    out, added = picks.tailor_skills(TEX, ["scikit-learn", "react", "pandas", "docker", "kafka", "oop"], have)
    assert "Data \\& Analytics: & scikit-learn, Polars, Power BI, Pandas \\\\" in out
    assert "Engineering:       & React, Git, FastAPI, Docker \\\\" in out
    assert added == ["Pandas", "Docker"]  # kafka is in no resume; the CV has no core row for OOD
    assert "Kafka" not in out and "Object-Oriented" not in out


def test_email_extraction_and_classification():
    page = 'Write to careers [at] acme.io or <a href="mailto:hello@acme.io">us</a>; logo@2x.png; jane.doe@acme.io'
    found = outreach.emails_in(page)
    assert {"careers@acme.io", "hello@acme.io", "jane.doe@acme.io"} <= found and "logo@2x.png" not in found
    assert outreach.classify("careers@acme.io") == "hiring"
    assert outreach.classify("hello@acme.io") == "general"
    assert outreach.classify("jane.doe@acme.io") is None  # a person: never used
    assert outreach.classify("support@acme.io") is None
    assert outreach.on_domain("hr@in.acme.io", ["acme.io"]) and not outreach.on_domain("hr@acme.io.evil.com", ["acme.io"])


class FakeClient:
    def __init__(self, pages):
        self.pages = pages

    def get(self, url):
        text = self.pages.get(url.rstrip("/"), "")
        return types.SimpleNamespace(status_code=200 if text else 404, text=text, url=url)


def test_find_address_prefers_hiring_and_skips_support_inboxes(monkeypatch):
    monkeypatch.setattr(outreach, "domains_for", lambda c: ["acme.io"])
    monkeypatch.setattr(outreach.time, "sleep", lambda s: None)
    home = '{"contactType": "customer service", "email": "info@acme.io"}'
    c = FakeClient({"https://acme.io": home})
    assert outreach.find_address(c, "Acme", "")[0] is None
    c = FakeClient({"https://acme.io": home, "https://acme.io/careers": "Mail jobs@acme.io"})
    assert outreach.find_address(c, "Acme", "")[:3] == ("jobs@acme.io", "hiring", "https://acme.io/careers")
    # An address in the company's own job ad wins, and other domains in the ad are ignored.
    assert outreach.find_address(c, "Acme", "send CVs to talent@acme.io or careers@gmail.com")[0] == "talent@acme.io"


def test_draft_is_about_the_role_and_true_facts():
    subject, body = outreach.draft(job("Backend Engineer Intern"), ["fastapi", "postgresql"], PROFILE)
    assert "Backend Engineer Intern opening" in body and "May to July 2027" in body and "{" not in body
    # The work is taken word for word from HIGHLIGHTS, whose facts come from profile.json and the resumes:
    # one told in full, a different one in a single line, and the subject names the full one.
    full = [h for h in outreach.HIGHLIGHTS if h[2] in body]
    short = [h for h in outreach.HIGHLIGHTS if h[3] in body]
    assert len(full) == len(short) == 1 and full[0] != short[0] and full[0][1] in subject
    # Story first, details last: links and phone sit below the sign-off.
    assert body.index(outreach.story_open(PROFILE)) < body.index("Warm regards") < body.index("GitHub:")


def test_why_line_comes_only_from_company_notes(monkeypatch, tmp_path):
    notes = tmp_path / "notes.json"
    notes.write_text('{"Acme": "Acme makes rockets."}', encoding="utf-8")
    monkeypatch.setattr(outreach, "NOTES", notes)
    assert "Acme makes rockets." in outreach.draft(job(), [], PROFILE)[1]
    monkeypatch.setattr(outreach, "NOTES", tmp_path / "missing.json")
    assert "form. \n" not in outreach.draft(job(), [], PROFILE)[1]  # no note: no dangling space, no invented reason


def test_address_reserved_for_one_purpose_is_skipped(monkeypatch):
    monkeypatch.setattr(outreach, "domains_for", lambda c: [])
    ad = ("If you need assistance or accommodation due to a disability, you may contact us at recruiting@acme.ai. "
          "Please note, this email is for accommodation requests only.")
    assert outreach.find_address(FakeClient({}), "Acme", ad)[0] is None
    assert outreach.find_address(FakeClient({}), "Acme", "Apply by mailing careers@acme.ai")[0] == "careers@acme.ai"


def test_graduates_only_roles_lose_30():
    text = "We are looking for fresh engineering graduates. Should be a graduate in CSE. python sql react"
    assert "asks for graduates" in reasons(job(), text)


def test_other_college_campus_hiring_is_excluded():
    score, why, *_ = picks.fit(job("BITS Pilani - Software Engineering Intern, 2027"), "", HAVE, PROFILE)
    assert score is None and why == ["campus hiring for another college"]


def test_community_membership_condition_loses_30():
    text = "Eligibility: Membership of Industry Academia Community (signup required). python sql"
    assert "-30 makes joining the company's own community" in reasons(job(), text)
