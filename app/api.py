import asyncio
import csv
import io
from datetime import datetime, timedelta

import httpx
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, or_

from app import autopilot
from app.catalog import CATEGORIES, CITIES, GROUPS, REGIONS
from app.config import get_settings
from app.db import Lead, SearchJob, SessionLocal
from app.pipeline import apply_pitch, create_job, enrich_leads, run_search
from app import whatsapp as whatsapp_mod
from app.pitch import PITCH_TYPES, ai_available, ai_pitch
from app.sources import available_sources

router = APIRouter(prefix="/api")
settings = get_settings()
_tasks: set[asyncio.Task] = set()

STATUSES = ["new", "contacted", "replied", "meeting", "won", "lost"]


def _bg(coro) -> None:
    t = asyncio.create_task(coro)
    _tasks.add(t)
    t.add_done_callback(_tasks.discard)


def lead_out(l: Lead, full: bool = False) -> dict:
    d = {
        "id": l.id, "name": l.name, "category": l.category, "city": l.city, "country": l.country,
        "lat": l.lat, "lon": l.lon,
        "address": l.address, "website": l.website, "has_website": l.has_website, "emails": l.emails or [],
        "phones": l.phones or [], "socials": l.socials or {}, "rating": l.rating, "reviews": l.reviews,
        "wa_status": l.wa_status or "none", "wa_number": l.wa_number or "",
        "source": l.source, "pitch_type": l.pitch_type, "pitch_summary": l.pitch_summary, "score": l.score,
        "status": l.status, "starred": l.starred, "enriched": l.enriched,
        "created_at": l.created_at.isoformat() + "Z" if l.created_at else None,
    }
    if full:
        d.update(lat=l.lat, lon=l.lon, site_audit=l.site_audit or {}, pitch_services=l.pitch_services or [],
                 pitch_points=l.pitch_points or [], pitch_opener=l.pitch_opener, pitch_ai=l.pitch_ai,
                 notes=l.notes, source_ref=l.source_ref, phone_info=(l.phone_info or {}).get("numbers", []),
                 updated_at=l.updated_at.isoformat() + "Z" if l.updated_at else None)
    return d


# ───────────── meta ─────────────

@router.get("/meta")
def meta():
    return {
        "categories": [{"key": k, "label": v[0], "group": v[1]} for k, v in CATEGORIES.items()],
        "groups": GROUPS,
        "regions": REGIONS,
        "countries": sorted({c[1] for c in CITIES}),
        "cities": [{"city": c, "country": k, "region": r} for c, k, r in CITIES],
        "sources": available_sources(),
        "ai": ai_available(),
        "pitch_types": PITCH_TYPES,
        "statuses": STATUSES,
        "wa_gateway": whatsapp_mod.gateway_enabled(),
        "agency_name": settings.agency_name,
    }


# ───────────── search ─────────────

class SearchIn(BaseModel):
    query: str = Field(min_length=2, max_length=120)
    location: str = Field(min_length=2, max_length=160)
    sources: list[str] = ["maps", "web"]
    limit: int = Field(100, ge=10, le=500)
    enrich: bool = True


@router.post("/search")
async def start_search(body: SearchIn):
    srcs = [s for s in body.sources if available_sources().get(s)] or ["maps"]
    job_id = create_job(body.query, body.location, srcs)
    _bg(run_search(job_id, body.query, body.location, srcs, body.limit, body.enrich))
    return {"job_id": job_id}


def job_out(j: SearchJob) -> dict:
    return {"id": j.id, "kind": j.kind, "query": j.query, "location": j.location, "sources": j.sources,
            "status": j.status, "found": j.found, "new": j.new, "enriched": j.enriched, "error": j.error,
            "created_at": j.created_at.isoformat() + "Z",
            "finished_at": j.finished_at.isoformat() + "Z" if j.finished_at else None}


@router.get("/jobs")
def jobs(kind: str | None = None, limit: int = 30):
    with SessionLocal() as db:
        q = db.query(SearchJob)
        if kind:
            q = q.filter(SearchJob.kind == kind)
        return [job_out(j) for j in q.order_by(SearchJob.id.desc()).limit(min(limit, 200))]


@router.get("/jobs/{job_id}")
def job(job_id: int):
    with SessionLocal() as db:
        j = db.get(SearchJob, job_id)
        if not j:
            raise HTTPException(404, "Job not found")
        leads = []
        if j.lead_ids:
            leads = [lead_out(l) for l in db.query(Lead).filter(Lead.id.in_(j.lead_ids))
                     .order_by(Lead.score.desc())]
        return {**job_out(j), "log": j.log, "leads": leads}


# ───────────── leads ─────────────

def _filtered(db, q=None, has_website=None, has_email=None, has_phone=None, pitch_type=None, country=None,
              category=None, status=None, min_score=None, starred=None, job_id=None, whatsapp=None):
    qry = db.query(Lead)
    if whatsapp:
        groups = {"yes": ["confirmed", "likely"], "confirmed": ["confirmed"], "likely": ["likely"],
                  "unknown": ["unknown"], "no": ["unlikely", "none"], "unlikely": ["unlikely"], "none": ["none"]}
        qry = qry.filter(Lead.wa_status.in_(groups.get(whatsapp, [whatsapp])))
    if q:
        like = f"%{q.strip()}%"
        qry = qry.filter(or_(Lead.name.ilike(like), Lead.website.ilike(like), Lead.city.ilike(like),
                             Lead.category.ilike(like), Lead.address.ilike(like)))
    if has_website is not None:
        qry = qry.filter(Lead.has_website.is_(has_website))
    if has_email is not None:
        qry = qry.filter((func.json_array_length(Lead.emails) > 0) if has_email else (func.json_array_length(Lead.emails) == 0))
    if has_phone is not None:
        qry = qry.filter((func.json_array_length(Lead.phones) > 0) if has_phone else (func.json_array_length(Lead.phones) == 0))
    if pitch_type:
        qry = qry.filter(Lead.pitch_type == pitch_type)
    if country:
        qry = qry.filter(Lead.country == country)
    if category:
        qry = qry.filter(Lead.category == category)
    if status:
        qry = qry.filter(Lead.status == status)
    if min_score:
        qry = qry.filter(Lead.score >= min_score)
    if starred:
        qry = qry.filter(Lead.starred.is_(True))
    if job_id:
        with SessionLocal() as db2:
            j = db2.get(SearchJob, job_id)
            qry = qry.filter(Lead.id.in_(j.lead_ids if j else []))
    return qry


SORTS = {"score": Lead.score.desc(), "newest": Lead.created_at.desc(), "name": Lead.name.asc(),
         "oldest": Lead.created_at.asc()}


@router.get("/leads")
def leads(q: str | None = None, has_website: bool | None = None, has_email: bool | None = None,
          has_phone: bool | None = None, pitch_type: str | None = None, country: str | None = None,
          category: str | None = None, status: str | None = None, min_score: int | None = None,
          starred: bool | None = None, job_id: int | None = None, whatsapp: str | None = None, sort: str = "newest",
          page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200)):
    with SessionLocal() as db:
        qry = _filtered(db, q, has_website, has_email, has_phone, pitch_type, country, category, status,
                        min_score, starred, job_id, whatsapp)
        total = qry.count()
        rows = qry.order_by(SORTS.get(sort, SORTS["newest"]), Lead.id.desc()) \
                  .offset((page - 1) * page_size).limit(page_size).all()
        return {"total": total, "page": page, "page_size": page_size, "items": [lead_out(l) for l in rows]}


@router.get("/leads/export.csv")
def export(q: str | None = None, has_website: bool | None = None, has_email: bool | None = None,
           has_phone: bool | None = None, pitch_type: str | None = None, country: str | None = None,
           category: str | None = None, status: str | None = None, min_score: int | None = None,
           starred: bool | None = None, job_id: int | None = None, whatsapp: str | None = None):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Name", "Category", "City", "Country", "Address", "Website", "Has website", "Email", "All emails",
                "Phone", "All phones", "WhatsApp", "WhatsApp number", "Facebook", "Instagram", "LinkedIn", "Rating", "Reviews", "Pitch",
                "Services to offer", "Pitch summary", "Opening message", "Score", "Status", "Source", "Added"])
    with SessionLocal() as db:
        for l in _filtered(db, q, has_website, has_email, has_phone, pitch_type, country, category, status,
                           min_score, starred, job_id, whatsapp).order_by(Lead.score.desc()).yield_per(500):
            s = l.socials or {}
            w.writerow([l.name, l.category, l.city, l.country, l.address, l.website, "Yes" if l.has_website else "No",
                        (l.emails or [""])[0], "; ".join(l.emails or []), (l.phones or [""])[0],
                        "; ".join(l.phones or []), {"confirmed": "Confirmed", "likely": "Likely (mobile)",
                        "unknown": "Unknown (verify)", "unlikely": "No (landline only)"}.get(l.wa_status, "No phone"), l.wa_number,
                        s.get("facebook", ""), s.get("instagram", ""),
                        s.get("linkedin", ""), l.rating or "", l.reviews or "", l.pitch_type,
                        "; ".join(l.pitch_services or []), l.pitch_summary, l.pitch_opener, l.score, l.status,
                        l.source, l.created_at.strftime("%Y-%m-%d")])
    name = f"leadatlas-{datetime.utcnow():%Y%m%d-%H%M}.csv"
    return StreamingResponse(iter(["﻿" + buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/leads/{lead_id}")
def lead(lead_id: int):
    with SessionLocal() as db:
        l = db.get(Lead, lead_id)
        if not l:
            raise HTTPException(404, "Lead not found")
        return lead_out(l, full=True)


class LeadPatch(BaseModel):
    status: str | None = None
    notes: str | None = Field(None, max_length=5000)
    starred: bool | None = None


@router.patch("/leads/{lead_id}")
def patch_lead(lead_id: int, body: LeadPatch):
    with SessionLocal() as db:
        l = db.get(Lead, lead_id)
        if not l:
            raise HTTPException(404, "Lead not found")
        if body.status is not None:
            if body.status not in STATUSES:
                raise HTTPException(400, "Unknown status")
            l.status = body.status
        if body.notes is not None:
            l.notes = body.notes
        if body.starred is not None:
            l.starred = body.starred
        db.commit()
        return lead_out(l, full=True)


@router.post("/leads/{lead_id}/recheck")
async def recheck(lead_id: int):
    with SessionLocal() as db:
        l = db.get(Lead, lead_id)
        if not l:
            raise HTTPException(404, "Lead not found")
        if not l.website:
            raise HTTPException(400, "This lead has no website to check")
        l.enriched = False
        db.commit()
    async with httpx.AsyncClient(timeout=settings.http_timeout) as client:
        await enrich_leads(client, [lead_id])
    with SessionLocal() as db:
        return lead_out(db.get(Lead, lead_id), full=True)


@router.post("/leads/{lead_id}/ai-pitch")
async def make_ai_pitch(lead_id: int):
    with SessionLocal() as db:
        l = db.get(Lead, lead_id)
        if not l:
            raise HTTPException(404, "Lead not found")
        try:
            p = await asyncio.to_thread(ai_pitch, l)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(502, f"AI pitch failed: {e}") from e
        for k, v in p.items():
            setattr(l, k, v)
        l.pitch_ai = True
        db.commit()
        return lead_out(l, full=True)


@router.post("/leads/{lead_id}/whatsapp-check")
async def whatsapp_check(lead_id: int):
    if not whatsapp_mod.gateway_enabled():
        raise HTTPException(400, "Live WhatsApp check needs WA_GATEWAY_URL (a self-hosted WAHA gateway) in .env. "
                                 "Without it, numbers are classified by type (mobile vs landline).")
    res = await whatsapp_mod.verify_lead(lead_id)
    if not res:
        raise HTTPException(404, "Lead not found")
    with SessionLocal() as db:
        return lead_out(db.get(Lead, lead_id), full=True)


@router.post("/leads/{lead_id}/reset-pitch")
def reset_pitch(lead_id: int):
    with SessionLocal() as db:
        l = db.get(Lead, lead_id)
        if not l:
            raise HTTPException(404, "Lead not found")
        l.pitch_ai = False
        apply_pitch(l)
        db.commit()
        return lead_out(l, full=True)


class BulkIn(BaseModel):
    ids: list[int]
    action: str  # status | delete | star | unstar
    value: str | None = None


@router.post("/leads/bulk")
def bulk(body: BulkIn):
    with SessionLocal() as db:
        rows = db.query(Lead).filter(Lead.id.in_(body.ids)).all()
        for l in rows:
            if body.action == "delete":
                db.delete(l)
            elif body.action == "status" and body.value in STATUSES:
                l.status = body.value
            elif body.action in ("star", "unstar"):
                l.starred = body.action == "star"
        db.commit()
        return {"updated": len(rows)}


# ───────────── dashboard ─────────────

@router.get("/stats")
def stats():
    with SessionLocal() as db:
        total = db.query(func.count(Lead.id)).scalar()
        with_email = db.query(func.count(Lead.id)).filter(func.json_array_length(Lead.emails) > 0).scalar()
        with_phone = db.query(func.count(Lead.id)).filter(func.json_array_length(Lead.phones) > 0).scalar()
        no_site = db.query(func.count(Lead.id)).filter(Lead.has_website.is_(False)).scalar()
        today = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
        added_today = db.query(func.count(Lead.id)).filter(Lead.created_at >= today).scalar()
        hot = db.query(func.count(Lead.id)).filter(Lead.score >= 70).scalar()
        wa = dict(db.query(Lead.wa_status, func.count(Lead.id)).group_by(Lead.wa_status).all())

        def group(col, n=8):
            return [{"label": k or "Unknown", "count": c} for k, c in
                    db.query(col, func.count(Lead.id)).group_by(col).order_by(func.count(Lead.id).desc()).limit(n)]

        since = today - timedelta(days=13)
        daily_rows = dict(db.query(func.date(Lead.created_at), func.count(Lead.id))
                          .filter(Lead.created_at >= since).group_by(func.date(Lead.created_at)).all())
        daily = [{"date": (since + timedelta(days=i)).strftime("%Y-%m-%d"),
                  "count": daily_rows.get((since + timedelta(days=i)).strftime("%Y-%m-%d"), 0)} for i in range(14)]
        hot_leads = [lead_out(l) for l in db.query(Lead).order_by(Lead.score.desc(), Lead.id.desc()).limit(8)]
        return {
            "total": total, "with_email": with_email, "with_phone": with_phone, "no_website": no_site,
            "with_website": total - no_site,
            "whatsapp": {k: wa.get(k, 0) for k in whatsapp_mod.STATUSES}, "added_today": added_today, "hot": hot,
            "by_pitch": group(Lead.pitch_type, 10), "by_country": group(Lead.country, 10),
            "by_category": group(Lead.category, 10), "by_status": group(Lead.status, 10),
            "daily": daily, "hot_leads": hot_leads,
        }


# ───────────── autopilot ─────────────

def _ap_out():
    st = autopilot.get_state()
    return {**st, "plan_size": autopilot.plan_size(st)}


@router.get("/autopilot")
def ap_status():
    return _ap_out()


class APConfig(BaseModel):
    categories: list[str] | None = None
    regions: list[str] | None = None
    countries: list[str] | None = None
    custom_locations: list[str] | None = None
    sources: list[str] | None = None
    per_target: int | None = Field(None, ge=20, le=500)
    pause_seconds: int | None = Field(None, ge=5, le=3600)


@router.put("/autopilot/config")
def ap_config(body: APConfig):
    changes = {k: v for k, v in body.model_dump().items() if v is not None}
    if "custom_locations" in changes:
        changes["custom_locations"] = [x.strip() for x in changes["custom_locations"] if x.strip()][:200]
    if "sources" in changes:
        changes["sources"] = [s for s in changes["sources"] if available_sources().get(s)] or ["maps"]
    autopilot.save_state(**changes)
    return _ap_out()


@router.post("/autopilot/start")
def ap_start():
    st = autopilot.get_state()
    if autopilot.plan_size(st) == 0:
        raise HTTPException(400, "Select at least one category and one region/location first.")
    autopilot.save_state(running=True, started_at=datetime.utcnow().isoformat(timespec="seconds"), last_error="")
    return _ap_out()


@router.post("/autopilot/stop")
def ap_stop():
    autopilot.save_state(running=False)
    return _ap_out()


@router.post("/autopilot/reset")
def ap_reset():
    autopilot.save_state(cursor=0, cycles=0, runs=0, found=0, new=0, last=None)
    return _ap_out()
