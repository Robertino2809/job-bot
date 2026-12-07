"""Job Agent – pronalazi nove oglase, ocjenjuje ih prema profilu i šalje najbolje na Telegram.

Pokretanje:
    python main.py              # normalno (Telegram + pamćenje viđenih)
    python main.py --dry-run    # samo ispiše rezultat, ništa ne šalje i ne pamti
    python main.py --no-llm     # bez LLM-a (ocjena po ključnim riječima)
"""
from __future__ import annotations

import argparse
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime

import yaml

import html as _html

from agent import cv, notify, state, tracker
from agent.filters import compile_any, prefilter
from agent import scorer
from agent.scorer import score_jobs
from agent.sources import croatia, hn, remote_boards

ROOT = os.path.dirname(os.path.abspath(__file__))
TIER_ORDER = {"remote_eligible": 0, "priority_city": 0, "other_croatia": 1, "unknown": 2}
TRACK_ORDER = {"dev": 0, "online": 1}


def collect(cfg: dict, seen_urls: set[str]) -> list:
    src = cfg["sources"]
    online = cfg.get("online_track", False)
    queries = cfg["himalayas_queries"] + (cfg.get("himalayas_online_queries", []) if online else [])
    tasks = {
        "himalayas": lambda: remote_boards.himalayas(queries),
        "remoteok": remote_boards.remoteok,
        "jobicy": lambda: remote_boards.jobicy(all_industries=online),
        "remotive": lambda: remote_boards.remotive(all_categories=online),
        "arbeitnow": remote_boards.arbeitnow,
        "weworkremotely": remote_boards.weworkremotely,
        "workingnomads": remote_boards.workingnomads,
        "hn_whoishiring": hn.hn_whoishiring,
        "posao_hr": croatia.posao_hr,
        "mojposao": lambda: croatia.mojposao(
            compile_any(cfg["role_patterns"]), compile_any(cfg["exclude_title_patterns"]), seen_urls,
            days=cfg.get("mojposao_days", 7), max_pages=cfg.get("mojposao_max_pages", 70),
            all_jobs=online),
    }
    enabled = {k: f for k, f in tasks.items() if src.get(k)}
    jobs = []
    with ThreadPoolExecutor(max_workers=len(enabled)) as ex:
        futures = {k: ex.submit(f) for k, f in enabled.items()}
        for k, fut in futures.items():
            try:
                res = fut.result()
            except Exception as e:  # noqa: BLE001
                logging.warning("Izvor %s pao: %s", k, e)
                res = []
            logging.info("%-15s %4d oglasa", k, len(res))
            jobs.extend(res)
    return jobs


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-llm", action="store_true")
    ap.add_argument("--reset", action="store_true", help="novi krug: zaboravi viđene oglase")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    for noisy in ("fontTools", "weasyprint"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    if args.no_llm:
        os.environ.pop("ANTHROPIC_API_KEY", None)

    with open(os.path.join(ROOT, "config.yaml"), encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    with open(os.path.join(ROOT, "profile.md"), encoding="utf-8") as f:
        profile = f.read()

    st = state.load()
    db = tracker.load_db()
    if args.reset:
        removed = tracker.reset(db)
        st = {"ids": {}, "urls": {}}
        logging.info("RESET: zaboravljeno %d oglasa bez prijave, viđeni oglasi obrisani", removed)
    if not args.dry_run:
        tracker.process_updates(db)   # klikovi na gumbe i naredbe od zadnjeg pokretanja
    jobs = collect(cfg, set(st["urls"]))
    kept, stats = prefilter(jobs, cfg)

    # dedup: isti posao s više portala + već viđeni u prošlim pokretanjima
    fresh, ids = [], set()
    for j in kept:
        if j.id in ids or j.id in st["ids"]:
            continue
        ids.add(j.id)
        fresh.append(j)
    # redoslijed za LLM (ako se dosegne max_llm_jobs, ostatak ide na ocjenu po ključnim riječima)
    fresh.sort(key=lambda j: (TRACK_ORDER.get(j.track, 9), TIER_ORDER.get(j.tier, 9)))
    logging.info("Filter: %s | novih za ocjenu: %d", stats, len(fresh))

    score_jobs(fresh, profile, cfg)
    fresh.sort(key=lambda j: (TRACK_ORDER.get(j.track, 9), -j.final_score, TIER_ORDER.get(j.tier, 9)))
    top = []
    for track in ("dev", "online"):
        picked = [j for j in fresh if j.track == track
                  and j.final_score >= cfg["min_score_to_notify"][track]]
        top += picked[: cfg["max_notify"][track]]

    header = f"Novi oglasi · {datetime.now():%d.%m.%Y. %H:%M} · {len(top)} od {len(fresh)} novih"
    if scorer.LLM_PROBLEM:
        header += f"\n⚠️ AI ocjenjivanje NE RADI: {scorer.LLM_PROBLEM}"
        logging.error("AI ocjenjivanje ne radi: %s", scorer.LLM_PROBLEM)
    notify.write_digest(fresh, os.path.join(ROOT, "data", "last_run.md"), header)

    top_ids = {j.id for j in top}
    for j in fresh:
        tracker.add_found(db, j, notified=j.id in top_ids)

    if args.dry_run:
        tracker.write_dashboard(db, os.path.join(ROOT, "data", "DASHBOARD.md"))
        for j in [x for x in fresh if x.track == "dev"][:15] + [x for x in fresh if x.track == "online"][:25]:
            print(f"{j.final_score:3d} {j.track:6s} [{j.tier:15s}] {j.title[:60]:60s} | {j.company[:25]:25s} | {j.source}")
        return

    def attach_application(chat, job, msg_id):
        """Uz svaki oglas: CV prilagođen oglasu (PDF) + nacrt pisma za kopiranje."""
        if not cfg.get("tailored_cv", True) or scorer.LLM_PROBLEM:
            return  # bez AI-ja nema prilagodbe, a isti CV 14 puta je samo smeće u chatu
        path, letter, subject, tailored = cv.prepare(job, cfg["llm"]["model"])
        if not tailored:
            return
        tracker.send_document(chat, path, "📄 CV prilagođen ovom oglasu", reply_to=msg_id)
        if letter:
            text = (f"✉️ <b>Pismo / mail</b> (dodirni tekst za kopiranje)\n"
                    f"<b>Predmet:</b> <code>{_html.escape(subject or job.title)}</code>\n\n"
                    f"<pre>{_html.escape(letter)}\n\nRobertino Puhanić\nrobertinopuhanic2809@gmail.com\nrobertinopuhanic.dev</pre>")
            tracker._tg("sendMessage", chat_id=chat, text=text[:4000], parse_mode="HTML",
                        reply_to_message_id=msg_id, disable_notification=True)

    if top:
        tracker.send_jobs(db, top, header, notify._fmt, after_each=attach_application)
    elif scorer.LLM_PROBLEM:
        tracker._tg("sendMessage", chat_id=os.getenv("TELEGRAM_CHAT_ID"), text=header)
    # ponedjeljkom ujutro tjedni sažetak
    now_utc = datetime.utcnow()
    if now_utc.weekday() == 0 and now_utc.hour < 7:
        tracker._tg("sendMessage", chat_id=os.getenv("TELEGRAM_CHAT_ID"),
                    text=tracker.summary_text(db), parse_mode="HTML")
    tracker.save_db(db)
    tracker.write_dashboard(db, os.path.join(ROOT, "data", "DASHBOARD.md"))
    today = date.today().isoformat()
    for j in fresh:
        st["ids"][j.id] = today
    for url in croatia.VISITED:
        st["urls"][url] = today
    state.save(st)


if __name__ == "__main__":
    main()
