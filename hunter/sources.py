"""Fetchers for public, keyless job sources. Each returns normalized job dicts.

Only documented public endpoints (or the JSON a public career site serves to every visitor) are used,
at low concurrency. Nothing behind a login and nothing a robots.txt disallows.
"""
import asyncio
import html
import json
import re
import time
from pathlib import Path
from urllib.parse import urlparse

import httpx

from . import rules

UA = {"User-Agent": "summer27-hunter/1.0 (personal job search; low rate)"}
SIMPLIFY_URL = "https://raw.githubusercontent.com/SimplifyJobs/Summer2027-Internships/dev/.github/scripts/listings.json"
BOARDS = json.loads((Path(__file__).parent / "boards.json").read_text(encoding="utf-8"))


def strip_html(s: str) -> str:
    s = html.unescape(s or "")  # Greenhouse double-escapes its content field
    s = re.sub(r"<(br|/p|/li|/h\d)[^>]*>", "\n", s, flags=re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"[ \t\xa0]+", " ", s)
    return re.sub(r"\n\s*\n+", "\n", s).strip()


def dedupe_key(url: str) -> str:
    """Same posting reached through Simplify and through the ATS API must collide."""
    u = urlparse(url or "")
    host = u.netloc.lower()
    # ".../X_JR123/apply/applyManually" and ".../uuid/application" are the same posting as the bare URL.
    # Only after the first segment: JazzHR's "/apply/<id>/<slug>" starts with "apply" and that id must stay.
    path = re.sub(r"(?<=.)/(apply|application|applymanually|applywithlinkedin)(/.*)?$", "", u.path.rstrip("/"), flags=re.I)
    if "greenhouse" in host:
        m = re.search(r"/([^/]+)/jobs/(\d+)", path)
        if m:
            return f"gh:{m.group(1).lower()}:{m.group(2)}"
        # Embedded form iframe: boards.greenhouse.io/embed/job_app?for=<board>&token=<job id>
        tok = re.search(r"(?:^|&)token=(\d+)", u.query or "")
        if tok:
            board = re.search(r"(?:^|&)for=([^&]+)", u.query or "")
            return f"gh:{board.group(1).lower() if board else '*'}:{tok.group(1)}"
    # Company sites that embed Greenhouse (rubrik.com/...?gh_jid=123); board unknown, upsert_jobs resolves it.
    gh = re.search(r"gh_jid=(\d+)", u.query or "")
    if gh:
        return f"gh:*:{gh.group(1)}"
    if host.endswith("lever.co"):
        m = re.search(r"/([^/]+)/([0-9a-f-]{36})", path)
        if m:
            return f"lever:{m.group(1).lower()}:{m.group(2)}"
    if host.endswith("ashbyhq.com"):
        m = re.search(r"/([^/]+)/([0-9a-f-]{36})", path)
        if m:
            return f"ashby:{m.group(1).lower()}:{m.group(2)}"
    if "myworkdayjobs" in host:
        # "_JR340771-1" is the same requisition reposted on a second career site: drop a 1-2 digit "-1".
        # Longer parts belong to the id itself: "R26-3473", "REQ-2026-17966".
        m = re.search(r"_([A-Z]*[-_]?\d+(?:-\d{3,})*)(?:-\d{1,2})?$", path)
        if m:
            return f"wd:{host.split('.')[0]}:{m.group(1)}"
    if host.endswith("smartrecruiters.com"):  # /<Company>/<id> and /<Company>/<id>-<slug>?oga=true
        m = re.match(r"/([^/]+)/(\d{6,})", path)
        if m:
            return f"sr:{m.group(1).lower()}:{m.group(2)}"
    if host.removeprefix("www.") == "amazon.jobs":  # /en/jobs/<id>/<slug>, /jobs/<id>/apply: one posting
        m = re.search(r"/jobs/(\d+)", path)
        if m:
            return f"amazon:{m.group(1)}"
    host = host.removeprefix("www.")
    # Keep the query: on Taleo, SuccessFactors and Greenhouse embeds it IS the job id (?job=123).
    query = "&".join(sorted(q for q in (u.query or "").split("&")
                            if q and not re.match(r"(utm_\w+|gh_src|source|src|ref|lever-source\w*|embed)=", q, re.I)))
    return f"url:{host}{path}" + (f"?{query}" if query else "")


ID_PARAMS = re.compile(r"^(job_?id|jobid|job|gh_jid|token|req(uisition)?_?id|posting_?id|id)$", re.I)
ID_TOKEN = re.compile(r"((?:JR|REQ|R)[-_]?\d{2,}(?:-\d{3,})*|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|\d{5,})", re.I)


def job_id(url: str) -> str | None:
    """The ATS's own id for a posting: from id-named query parameters, else the last path segment that ends in one.
    Never from arbitrary query values (a PIN code or a company id would merge unrelated jobs)."""
    key = dedupe_key(url)
    if not key.startswith("url:"):  # gh/lever/ashby/wd keys already end in the ATS id
        return key.rsplit(":", 1)[1].lower()  # gh:board:id, wd:tenant:REQ, amazon:id
    u = urlparse(url or "")
    for part in (u.query or "").split("&"):
        k, _, v = part.partition("=")
        if ID_PARAMS.match(k) and v:
            return v.lower()
    for seg in reversed([s for s in u.path.split("/") if s]):
        if re.fullmatch(r"(apply|application|applymanually|job|details?|view|description)", seg, re.I):  # iCIMS: /jobs/171547/job
            continue
        m = ID_TOKEN.search(seg)
        if m and seg.lower().endswith(m.group(1).lower()):
            return re.sub(r"-\d{1,2}$", "", m.group(1)).lower() if m.group(1)[0].isalpha() else m.group(1).lower()
        break
    return None


def remote_locations(locs: list[str], remote: bool, country: str = "") -> list[str]:
    """A remote flag next to a country-specific place is remote within that country, not anywhere."""
    locs = [l for l in locs if l]
    if not remote:
        return locs
    if locs or country:
        return locs + [f"Remote ({country or locs[0]})"]
    return ["Remote"]


def make_job(*, source, company, title, url, apply_url=None, locations, description="", posted=None,
             simplify_terms=None, degrees=None, sponsorship=None, ats=None, board=None) -> dict:
    desc = (description or "")[:20000]
    url = re.sub(r"^http://", "https://", url or "")
    apply_url = re.sub(r"^http://", "https://", apply_url or "") or None
    loc_text = "; ".join(locations)
    job = {
        "source": source,
        "ats": ats or source,
        "company": BOARDS.get("names", {}).get(company, company),
        "title": title.strip(),
        "url": url,
        "apply_url": apply_url or url,
        "locations": locations,
        "description": desc,
        "posted": posted,
        "region": rules.region(locations),
        "term": rules.term(title, desc + " " + loc_text, simplify_terms),
        "flags": rules.eligibility(title, desc, degrees),
        "family": rules.family(title),
        "sponsorship": sponsorship,
    }
    # A bare "Remote" from a US employer nearly always means remote within the US; say so instead of implying worldwide.
    if job["region"] == "remote" and (re.search(r"\b(usa|us|united[- ]states)\b", url, re.I)
                                      or not any(re.search(r"[a-z]", re.sub(r"(?i)remote|anywhere|worldwide", "", l)) for l in locations)):
        job["flags"] = [*job["flags"], "remote, country not stated"]
    # The posting URL identifies the job; apply URLs carry suffixes and tracking that vary by source.
    job["key"] = dedupe_key(url or apply_url)
    job["board"] = board or source
    return job


# ---------------------------------------------------------------- Simplify (GitHub)
async def simplify(client: httpx.AsyncClient) -> list[dict]:
    r = await client.get(SIMPLIFY_URL)
    r.raise_for_status()
    out = []
    for x in r.json():
        terms = x.get("terms") or []
        if not (x.get("active") and x.get("is_visible", True) and any("2027" in t for t in terms)):
            continue
        out.append(make_job(source="simplify", company=x["company_name"], title=x["title"], url=x["url"],
                            locations=x.get("locations") or [], posted=x.get("date_posted"),
                            simplify_terms=terms, degrees=x.get("degrees"), sponsorship=x.get("sponsorship"),
                            ats=ats_from_url(x["url"])))
    return out


def ats_from_url(url: str) -> str:
    h = urlparse(url).netloc
    for k in ("greenhouse", "lever", "ashbyhq", "myworkdayjobs", "smartrecruiters", "icims", "oraclecloud", "successfactors"):
        if k in h:
            return {"ashbyhq": "ashby", "myworkdayjobs": "workday"}.get(k, k)
    return "other"


# ---------------------------------------------------------------- Greenhouse
async def greenhouse(client, token: str) -> list[dict]:
    r = await client.get(f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs", params={"content": "true"})
    r.raise_for_status()
    out = []
    for j in r.json().get("jobs", []):
        if not rules.is_internship(j["title"]):
            continue
        locs = [(j.get("location") or {}).get("name", "")] + [o.get("name", "") for o in j.get("offices", []) if o.get("name")]
        job = make_job(source="greenhouse", company=j.get("company_name") or token, title=j["title"],
                       url=j["absolute_url"], locations=[l for l in dict.fromkeys(locs) if l],
                       description=strip_html(j.get("content", "")), posted=j.get("updated_at"))
        job["key"] = f"gh:{token.lower()}:{j['id']}"  # absolute_url may be the company's own site
        out.append(job)
    return out


# ---------------------------------------------------------------- Lever
async def lever(client, slug: str) -> list[dict]:
    r = await client.get(f"https://api.lever.co/v0/postings/{slug}", params={"mode": "json"})
    r.raise_for_status()
    out = []
    for j in r.json():
        if not rules.is_internship(j["text"]):
            continue
        cat = j.get("categories") or {}
        locs = remote_locations(list(dict.fromkeys([cat.get("location") or ""] + (cat.get("allLocations") or []))),
                                j.get("workplaceType") == "remote", j.get("country") or "")
        desc = j.get("descriptionPlain", "") + "\n" + "\n".join(
            f"{l.get('text','')}\n{strip_html(l.get('content',''))}" for l in j.get("lists", [])) + "\n" + j.get("additionalPlain", "")
        out.append(make_job(source="lever", company=slug, title=j["text"], url=j["hostedUrl"], apply_url=j.get("applyUrl"),
                            locations=[l for l in locs if l], description=desc,
                            posted=(j.get("createdAt") or 0) // 1000 or None))
    return out


# ---------------------------------------------------------------- Ashby
async def ashby(client, name: str) -> list[dict]:
    r = await client.get(f"https://api.ashbyhq.com/posting-api/job-board/{name}")
    r.raise_for_status()
    out = []
    for j in r.json().get("jobs", []):
        if not rules.is_internship(j["title"]) or j.get("isListed") is False:
            continue
        country = ((j.get("address") or {}).get("postalAddress") or {}).get("addressCountry", "")
        locs = remote_locations([j.get("location") or ""] + [s.get("location", "") for s in j.get("secondaryLocations") or []],
                                bool(j.get("isRemote") or j.get("workplaceType") == "Remote"), country)
        out.append(make_job(source="ashby", company=name, title=j["title"], url=j["jobUrl"], apply_url=j.get("applyUrl"),
                            locations=[l for l in dict.fromkeys(locs) if l], description=j.get("descriptionPlain", ""),
                            posted=j.get("publishedAt")))
    return out


# ---------------------------------------------------------------- SmartRecruiters
async def smartrecruiters(client, company: str) -> list[dict]:
    base = f"https://api.smartrecruiters.com/v1/companies/{company}/postings"
    hits, offset = [], 0
    while True:
        r = await client.get(base, params={"limit": 100, "offset": offset})
        r.raise_for_status()
        d = r.json()
        hits += [p for p in d.get("content", []) if rules.is_internship(p.get("name", ""))]
        offset += 100
        if offset >= d.get("totalFound", 0) or offset >= 3000:
            break
    out = []
    for p in hits:
        d = await client.get(f"{base}/{p['id']}")
        d.raise_for_status()
        det = d.json()
        loc = p.get("location") or {}
        place = ", ".join(x for x in (loc.get("city"), loc.get("region"), {"in": "India"}.get(loc.get("country", ""), loc.get("country", "").upper())) if x)
        locs = remote_locations([place], bool(loc.get("remote")))
        secs = (det.get("jobAd") or {}).get("sections") or {}
        desc = "\n".join(strip_html(s.get("text", "")) for s in secs.values() if isinstance(s, dict))
        url = det.get("postingUrl") or f"https://jobs.smartrecruiters.com/{company}/{p['id']}"
        out.append(make_job(source="smartrecruiters", company=(p.get("company") or {}).get("name", company), title=p["name"],
                            url=url, apply_url=det.get("applyUrl") or url, locations=locs, description=desc,
                            posted=p.get("releasedDate")))
    return out


# ---------------------------------------------------------------- Workday (public career-site JSON)
async def workday(client, tenant: str, wd: str, site: str) -> list[dict]:
    host = f"https://{tenant}.{wd}.myworkdayjobs.com"
    api = f"{host}/wday/cxs/{tenant}/{site}"
    found, complete = {}, True
    for query in ("intern", "internship India"):
        for offset in range(0, 400, 20):
            r = await client.post(f"{api}/jobs", json={"appliedFacets": {}, "limit": 20, "offset": offset, "searchText": query})
            r.raise_for_status()
            posts = r.json().get("jobPostings", [])
            for p in posts:
                if rules.is_internship(p.get("title", "")):
                    found[p["externalPath"]] = p
            if len(posts) < 20:
                break
        else:
            complete = False  # more results than we page through: don't treat unseen jobs as closed
    out = []
    for path, p in found.items():
        d = await client.get(f"{api}{path}")
        d.raise_for_status()
        info = d.json().get("jobPostingInfo", {})
        locs = [info.get("location") or p.get("locationsText", "")] + (info.get("additionalLocations") or [])
        url = info.get("externalUrl") or f"{host}/{site}{path}"
        out.append(make_job(source="workday", company=tenant, title=p["title"], url=url, apply_url=url.rstrip("/") + "/apply",
                            locations=[l for l in locs if l], description=strip_html(info.get("jobDescription", "")),
                            posted=info.get("startDate")))
    return out, complete


# ---------------------------------------------------------------- Amazon (public search JSON; robots.txt only blocks /internal)
async def amazon(client, country: str = "IND") -> list[dict]:
    out, seen = [], set()
    for q in ("intern", "internship", "SDE intern", "applied scientist intern"):
        r = await client.get("https://www.amazon.jobs/en/search.json",
                             params={"base_query": q, "country": country, "result_limit": 100, "offset": 0})
        r.raise_for_status()
        for j in r.json().get("jobs", []):
            if j["id_icims"] in seen or not rules.is_internship(j["title"]):
                continue
            seen.add(j["id_icims"])
            url = "https://www.amazon.jobs" + j["job_path"]
            desc = "\n".join(strip_html(j.get(k, "")) for k in ("description", "basic_qualifications", "preferred_qualifications"))
            out.append(make_job(source="amazon", company="Amazon", title=j["title"], url=url,
                                locations=[j.get("normalized_location") or f"{j.get('city')}, India"], description=desc,
                                posted=j.get("posted_date")))
    return out


# ---------------------------------------------------------------- Himalayas (public remote-jobs API)
HIMALAYAS_TECH = {"Developer", "Data Science", "Research & Development"}


async def himalayas(client) -> list[dict]:
    """Remote internships open to India (the country filter includes worldwide ones).
    API terms: Apply goes to applicationLink unchanged, Himalayas is shown as the source, expired jobs are dropped."""
    out, now = [], time.time()
    for page in range(1, 11):
        r = await client.get("https://himalayas.app/jobs/api/search",
                             params={"country": "India", "employment_type": "Intern", "ai_training": "hide", "page": page})
        r.raise_for_status()
        batch = r.json().get("jobs", [])
        for x in batch:
            if (x.get("expiryDate") or now + 1) < now:
                continue
            if not HIMALAYAS_TECH & set(x.get("parentCategories") or []):  # titles alone let in SEO and compliance roles
                continue
            countries = x.get("locationRestrictions") or []
            where = "Remote (worldwide)" if not countries else "Remote (India)"
            j = make_job(source="himalayas", company=x["companyName"], title=x["title"], url=x["applicationLink"],
                         locations=[where], description=strip_html(x.get("description") or x.get("excerpt") or ""),
                         posted=x.get("pubDate"), ats="himalayas")
            if not countries:  # stated worldwide, so not the US-only "Remote" this flag warns about
                j["flags"] = [f for f in j["flags"] if f != "remote, country not stated"]
            out.append(j)
        if len(batch) < 20:
            break
        await asyncio.sleep(1.5)
    return out


class PoliteClient:
    """httpx client that backs off on 429 and 5xx instead of failing the whole board."""

    def __init__(self, client: httpx.AsyncClient):
        self.c = client

    async def _send(self, method, url, **kw):
        for attempt in range(4):
            r = await self.c.request(method, url, **kw)
            if r.status_code != 429 and r.status_code < 500:
                return r
            wait = float(r.headers.get("Retry-After", "0") or 0) if r.headers.get("Retry-After", "").isdigit() else 0
            await asyncio.sleep(max(wait, 2 ** attempt))
        return r

    async def get(self, url, **kw):
        return await self._send("GET", url, **kw)

    async def post(self, url, **kw):
        return await self._send("POST", url, **kw)


async def fetch_all(include=("simplify", "lists", "greenhouse", "lever", "ashby", "smartrecruiters", "workday", "amazon", "himalayas")) -> tuple[list[dict], list[dict]]:
    """Returns (jobs, report). The report has one row per board so failures are visible, not silent."""
    sem = asyncio.Semaphore(6)
    report = []

    async with httpx.AsyncClient(timeout=30, headers=UA, follow_redirects=True) as raw:
        client = PoliteClient(raw)

        async def run(kind, label, coro_fn, *args):
            async with sem:
                t0 = time.time()
                try:
                    res = await coro_fn(client, *args)
                    jobs, complete = res if isinstance(res, tuple) else (res, True)
                    for j in jobs:
                        j["board"] = f"{kind}/{label}"
                    report.append({"source": kind, "board": label, "ok": True, "complete": complete,
                                   "jobs": len(jobs), "secs": round(time.time() - t0, 1)})
                    return jobs
                except Exception as e:  # one dead board must not sink the refresh
                    report.append({"source": kind, "board": label, "ok": False, "error": f"{type(e).__name__}: {e}"[:300]})
                    return []

        tasks = []
        if "simplify" in include:
            tasks.append(run("simplify", "Summer2027-Internships", simplify))
        if "lists" in include:
            from . import lists  # lists imports this module
            tasks += [run("list", label, fn) for label, fn in lists.FETCHERS.items()]
        for kind, fn in (("greenhouse", greenhouse), ("lever", lever), ("ashby", ashby), ("smartrecruiters", smartrecruiters)):
            if kind in include:
                tasks += [run(kind, b, fn, b) for b in BOARDS[kind]]
        if "workday" in include:
            tasks += [run("workday", t, workday, t, wd, s) for t, wd, s in BOARDS["workday"]]
        if "amazon" in include:
            tasks.append(run("amazon", "amazon.jobs India", amazon))
        if "himalayas" in include:
            tasks.append(run("himalayas", "remote, open to India", himalayas))
        results = await asyncio.gather(*tasks)
    return [j for batch in results for j in batch], report
