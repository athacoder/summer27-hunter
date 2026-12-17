"""Community-maintained internship lists on GitHub, beyond Simplify.

Each list is fetched raw from GitHub (public, no login). Lists whose links go through their own redirect
service (vanshb03, zapply) are marked `via_redirect`; db.upsert_jobs folds those into a job it already has
from another source when company and title agree, so they add only postings nobody else carries.
"""
import html
import re
from urllib.parse import urlparse

from . import rules
from .sources import ats_from_url, dedupe_key, make_job, strip_html

RAW = "https://raw.githubusercontent.com"
LISTS = {
    # label: (repo, branch, path) -- the repo is also what the daily digest checks for new commits
    "vanshb03": ("vanshb03/Summer2027-Internships", "dev", ".github/scripts/listings.json"),
    "zshah101": ("zshah101/Automated-List-Of-Summer-2027-and-Fall-2026-Tech-Internships", "main", "data/jobs.json"),
    "speedyapply-us": ("speedyapply/2027-SWE-College-Jobs", "main", "README.md"),
    "speedyapply-intl": ("speedyapply/2027-SWE-College-Jobs", "main", "INTERN_INTL.md"),
    "zapply": ("zapplyjobs/Internships-2027", "main", "README.md"),
}


def raw_url(label: str) -> str:
    repo, branch, path = LISTS[label]
    return f"{RAW}/{repo}/{branch}/{path}"


async def vanshb03(client) -> list[dict]:
    r = await client.get(raw_url("vanshb03"))
    r.raise_for_status()
    out = []
    for x in r.json():
        if not (x.get("active") and x.get("is_visible", True)):
            continue
        season = x.get("season") or ""
        j = make_job(source="vanshb03", company=x["company_name"], title=x["title"], url=x["url"],
                     locations=x.get("locations") or [], posted=x.get("date_posted"), sponsorship=x.get("sponsorship"),
                     simplify_terms=["Summer 2027"] if season == "Summer" else None, ats="other")
        j["via_redirect"] = True
        out.append(j)
    await resolve_redirects(client, out)
    return out


async def zshah101(client) -> list[dict]:
    r = await client.get(raw_url("zshah101"))
    r.raise_for_status()
    out = []
    for x in r.json().values():
        season = x.get("season") or ""
        if not x.get("is_open") or ("2026" in season and "2027" not in season):
            continue
        out.append(make_job(source="zshah101", company=x["company"], title=x["title"], url=x["url"],
                            locations=[x["location"]] if x.get("location") else [], posted=x.get("posted_at"),
                            simplify_terms=[season] if "2027" in season else None, ats=ats_from_url(x["url"]),
                            sponsorship=None if x.get("sponsorship") == "unknown" else x.get("sponsorship")))
    return out


async def resolve_redirects(client, jobs: list[dict]) -> None:
    """India and remote roles are the ones you apply to, and few: follow their redirect to the employer's page so the
    key matches the ATS record and the extension recognises the page. Abroad ones keep the redirect link."""
    for j in jobs:
        if not j.get("via_redirect") or j["region"] not in ("india", "remote"):
            continue
        try:
            r = await client.get(j["url"])
            final = str(r.url)
        except Exception:
            continue
        if r.status_code < 400 and urlparse(final).netloc != urlparse(j["url"]).netloc:
            j["url"] = j["apply_url"] = final
            j["key"], j["ats"] = dedupe_key(final), ats_from_url(final)
            j["via_redirect"] = False


HREF = re.compile(r'href="([^"]+)"|\]\((https?://[^)\s]+)\)')


def parse_md_tables(text: str) -> list[dict]:
    """Rows of every markdown table that has Company / (Position|Role) / Location columns and an apply link."""
    rows, cols = [], None
    for line in text.splitlines():
        if not line.startswith("|"):
            cols = None
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        low = [strip_html(c).strip("* ").lower() for c in cells]
        if "company" in low and ("position" in low or "role" in low):
            cols = {name: low.index(name) for name in low}
            continue
        if cols is None or set(line) <= set("|-: "):
            continue
        get = lambda name: cells[cols[name]] if name in cols and cols[name] < len(cells) else ""
        links = [a or b for a, b in HREF.findall(line)]
        apply = next((u for u in reversed(links) if "imgur" not in u and not u.endswith((".png", ".svg"))), None)
        company = html.unescape(strip_html(re.sub(r"\*\*", "", get("company")))).strip()
        title = html.unescape(strip_html(get("position") or get("role"))).strip()
        if company and title and apply and not company.startswith("↳"):
            rows.append({"company": company, "title": title, "location": strip_html(get("location")).strip(), "url": apply})
    return rows


def _md_fetcher(label: str, redirect: bool):
    async def fetch(client) -> list[dict]:
        r = await client.get(raw_url(label))
        r.raise_for_status()
        out = []
        for x in parse_md_tables(r.text):
            j = make_job(source=label.split("-")[0], company=x["company"], title=x["title"], url=x["url"],
                         locations=[x["location"]] if x["location"] else [], ats="other" if redirect else ats_from_url(x["url"]))
            if redirect:
                j["via_redirect"] = True
            out.append(j)
        await resolve_redirects(client, out)
        return out
    fetch.__name__ = label
    return fetch


speedyapply_us = _md_fetcher("speedyapply-us", redirect=False)
speedyapply_intl = _md_fetcher("speedyapply-intl", redirect=False)
zapply = _md_fetcher("zapply", redirect=True)

def _interns_only(fn):
    """Same rule as the ATS fetchers: these lists also carry "Stage", "Praktikum" and fellowship roles."""
    async def wrapped(client):
        return [j for j in await fn(client) if rules.is_internship(j["title"])]
    wrapped.__name__ = fn.__name__
    return wrapped


FETCHERS = {label: _interns_only(fn) for label, fn in {
    "vanshb03": vanshb03, "zshah101": zshah101, "speedyapply-us": speedyapply_us,
    "speedyapply-intl": speedyapply_intl, "zapply": zapply}.items()}


async def last_commits(client) -> dict:
    """When each list's repo last changed, from the GitHub API (unauthenticated: 60 calls an hour is plenty)."""
    out = {}
    for repo in sorted({r for r, _, _ in LISTS.values()} | {"SimplifyJobs/Summer2027-Internships"}):
        try:
            r = await client.get(f"https://api.github.com/repos/{repo}")
            out[repo] = r.json().get("pushed_at") if r.status_code == 200 else f"HTTP {r.status_code}"
        except Exception as e:  # the digest still works without it
            out[repo] = f"{type(e).__name__}"
    return out
