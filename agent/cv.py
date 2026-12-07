"""Prilagođeni životopis + pismo za svaki oglas.

- činjenice dolaze ISKLJUČIVO iz cv/master.yaml
- LLM bira i preslaže stavke, preformulira ih terminologijom iz oglasa (ATS ključne riječi)
  i piše kratko pismo/mail; sve što vrati provjerava se prema master CV-u
  (nepoznate stavke i vještine se izbacuju)
- PDF se radi iz cv/template.html (WeasyPrint)
- bez LLM-a dobiješ neprilagođeni CV iz master podataka, da uvijek imaš nešto za poslati
"""
from __future__ import annotations

import json
import logging
import os
import re
import tempfile

import requests
import yaml

from .models import Job

log = logging.getLogger("cv")
ROOT = os.path.join(os.path.dirname(__file__), "..", "cv")

LABELS = {
    "en": {"summary": "Summary", "experience": "Experience", "projects": "Projects", "skills": "Skills",
           "education": "Education", "languages": "Languages", "awards": "Awards"},
    "hr": {"summary": "Sažetak", "experience": "Radno iskustvo", "projects": "Projekti", "skills": "Vještine",
           "education": "Obrazovanje", "languages": "Jezici", "awards": "Nagrade"},
}
BANNED = ["passionate", "strastven", "dynamic team", "dinamičn", "excited to apply", "thrilled",
          "od prve skice", "first sketch", "cutting-edge", "synergy", "go-getter"]

PROMPT = """Prilagodi životopis kandidata oglasu za posao i napiši kratko pismo za prijavu.

MASTER CV (jedini dopušteni izvor činjenica, YAML):
{master}

OGLAS:
Naslov: {title}
Tvrtka: {company}
Lokacija: {location}
Opis:
{description}

PRAVILA (stroga):
1. NE izmišljaj ništa. Svaka rečenica mora se temeljiti na stavci iz master CV-a. Ne dodaji tehnologije,
   brojke, godine, titule ni odgovornosti kojih nema. Ako oglas traži nešto što kandidat nema, to izostavi.
2. Preformuliraj stavke tako da koriste terminologiju iz oglasa (ATS ključne riječi) SAMO kad znače isto
   (npr. "REST APIs" → "RESTful API development" je u redu; "React" → "Vue" NIJE).
3. Odaberi najrelevantnije: najviše 5 stavki po poslu, najviše 3 po projektu, ukupno 11–15 stavki
   (CV mora ispuniti jednu A4 stranicu, ali ne prijeći je). Izostavi poslove/projekte
   koji nisu relevantni (ali uvijek zadrži barem 2 posla). Poredaj od najrelevantnijeg.
4. Vještine: koristi samo nazive grupa i stavke iz master CV-a, poredaj ih po relevantnosti za oglas.
5. Jezik: ako je oglas na hrvatskom, sve (CV i pismo) na hrvatskom ("language": "hr"), inače engleski ("en").
6. Pismo: 90–160 riječi, bez naslova i potpisa s kontaktima (dodaje se automatski).
   - Za developerske poslove prva rečenica nakon pozdrava je TOČNO:
     hr: "Ja sam Robertino Puhanić, full stack developer s 2+ godine iskustva."
     en: "I'm Robertino Puhanić, a full stack developer with 2+ years of experience."
   - Za ostale poslove počni s "Ja sam Robertino Puhanić" / "I'm Robertino Puhanić" i najrelevantnijim iskustvom za taj posao.
   - Zatim 2–3 konkretne stvari iz iskustva koje odgovaraju zahtjevima oglasa, pa jedna rečenica o dostupnosti za razgovor.
   - Prirodan, jednostavan ton. BEZ crtica (— ili –), bez fraza poput "passionate", "dynamic team",
     "excited to apply", "strastven", bez laskanja tvrtki.

Vrati ISKLJUČIVO JSON:
{{"language": "en|hr",
  "headline": "<jedan redak, npr. 'Frontend Developer · React | Next.js | TypeScript'>",
  "summary": "<2–3 rečenice samo iz summary_facts i iskustva>",
  "experience": [{{"id": "<id posla>", "bullets": [{{"id": "<id stavke>", "text": "<preformulirana stavka>"}}]}}],
  "projects": [{{"id": "<id projekta>", "bullets": [{{"id": "<id stavke>", "text": "..."}}]}}],
  "skills": [{{"group": "<naziv grupe iz master CV-a>", "items": ["..."]}}],
  "letter_subject": "<predmet maila>",
  "letter": "<pismo, s pozdravom na početku>"}}"""


def load_master() -> dict:
    with open(os.path.join(ROOT, "master.yaml"), encoding="utf-8") as f:
        return yaml.safe_load(f)


def _call_llm(prompt: str, model: str, key: str) -> dict:
    r = requests.post(
        "https://api.anthropic.com/v1/messages",
        headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
        json={"model": model, "max_tokens": 2500, "messages": [{"role": "user", "content": prompt}]},
        timeout=120,
    )
    if not r.ok:
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
    text = "".join(b.get("text", "") for b in r.json().get("content", []))
    return json.loads(re.search(r"\{.*\}", text, re.S).group(0))


def _clean(text: str) -> str:
    text = re.sub(r"\s*[—–]\s*", ", ", text or "")
    return re.sub(r",\s*,", ",", text).strip()


def _base(master: dict, track: str) -> dict:
    """Neprilagođeni CV (kad LLM ne radi)."""
    headline = master["headlines"]["design" if track == "online" else "dev"]
    exp_ids = ["peoplet", "videoalfa", "freelance"] if track == "online" else ["peoplet", "freelance"]
    exps = [e for i in exp_ids for e in master["experience"] if e["id"] == i]
    return {
        "lang": "en", "headline": headline,
        "summary": (
            "Full stack developer with 2+ years of experience, currently finishing my Master's in Informatics. "
            "I work mainly with React, Next.js, TypeScript and Python/Django, alongside PostgreSQL, Neo4j and Supabase. "
            "I spent a year as lead developer at Peoplet.io and built Traqr, a SaaS I designed, built and launched on my own. "
            "Graphic design background since 2018."
        ),
        "experience": [{**{k: e[k] for k in ("title", "company", "dates", "stack")},
                        "bullets": list(e["bullets"].values())[:5 if e["id"] == "peoplet" else 3]} for e in exps],
        "projects": [{**{k: p[k] for k in ("title", "meta", "stack")},
                      "bullets": list(p["bullets"].values())[:2]} for p in master["projects"][:2]],
        "skills": list(master["skills"].items()),
        "letter": None, "subject": None,
    }


def _merge(master: dict, out: dict) -> dict:
    """Spoji LLM izlaz s masterom; sve nepoznato se izbacuje."""
    exp_by_id = {e["id"]: e for e in master["experience"]}
    proj_by_id = {p["id"]: p for p in master["projects"]}

    def pick(src: dict, items: list, limit: int) -> list:
        res = []
        for it in items or []:
            e = src.get(it.get("id"))
            if not e:
                continue
            bullets = [_clean(b.get("text") or e["bullets"].get(b.get("id"), ""))
                       for b in it.get("bullets", []) if b.get("id") in e["bullets"]][:limit]
            if bullets:
                res.append({**{k: e[k] for k in e if k not in ("bullets", "id")}, "bullets": bullets})
        return res

    experience = pick(exp_by_id, out.get("experience"), 5)
    if len(experience) < 2:  # sigurnosna mreža
        experience = _base(master, "dev")["experience"]

    allowed = {g: {i.lower(): i for i in items} for g, items in master["skills"].items()}
    skills = []
    for grp in out.get("skills") or []:
        g = grp.get("group")
        if g in allowed:
            items = [allowed[g][i.lower()] for i in grp.get("items", []) if i.lower() in allowed[g]]
            if items:
                skills.append((g, items))
    if not skills:
        skills = list(master["skills"].items())

    return {
        "lang": "hr" if out.get("language") == "hr" else "en",
        "headline": (out.get("headline") or master["headlines"]["dev"]).strip(),
        "summary": _clean(out.get("summary", "")),
        "experience": experience,
        "projects": pick(proj_by_id, out.get("projects"), 3),
        "skills": skills,
        "letter": _clean(out.get("letter", "")),
        "subject": out.get("letter_subject", ""),
    }


def render_pdf(master: dict, cv: dict, path: str) -> None:
    from jinja2 import Environment, FileSystemLoader, select_autoescape
    from weasyprint import HTML

    env = Environment(loader=FileSystemLoader(ROOT), autoescape=select_autoescape(["html"]))
    data = {**{k: master[k] for k in ("name", "email", "portfolio", "location", "linkedin", "github",
                                         "education", "languages", "awards")}, **cv}
    if cv["lang"] == "hr":
        data["education"] = [e.replace("Master's Degree in Informatics", "Diplomski studij informatike")
                             .replace("Bachelor's Degree in Informatics (professional)", "Stručni prijediplomski studij informatike")
                             .replace("Juraj Dobrila University of Pula", "Sveučilište Jurja Dobrile u Puli")
                             .replace("Josip Juraj Strossmayer University of Osijek", "Sveučilište J. J. Strossmayera u Osijeku")
                             for e in master["education"]]
        data["languages"] = "Hrvatski (materinji) | Engleski (tečno)"
    html = env.get_template("template.html").render(cv=data, L=LABELS[cv["lang"]])
    HTML(string=html, base_url=ROOT).write_pdf(path)


def prepare(job: Job, model: str) -> tuple[str, str | None, str | None, bool]:
    """Vrati (put do PDF-a, pismo, predmet, prilagođeno?)."""
    master = load_master()
    key = (os.getenv("ANTHROPIC_API_KEY") or "").strip()
    cv, tailored = None, False
    if key:
        try:
            prompt = PROMPT.format(
                master=yaml.safe_dump({k: master[k] for k in ("headlines", "summary_facts", "experience", "projects", "skills")},
                                      allow_unicode=True, sort_keys=False),
                title=job.title, company=job.company, location=job.location or "-",
                description=job.description[:5000])
            cv = _merge(master, _call_llm(prompt, model, key))
            tailored = True
            if cv["letter"] and any(b in cv["letter"].lower() for b in BANNED):
                log.info("Pismo sadrži zabranjenu frazu, svejedno šaljem (provjeri ga).")
        except Exception as e:  # noqa: BLE001
            log.warning("Prilagodba CV-a nije uspjela za '%s': %s", job.title, e)
    if cv is None:
        cv = _base(master, job.track)
    safe = re.sub(r"[^A-Za-z0-9]+", "_", job.company or "oglas").strip("_")[:30] or "oglas"
    path = os.path.join(tempfile.gettempdir(), f"Robertino_Puhanic_CV_{safe}.pdf")
    render_pdf(master, cv, path)
    return path, cv["letter"], cv["subject"], tailored
