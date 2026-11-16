"""Hrvatski portali.

- Posao.hr: službeni RSS feed (zadnjih ~30 oglasa svih kategorija, zato agent radi više puta dnevno).
- MojPosao: nema RSS, ali objavljuje sitemap svih oglasa (robots.txt dopušta crawl, crawl-delay 1s).
  Agent čita samo najnoviji sitemap, filtrira po nazivu u URL-u i otvara samo oglase koji
  izgledaju kao developerski. Po pokretanju najviše `max_pages` stranica, s pauzom od 1.5 s.
"""
from __future__ import annotations

import logging
import re
import time
import xml.etree.ElementTree as ET
from datetime import date, timedelta

from bs4 import BeautifulSoup

from ..http import get
from ..models import Job, strip_html

log = logging.getLogger("sources")


def posao_hr() -> list[Job]:
    xml = get("https://www.posao.hr/rss/", as_json=False)
    if not xml:
        return []
    out = []
    root = ET.fromstring(xml.encode("utf-8"))
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        desc = strip_html(re.sub(r"<div>", "\n", it.findtext("description") or ""))
        company = re.search(r"Poslodavac:\s*(.+?)\s*(?:\n|Mjesto rada|$)", desc)
        place = re.search(r"Mjesto rada:\s*(.+?)\s*(?:\n|Rok za prijavu|$)", desc)
        out.append(Job(
            source="Posao.hr", title=title, company=company.group(1).strip() if company else "",
            url=(it.findtext("link") or "").strip(),
            location=place.group(1).strip() if place else "",
            remote="remote" in desc.lower() or "rad od kuće" in desc.lower(),
            description=desc, posted=(it.findtext("pubDate") or "")[:16],
        ))
    return out


def _latest_job_sitemaps() -> list[str]:
    idx = get("https://mojposao.hr/sitemap.xml", as_json=False) or ""
    maps = re.findall(r"<loc>(https://mojposao\.hr/sitemap-job-(\d+)\.xml)</loc>", idx)
    maps.sort(key=lambda m: int(m[1]))
    return [m[0] for m in maps[-2:]]  # zadnja dva (aktivni oglasi su na kraju)


# Svi URL-ovi koje je agent otvorio u ovom pokretanju (main.py ih pamti da ih ne otvara ponovno)
VISITED: set[str] = set()


def mojposao(role_re: re.Pattern, exclude_re: re.Pattern, seen_urls: set[str],
             days: int = 7, max_pages: int = 70, all_jobs: bool = False) -> list[Job]:
    """all_jobs=True: otvara i ne-developerske oglase da provjeri jesu li remote (online trag)."""
    cutoff = (date.today() - timedelta(days=days)).isoformat()
    dev, other = [], []
    for sm in _latest_job_sitemaps():
        xml = get(sm, as_json=False, timeout=90) or ""
        for url, lastmod in re.findall(r"<loc>([^<]+)</loc>\s*<lastmod>([^<]+)</lastmod>", xml):
            if lastmod < cutoff or url in seen_urls:
                continue
            slug = url.rsplit("/", 1)[-1].replace("-", " ")
            if role_re.search(slug):
                if not exclude_re.search(slug):
                    dev.append((lastmod, url))
            elif all_jobs:
                other.append((lastmod, url))
    # developerski prvo, zatim ostali; unutar grupe najnoviji prvo
    ordered = [u for _, u in sorted(dev, reverse=True)] + [u for _, u in sorted(other, reverse=True)]
    candidates = list(dict.fromkeys(ordered))[:max_pages]
    log.info("MojPosao: %d dev + %d ostalih novih, otvaram %d", len(dev), len(other), len(candidates))

    out = []
    for url in candidates:
        time.sleep(1.5)
        page = get(url, as_json=False)
        VISITED.add(url)
        if not page or "Ovaj oglas nije aktivan" in page:
            continue
        soup = BeautifulSoup(page, "html.parser")
        # <title>: "Naziv | Lokacije | Tvrtka | MojPosao"
        parts = [p.strip() for p in (soup.title.string if soup.title else "").split("|")]
        title = parts[0] if parts else ""
        location = parts[1] if len(parts) > 2 else ""
        company = parts[2] if len(parts) > 3 else ""
        for t in soup(["script", "style", "header", "footer", "nav"]):
            t.decompose()
        text = " ".join(soup.get_text(" ").split())
        start = text.find("Opis posla")
        body = text[start:] if start >= 0 else text
        mode = re.search(r"Način rada\s+(\w+)", text)
        mode = mode.group(1).lower() if mode else ""
        body = body.split("Plaće su porasle")[0]
        if mode and mode not in location.lower():
            location = f"{location} ({mode})"
        out.append(Job(
            source="MojPosao", title=title, company=company, url=url, location=location,
            remote=mode == "remote" or "lokacija rada: remote" in text.lower(),
            description=body[:5000],
        ))
    return out
