# LeadAtlas — global lead extraction for a digital marketing agency

Finds businesses anywhere in the world, gets their contact details, checks their website, and gives each one a plain-English pitch guide that says what to sell them.

**Run it:** `start.bat` (or `python -m uvicorn main:app --port 8100`) and open http://localhost:8100.
It needs no API keys and no setup. The database (`leadatlas.db`, SQLite) is created on first start.

## What it does

| | |
|---|---|
| **Find leads (manual)** | Business type + location → **Search**. Pulls from maps + web, removes duplicates, crawls each website, scores and pitches each lead. Progress shows live. |
| **Autopilot (24/7)** | Works through every selected category in every selected city (145 cities across 9 regions + your own locations), around the clock. State is saved in the DB, so it **resumes after a restart**. |
| **Per lead** | Name, category, address, city/country, **website (or "No website")**, **emails**, **phones** (+ WhatsApp link), socials, rating, a website audit, a **pitch type**, **services to offer**, a **simple summary**, **talking points**, a **ready-to-send opener**, and a 0–100 score. |
| **Lead vault** | Filters (pitch, country, status, has website/email/phone, starred), bulk actions, notes, pipeline status, CSV export. |

## Pitch logic (rule-based, free)

- No website → **Website Build**
- Domain dead / parked → **Website Rebuild**
- 2+ site problems (no HTTPS, not mobile-friendly, outdated, slow, broken SSL) → **Website Redesign**
- Business that runs on enquiries (law, real estate, B2B, clinics…) with no form/booking/chat or no tracking → **Lead Automation**
- Retail with no online store → **E-commerce Store**
- Good site but no analytics/pixel → **Digital Marketing**; missing SEO basics → **SEO**
- Healthy site in a booking/ordering business → **App Development**

With `OPENAI_API_KEY` or `GROQ_API_KEY` set, the "Write AI pitch" button in a lead's panel rewrites that lead's pitch using an LLM.

## Sources

| Source | Key | Notes |
|---|---|---|
| OpenStreetMap (Nominatim + Overpass) | none | Worldwide listings, often including phone, email and website |
| Web search (DuckDuckGo, Bing fallback) | none | Businesses with their own websites. Directories, portals and listicles are filtered out. Skipped for restaurants, cafes, hotels and similar, where results are mostly city guides |
| Google Maps via SerpAPI | `SERPAPI_KEY` | Richest local data (ratings, reviews, phones) |
| Google Places API | `GOOGLE_PLACES_API_KEY` | Official Google data |

Copy `.env.example` → `.env`, add keys, restart.

## Layout

```
main.py              FastAPI app; starts the autopilot + website backfill loops
app/catalog.py       49 categories (with OSM tags) + 145 world cities
app/sources.py       maps / web / SerpAPI / Places discovery
app/enrich.py        website crawl: emails, phones, socials, audit
app/pitch.py         pitch rules, score, optional AI pitch
app/pipeline.py      search job: discover → dedupe → crawl → pitch
app/autopilot.py     24/7 sweep loop
app/api.py           REST API
frontend/            single-page UI (no build step)
```

## Notes

- Public OpenStreetMap servers are shared and rate-limited. The app sends one request at a time and pauses between targets. Big cities can take 1–2 minutes per target.
- Leads are de-duplicated by website domain (or by name + city), so re-running a search only adds new businesses.
- Large chains (the same website appearing 3+ times in a city) are skipped.
