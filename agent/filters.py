from __future__ import annotations

import re

from .models import Job

ELIGIBLE = re.compile(
    r"worldwide|anywhere|world|global|international|europe|\beu\b|emea|\bcet\b|\bcest\b|"
    r"croatia|hrvatska|otvoreno za hr|balkan|eastern europe|central europe", re.I)
US_ONLY = re.compile(
    r"\bus\b|\busa\b|u\.s\.|united states|north america|\bcanada\b|latam|latin america|"
    r"\buk\b|united kingdom|india|philippines|australia|brazil|mexico|americas|costa rica|colombia|"
    r"argentina|chile|peru|toronto|new york|san francisco|london|singapore|japan|non-eu", re.I)
CROATIAN_SOURCES = {"Posao.hr", "MojPosao"}


def compile_any(patterns: list[str]) -> re.Pattern:
    return re.compile("|".join(f"(?:{p})" for p in patterns), re.I)


def classify_location(job: Job, cfg: dict) -> str:
    loc = f"{job.location} {job.title}".lower()
    # regija u naslovu ("... - Costa Rica, Mexico", "... (US only)") je jača od "Anywhere" u polju lokacije
    if US_ONLY.search(job.title) and not ELIGIBLE.search(job.title):
        return "excluded"
    if job.remote:
        if ELIGIBLE.search(loc):
            return "remote_eligible"
        if US_ONLY.search(job.location) or re.search(r"\bonly\b|asia|oceania|africa", job.location, re.I):
            return "excluded"
        # izričit popis zemalja u kojem nema Hrvatske ni Europe
        if job.location.count(",") >= 2 and job.source not in CROATIAN_SOURCES:
            return "excluded"
        if job.source in CROATIAN_SOURCES:
            return "remote_eligible"
        if any(c in loc for c in cfg["priority_cities"]):
            return "priority_city"
        return "unknown"
    if any(c in loc for c in cfg["priority_cities"]):
        return "priority_city"
    if any(t in loc for t in cfg["other_croatia_terms"]):
        return "other_croatia"
    if job.source in CROATIAN_SOURCES:
        return "other_croatia"
    return "excluded"


YEARS_RANGE = re.compile(r"(\d{1,2})\s*(?:-|–|to|do)\s*\d{1,2}\s*\+?\s*(?:years|yrs|godin)", re.I)
YEARS_SINGLE = re.compile(r"(?:minimum|min\.?|at least|najmanje|barem)?\s*(\d{1,2})\s*\+?\s*(?:years|yrs|godin)", re.I)
YEARS_CONTEXT = re.compile(r"experience|iskust", re.I)


def required_years(text: str) -> int | None:
    """Najmanji broj godina iskustva koji oglas traži (gleda samo rečenice koje spominju iskustvo)."""
    found = []
    for sent in re.split(r"(?<=[.!?\n•;])", text or ""):
        if not YEARS_CONTEXT.search(sent):
            continue
        ranges = YEARS_RANGE.findall(sent)
        if ranges:
            found += [int(x) for x in ranges]
            continue
        found += [int(x) for x in YEARS_SINGLE.findall(sent)]
    found = [n for n in found if 1 <= n <= 15]
    return max(found) if found else None


def prefilter(jobs: list[Job], cfg: dict) -> tuple[list[Job], dict]:
    """Dva traga:
    - dev: naslov odgovara developerskoj ulozi; remote, Osijek/Zagreb ili ostatak HR
    - online: sve ostalo, ali SAMO remote dostupan iz Hrvatske
    """
    role_re = compile_any(cfg["role_patterns"])
    excl_re = compile_any(cfg["exclude_title_patterns"])
    online_on = cfg.get("online_track", False)
    online_excl = compile_any(cfg.get("online_exclude_title_patterns") or ["$^"])
    online_incl = compile_any(cfg.get("online_include_patterns") or [".*"])
    senior_re = compile_any(cfg.get("seniority_exclude_patterns") or ["$^"])
    max_years = cfg.get("max_years_required", 99)
    stats = {"ukupno": len(jobs), "dev": 0, "online": 0, "odbaceno_naslov": 0,
             "odbaceno_senior": 0, "odbaceno_lokacija": 0}
    kept = []
    for j in jobs:
        if not j.title or not j.url:
            continue
        if senior_re.search(j.title):
            stats["odbaceno_senior"] += 1
            continue
        yrs = required_years(j.description)
        if yrs is not None and yrs > max_years:
            stats["odbaceno_senior"] += 1
            continue
        if role_re.search(j.title):
            if excl_re.search(j.title):
                stats["odbaceno_naslov"] += 1
                continue
            j.track = "dev"
        elif online_on and j.remote:
            if not online_incl.search(j.title) or online_excl.search(j.title):
                stats["odbaceno_naslov"] += 1
                continue
            j.track = "online"
        else:
            continue
        j.tier = classify_location(j, cfg)
        if j.tier == "excluded" or (j.track == "online" and j.tier not in ("remote_eligible", "unknown")):
            stats["odbaceno_lokacija"] += 1
            continue
        stats[j.track] += 1
        kept.append(j)
    return kept, stats
