"""Hacker News 'Ask HN: Who is hiring?' – mjesečna tema, preko Algolia API-ja."""
from __future__ import annotations

import re

from ..http import get
from ..models import Job, strip_html


def hn_whoishiring() -> list[Job]:
    data = get("https://hn.algolia.com/api/v1/search_by_date",
               params={"tags": "story,author_whoishiring", "hitsPerPage": 5})
    story = next((h for h in (data or {}).get("hits", [])
                  if (h.get("title") or "").startswith("Ask HN: Who is hiring")), None)
    if not story:
        return []
    item = get(f"https://hn.algolia.com/api/v1/items/{story['objectID']}", timeout=60)
    out = []
    for c in (item or {}).get("children", []):
        text = strip_html(c.get("text") or "")
        if not text:
            continue
        first = text.split("\n", 1)[0]
        parts = [p.strip() for p in first.split("|")]
        if len(parts) < 2:
            continue
        company, title = parts[0], parts[1]
        location = " | ".join(parts[2:5])
        m = re.search(r"https?://\S+", text)
        out.append(Job(
            source="HN Who is hiring", title=title[:120], company=company[:80],
            url=f"https://news.ycombinator.com/item?id={c['id']}",
            location=location, remote="remote" in first.lower(),
            description=text[:4000], posted=(c.get("created_at") or "")[:10],
            salary=next((p for p in parts if re.search(r"[$€£]\s?\d", p)), ""),
        ))
        if m:
            out[-1].description += f"\nLink: {m.group(0)}"
    return out
