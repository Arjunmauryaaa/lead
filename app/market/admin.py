"""Owner API for KaamHub (behind the admin guard like every /api route)."""
from __future__ import annotations

from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import FileResponse

from app.company.models import Alert
from app.config import get_settings
from app.db import SessionLocal, now
from app.market import engine
from app.market.models import MCategory, MJob, MWalletTx, MWorker
from app.market.biz import overview as biz_overview
from app.market.earn import overview as earn_overview
from app.market.models import MOpportunity
from app.market.web import ID_DIR, STATUS
from app.tunnel import public_base

s = get_settings()
router = APIRouter(prefix="/api/market", tags=["market"])


def _w(w: MWorker, cats: dict) -> dict:
    return {"id": w.id, "name": w.name, "phone": w.phone, "email": w.email, "area": w.area, "skills": w.skills_text,
            "categories": [cats.get(c, c) for c in w.categories or []], "verified": w.verified, "status": w.status,
            "available": w.available, "rating": round(w.rating_sum / w.rating_n, 1) if w.rating_n else None,
            "ratings": w.rating_n, "jobs_done": w.jobs_done, "wallet": w.wallet, "payout_to": w.payout_to,
            "has_id": bool(w.id_doc), "radius": w.radius_km, "remote": w.remote, "geo": w.lat is not None,
            "created_at": w.created_at.isoformat(), "last_seen_at": w.last_seen_at.isoformat() if w.last_seen_at else None}


def _j(j: MJob, cats: dict, workers: dict) -> dict:
    return {"id": j.id, "token": j.token, "title": j.title, "category": cats.get(j.category, j.category), "status": j.status,
            "status_label": STATUS.get(j.status, (j.status,))[0], "source": j.source, "customer": j.customer_name,
            "phone": j.customer_phone, "area": j.area or j.city, "text": j.text, "when": j.when_text, "urgent": j.urgent,
            "price_min": j.price_min, "price_max": j.price_max, "price_final": j.price_final, "commission": j.commission,
            "pay_mode": j.pay_mode, "paid": j.paid, "rating": j.rating, "review": j.review, "worker": workers.get(j.worker_id),
            "offered": len(j.offered or []), "ai": j.ai, "log": (j.log or [])[-8:], "created_at": j.created_at.isoformat()}


def launch_kit() -> dict:
    base = public_base() or "<your public address>"
    city, name, pct = s.market_city, s.market_name, int(s.market_commission * 100)
    return {
        "worker_whatsapp": (f"🙏 नमस्ते! {name} पर {city} में अपने हुनर से रोज़ काम पाएँ — बिजली, नल, सफ़ाई, खाना बनाना, सिलाई, "
                            f"ड्राइविंग, पढ़ाना… कोई भी काम।\n✅ जुड़ना मुफ़्त  ✅ आपके इलाके के काम WhatsApp पर  ✅ ग्राहक सीधे आपको पैसे देता है "
                            f"(सिर्फ़ {pct}% कमीशन)\n2 मिनट में जुड़ें: {base}/hub/join\n\n"
                            f"Get daily work near you in {city} — any skill. Free to join, customers pay you directly, "
                            f"only {pct}% commission. Join: {base}/hub/join"),
        "worker_flyer": (f"काम चाहिए? · NEED WORK?\n{name.upper()}\nElectrician · Plumber · Maid · Cook · Driver · Tailor · Tutor · Painter · "
                         f"Any skill\nFree to join · Jobs near your home on WhatsApp · Get paid directly\n{base}/hub/join"),
        "customer_whatsapp": (f"Need anything done at home or for your shop in {city}? Plumber, electrician, cleaning, AC, cook, tutor, "
                              f"photographer, website — just write what you need (Hindi/English) and a verified local pro accepts in "
                              f"minutes. Pay after the work. {base}/hub"),
        "society_notice": (f"Dear residents — {name} is a free service to book trusted local workers (electrician, plumber, "
                           f"cleaning, carpenter, pest control and more) near our society. Ratings for every worker, pay after "
                           f"the job. Book: {base}/hub"),
        "business_pitch": (f"Namaste! I run {name} — free 14-day trial for service businesses like yours. You get your own online "
                           f"booking page (customers pick a service and time slot), a job app for every staff member and WhatsApp alerts "
                           f"for every booking. 0% commission on your customers; plans from ₹999/month after the trial. "
                           f"Set up in 3 minutes: {base}/hub/business"),
        "where_to_post": ["WhatsApp groups of housing societies and local markets", "Labour nakas (morning) — print the flyer",
                          f"Facebook groups: '<area> {city}' residents & buy/sell groups", "Electrical / hardware shops — ask to stick the flyer",
                          "ITI and polytechnic notice boards (skilled freshers)", "Google Business profile for KaamHub in your area"],
    }


@router.get("/overview")
def overview():
    with SessionLocal() as db:
        cats = {c.slug: c.name for c in db.query(MCategory)}
        workers = db.query(MWorker).order_by(MWorker.id.desc()).limit(300).all()
        wn = {w.id: w.name for w in workers}
        jobs = db.query(MJob).order_by(MJob.id.desc()).limit(150).all()
        for j in jobs:
            if j.worker_id and j.worker_id not in wn:
                w = db.get(MWorker, j.worker_id)
                wn[j.worker_id] = w.name if w else "?"
        payouts = []
        for t in db.query(MWalletTx).filter(MWalletTx.kind == "payout", MWalletTx.status == "pending"):
            pw = db.get(MWorker, t.worker_id)
            payouts.append({"id": t.id, "worker": pw.name if pw else "?", "phone": pw.phone if pw else "",
                            "to": pw.payout_to if pw else "", "amount": -t.amount, "at": t.created_at.isoformat()})
        gaps = [{"title": a.title, "at": a.created_at.isoformat()} for a in
                db.query(Alert).filter(Alert.dedupe.like("gap:%")).order_by(Alert.id.desc()).limit(20)]
        top = [{"slug": c.slug, "name": c.name, "group": c.group, "jobs": c.jobs, "source": c.source,
                "workers": sum(1 for w in workers if c.slug in (w.categories or [])),
                "price": f"{engine.money(c.price_min)}–{engine.money(c.price_max)}", "unit": c.unit}
               for c in db.query(MCategory).order_by(MCategory.jobs.desc(), MCategory.name)]
        return {"name": s.market_name, "city": s.market_city, "commission": s.market_commission, "public": public_base(),
                "stats": engine.stats(db), "workers": [_w(w, cats) for w in workers], "jobs": [_j(j, cats, wn) for j in jobs],
                "payouts": payouts, "gaps": gaps, "categories": top, "kit": launch_kit(), "business": biz_overview(db),
                "earn": earn_overview(db)}


def _get_worker(db, wid: int) -> MWorker:
    w = db.get(MWorker, wid)
    if not w:
        raise HTTPException(404, "Worker not found")
    return w


@router.post("/workers/{wid}/{action}")
def worker_action(wid: int, action: str, body: dict = Body(default={})):
    with SessionLocal() as db:
        w = _get_worker(db, wid)
        if action == "verify":
            w.verified = not w.verified
        elif action in ("suspend", "pause"):
            w.status = "suspended" if action == "suspend" else "paused"
        elif action == "activate":
            w.status = "active"
        elif action == "pin":
            import re
            from app.company.saas import hash_pw
            pin = str(body.get("pin", ""))
            if not re.fullmatch(r"\d{4,6}", pin):
                raise HTTPException(400, "PIN must be 4–6 digits")
            w.pin_hash = hash_pw(pin)
        elif action == "adjust":
            amt = float(body.get("amount") or 0)
            if amt:
                engine._wallet(db, w, amt, "adjust", f"adjust:{w.id}:{now():%Y%m%d%H%M%S}", str(body.get("note") or "Manual adjustment"))
        else:
            raise HTTPException(400, "Unknown action")
        db.commit()
        return {"ok": True}


@router.get("/workers/{wid}/id")
def worker_id_doc(wid: int):
    with SessionLocal() as db:
        w = _get_worker(db, wid)
        p = ID_DIR / (w.id_doc or "-")
        if not w.id_doc or not p.is_file():
            raise HTTPException(404, "No ID uploaded")
        return FileResponse(p, headers={"Cache-Control": "no-store"})


@router.post("/payouts/{tx_id}/paid")
def payout_paid(tx_id: int):
    with SessionLocal() as db:
        t = db.get(MWalletTx, tx_id)
        if not t or t.kind != "payout" or t.status != "pending":
            raise HTTPException(404, "Payout not found")
        t.status = "done"  # the amount was already held from the wallet when requested
        db.commit()
        w = db.get(MWorker, t.worker_id)
        if w:
            engine.notify(w.phone, w.email, "payout sent", f"{engine.money(-t.amount)} has been sent to {w.payout_to}. Thank you!")
        return {"ok": True}


@router.post("/jobs/{jid}/{action}")
def job_action(jid: int, action: str):
    with SessionLocal() as db:
        j = db.get(MJob, jid)
        if not j:
            raise HTTPException(404, "Job not found")
        if action == "cancel" and j.status not in ("done",):
            j.status = "cancelled"
        elif action == "resolve" and j.status == "disputed":
            j.status = "done" if j.done_at else "cancelled"
        elif action == "reopen" and j.status in ("expired", "cancelled", "disputed") and not j.done_at:
            j.status, j.worker_id, j.offered, j.created_at = "open", None, [], now()
        else:
            raise HTTPException(400, "Not possible for this job")
        engine._log(j, f"Owner: {action}")
        db.commit()
        return {"ok": True}


@router.post("/propose")
def propose_now():
    with SessionLocal() as db:
        return {"proposed": engine.propose(db), "sent": engine.send_offers(db)}


@router.post("/opps")
def add_opp(data: dict = Body(...)):
    """Add a real, verified opportunity (partner programme, agency, employer). Earners see it when it matches them."""
    title, url = str(data.get("title", "")).strip()[:160], str(data.get("url", "")).strip()[:400]
    if not title:
        raise HTTPException(400, "Title is required")
    if not url.lower().startswith(("https://", "http://")):
        raise HTTPException(400, "Link must start with https:// or http://")
    clean = lambda k, n: ",".join(x.strip() for x in str(data.get(k, "")).split(",") if x.strip())[:n]  # noqa: E731
    try:
        fee = max(0.0, float(data.get("referral_fee") or 0))
    except (TypeError, ValueError):
        raise HTTPException(400, "Referral fee must be a number")
    kind = str(data.get("kind", "commission"))
    with SessionLocal() as db:
        o = MOpportunity(title=title, org=str(data.get("org", "")).strip()[:120],
                         kind=kind if kind in ("commission", "job", "agency", "course", "gig") else "commission",
                         countries=clean("countries", 200), cities=clean("cities", 300), tags=clean("tags", 300),
                         pay=str(data.get("pay", "")).strip()[:120], details=str(data.get("details", "")).strip()[:2000],
                         url=url, referral_fee=fee)
        db.add(o)
        db.commit()
        return {"ok": True, "id": o.id}


@router.post("/opps/{oid}/toggle")
def toggle_opp(oid: int):
    with SessionLocal() as db:
        o = db.get(MOpportunity, oid)
        if not o:
            raise HTTPException(404, "Not found")
        o.active = not o.active
        db.commit()
        return {"ok": True, "active": o.active}
