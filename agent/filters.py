from __future__ import annotations

import re

from .models import Job

ELIGIBLE = re.compile(
    r"worldwide|anywhere|world|global|international|europe|\beu\b|emea|\bcet\b|\bcest\b|"
    r"croatia|hrvatska|otvoreno za hr|balkan|eastern europe|central europe", re.I)
US_ONLY = re.compile(
    r"\bus\b|\busa\b|u\.s\.|united states|north america|\bcanada\b|latam|latin america|"
    r"\buk\b|united kingdom|india|philippines|australia|brazil|mexico|americas", re.I)
CROATIAN_SOURCES = {"Posao.hr", "MojPosao"}


def compile_any(patterns: list[str]) -> re.Pattern:
    return re.compile("|".join(f"(?:{p})" for p in patterns), re.I)


def classify_location(job: Job, cfg: dict) -> str:
    loc = f"{job.location} {job.title}".lower()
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


def prefilter(jobs: list[Job], cfg: dict) -> tuple[list[Job], dict]:
    """Dva traga:
    - dev: naslov odgovara developerskoj ulozi; remote, Osijek/Zagreb ili ostatak HR
    - online: sve ostalo, ali SAMO remote dostupan iz Hrvatske
    """
    role_re = compile_any(cfg["role_patterns"])
    excl_re = compile_any(cfg["exclude_title_patterns"])
    online_on = cfg.get("online_track", False)
    online_excl = compile_any(cfg.get("online_exclude_title_patterns") or ["$^"])
    stats = {"ukupno": len(jobs), "dev": 0, "online": 0, "odbaceno_naslov": 0, "odbaceno_lokacija": 0}
    kept = []
    for j in jobs:
        if not j.title or not j.url:
            continue
        if role_re.search(j.title):
            if excl_re.search(j.title):
                stats["odbaceno_naslov"] += 1
                continue
            j.track = "dev"
        elif online_on and j.remote:
            if online_excl.search(j.title):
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
