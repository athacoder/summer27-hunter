"""A resume made for one job. You do the rewriting; this handles the rest.

    python -m hunter.tailor find "hevo"      # search tracked jobs
    python -m hunter.tailor brief <key>      # job text + which keywords each existing resume already covers
    python -m hunter.tailor new <key>        # copy the best-covering .tex to Atharva_S_Resume_<Company>_<Role>.tex
    python -m hunter.tailor build <key>      # compile to PDF, check it is one page, attach it to the job
    python -m hunter.tailor pdf <file.tex>   # compile any resume in the resumes folder

After `build`, the extension uploads this PDF for that job instead of the generic variant.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import httpx

from . import db, sources
from .profile import load_profile

TAILOR = db.DATA / "tailor"
INDEX = TAILOR / "index.json"
SLUG_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
# Beyond profile skills: terms postings ask for that a resume should name if (and only if) it is true.
EXTRA_TERMS = ["aws", "azure", "gcp", "spark", "pyspark", "kafka", "airflow", "dbt", "snowflake", "databricks", "tableau",
               "excel", "r", "c++", "c", "go", "rust", "javascript", "node.js", "html", "css", "mongodb", "redis", "graphql",
               "kubernetes", "linux", "pytorch", "tensorflow", "keras", "langchain", "hugging face", "transformers",
               "computer vision", "opencv", "mlops", "deep learning", "time series", "data structures", "algorithms",
               "object-oriented", "microservices", "etl", "data pipeline", "data warehouse", "statistics", "probability",
               "experimentation", "causal inference", "recommendation", "llms", "fine-tuning", "vector database",
               "agile", "unit testing", "flask", "django", "spring", "matlab", "jupyter", "looker", "bigquery"]


def resumes_dir() -> Path:
    return load_profile()["resume_paths"]["general"].parent


def slug_for(company: str, title: str) -> str:
    words = re.findall(r"[A-Za-z0-9]+", f"{company} {title}")
    drop = {"intern", "internship", "summer", "2027", "2026", "the", "and", "of", "for", "-"}
    core = [w for w in words if w.lower() not in drop][:7]
    return "_".join(core + ["Intern"])[:70]


def slug_path(slug: str, ext: str) -> Path:
    if not SLUG_RE.match(slug):
        raise ValueError(f"bad slug {slug!r}")
    return resumes_dir() / "tailored" / f"Atharva_S_Resume_{slug}.{ext}"


def _index() -> dict:
    return json.loads(INDEX.read_text(encoding="utf-8")) if INDEX.exists() else {}


def _job(con, key: str) -> dict:
    r = con.execute("SELECT * FROM jobs WHERE key=?", (key,)).fetchone()
    if not r:
        sys.exit(f"No job with key {key}. Try: python -m hunter.tailor find <words>")
    return db.row_to_job(r, with_description=True)


def job_text(job: dict) -> str:
    """The stored description, or the posting page's text when the source only had a title (Simplify, lists)."""
    if len(job.get("description") or "") > 300:
        return job["description"]
    try:
        r = httpx.get(job["url"], headers=sources.UA, timeout=20, follow_redirects=True)
        text = sources.strip_html(re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", r.text))
        return text[:20000] if len(text) > 300 else (job.get("description") or "")
    except httpx.HTTPError:
        return job.get("description") or ""


def keywords(text: str, profile: dict) -> list[str]:
    vocab = {w for ws in profile["skills"].values() for w in ws} | set(EXTRA_TERMS)
    low = text.lower()
    return sorted(w for w in vocab if re.search(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9+#])", low))


def coverage(words: list[str], tex: str) -> list[str]:
    low = tex.lower()
    return [w for w in words if re.search(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9+#])", low)]


def candidates() -> list[Path]:
    """Every resume source you have, newest first; the plain CV is a different document, not a resume."""
    return sorted((p for p in resumes_dir().glob("Atharva_S_Resume_*.tex") if not p.stem.endswith("_CV")),
                  key=lambda p: -p.stat().st_mtime)


def brief(con, key: str) -> Path:
    job, profile = _job(con, key), load_profile()
    text = job_text(job)
    words = keywords(f"{job['title']} {text}", profile)
    ranked = sorted(((len(coverage(words, p.read_text(encoding="utf-8"))), -i, p) for i, p in enumerate(candidates())), reverse=True)
    slug = _index().get(key) or slug_for(job["company"], job["title"])
    base = ranked[0][2] if ranked else None
    have = coverage(words, base.read_text(encoding="utf-8")) if base else []
    L = [f"# {job['company']}: {job['title']}", f"Key `{key}` · {', '.join(job['locations'][:3])} · {job['term']} · [posting]({job['url']})", "",
         f"Target file: `{slug_path(slug, 'tex')}`", "",
         "## Resume sources by keyword coverage", *[f"- {n}/{len(words)}: {p.name}" for n, _, p in ranked], "",
         f"## Keywords the posting asks for (base: {base.name if base else 'none'})",
         f"- Already in the resume: {', '.join(have) or 'none'}",
         f"- Missing: {', '.join(w for w in words if w not in have) or 'none'}",
         "  Add a missing one only where profile.json `facts` or another resume shows you have really used it.", "",
         "## Posting text", text.strip()[:12000]]
    TAILOR.mkdir(parents=True, exist_ok=True)
    out = TAILOR / f"{slug}.md"
    out.write_text("\n".join(L), encoding="utf-8")
    return out


def new(con, key: str, base: str | None = None) -> Path:
    job = _job(con, key)
    idx = _index()
    slug = idx.get(key) or slug_for(job["company"], job["title"])
    target = slug_path(slug, "tex")
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        print(f"{target.name} already exists; edit it in place.")
    else:
        src = resumes_dir() / base if base else max(
            candidates(), key=lambda p: len(coverage(keywords(f"{job['title']} {job_text(job)}", load_profile()), p.read_text(encoding="utf-8"))))
        shutil.copyfile(src, target)
        ensure_no_ligatures(target)
        print(f"Copied {src.name} -> {target.name}")
    TAILOR.mkdir(parents=True, exist_ok=True)
    INDEX.write_text(json.dumps({**idx, key: slug}, indent=1), encoding="utf-8")
    return target


def latex_engine() -> list[str] | None:
    """HUNTER_LATEX (a path to tectonic, pdflatex or xelatex) wins; otherwise the first one on PATH."""
    # A fresh MiKTeX install reaches PATH only in new terminals, so also look where its installer puts pdflatex.
    miktex = [Path(os.environ.get(v, "")) / "MiKTeX/miktex/bin/x64/pdflatex.exe" for v in ("LOCALAPPDATA", "ProgramFiles")]
    miktex = [str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/MiKTeX/miktex/bin/x64/pdflatex.exe")] + [str(p) for p in miktex]
    exe = os.environ.get("HUNTER_LATEX") or next(filter(None, map(shutil.which, ("tectonic", "pdflatex", "xelatex"))), None) \
        or next((p for p in miktex if Path(p).exists()), None)
    if not exe:
        return None
    name = Path(exe).stem.lower()
    return [exe, "-X", "compile"] if name == "tectonic" else [exe, "-interaction=nonstopmode", "-halt-on-error"]


def compile_tex(tex: Path) -> Path:
    cmd = latex_engine()
    if not cmd:
        sys.exit("No LaTeX engine found. Install MiKTeX or Tectonic (see README), or set HUNTER_LATEX to its path.")
    with tempfile.TemporaryDirectory() as tmp:
        shutil.copy(tex, tmp)
        logo = next((p for p in (tex.parent / "logo.png", resumes_dir() / "logo.png") if p.exists()), None)
        if logo:
            shutil.copy(logo, tmp)
        r = subprocess.run([*cmd, tex.name], cwd=tmp, capture_output=True, text=True, timeout=600)
        pdf = Path(tmp) / f"{tex.stem}.pdf"
        if r.returncode or not pdf.exists():
            sys.exit(f"LaTeX failed:\n{(r.stdout + r.stderr)[-3000:]}")
        out = tex.with_suffix(".pdf")
        shutil.copyfile(pdf, out)
    from .verify import unreadable_text
    if odd := unreadable_text(out):
        print(f"WARNING: {out.name}: parsers will misread {odd}. Add NO_LIGATURES to the preamble (see tailor.py).")
    return out


# pdfLaTeX writes fi/ff/fl as single ligature glyphs, which resume parsers read as one odd character.
NO_LIGATURES = ("% No fi/ff/fl ligatures: resume parsers read a ligature as one odd character, missing the keyword.\n"
                "\\usepackage[protrusion=false,expansion=false]{microtype}\n"
                "\\DisableLigatures[f]{encoding = *, family = *}\n")


def ensure_no_ligatures(tex: Path) -> None:
    src = tex.read_text(encoding="utf-8")
    if "DisableLigatures" not in src:
        tex.write_text(src.replace("\\begin{document}", NO_LIGATURES + "\n\\begin{document}", 1), encoding="utf-8")


def pages(pdf: Path) -> int:
    from pypdf import PdfReader
    return len(PdfReader(str(pdf)).pages)


def build(con, key: str) -> Path:
    slug = _index().get(key)
    if not slug or not slug_path(slug, "tex").exists():
        sys.exit("Run `new` first.")
    pdf = compile_tex(slug_path(slug, "tex"))
    n = pages(pdf)
    if n != 1:
        print(f"WARNING: {pdf.name} has {n} pages; recruiters expect one.")
    variant = f"t-{slug}"
    with con:
        con.execute("""INSERT INTO apps (key, status, resume, updated) VALUES (?, 'shortlisted', ?, strftime('%s','now'))
                       ON CONFLICT(key) DO UPDATE SET resume=excluded.resume, updated=excluded.updated""", (key, variant))
    print(f"Built {pdf} ({n} page). The extension will attach it for this job (resume '{variant}').")
    return pdf


def find(con, words: str) -> None:
    like = f"%{words}%"
    for r in con.execute("""SELECT key, company, title, region, score FROM jobs WHERE active=1 AND (company LIKE ? OR title LIKE ?)
                            ORDER BY region='india' DESC, score DESC LIMIT 25""", (like, like)):
        print(f"{r['score']:>3}  {r['region']:<7} {r['company']} | {r['title']}\n     {r['key']}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    cmd, arg = sys.argv[1], sys.argv[2]
    con = db.connect()
    if cmd == "find":
        find(con, " ".join(sys.argv[2:]))
    elif cmd == "brief":
        print(brief(con, arg))
    elif cmd == "new":
        print(new(con, arg, sys.argv[3] if len(sys.argv) > 3 else None))
    elif cmd == "build":
        build(con, arg)
    elif cmd == "pdf":  # any resume .tex in the resumes folder, e.g. Atharva_S_Resume_General.tex
        pdf = compile_tex(resumes_dir() / Path(arg).name)
        print(f"Built {pdf} ({pages(pdf)} page)")
    else:
        sys.exit(__doc__)
