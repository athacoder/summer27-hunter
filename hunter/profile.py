import json
import os
from pathlib import Path

from .db import ROOT

# HUNTER_PROFILE points at another file, e.g. profile.example.json in CI.
PROFILE_PATH = ROOT / os.environ.get("HUNTER_PROFILE", "profile.json")


def load_profile() -> dict:
    p = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
    p["resume_paths"] = {k: (ROOT / v).resolve() for k, v in p.get("resumes", {}).items()}
    return p


def public_profile(p: dict) -> dict:
    """What the extension needs: everything except local file paths."""
    return {k: v for k, v in p.items() if k not in ("resume_paths", "resumes", "skills")} | {"resume_variants": list(p.get("resumes", {}))}
