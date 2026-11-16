from __future__ import annotations

import hashlib
import html
import re
from dataclasses import dataclass, field


@dataclass
class Job:
    source: str
    title: str
    company: str
    url: str
    location: str = ""          # slobodan tekst lokacije / ograničenja
    remote: bool = False
    description: str = ""
    posted: str = ""            # ISO datum ako postoji
    salary: str = ""
    # popunjava pipeline
    track: str = ""             # dev | online
    tier: str = ""              # remote_eligible | priority_city | other_croatia | unknown | excluded
    score: int | None = None
    reason: str = ""
    red_flags: list[str] = field(default_factory=list)

    @property
    def id(self) -> str:
        # isti posao na više portala -> isti id (tvrtka + naslov), da ne dobiješ duplikate
        key = f"{norm(self.company)}|{norm(self.title)}"
        return hashlib.sha1(key.encode()).hexdigest()[:16]

    @property
    def final_score(self) -> int:
        return self.score if self.score is not None else 0


def norm(s: str) -> str:
    s = (s or "").lower()
    s = re.sub(r"\((m|f|ž|w|d|x|n)(/(m|f|ž|w|d|x|n))*\)", "", s)
    return re.sub(r"[^a-z0-9čćđšž]+", " ", s).strip()


def strip_html(s: str) -> str:
    s = re.sub(r"<(br|/p|/li|/div|/h\d)[^>]*>", "\n", s or "", flags=re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"[ \t]+", " ", s)
    return re.sub(r"\n\s*\n+", "\n", s).strip()
