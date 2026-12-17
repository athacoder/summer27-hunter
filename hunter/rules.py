"""Pure classification rules: is this an internship, where is it, which term, am I eligible, how well does it match."""
import re

INTERN_RE = re.compile(r"\b(intern|internship|interns|co-?op|summer analyst|summer associate|apprentice\w*|trainee|industrial training)\b", re.I)
# Seniority words that rule a title out wherever they appear.
# Letter lookarounds, not \b: "IN_RBIC_Sr. Executive" has an underscore, which \b counts as part of a word.
SENIOR_RE = re.compile(r"(?<![a-z])(senior|sr|staff|principal|director|vice president|head of|assistant manager)(?![a-z])", re.I)
# "Intern Program Manager" / "Internship Coordinator" run the programme; "Product Manager Intern" is an intern.
RUNS_INTERNS_RE = re.compile(r"\bintern(ship)?s?\s+(program(me)?\s+)?(manager|coordinator|recruiter|lead|director|specialist)\b", re.I)

INDIA_PLACES = ("india", "bengaluru", "bangalore", "hyderabad", "pune", "mumbai", "gurgaon", "gurugram", "noida",
                "chennai", "delhi", "kolkata", "ahmedabad", "jaipur", "kochi", "trivandrum", "thiruvananthapuram",
                "coimbatore", "mysore", "mysuru", "chandigarh", "indore", "manipal", "mangalore", "goa", "bhubaneswar",
                "visakhapatnam", "vizag", "nagpur", "lucknow", "gandhinagar", "mohali", "vadodara", "surat", "nashik",
                "bhopal", "patna", "guwahati", "dehradun", "vijayawada", "madurai", "kanpur", "ghaziabad", "faridabad",
                "navi mumbai", "thane", "hubli", "belgaum", "udupi", "ranchi", "raipur",
                "karnataka", "maharashtra", "telangana", "tamil nadu", "haryana", "uttar pradesh", "kerala", "gujarat",
                "west bengal", "rajasthan", "andhra pradesh", "odisha", "orissa", "punjab", "madhya pradesh", "bihar",
                "assam", "uttarakhand", "jharkhand", "chhattisgarh")
# Names shared with places outside India: "Indianapolis", "Kochi, Japan", "Hyderabad, Sindh", "Punjab, Pakistan".
INDIA_FALSE = re.compile(r"indiana|indianapolis|indian wells|indian trail|indian land", re.I)
FOREIGN_RE = re.compile(r"\b(pakistan|sindh|japan|bangladesh|sri lanka|nepal|united states|usa|u\.s\.|canada|united kingdom|uk)\b", re.I)
REMOTE_RE = re.compile(r"\b(remote|anywhere|work from home|wfh|distributed)\b", re.I)


def is_internship(title: str) -> bool:
    title = title or ""
    return bool(INTERN_RE.search(title)) and not SENIOR_RE.search(title) and not RUNS_INTERNS_RE.search(title)


def _is_india(loc: str) -> bool:
    if FOREIGN_RE.search(loc) and not re.search(r"\bindia\b", loc, re.I):
        return False
    low = INDIA_FALSE.sub("", loc.lower())
    return any(re.search(rf"\b{p}\b", low) for p in INDIA_PLACES)


def region(locations: list[str]) -> str:
    """india | remote | abroad. 'remote' means remote with no country lock."""
    locs = [l for l in (locations or []) if l]
    if any(_is_india(l) for l in locs):
        return "india"
    # Any country-specific place next to "Remote" means remote within that country.
    rest_all = [re.sub(r"\b(remote|anywhere|worldwide|global|globally|work from home|wfh|distributed|fully|first|friendly|only|apac|asia)\b",
                       "", l, flags=re.I) for l in locs]
    if locs and all(not re.search(r"[a-z]", r, re.I) for r in rest_all) and any(REMOTE_RE.search(l) for l in locs):
        return "remote"
    return "abroad"


YEAR_RE = re.compile(r"\b(202[5-9])\b")
# Years that date the posting, not the internship: "apply before 31 December 2026", "posted on ...".
DEADLINE_YEAR_RE = re.compile(r"(apply (by|before)|deadline|last date|posted( on)?|closing date|applications close)[^.\n]{0,40}\b202\d\b", re.I)


def term(title: str, text: str, simplify_terms: list[str] | None = None) -> str:
    """Summer 2027 | Off-cycle 2027 | 2026 (past) | Unknown."""
    if simplify_terms:
        t = " ".join(simplify_terms)
        if "Summer 2027" in t:
            return "Summer 2027"
        if "2027" in t:
            return "Off-cycle 2027"
        if "2026" in t:
            return "2026 (past)"
    title_years = set(YEAR_RE.findall(title))
    body = DEADLINE_YEAR_RE.sub(" ", text[:4000])
    # The title names the internship's own term; the body may mention graduation years.
    years = title_years or set(YEAR_RE.findall(body))
    blob = f"{title} {body}".lower()
    if "2027" in years:
        if re.search(r"\b(winter|fall|autumn|spring|off[- ]cycle|january|jan)\b", title, re.I):
            return "Off-cycle 2027"
        summer = re.search(r"\bsummer\b|\b(may|june)\s*(20)?27\b|\b(may|june)\s*(-|–|to)\s*(july|august|aug)\b", blob)
        return "Summer 2027" if summer else "Off-cycle 2027"
    # A body "2026" is often an award or a founding year; only one tied to the internship names the term.
    if "2026" in title_years or re.search(
            r"\b(summer|fall|autumn|winter|spring|intern\w*|start\w*|join\w*)\b[^.]{0,20}\b2026\b|\b2026\b[^.]{0,15}\b(intern|summer|batch)", body, re.I):
        return "2026 (past)"
    return "Unknown"


PHD_RE = re.compile(r"\b(ph\.?\s?d|doctoral)\b", re.I)
MASTERS_RE = re.compile(r"\b(master'?s|m\.?s\.? (student|degree)|mtech|m\.tech|mba)\b", re.I)
# "BE" only in capitals or next to BTech/degree, so the verb "be" doesn't count as a bachelor's degree.
BACHELOR_RE = re.compile(r"(?i:\b(bachelor'?s?|b\.?\s?tech|undergrad\w*|b\.?s\.? (in|degree|student)|bs/ms|bs or ms)\b)|\bB\.?E\.?\b|(?i:\bbe\s*/\s*b\.?tech)")
FINAL_YEAR_RE = re.compile(r"(final[- ]year|graduating in 2027|2027 (batch|graduates|pass(ing)?[- ]?outs?)|batch of 2027|class of 2027|graduat\w* (by|in|before) (dec(ember)?|june|may)? ?2027)", re.I)
BATCH_2028_RE = re.compile(r"(2028 (batch|graduates|pass(ing)?[- ]?outs?)|batch of 2028|class of 2028|graduat\w* (in|by|between)[^.]{0,30}2028|pre[- ]final[- ]year|penultimate)", re.I)


def eligibility(title: str, text: str, degrees: list[str] | None = None) -> list[str]:
    """Warnings that would make the user ineligible. Empty list = no red flags found."""
    flags = []
    blob = f"{title}\n{text}"
    if degrees:
        if not any("bachelor" in d.lower() for d in degrees):
            flags.append("Master's/PhD only")
    elif not BACHELOR_RE.search(blob):
        if PHD_RE.search(blob):
            flags.append("PhD only")
        elif MASTERS_RE.search(blob):
            flags.append("Master's only")
    if FINAL_YEAR_RE.search(blob) and not BATCH_2028_RE.search(blob):
        flags.append("Final-year (2027 grads) only?")
    if re.search(r"\b6[- ]months?\b|\bsix months\b", blob, re.I) and re.search(r"\bjan(uary)?\b", blob, re.I):
        flags.append("6-month Jan start")
    return flags


def match_score(title: str, text: str, skills: dict[str, list[str]]) -> tuple[int, list[str]]:
    """0-100. Title hits weigh 3x; capped description hits so long postings don't win by length."""
    t, d = title.lower(), text.lower()
    found, score = [], 0.0
    for group, words in skills.items():
        for w in words:
            pat = rf"(?<![a-z]){re.escape(w)}(?![a-z])"
            in_t, in_d = bool(re.search(pat, t)), bool(re.search(pat, d))
            if in_t or in_d:
                found.append(w)
                score += (3 if in_t else 0) + (1 if in_d else 0) * (1.5 if group in ("core", "ai") else 1)
    fam = family(title)
    score += {"ai_ml": 12, "data_science": 12, "data_analyst": 6, "swe": 5}.get(fam, 0)
    if re.search(r"\b(hardware|mechanical|electrical|civil|chemical|sales|marketing|legal|accounting|finance intern|hr\b|human resources|recruiting)\b", t):
        score -= 15
    return max(0, min(100, round(score * 3))), found


def family(title: str) -> str:
    t = title.lower()
    if re.search(r"\b(ai|ml|ai/ml|machine learning|deep learning|llms?|nlp|genai|generative|computer vision|applied scientist|research scien\w*)\b", t):
        return "ai_ml"
    if re.search(r"\b(data scien\w*|analytics engineer\w*|quant|quantitative|statistic\w*|decision scien\w*)\b", t):
        return "data_science"
    if re.search(r"\b(data analy\w*|business analy\w*|business intelligence|bi|analyst)\b", t):
        return "data_analyst"
    if re.search(r"\b(software|swe|sde|developer|engineer\w*|full[- ]?stack|back[- ]?end|front[- ]?end|platform|devops|cloud|"
                 r"web|python|java|javascript|typescript|django|flask|fastapi|react|node(\.?js)?|mern|mobile|android|ios|flutter|"
                 r"app development|programm\w+|coding|data infrastructure|data platform)\b", t):
        return "swe"
    return "general"


def resume_for(title: str) -> str:
    return family(title)
