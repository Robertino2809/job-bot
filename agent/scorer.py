"""Ocjenjivanje oglasa prema profilu kandidata.

S ANTHROPIC_API_KEY koristi LLM (jeftin model, jedan poziv po oglasu).
Bez ključa radi jednostavno ocjenjivanje po preklapanju tehnologija, da agent radi i bez troška.
"""
from __future__ import annotations

import json
import logging
import os
import re

import requests

from .models import Job

log = logging.getLogger("scorer")

PROMPT = """Ti si iskusan tech recruiter. Ocijeni koliko oglas odgovara kandidatu.

PROFIL KANDIDATA:
{profile}

TRAG: {track_desc}

OGLAS:
Naslov: {title}
Tvrtka: {company}
Lokacija: {location}
Izvor: {source}
Opis:
{description}

Pravila ocjenjivanja (0-100):
{track_rules}
- Obavezan jezik koji kandidat ne zna (npr. njemački) = najviše 25.
- Ako iz oglasa jasno proizlazi da se kandidat iz Hrvatske NE može javiti (samo SAD, samo UK, onsite izvan HR) = najviše 10.
- Nejasni, MLM, "zaradi od kuće" i sumnjivi oglasi = najviše 10.

Odgovori ISKLJUČIVO JSON objektom, bez ikakvog drugog teksta:
{{"score": <0-100>, "reason": "<jedna kratka rečenica na hrvatskom zašto>", "red_flags": ["<kratko>", ...]}}"""

TRACKS = {
    "dev": ("developerski posao",
            "- Stack i tip uloge (full stack > backend > frontend) prema profilu: najveća težina.\n"
            "- Traženo iskustvo: 0-4 godine je dobro; 5+ godina ili jasno senior/lead razina snižava ocjenu."),
    "online": ("ne-developerski posao od kuće; kandidatu trenutno treba bilo kakav legitiman online posao",
               "- Može li ga kandidat realno dobiti i raditi s onim što zna (dizajn, video, web, SEO, sadržaj, "
               "administracija, IT/tehnička podrška, unos podataka, AI training i evaluacija koda, korisnička "
               "podrška na engleskom ili hrvatskom): najveća težina. Početničke uloge su u redu.\n"
               "- Legitimnost: poznata ili provjerljiva tvrtka, jasan opis posla i plaćanja.\n"
               "- Posao koji traži licencu, certifikat ili iskustvo koje kandidat nema = najviše 30.\n"
               "- Telefonsko anketiranje = 0."),
}

STACK = ["react", "next", "typescript", "javascript", "python", "django", "fastapi", "postgres",
         "neo4j", "supabase", "tailwind", "node", "rest", "stripe", "docker", "aws", "full stack",
         "fullstack", "full-stack", "graph", "sql"]


ONLINE_SKILLS = ["design", "dizajn", "figma", "photoshop", "illustrator", "canva", "video", "edit",
                 "content", "seo", "social media", "wordpress", "shopify", "web", "english", "engleski",
                 "support", "podrška", "admin", "data entry", "virtual assistant"]


def _keyword_score(job: Job) -> tuple[int, str]:
    text = f"{job.title} {job.description}".lower()
    if job.track == "online":
        hits = [k for k in ONLINE_SKILLS if k in text]
        score = min(75, 25 + 7 * len(hits))
        if re.search(r"german|deutsch|njemačk|french|dutch|italian|spanish", text):
            score = min(score, 20)
        return score, f"Vještine: {', '.join(hits[:6]) or 'slabo'} (bez LLM-a)"
    hits = [k for k in STACK if k in text]
    score = min(85, 30 + 6 * len(hits))
    if re.search(r"\bsenior\b|\blead\b", job.title, re.I):
        score -= 15
    if re.search(r"german|deutsch|njemačk", text):
        score = min(score, 25)
    return max(score, 0), f"Preklapanje stacka: {', '.join(hits[:6]) or 'slabo'} (bez LLM-a)"


def _llm_score(job: Job, profile: str, model: str, key: str) -> tuple[int, str, list[str]]:
    desc, rules = TRACKS.get(job.track, TRACKS["dev"])
    msg = PROMPT.format(profile=profile, track_desc=desc, track_rules=rules, title=job.title, company=job.company,
                        location=job.location or "nije navedeno", source=job.source,
                        description=job.description[:2500])
    r = requests.post(
        "https://api.anthropic.com/v1/messages",
        headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
        json={"model": model, "max_tokens": 300, "messages": [{"role": "user", "content": msg}]},
        timeout=60,
    )
    r.raise_for_status()
    text = "".join(b.get("text", "") for b in r.json().get("content", []))
    data = json.loads(re.search(r"\{.*\}", text, re.S).group(0))
    return int(data["score"]), str(data.get("reason", "")), list(data.get("red_flags", []))


def score_jobs(jobs: list[Job], profile: str, cfg: dict) -> None:
    key = os.getenv("ANTHROPIC_API_KEY")
    model = cfg["llm"]["model"]
    bonus = cfg["tier_bonus"]
    for i, job in enumerate(jobs):
        base, reason, flags = None, "", []
        if key and i < cfg["max_llm_jobs"]:
            try:
                base, reason, flags = _llm_score(job, profile, model, key)
            except Exception as e:  # noqa: BLE001
                log.warning("LLM nije uspio za '%s': %s", job.title, e)
        if base is None:
            base, reason = _keyword_score(job)
        job.score = max(0, min(100, base + bonus.get(job.tier, 0)))
        job.reason, job.red_flags = reason, flags
