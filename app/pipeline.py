"""Search pipeline: discover → dedupe/save → crawl websites → pitch. Used by manual search and autopilot."""
import asyncio
import logging
import re
from collections import Counter
from datetime import datetime

import httpx

from app import sources
from app.catalog import CATEGORIES, resolve_category
from app.config import get_settings
from app.db import Lead, SearchJob, SessionLocal, now
from app.enrich import domain_of, enrich_website, normalize_url
from app import whatsapp
from app.pitch import build_pitch

log = logging.getLogger("pipeline")
settings = get_settings()


# Consumer categories where web results are city guides/magazines, not businesses.
WEB_SKIP = {"restaurant", "cafe", "bar", "bakery", "hotel", "supermarket", "pharmacy", "school", "kindergarten"}


def dedupe_key(d: dict) -> str:
    if d.get("website"):
        dom = domain_of(d["website"])
        if dom:
            return "d:" + dom
    name = re.sub(r"[^a-z0-9]", "", (d.get("name") or "").lower())
    city = re.sub(r"[^a-z0-9]", "", (d.get("city") or "").lower())
    return f"n:{name}|{city}"[:300]


GENERIC_TITLE = re.compile(r"^(home|homepage|welcome|index|official site|best\b|top\b|\d+\b)|near me|in \w+$", re.I)


def nice_name(title: str, website: str) -> str:
    """'Home' / 'Best Dentist in Pune' → a name from the domain (smilex.co.in → Smilex)."""
    if title and not GENERIC_TITLE.search(title.strip()):
        return title
    dom = domain_of(website).split(".")[0]
    return re.sub(r"[-_]+", " ", dom).title() or title


def apply_pitch(lead: Lead) -> None:
    whatsapp.apply(lead)
    if lead.pitch_ai:
        return
    p = build_pitch(lead)
    for k, v in p.items():
        setattr(lead, k, v)


def _merge_list(a: list, b: list) -> list:
    out = list(a or [])
    for x in b or []:
        if x and x not in out:
            out.append(x)
    return out[:6]


def upsert(db, d: dict) -> tuple[Lead, bool]:
    d = dict(d)
    d["website"] = normalize_url(d.get("website", ""))
    key = dedupe_key(d)
    lead = db.query(Lead).filter(Lead.dedupe_key == key).one_or_none()
    if lead is None and d["website"]:
        # same business seen earlier without a website?
        lead = db.query(Lead).filter(Lead.dedupe_key == dedupe_key({**d, "website": ""})).one_or_none()
        if lead:
            lead.dedupe_key = key
    created = lead is None
    if created:
        lead = Lead(dedupe_key=key, name=d["name"][:300], emails=[], phones=[], socials={}, site_audit={},
                    pitch_services=[], pitch_points=[])
        db.add(lead)
    # Fill gaps, never overwrite good data with empty data. Map names beat page titles.
    if created or (d["source"] != "web" and lead.source == "web"):
        lead.name = d["name"][:300] or lead.name
    for f in ("category", "address", "city", "country", "lat", "lon", "rating", "reviews"):
        if d.get(f) not in (None, "") and getattr(lead, f) in (None, ""):
            setattr(lead, f, d[f])
    if d["website"] and not lead.website:
        lead.website = d["website"]
        lead.enriched = False
    lead.has_website = bool(lead.website)
    lead.emails = _merge_list(lead.emails, [e.lower() for e in d.get("emails", [])])
    lead.phones = _merge_list(lead.phones, d.get("phones", []))
    lead.socials = {**(d.get("socials") or {}), **(lead.socials or {})}
    if not lead.source:
        lead.source, lead.source_ref = d["source"], d["source_ref"]
    elif d["source"] not in lead.source.split("+"):
        lead.source = (lead.source + "+" + d["source"])[:40]
    apply_pitch(lead)
    return lead, created


class JobLogger:
    def __init__(self, job_id: int, echo=None):
        self.job_id = job_id
        self.echo = echo

    def __call__(self, msg: str, **counts) -> None:
        with SessionLocal() as db:
            job = db.get(SearchJob, self.job_id)
            job.log = [*job.log[-199:], {"t": datetime.utcnow().strftime("%H:%M:%S"), "m": msg}]
            for k, v in counts.items():
                setattr(job, k, v)
            db.commit()
        if self.echo:
            self.echo(msg)
        log.info("[job %s] %s", self.job_id, msg)


async def enrich_leads(client: httpx.AsyncClient, lead_ids: list[int], progress=None) -> int:
    sem = asyncio.Semaphore(settings.enrich_concurrency)
    done = 0

    async def one(lid: int):
        nonlocal done
        with SessionLocal() as db:
            lead = db.get(Lead, lid)
            if not lead or not lead.website or lead.enriched:
                return
            website = lead.website
        async with sem:
            try:
                res = await asyncio.wait_for(enrich_website(client, website), timeout=60)
            except Exception as e:  # noqa: BLE001 — one bad site must never stop the batch
                res = {"audit": {"reachable": False, "error": str(e)[:200]}, "emails": [], "phones": [], "socials": {}}
        with SessionLocal() as db:
            lead = db.get(Lead, lid)
            site_name = res.get("site_name") or ""
            no_contact = not (res["emails"] or res["phones"] or lead.emails or lead.phones)
            if lead.source == "web" and (no_contact or res["audit"].get("directory") or sources.LISTICLE.search(lead.name)
                                         or sources._is_directory(domain_of(lead.website)) or re.search(
                    r"director(y|ies)|listing|marketplace|classified|staging|magazine|travel guide|news|"
                    r"\d[\d,]{2,}\s+(places|restaurants|businesses|listings)", site_name + " " + lead.name, re.I)):
                db.delete(lead)  # a listing site, not a business
                db.commit()
                return
            if lead.source == "web":
                lead.name = res.get("site_name") or nice_name(lead.name, lead.website)
            lead.site_audit = res["audit"]
            lead.emails = _merge_list(lead.emails, res["emails"])
            lead.phones = _merge_list(lead.phones, res["phones"])
            lead.socials = {**res["socials"], **(lead.socials or {})}
            lead.enriched = True
            apply_pitch(lead)
            db.commit()
        done += 1
        if progress and done % 5 == 0:
            progress(done)

    await asyncio.gather(*(one(i) for i in lead_ids))
    return done


async def run_search(job_id: int, query: str, location: str, srcs: list[str], limit: int = 100,
                     enrich: bool = True) -> dict:
    jl = JobLogger(job_id)
    with SessionLocal() as db:
        job = db.get(SearchJob, job_id)
        job.status = "running"
        db.commit()

    found = new = 0
    lead_ids: list[int] = []
    try:
        async with httpx.AsyncClient(timeout=settings.http_timeout, limits=httpx.Limits(max_connections=30)) as client:
            jl(f"Locating “{location}”…")
            geo = await sources.geocode(client, location)
            jl(f"Found {geo['city']}, {geo['country']}")

            cat_key = resolve_category(query)
            label = CATEGORIES[cat_key][0] if cat_key else query.strip().title()
            if cat_key:
                jl(f"Category matched: {label}")

            raw: list[dict] = []
            avail = sources.available_sources()
            for src in srcs:
                if not avail.get(src):
                    continue
                try:
                    if src == "maps":
                        jl("Scanning map listings (OpenStreetMap)…")
                        got = await sources.search_maps(client, geo, cat_key, query, label, limit=limit)
                    elif src == "web":
                        if cat_key in WEB_SKIP:
                            jl("Web search skipped — results for this category are mostly guides; maps data is used")
                            continue
                        jl("Searching the web…")
                        got = await sources.search_web(client, geo, label, limit=min(limit, 40))
                    elif src == "serpapi":
                        jl("Searching Google Maps (SerpAPI)…")
                        got = await sources.search_serpapi(client, geo, label, limit=min(limit, 60))
                    elif src == "places":
                        jl("Searching Google Places…")
                        got = await sources.search_places(client, geo, label, limit=min(limit, 20))
                    else:
                        continue
                    jl(f"{src}: {len(got)} businesses")
                    raw += got
                except Exception as e:  # noqa: BLE001
                    jl(f"{src} failed: {e}")

            # Skip big chains: same website appearing 3+ times in one city = franchise, not a prospect.
            dom_counts = Counter(domain_of(d["website"]) for d in raw if d.get("website"))
            chains = {d for d, c in dom_counts.items() if c >= 3}
            raw = [d for d in raw if not (d.get("website") and domain_of(d["website"]) in chains)]
            if chains:
                jl(f"Skipped {len(chains)} chain brand(s)")

            with SessionLocal() as db:
                for d in raw:
                    if not d.get("name"):
                        continue
                    if d["source"] != "web" and not (d["website"] or d["emails"] or d["phones"]):
                        continue  # no way to contact them
                    lead, created = upsert(db, d)
                    db.flush()
                    found += 1
                    new += created
                    if lead.id not in lead_ids:
                        lead_ids.append(lead.id)
                db.commit()
            jl(f"Saved {found} leads ({new} new)", found=found, new=new, lead_ids=lead_ids)

            if enrich:
                with SessionLocal() as db:
                    todo = [l.id for l in db.query(Lead).filter(Lead.id.in_(lead_ids), Lead.has_website.is_(True),
                                                                 Lead.enriched.is_(False))]
                if todo:
                    jl(f"Visiting {len(todo)} websites for emails, phones & site audit…")
                    n = await enrich_leads(client, todo, progress=lambda k: jl(f"Crawled {k}/{len(todo)} websites", enriched=k))
                    jl(f"Website crawl complete ({n} sites)", enriched=n)

        with SessionLocal() as db:
            job = db.get(SearchJob, job_id)
            job.status, job.finished_at = "done", now()
            db.commit()
        jl("Done ✓")
    except Exception as e:  # noqa: BLE001
        log.exception("job %s failed", job_id)
        with SessionLocal() as db:
            job = db.get(SearchJob, job_id)
            job.status, job.error, job.finished_at = "failed", str(e)[:500], now()
            db.commit()
        jl(f"Failed: {e}")
    return {"found": found, "new": new, "lead_ids": lead_ids}


async def backfill_forever() -> None:
    """Crawl any lead whose website was never checked (e.g. a search interrupted by a restart)."""
    from datetime import timedelta
    while True:
        await asyncio.sleep(45)
        try:
            cutoff = now() - timedelta(minutes=10)
            with SessionLocal() as db:
                ids = [l.id for l in db.query(Lead.id).filter(Lead.has_website.is_(True), Lead.enriched.is_(False),
                                                              Lead.updated_at < cutoff).limit(40)]
            if ids:
                log.info("Backfill: crawling %d unchecked websites", len(ids))
                async with httpx.AsyncClient(timeout=settings.http_timeout) as client:
                    await enrich_leads(client, ids)
        except Exception:  # noqa: BLE001
            log.exception("backfill failed")


def create_job(query: str, location: str, srcs: list[str], kind: str = "manual") -> int:
    with SessionLocal() as db:
        job = SearchJob(kind=kind, query=query[:200], location=location[:200], sources=srcs, log=[], lead_ids=[])
        db.add(job)
        db.commit()
        return job.id
