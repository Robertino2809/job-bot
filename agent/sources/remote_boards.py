"""Remote job boardovi s javnim API-jem (bez scrapinga)."""
from __future__ import annotations

import logging
import os
import time
from datetime import datetime, timezone

from ..http import get
from ..models import Job, strip_html

log = logging.getLogger("sources")


def _ts(epoch) -> str:
    try:
        return datetime.fromtimestamp(int(epoch), tz=timezone.utc).date().isoformat()
    except Exception:  # noqa: BLE001
        return ""


def himalayas(queries: list[str]) -> list[Job]:
    """Pretraga ograničena na oglase otvorene kandidatima iz Hrvatske."""
    headers = {}
    if key := os.getenv("HIMALAYAS_API_KEY"):
        headers["Authorization"] = f"Bearer {key}"
    jobs: dict[str, Job] = {}
    for i, q in enumerate(queries):
        if i:
            time.sleep(4)  # Himalayas bez ključa ima strog rate limit
        data = get("https://himalayas.app/jobs/api/search",
                   params={"q": q, "country": "Croatia", "page": 1}, headers=headers)
        for j in (data or {}).get("jobs", []):
            url = j.get("applicationLink") or j.get("guid")
            restr = ", ".join(j.get("locationRestrictions") or []) or "Worldwide"
            sal = ""
            if j.get("minSalary"):
                sal = f"{int(float(j['minSalary'])):,}–{int(float(j.get('maxSalary') or j['minSalary'])):,} {j.get('currency','')}/{j.get('salaryPeriod','')}"
            jobs[url] = Job(
                source="Himalayas", title=j.get("title", ""), company=j.get("companyName", ""),
                url=url, location=f"Remote ({restr}) – otvoreno za HR", remote=True,
                description=strip_html(j.get("description") or j.get("excerpt", "")),
                posted=_ts(j.get("pubDate")), salary=sal,
            )
    return list(jobs.values())


def remoteok() -> list[Job]:
    data = get("https://remoteok.com/api")
    out = []
    for j in (data or [])[1:]:  # prvi element je legal notice
        sal = ""
        if j.get("salary_min"):
            sal = f"${j['salary_min']:,}–${j.get('salary_max', 0):,}/god"
        out.append(Job(
            source="RemoteOK", title=j.get("position", ""), company=j.get("company", ""),
            url=j.get("url", ""), location=f"Remote ({j.get('location') or 'nije navedeno'})",
            remote=True, description=strip_html(j.get("description", "")),
            posted=(j.get("date") or "")[:10], salary=sal,
        ))
    return out


def jobicy(all_industries: bool = False) -> list[Job]:
    # geo=croatia vraća oglase na koje se smije javiti iz Hrvatske (Europe/EMEA/Anywhere)
    params = {"count": 100, "geo": "croatia"}
    if not all_industries:
        params["industry"] = "engineering"
    data = get("https://jobicy.com/api/v2/remote-jobs", params=params)
    out = []
    for j in (data or {}).get("jobs", []):
        out.append(Job(
            source="Jobicy", title=j.get("jobTitle", ""), company=j.get("companyName", ""),
            url=j.get("url", ""), location=f"Remote ({j.get('jobGeo','')}) – otvoreno za HR", remote=True,
            description=strip_html(j.get("jobDescription", "")), posted=(j.get("pubDate") or "")[:10],
        ))
    return out


def remotive(all_categories: bool = False) -> list[Job]:
    params = {} if all_categories else {"category": "software-dev"}
    data = get("https://remotive.com/api/remote-jobs", params=params)
    out = []
    for j in (data or {}).get("jobs", []):
        out.append(Job(
            source="Remotive", title=j.get("title", ""), company=j.get("company_name", ""),
            url=j.get("url", ""), location=f"Remote ({j.get('candidate_required_location','')})",
            remote=True, description=strip_html(j.get("description", "")),
            posted=(j.get("publication_date") or "")[:10], salary=j.get("salary", ""),
        ))
    return out


def arbeitnow() -> list[Job]:
    data = get("https://www.arbeitnow.com/api/job-board-api")
    out = []
    for j in (data or {}).get("data", []):
        if not j.get("remote"):
            continue
        out.append(Job(
            source="Arbeitnow", title=j.get("title", ""), company=j.get("company_name", ""),
            url=j.get("url", ""), location=f"Remote ({j.get('location','')})", remote=True,
            description=strip_html(j.get("description", "")), posted=_ts(j.get("created_at")),
        ))
    return out


def weworkremotely() -> list[Job]:
    """Službeni RSS (zadnjih ~100 oglasa svih kategorija)."""
    import xml.etree.ElementTree as ET
    xml = get("https://weworkremotely.com/remote-jobs.rss", as_json=False)
    if not xml:
        return []
    out = []
    for it in ET.fromstring(xml.encode("utf-8")).iter("item"):
        raw = (it.findtext("title") or "").strip()
        company, _, title = raw.partition(": ")
        if not title:
            company, title = "", raw
        out.append(Job(
            source="We Work Remotely", title=title, company=company,
            url=(it.findtext("link") or "").strip(),
            location=f"Remote ({it.findtext('region') or it.findtext('country') or 'nije navedeno'})",
            remote=True, description=strip_html(it.findtext("description") or ""),
            posted=(it.findtext("pubDate") or "")[:16],
        ))
    return out


def workingnomads() -> list[Job]:
    data = get("https://www.workingnomads.com/api/exposed_jobs/")
    out = []
    for j in data or []:
        out.append(Job(
            source="Working Nomads", title=j.get("title", ""), company=j.get("company_name", ""),
            url=j.get("url", ""), location=f"Remote ({j.get('location') or 'nije navedeno'})", remote=True,
            description=strip_html(j.get("description", "")), posted=(j.get("pub_date") or "")[:10],
        ))
    return out
