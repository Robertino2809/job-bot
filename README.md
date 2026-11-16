# Job Agent

Osobni agent koji nekoliko puta dnevno skuplja nove developerske oglase, filtrira ih po ulozi i lokaciji, ocjenjuje svaki prema mom profilu pomoću LLM-a i šalje najbolje na Telegram. Prijave šaljem sam.

## Dva traga

- **💻 Developer**: full stack, backend, frontend. Remote dostupan iz HR, Osijek, Zagreb, pa ostatak Hrvatske.
- **🌐 Ostali online poslovi**: sve što se radi od kuće i smije se raditi iz Hrvatske (dizajn, video, SEO, sadržaj, podrška, administracija...), osim telefonskog anketiranja. Isključi ga s `online_track: false`.

## Praćenje prijava i dashboard

- Svaki oglas stiže na Telegram kao zasebna poruka s gumbima: **✅ Prijavio sam se**, **🙈 Ne zanima**, zatim **💬 Javili su se**, **🎤 Intervju**, **🎉 Ponuda**, **❌ Odbijen** i **↩️ Poništi**.
- Agent klikove obradi na idućem pokretanju (najviše 3 sata, ili odmah ako ručno pokreneš workflow) i osvježi poruku sa statusom.
- Naredbe u chatu s botom:
  - `/dodaj Naziv | Tvrtka | link` za prijavu poslanu izvan agenta (HZZ, mail firmi...)
  - `/stats` za sažetak
- Ponedjeljkom ujutro stiže tjedni sažetak.
- **Dashboard:** [`data/DASHBOARD.md`](data/DASHBOARD.md) s brojkama, tjednim grafom, statistikom po izvoru, popisom aktivnih prijava i podsjetnikom za follow-up nakon 7 dana.
- Svi podaci su u `data/jobs.json`.

## Izvori

| Izvor | Kako | Napomena |
|---|---|---|
| Himalayas | javni API, filter `country=Croatia` | samo oglasi otvoreni kandidatima iz HR |
| Jobicy | javni API, `geo=croatia` | remote, EU/EMEA |
| RemoteOK | javni API | zadnjih ~100 oglasa |
| Remotive | javni API | software-dev kategorija |
| HN "Who is hiring?" | Algolia API | mjesečna tema |
| Posao.hr | službeni RSS | zadnjih ~30 oglasa, zato agent radi svaka 3 sata |
| MojPosao | javni sitemap + otvaranje samo relevantnih oglasa | crawl-delay poštovan, max 40 stranica po pokretanju |
| Arbeitnow | javni API | isključen po defaultu (njemačko tržište) |

## Kako radi

1. **Skupljanje** iz svih izvora paralelno.
2. **Filter**: naslov mora odgovarati ulozi (`role_patterns`), ne smije sadržavati isključene pojmove (`exclude_title_patterns`), lokacija mora biti remote dostupan iz HR/EU, Osijek, Zagreb ili ostatak Hrvatske.
3. **Dedup**: isti posao s više portala i oglasi viđeni u prošlim pokretanjima se preskaču (`data/seen.json`).
4. **Ocjenjivanje**: LLM ocjenjuje 0–100 prema `profile.md` (stack, razina, jezik, smije li se javiti iz HR). Na to se dodaje bonus za lokaciju. Bez API ključa radi jednostavno ocjenjivanje po ključnim riječima.
5. **Obavijest**: oglasi iznad `min_score_to_notify` idu na Telegram; svi novi oglasi s ocjenama zapisuju se u `data/last_run.md`.

## Postavljanje

### 1. Telegram bot
1. U Telegramu otvori **@BotFather** → `/newbot` → dobiješ **token**.
2. Pošalji svom novom botu bilo koju poruku.
3. Otvori `https://api.telegram.org/bot<TOKEN>/getUpdates` i iz odgovora kopiraj `chat.id`.

### 2. Anthropic API ključ
console.anthropic.com → API Keys. Trošak je reda veličine centi dnevno (jeftin model, samo oglasi koji prođu filter).

### 3. GitHub
1. Napravi repo i pushaj ovaj folder.
2. **Settings → Secrets and variables → Actions** dodaj:
   - `ANTHROPIC_API_KEY`
   - `TELEGRAM_BOT_TOKEN`
   - `TELEGRAM_CHAT_ID`
   - `HIMALAYAS_API_KEY` (opcionalno, besplatan na himalayas.app; bez njega Himalayas povremeno vraća rate limit)
3. **Actions → Job Agent → Run workflow** za prvo pokretanje.

### Lokalno
```bash
pip install -r requirements.txt
python main.py --dry-run --no-llm   # brzi test bez ključeva
ANTHROPIC_API_KEY=... python main.py --dry-run
```

## Prilagodba
Sve se mijenja u `config.yaml`: uloge, isključene tehnologije, prioritetne lokacije, bonusi, prag ocjene, uključeni izvori. Profil za ocjenjivanje je `profile.md`.
