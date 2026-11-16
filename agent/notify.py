from __future__ import annotations

import html
import logging
import os

import requests

from .models import Job

log = logging.getLogger("notify")

TIER_LABEL = {
    "remote_eligible": "🌍 Remote",
    "priority_city": "📍 Osijek/Zagreb",
    "other_croatia": "🇭🇷 Ostatak HR",
    "unknown": "❔ Remote (nejasno za HR)",
}


def _fmt(job: Job) -> str:
    e = html.escape
    lines = [
        f"<b>{job.final_score}</b> · <a href=\"{e(job.url)}\">{e(job.title)}</a>",
        f"{e(job.company)} · {TIER_LABEL.get(job.tier, job.tier)} · {e(job.source)}",
    ]
    if job.location:
        lines.append(f"<i>{e(job.location[:90])}</i>")
    if job.salary:
        lines.append(f"💰 {e(job.salary)}")
    if job.reason:
        lines.append(f"→ {e(job.reason)}")
    if job.red_flags:
        lines.append(f"⚠️ {e('; '.join(job.red_flags[:3]))}")
    return "\n".join(lines)


TRACK_TITLE = {"dev": "💻 Developer", "online": "🌐 Ostali online poslovi"}


def build_messages(jobs: list[Job], header: str) -> list[str]:
    msgs, cur = [], f"<b>{html.escape(header)}</b>\n"
    track = None
    for j in jobs:
        block = ""
        if j.track != track:
            track = j.track
            block += f"\n<b>— {TRACK_TITLE.get(track, track)} —</b>\n"
        block += "\n" + _fmt(j) + "\n"
        if len(cur) + len(block) > 3800:
            msgs.append(cur)
            cur = ""
        cur += block
    msgs.append(cur)
    return msgs


def send_telegram(messages: list[str]) -> bool:
    token, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not (token and chat):
        log.info("Telegram nije postavljen – preskačem slanje.")
        return False
    ok = True
    for m in messages:
        r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                          json={"chat_id": chat, "text": m, "parse_mode": "HTML",
                                "disable_web_page_preview": True}, timeout=30)
        if not r.ok:
            log.warning("Telegram greška: %s %s", r.status_code, r.text[:200])
            ok = False
    return ok


def write_digest(jobs: list[Job], path: str, header: str) -> None:
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"# {header}\n\n")
        track = None
        for j in jobs:
            if j.track != track:
                track = j.track
                f.write(f"# {TRACK_TITLE.get(track, track)}\n\n")
            f.write(f"## {j.final_score} · [{j.title}]({j.url})\n")
            f.write(f"{j.company} · {TIER_LABEL.get(j.tier, j.tier)} · {j.source}  \n")
            if j.location:
                f.write(f"Lokacija: {j.location}  \n")
            if j.salary:
                f.write(f"Plaća: {j.salary}  \n")
            f.write(f"{j.reason}\n")
            if j.red_flags:
                f.write(f"\n⚠️ {'; '.join(j.red_flags)}\n")
            f.write("\n")
