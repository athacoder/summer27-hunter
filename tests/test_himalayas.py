import asyncio
import time

from hunter import sources


class FakeResp:
    def __init__(self, data):
        self.data = data

    def raise_for_status(self):
        pass

    def json(self):
        return self.data


class FakeClient:
    def __init__(self, jobs):
        self.jobs = jobs

    async def get(self, url, params=None):
        return FakeResp({"jobs": self.jobs if params["page"] == 1 else []})


def hjob(title, cats, countries, expires_in=86400):
    return {"title": title, "companyName": "Acme", "applicationLink": f"https://himalayas.app/companies/acme/jobs/{len(title)}",
            "parentCategories": cats, "locationRestrictions": countries, "description": "<p>Python</p>",
            "pubDate": 1, "expiryDate": time.time() + expires_in}


def test_himalayas_keeps_open_tech_roles_and_marks_where_remote():
    jobs = asyncio.run(sources.himalayas(FakeClient([
        hjob("Python Developer Intern", ["Developer"], ["India"]),
        hjob("ML Intern", ["Data Science"], []),
        hjob("AI Visibility Engineer - Intern", ["Marketing"], ["India"]),  # SEO work despite the title
        hjob("Backend Intern", ["Developer"], ["India"], expires_in=-10),  # expired: API terms say drop it
    ])))
    assert [j["title"] for j in jobs] == ["Python Developer Intern", "ML Intern"]
    india, world = jobs
    assert india["region"] == "india" and india["locations"] == ["Remote (India)"]
    assert world["region"] == "remote" and "remote, country not stated" not in world["flags"]
    assert india["apply_url"].startswith("https://himalayas.app/")


def test_open_check_uses_the_himalayas_job_endpoint():
    from hunter import verify

    class R:
        def __init__(self, code, data=None):
            self.status_code, self.data = code, data

        def json(self):
            return self.data

    class C:
        def __init__(self):
            self.urls = []

        def get(self, url):
            self.urls.append(url)
            if url.endswith("/gone"):
                return R(404)
            return R(200, {"job": {"expiryDate": time.time() + 86400}})

    c = C()
    job = {"apply_url": "", "key": "url:x", "url": "https://himalayas.app/companies/acme/jobs/ml-intern?utm_source=api"}
    assert verify._still_open(c, job)[0] is True
    assert c.urls == ["https://himalayas.app/jobs/api/companies/acme/jobs/ml-intern"]
    assert verify._still_open(c, {**job, "url": "https://himalayas.app/companies/acme/jobs/gone"})[0] is False
