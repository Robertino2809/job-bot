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
        if re.search(r"croatian|hrvatsk", job.title, re.I):
            score = max(score, 80)   # posao koji traži baš hrvatski jezik = rijetka prednost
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


class LLMError(Exception):
    def __init__(self, status: int, body: str):
        super().__init__(f"HTTP {status}: {body}")
        self.status = status


# Ako LLM ne radi, ovdje je razlog; main.py ga stavlja u Telegram poruku.
LLM_PROBLEM: str = ""

HINTS = {
    401: "API ključ nije ispravan (provjeri secret ANTHROPIC_API_KEY)",
    403: "API ključ nema pristup",
    400: "zahtjev odbijen – najčešće nema kredita na Anthropic računu ili je model krivo naveden",
    404: "model ne postoji – provjeri llm.model u config.yaml",
    429: "limit zahtjeva ili dosegnut mjesečni limit potrošnje (provjeri Limits u Anthropic konzoli)",
    529: "Anthropic API je preopterećen, pokušat će ponovno idući put",
}


_last_call = [0.0]


def llm_post(payload: dict, key: str, timeout: int = 90) -> dict:
    """Poziv Anthropic API-ja s razmakom između poziva i ponovnim pokušajima za 429/5xx."""
    import time
    for attempt in range(4):
        wait = 1.3 - (time.time() - _last_call[0])   # ~45 poziva/min, ispod limita novih računa
        if wait > 0:
            time.sleep(wait)
        _last_call[0] = time.time()
        r = requests.post(
            "https://api.anthropic.com/v1/messages",
            headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
            json=payload, timeout=timeout,
        )
        if r.ok:
            return r.json()
        if (r.status_code == 429 or r.status_code >= 500) and attempt < 3:
            retry_after = r.headers.get("retry-after")
            time.sleep(min(float(retry_after), 60) if retry_after and retry_after.replace(".", "").isdigit()
                       else 5 * (2 ** attempt))
            continue
        raise LLMError(r.status_code, r.text[:300])
    raise LLMError(0, "nepoznata greška")


def _llm_score(job: Job, profile: str, model: str, key: str) -> tuple[int, str, list[str]]:
    desc, rules = TRACKS.get(job.track, TRACKS["dev"])
    msg = PROMPT.format(profile=profile, track_desc=desc, track_rules=rules, title=job.title, company=job.company,
                        location=job.location or "nije navedeno", source=job.source,
                        description=job.description[:2500])
    resp = llm_post({"model": model, "max_tokens": 1200, "messages": [{"role": "user", "content": msg}]}, key)
    data = parse_json(resp)
    return int(data["score"]), str(data.get("reason", "")), list(data.get("red_flags", []))


def parse_json(resp: dict) -> dict:
    """Izvuci JSON iz odgovora; podnosi tekst oko JSON-a i odsječen kraj."""
    text = "".join(b.get("text", "") for b in resp.get("content", []) if b.get("type") == "text")
    m = re.search(r"\{.*\}", text, re.S)
    if m:
        try:
            return json.loads(m.group(0))
        except json.JSONDecodeError:
            pass
    score = re.search(r'"score"\s*:\s*(\d+)', text)
    if score:   # odsječen odgovor: spasi barem ocjenu i razlog
        reason = re.search(r'"reason"\s*:\s*"([^"]*)', text)
        return {"score": int(score.group(1)), "reason": reason.group(1) if reason else "", "red_flags": []}
    raise ValueError(f"nema JSON-a u odgovoru (stop_reason={resp.get('stop_reason')}, "
                     f"blokovi={[b.get('type') for b in resp.get('content', [])]}, tekst={text[:120]!r})")


def score_jobs(jobs: list[Job], profile: str, cfg: dict) -> None:
    global LLM_PROBLEM
    key = (os.getenv("ANTHROPIC_API_KEY") or "").strip()
    model = cfg["llm"]["model"]
    bonus = cfg["tier_bonus"]
    if not key and jobs:
        LLM_PROBLEM = "ANTHROPIC_API_KEY nije postavljen u GitHub Secrets ovog repoa"
        log.error("LLM: %s", LLM_PROBLEM)
    failures, last_err = 0, ""
    for i, job in enumerate(jobs):
        base, reason, flags = None, "", []
        if key and i < cfg["max_llm_jobs"] and not LLM_PROBLEM:
            try:
                base, reason, flags = _llm_score(job, profile, model, key)
                failures = 0
            except LLMError as e:
                log.error("LLM greška: %s", e)
                last_err = f"{HINTS.get(e.status, 'greška API-ja')} ({e})"
                if e.status != 429 and 400 <= e.status < 500:
                    LLM_PROBLEM = f"{HINTS.get(e.status, 'greška API-ja')} ({e})"[:300]
                failures += 1
            except Exception as e:  # noqa: BLE001
                log.warning("LLM nije uspio za '%s': %s", job.title, e)
                last_err = f"{type(e).__name__}: {e}"
                failures += 1
            if failures >= 5 and not LLM_PROBLEM:
                LLM_PROBLEM = f"5 neuspjelih poziva zaredom. Zadnja greška: {last_err}"[:350]
        if base is None:
            base, reason = _keyword_score(job)
        job.score = max(0, min(100, base + bonus.get(job.tier, 0)))
        job.reason, job.red_flags = reason, flags
