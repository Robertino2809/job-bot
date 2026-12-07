"""Praćenje prijava: baza poslova, Telegram gumbi/naredbe i dashboard.

Tok:
- svaki oglas poslan na Telegram dolazi kao zasebna poruka s gumbima
- klik na gumb Telegram sprema kao "update"; agent ga pokupi na idućem pokretanju
  (getUpdates), promijeni status u data/jobs.json i osvježi poruku
- naredbe u chatu s botom:
    /dodaj Naziv | Tvrtka | link   -> ručno dodana prijava (npr. HZZ, mail firmi)
    /stats                          -> sažetak
- data/DASHBOARD.md se generira na svakom pokretanju (GitHub ga prikazuje s grafovima)
"""
from __future__ import annotations

import html
import json
import logging
import os
import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

import requests

from .models import Job

log = logging.getLogger("tracker")
DATA = os.path.join(os.path.dirname(__file__), "..", "data")
JOBS_PATH = os.path.join(DATA, "jobs.json")
META_PATH = os.path.join(DATA, "tracker_meta.json")

# status -> (oznaka, emoji)
STATUS = {
    "novo": ("Novo", "🆕"),
    "prijavljen": ("Prijavljen", "✅"),
    "javili_se": ("Javili su se", "💬"),
    "intervju": ("Intervju", "🎤"),
    "ponuda": ("Ponuda", "🎉"),
    "odbijen": ("Odbijen", "❌"),
    "preskoceno": ("Ne zanima", "🙈"),
}
CODE = {"p": "prijavljen", "j": "javili_se", "i": "intervju", "n": "ponuda", "o": "odbijen", "s": "preskoceno", "u": "novo"}
CODE_OF = {v: k for k, v in CODE.items()}
# koji gumbi se nude u kojem statusu
NEXT = {
    "novo": ["prijavljen", "preskoceno"],
    "prijavljen": ["javili_se", "odbijen"],
    "javili_se": ["intervju", "odbijen"],
    "intervju": ["ponuda", "odbijen"],
}
BUTTON_TEXT = {
    "prijavljen": "✅ Prijavio sam se", "preskoceno": "🙈 Ne zanima", "javili_se": "💬 Javili su se",
    "intervju": "🎤 Intervju", "ponuda": "🎉 Ponuda", "odbijen": "❌ Odbijen",
}
# statusi koji znače "prijavio sam se" (za izračun postotaka)
APPLIED = {"prijavljen", "javili_se", "intervju", "ponuda", "odbijen"}
RESPONDED = {"javili_se", "intervju", "ponuda"}


# ───────────────────────── baza ─────────────────────────

def _load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def _save(path, data):
    os.makedirs(DATA, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)


def load_db() -> dict:
    return _load(JOBS_PATH, {})


def reset(db: dict) -> int:
    """Novi krug: zaboravi oglase na koje se nisi prijavio (prijave i povijest ostaju)."""
    keep = {k: v for k, v in db.items() if v["status"] not in ("novo", "preskoceno")}
    removed = len(db) - len(keep)
    db.clear()
    db.update(keep)
    return removed


def save_db(db: dict) -> None:
    _save(JOBS_PATH, db)


def add_found(db: dict, job: Job, notified: bool) -> None:
    if job.id in db:
        return
    db[job.id] = {
        "title": job.title, "company": job.company, "url": job.url, "source": job.source,
        "track": job.track, "tier": job.tier, "score": job.final_score,
        "found": date.today().isoformat(), "notified": notified,
        "status": "novo", "history": [],
    }


def set_status(db: dict, jid: str, status: str) -> bool:
    j = db.get(jid)
    if not j or j["status"] == status:
        return False
    j["status"] = status
    j["history"].append([status, date.today().isoformat()])
    if status == "prijavljen" and not j.get("applied"):
        j["applied"] = date.today().isoformat()
    return True


# ───────────────────────── Telegram ─────────────────────────

def _tg(method: str, **payload):
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        return None
    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/{method}", json=payload, timeout=30)
        data = r.json()
        if not data.get("ok"):
            log.debug("Telegram %s: %s", method, data.get("description"))
        return data
    except Exception as e:  # noqa: BLE001
        log.warning("Telegram %s greška: %s", method, e)
        return None


def keyboard(jid: str, status: str) -> dict:
    btns = [{"text": BUTTON_TEXT[s], "callback_data": f"st:{CODE_OF[s]}:{jid}"} for s in NEXT.get(status, [])]
    if status not in ("novo",):
        btns.append({"text": "↩️ Poništi", "callback_data": f"st:u:{jid}"})
    return {"inline_keyboard": [btns]} if btns else {"inline_keyboard": []}


def status_line(job: dict) -> str:
    label, emoji = STATUS[job["status"]]
    if job["status"] == "novo":
        return ""
    when = job["history"][-1][1] if job["history"] else ""
    return f"\n\n<b>Status: {emoji} {label}</b> ({datetime.fromisoformat(when):%d.%m.})" if when else ""


def send_document(chat: str, path: str, caption: str = "", reply_to: int | None = None) -> bool:
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        return False
    data = {"chat_id": chat, "caption": caption[:1000], "parse_mode": "HTML", "disable_notification": True}
    if reply_to:
        data["reply_to_message_id"] = reply_to
    try:
        with open(path, "rb") as f:
            r = requests.post(f"https://api.telegram.org/bot{token}/sendDocument",
                              data=data, files={"document": (os.path.basename(path), f, "application/pdf")}, timeout=60)
        return r.ok
    except Exception as e:  # noqa: BLE001
        log.warning("Slanje PDF-a nije uspjelo: %s", e)
        return False


def send_jobs(db: dict, jobs: list[Job], header: str, fmt, after_each=None) -> None:
    """Zaglavlje + svaki oglas kao zasebna (tiha) poruka s gumbima."""
    chat = os.getenv("TELEGRAM_CHAT_ID")
    if not chat or not os.getenv("TELEGRAM_BOT_TOKEN"):
        log.info("Telegram nije postavljen – preskačem slanje.")
        return
    _tg("sendMessage", chat_id=chat, text=f"<b>{html.escape(header)}</b>", parse_mode="HTML")
    track_title = {"dev": "💻 Developer", "online": "🌐 Ostali online poslovi"}
    track = None
    for j in jobs:
        if j.track != track:
            track = j.track
            _tg("sendMessage", chat_id=chat, text=f"<b>— {track_title.get(track, track)} —</b>",
                parse_mode="HTML", disable_notification=True)
        text = fmt(j)
        res = _tg("sendMessage", chat_id=chat, text=text, parse_mode="HTML",
                  disable_web_page_preview=True, disable_notification=True,
                  reply_markup=keyboard(j.id, "novo"))
        if res and res.get("ok"):
            db[j.id]["msg_id"] = res["result"]["message_id"]
            db[j.id]["msg_text"] = text
            if after_each:
                try:
                    after_each(chat, j, res["result"]["message_id"])
                except Exception as e:  # noqa: BLE001
                    log.warning("Priprema prijave nije uspjela za '%s': %s", j.title, e)


def process_updates(db: dict) -> int:
    """Pokupi klikove na gumbe i naredbe od zadnjeg pokretanja."""
    chat = str(os.getenv("TELEGRAM_CHAT_ID") or "").strip()
    if not chat or not os.getenv("TELEGRAM_BOT_TOKEN"):
        return 0
    meta = _load(META_PATH, {"offset": 0})
    res = _tg("getUpdates", offset=meta["offset"], timeout=0,
              allowed_updates=["message", "callback_query"])
    # dijagnostika: sprema se u data/tracker_meta.json da se vidi što je Telegram vratio
    diag = {"vrijeme": datetime.now().isoformat(timespec="minutes"),
            "ok": bool(res and res.get("ok")),
            "greska": (res or {}).get("description") if res else "nema odgovora od Telegrama",
            "primljeno": len((res or {}).get("result", [])), "klikova": 0, "naredbi": 0,
            "preskoceno_drugi_chat": 0, "preskoceno_nepoznat_oglas": 0}
    if not diag["ok"]:
        log.error("Telegram getUpdates nije uspio: %s", diag["greska"])
    changed = 0
    for upd in (res or {}).get("result", []):
        meta["offset"] = upd["update_id"] + 1
        if cq := upd.get("callback_query"):
            diag["klikova"] += 1
            if str(cq.get("message", {}).get("chat", {}).get("id")).strip() != chat:
                diag["preskoceno_drugi_chat"] += 1
                continue
            m = re.fullmatch(r"st:(\w):(\w+)", cq.get("data", ""))
            if not m or m.group(2) not in db:
                diag["preskoceno_nepoznat_oglas"] += 1
                continue
            code, jid = m.groups()
            job = db[jid]
            new = CODE[code]
            if new == "novo" and job["history"]:      # poništi zadnju promjenu
                job["history"].pop()
                new = job["history"][-1][0] if job["history"] else "novo"
                job["status"] = new
                if new == "novo":
                    job.pop("applied", None)
                ok = True
            else:
                ok = set_status(db, jid, new)
            if ok:
                changed += 1
                _refresh_message(chat, jid, job)
            _tg("answerCallbackQuery", callback_query_id=cq["id"], text=f"{STATUS[job['status']][1]} {STATUS[job['status']][0]}")
        elif msg := upd.get("message"):
            diag["naredbi"] += 1
            if str(msg.get("chat", {}).get("id")).strip() != chat:
                diag["preskoceno_drugi_chat"] += 1
                continue
            changed += _handle_command(db, chat, (msg.get("text") or "").strip())
    meta["zadnja_provjera"] = diag
    log.info("Telegram: %s", diag)
    _save(META_PATH, meta)
    if changed:
        log.info("Telegram: %d promjena statusa/naredbi", changed)
    return changed


def _refresh_message(chat: str, jid: str, job: dict) -> None:
    if not job.get("msg_id"):
        return
    _tg("editMessageText", chat_id=chat, message_id=job["msg_id"],
        text=job.get("msg_text", html.escape(job["title"])) + status_line(job),
        parse_mode="HTML", disable_web_page_preview=True, reply_markup=keyboard(jid, job["status"]))


def _handle_command(db: dict, chat: str, text: str) -> int:
    if text.startswith("/dodaj"):
        parts = [p.strip() for p in text[len("/dodaj"):].split("|")]
        if not parts or not parts[0]:
            _tg("sendMessage", chat_id=chat, text="Koristi: /dodaj Naziv posla | Tvrtka | link")
            return 0
        title, company = parts[0], parts[1] if len(parts) > 1 else ""
        url = parts[2] if len(parts) > 2 else ""
        jid = "r" + format(abs(hash((title, company, datetime.now().isoformat()))), "x")[:15]
        db[jid] = {"title": title, "company": company, "url": url, "source": "Ručno", "track": "dev"
                   if re.search(r"develop|engineer|programer|stack|front|back", title, re.I) else "online",
                   "tier": "", "score": None, "found": date.today().isoformat(), "notified": False,
                   "status": "novo", "history": []}
        set_status(db, jid, "prijavljen")
        res = _tg("sendMessage", chat_id=chat, parse_mode="HTML",
                  text=f"✅ Dodano: <b>{html.escape(title)}</b> {html.escape(company)}",
                  reply_markup=keyboard(jid, "prijavljen"))
        if res and res.get("ok"):
            db[jid]["msg_id"] = res["result"]["message_id"]
            db[jid]["msg_text"] = f"<b>{html.escape(title)}</b> · {html.escape(company)} · Ručno"
        return 1
    if text.startswith("/stats"):
        _tg("sendMessage", chat_id=chat, text=summary_text(db), parse_mode="HTML")
        return 1
    if text.startswith("/start") or text.startswith("/help"):
        _tg("sendMessage", chat_id=chat, text=(
            "Gumbi ispod oglasa mijenjaju status (agent ih obradi na idućem pokretanju, svaka 3 sata).\n\n"
            "/dodaj Naziv | Tvrtka | link – prijava koju si poslao izvan agenta\n/stats – sažetak"))
        return 1
    return 0


# ───────────────────────── statistika i dashboard ─────────────────────────

def stats(db: dict) -> dict:
    jobs = list(db.values())
    found = [j for j in jobs if j["source"] != "Ručno" and j.get("notified")]
    applied = [j for j in jobs if j["status"] in APPLIED]
    responded = [j for j in jobs if j["status"] in RESPONDED or _ever(j, RESPONDED)]
    week_ago = (date.today() - timedelta(days=7)).isoformat()
    return {
        "found": len(found),
        "found_week": sum(1 for j in found if j["found"] >= week_ago),
        "scanned": sum(1 for j in jobs if j["source"] != "Ručno"),
        "applied": len(applied),
        "applied_week": sum(1 for j in applied if j.get("applied", "") >= week_ago),
        "responded": len(responded),
        "interview": sum(1 for j in jobs if j["status"] in ("intervju", "ponuda") or _ever(j, {"intervju"})),
        "offer": sum(1 for j in jobs if j["status"] == "ponuda"),
        "rejected": sum(1 for j in jobs if j["status"] == "odbijen"),
        "skipped": sum(1 for j in jobs if j["status"] == "preskoceno"),
    }


def _ever(job: dict, statuses: set) -> bool:
    return any(s in statuses for s, _ in job.get("history", []))


def _pct(a: int, b: int) -> str:
    return f"{round(100 * a / b)} %" if b else "–"


def summary_text(db: dict) -> str:
    s = stats(db)
    return (
        "<b>📊 Sažetak</b>\n"
        f"Pronađeno i poslano: <b>{s['found']}</b> (zadnjih 7 dana: {s['found_week']})\n"
        f"Prijavljeno: <b>{s['applied']}</b> (zadnjih 7 dana: {s['applied_week']})\n"
        f"Javili su se: <b>{s['responded']}</b> ({_pct(s['responded'], s['applied'])} prijava)\n"
        f"Intervjui: <b>{s['interview']}</b> · Ponude: <b>{s['offer']}</b> · Odbijeno: {s['rejected']}"
    )


def write_dashboard(db: dict, path: str) -> None:
    s = stats(db)
    jobs = list(db.values())
    today = date.today()

    # zadnjih 8 tjedana
    weeks = [(today - timedelta(days=today.weekday()) - timedelta(weeks=i)) for i in range(7, -1, -1)]
    def wk(d: str) -> date:
        x = date.fromisoformat(d)
        return x - timedelta(days=x.weekday())
    found_w = Counter(wk(j["found"]) for j in jobs if j.get("notified"))
    applied_w = Counter(wk(j["applied"]) for j in jobs if j.get("applied"))
    labels = ", ".join(f'"{w:%d.%m.}"' for w in weeks)

    by_src = defaultdict(lambda: [0, 0, 0])
    for j in jobs:
        row = by_src[j["source"]]
        if j.get("notified"):
            row[0] += 1
        if j["status"] in APPLIED:
            row[1] += 1
        if j["status"] in RESPONDED or _ever(j, RESPONDED):
            row[2] += 1

    active = sorted([j for j in jobs if j["status"] in ("prijavljen", "javili_se", "intervju", "ponuda")],
                    key=lambda j: j.get("applied", ""), reverse=True)
    follow_up = [j for j in active if j["status"] == "prijavljen" and j.get("applied")
                 and (today - date.fromisoformat(j["applied"])).days >= 7]

    L = []
    L.append(f"# 📊 Job Agent – dashboard\n\n_Osvježeno: {datetime.now():%d.%m.%Y. %H:%M} (UTC)_\n")
    L.append("| Pronađeno | Prijavljeno | Javili su se | Intervjui | Ponude | Odbijeno |")
    L.append("|:-:|:-:|:-:|:-:|:-:|:-:|")
    L.append(f"| **{s['found']}** | **{s['applied']}** | **{s['responded']}** | **{s['interview']}** | **{s['offer']}** | {s['rejected']} |")
    L.append(f"| +{s['found_week']} ovaj tjedan | +{s['applied_week']} ovaj tjedan | {_pct(s['responded'], s['applied'])} prijava | "
             f"{_pct(s['interview'], s['applied'])} prijava | | |\n")
    L.append(f"Agent je ukupno ocijenio **{s['scanned']}** novih oglasa; na Telegram je poslao one iznad praga. "
             f"Označeno kao „ne zanima”: {s['skipped']}.\n")

    L.append("## Tjedni pregled\n")
    L.append("```mermaid\nxychart-beta\n  title \"Pronađeno (stupci) i prijavljeno (linija) po tjednu\"")
    L.append(f"  x-axis [{labels}]")
    L.append(f"  bar [{', '.join(str(found_w.get(w, 0)) for w in weeks)}]")
    L.append(f"  line [{', '.join(str(applied_w.get(w, 0)) for w in weeks)}]\n```\n")

    L.append("## Lijevak\n")
    L.append("```mermaid\npie showData\n  title Status prijava")
    for key in ("prijavljen", "javili_se", "intervju", "ponuda", "odbijen"):
        n = sum(1 for j in jobs if j["status"] == key)
        if n:
            L.append(f'  "{STATUS[key][0]}" : {n}')
    if not s["applied"]:
        L.append('  "Još nema prijava" : 1')
    L.append("```\n")

    L.append("## Po izvoru\n\nKoji izvori ti stvarno donose odgovore – tamo ulaži vrijeme.\n")
    L.append("| Izvor | Poslano | Prijavljeno | Javili su se | Stopa odgovora |")
    L.append("|---|:-:|:-:|:-:|:-:|")
    for src, (f_, a, r) in sorted(by_src.items(), key=lambda x: -x[1][1] * 1000 - x[1][0]):
        L.append(f"| {src} | {f_} | {a} | {r} | {_pct(r, a)} |")
    L.append("")

    if follow_up:
        L.append("## ⏰ Vrijeme za follow-up\n\nPrijavljen si prije 7+ dana, a nisu se javili. Kratak, pristojan mail često pomogne.\n")
        for j in follow_up:
            d = (today - date.fromisoformat(j["applied"])).days
            L.append(f"- [{j['title']}]({j['url']}) – {j['company']} · prije {d} dana")
        L.append("")

    L.append("## Aktivne prijave\n")
    if active:
        L.append("| Status | Posao | Tvrtka | Izvor | Prijavljen |")
        L.append("|---|---|---|---|---|")
        for j in active:
            label, emoji = STATUS[j["status"]]
            title = f"[{j['title']}]({j['url']})" if j.get("url") else j["title"]
            applied = datetime.fromisoformat(j["applied"]).strftime("%d.%m.") if j.get("applied") else ""
            L.append(f"| {emoji} {label} | {title} | {j['company']} | {j['source']} | {applied} |")
    else:
        L.append("_Još nema. Klikni „✅ Prijavio sam se” ispod oglasa u Telegramu ili pošalji botu `/dodaj Naziv | Tvrtka | link`._")
    L.append("")

    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(L))
