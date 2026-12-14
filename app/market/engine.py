"""KaamHub's engine: matching (like Uber dispatch), the job lifecycle, money (commission, wallet, payouts) and the
AI demand engine that creates jobs for local workers from the business database.

Dispatch: every open job is pushed to the 3 best workers at a time — right skill, nearest first, best rated, verified
first. First to accept gets it; offers that sit for 8 minutes move on to the next workers.
"""
from __future__ import annotations

import asyncio
import logging
import math
import secrets
import threading
import time
from datetime import timedelta

import httpx
from sqlalchemy import func

from app.company import channels as ch
from app.company import payments
from app.company.alerts import raise_alert
from app.company.events import emit
from app.company.models import Conversation, LedgerEntry, Suppression
from app.config import get_settings
from app.db import GeoCache, Lead, SessionLocal, kv_get, kv_set, now
from app.market.models import MCategory, MJob, MWalletTx, MWorker

log = logging.getLogger("leadatlas.market")
s = get_settings()
OFFER_TTL = 8 * 60
BATCH = 3
_geo_lock = threading.Lock()
_geo_last = [0.0]


# ───────────────────────── geography ─────────────────────────

def geocode(place: str) -> tuple[float | None, float | None]:
    """'Andheri West, Mumbai' → (lat, lon). OpenStreetMap Nominatim, cached forever, 1 request/second."""
    key = "mk:" + place.strip().lower()
    if len(key) < 6:
        return None, None
    with SessionLocal() as db:
        hit = db.get(GeoCache, key)
        if hit:
            return hit.data.get("lat"), hit.data.get("lon")
    with _geo_lock:
        wait = 1.1 - (time.time() - _geo_last[0])
        if wait > 0:
            time.sleep(wait)
        try:
            r = httpx.get("https://nominatim.openstreetmap.org/search", params={"q": place, "format": "jsonv2", "limit": 1},
                          headers={"User-Agent": s.user_agent, "Accept-Language": "en"}, timeout=15)
            res = r.json() if r.status_code == 200 else []
        except (httpx.HTTPError, ValueError):
            return None, None
        finally:
            _geo_last[0] = time.time()
    lat, lon = (float(res[0]["lat"]), float(res[0]["lon"])) if res else (None, None)
    with SessionLocal() as db:
        db.merge(GeoCache(query=key, data={"lat": lat, "lon": lon}))
        db.commit()
    return lat, lon


def km(a_lat, a_lon, b_lat, b_lon) -> float | None:
    if None in (a_lat, a_lon, b_lat, b_lon):
        return None
    p = math.pi / 180
    h = (math.sin((b_lat - a_lat) * p / 2) ** 2 + math.cos(a_lat * p) * math.cos(b_lat * p) * math.sin((b_lon - a_lon) * p / 2) ** 2)
    return 12742 * math.asin(math.sqrt(h))


# ───────────────────────── notifications ─────────────────────────

def _base() -> str:
    from app.tunnel import public_base
    return public_base()


def notify(phone: str, email: str, subject: str, text: str) -> str:
    """WhatsApp if a gateway is connected, else email. Returns the channel used ('' = shown in the app only)."""
    if phone and ch.whatsapp_ready() and ch.s.whatsapp_provider == "waha":
        try:
            ch.send_whatsapp(phone, text)
            return "whatsapp"
        except ch.ChannelError as e:
            log.info("WhatsApp notify failed: %s", e)
    if email and ch.email_ready():
        try:
            ch.send_email(email, f"{s.market_name}: {subject}", text, internal=True)
            return "email"
        except ch.ChannelError as e:
            log.info("Email notify failed: %s", e)
    return ""


def _log(job: MJob, msg: str) -> None:
    job.log = [*(job.log or [])[-60:], {"at": now().isoformat(timespec="seconds"), "m": msg}]


def money(v: float, cur: str = "") -> str:
    return payments.fmt(v, cur or s.market_currency)


# ───────────────────────── jobs ─────────────────────────

def create_job(db, *, text: str, name: str, phone: str, email: str, area: str, address: str, city: str,
               pay_mode: str = "cash", source: str = "customer", lead_id: int | None = None, status: str = "open",
               parsed: dict | None = None, package: str = "", package_price: float = 0, slot_date: str = "",
               slot: str = "", business_id: int | None = None, discount: float = 0) -> MJob:
    from app.market import ai
    p = parsed or ai.parse_request(db, text)
    cat = db.get(MCategory, p["category"]) or db.get(MCategory, "other")
    area = area or p.get("area", "")
    db.commit()
    lat, lon = geocode(f"{area}, {city}") if area else geocode(city)
    job = MJob(token=secrets.token_urlsafe(16), source=source, lead_id=lead_id, customer_name=name[:120],
               customer_phone=phone[:24], customer_email=email[:200], text=text[:1500], category=cat.slug,
               title=p.get("title") or cat.name, details=p.get("details") or text, city=city[:80], area=area[:200],
               address=address[:400], lat=lat, lon=lon, when_text=p.get("when_text", ""), urgent=bool(p.get("urgent")),
               price_min=cat.price_min, price_max=cat.price_max, currency=s.market_currency, status=status,
               pay_mode=pay_mode if pay_mode in ("cash", "online") else "cash", ai=bool(p.get("ai")),
               package=package[:120], slot_date=slot_date[:10], slot=slot[:20], business_id=business_id,
               discount=round(max(0.0, discount), 2))
    if package_price > 0:
        job.price_min = job.price_max = float(package_price)
    _log(job, "Request received" if source == "customer" else "Offer created by the AI for this business")
    cat.jobs = (cat.jobs or 0) + 1
    db.add(job)
    db.commit()
    emit("cro", "received", f"{s.market_name}: new {cat.name} request in {area or city}", ref=f"mjob:{job.id}")
    return job


def candidates(db, job: MJob, exclude: set[int]) -> list[tuple[MWorker, float | None]]:
    cat = db.get(MCategory, job.category)
    q = db.query(MWorker).filter(MWorker.status == "active", MWorker.available.is_(True))
    if job.business_id:  # booked on a business's own page: only its own team, no commission
        q = q.filter(MWorker.business_id == job.business_id)
    else:
        q = q.filter(MWorker.wallet > s.market_wallet_floor)
    rows = q.all()
    out = []
    for w in rows:
        if w.id in exclude or job.category not in (w.categories or []):
            continue
        d = km(job.lat, job.lon, w.lat, w.lon)
        remote_ok = cat is not None and not cat.onsite and w.remote
        if not remote_ok:
            if d is not None and d > (w.radius_km or 8):
                continue
            if d is None and (w.city or "").strip().lower() != (job.city or "").strip().lower():
                continue
        out.append((w, d))
    rating = lambda w: (w.rating_sum / w.rating_n) if w.rating_n else 4.0  # noqa: E731
    out.sort(key=lambda x: (not x[0].verified, x[1] if x[1] is not None else 50, -rating(x[0]), x[0].jobs_declined))
    return out


def dispatch(db) -> int:
    n = 0
    t = time.time()
    for job in db.query(MJob).filter(MJob.status == "open").order_by(MJob.urgent.desc(), MJob.id).limit(200).all():
        if job.created_at < now() - timedelta(hours=48):
            job.status = "expired"
            _log(job, "No worker accepted within 48 hours")
            db.commit()
            notify(job.customer_phone, job.customer_email, "we couldn't find a worker",
                   f"Sorry — no {job.title} was free near {job.area or job.city} this time. You weren't charged.")
            continue
        offered = job.offered or []
        live = [o for o in offered if t - o["at"] < OFFER_TTL]
        if len(live) >= BATCH:
            continue
        cands = candidates(db, job, {o["w"] for o in offered})[: BATCH - len(live)]
        if not cands:
            if not offered and job.created_at < now() - timedelta(minutes=20):
                raise_alert(db, "client", f"{s.market_name}: no worker for “{job.title}” in {job.area or job.city}",
                            "Supply gap — recruit this skill in this area (Marketplace → Launch kit has the messages).",
                            "info", ref=f"mjob:{job.id}", dedupe=f"gap:{job.category}:{(job.area or job.city).lower()}:{now():%Y%m%d}")
            continue
        for w, d in cands:
            offered.append({"w": w.id, "at": t, "km": round(d, 1) if d is not None else None})
            link = f"{_base()}/hub/w" if _base() else "the KaamHub app"
            notify(w.phone, w.email, f"new job: {job.title}",
                   f"New job near you: {job.package or job.title}{f' ({d:.1f} km)' if d is not None else ''} · {job.area or job.city} · "
                   f"{when_label(job)} · {price_label(job)}.\nFirst to accept gets it: {link}")
            n += 1
        job.offered = offered
        _log(job, f"Offered to {len(cands)} worker(s)")
        db.commit()
    return n


def accept(db, job_id: int, worker: MWorker) -> tuple[bool, str]:
    job = db.get(MJob, job_id)
    if not job or job.status != "open":
        return False, "Someone else took this job."
    if job.category not in (worker.categories or []) or worker.status != "active":
        return False, "This job doesn't match your skills."
    if job.business_id and worker.business_id != job.business_id:
        return False, "This booking is for another team."
    if not job.business_id and worker.wallet <= s.market_wallet_floor:
        return False, f"Please top up your wallet first (you owe {money(-worker.wallet)} commission)."
    won = db.query(MJob).filter(MJob.id == job_id, MJob.status == "open").update(
        {"status": "assigned", "worker_id": worker.id, "assigned_at": now()}, synchronize_session=False)
    db.commit()
    if not won:
        return False, "Someone else took this job."
    db.refresh(job)
    _log(job, f"Accepted by {worker.name}")
    db.commit()
    track = f"{_base()}/hub/j/{job.token}" if _base() else ""
    notify(job.customer_phone, job.customer_email, f"{worker.name} is coming",
           f"Good news! {worker.name} ({worker_rating(worker)}) accepted your request “{job.title}”. "
           f"Phone: +{worker.phone}. {('Track: ' + track) if track else ''}")
    emit("cs", "deliver", f"{s.market_name}: {worker.name} took “{job.title}” in {job.area or job.city}", ref=f"mjob:{job.id}")
    return True, ""


def when_label(job: MJob) -> str:
    from app.market.catalog import SLOTS
    if job.slot_date:
        from datetime import date
        try:
            d = date.fromisoformat(job.slot_date)
            day = "Today" if d == now().date() else "Tomorrow" if (d - now().date()).days == 1 else f"{d:%a %d %b}"
        except ValueError:
            day = job.slot_date
        return f"{day}, {dict(SLOTS).get(job.slot, job.slot)}".strip(", ")
    return job.when_text or "flexible time"


def price_label(job: MJob) -> str:
    if job.price_min == job.price_max and job.price_max:
        return money(job.price_max, job.currency)
    return f"{money(job.price_min, job.currency)}–{money(job.price_max, job.currency)}"


def worker_rating(w: MWorker) -> str:
    return f"★ {w.rating_sum / w.rating_n:.1f} · {w.jobs_done} jobs" if w.rating_n else ("new · ID verified" if w.verified else "new")


def release(db, job: MJob, worker: MWorker, reason: str = "") -> None:
    job.status, job.worker_id, job.assigned_at = "open", None, None
    worker.jobs_declined += 1
    _log(job, f"{worker.name} released the job {reason}".strip())
    db.commit()


def complete(db, job: MJob, worker: MWorker, final_price: float) -> MJob:
    job.price_final = round(max(0.0, final_price), 2)
    job.commission = 0.0 if job.business_id else round(job.price_final * s.market_commission, 2)
    job.status, job.done_at = "done", now()
    worker.jobs_done += 1
    _log(job, f"Completed — {money(job.price_final)}")
    disc = min(job.discount or 0, job.price_final) if not job.business_id else 0
    if job.business_id:  # a business's own customer: they collect it themselves, no commission
        pass
    elif job.pay_mode == "cash":
        _wallet(db, worker, -job.commission, "commission", f"mjob:{job.id}", f"{int(s.market_commission * 100)}% of {money(job.price_final)} — {job.title}")
        _book(db, job)
    else:
        provider = payments.pick(job.currency)
        if provider:
            db.commit()
            try:
                res = payments.create_payment(provider, name=f"{job.title} — {s.market_name}", amount=round(job.price_final - disc, 2),
                                              currency=job.currency, ref=f"mjob:{job.id}",
                                              return_url=f"{_base()}/hub/j/{job.token}" if _base() else "")
                job.pay_provider, job.pay_ref, job.pay_url = provider, res["ref"], res["url"]
            except ch.ChannelError as e:
                log.warning("Job payment link failed: %s", e)
        if not job.pay_url:  # no online payment possible: fall back to paying the worker directly
            job.pay_mode = "cash"
            _wallet(db, worker, -job.commission, "commission", f"mjob:{job.id}", f"commission — {job.title}")
            _book(db, job)
    if disc:  # launch offer: the customer pays less and the platform covers it
        if job.pay_mode == "cash":  # the pro collected less in cash, so we make them whole in their wallet
            _wallet(db, worker, disc, "offer", f"mjob:{job.id}:offer", f"Launch offer on “{job.package or job.title}” — paid by {s.market_name}")
        _book_offer(db, job, disc)  # online: the pro is credited their full share when the (smaller) payment lands
    db.commit()
    track = f"{_base()}/hub/j/{job.token}" if _base() else ""
    due = money(job.price_final - disc) + (f" after your {money(disc)} launch offer" if disc else "")
    notify(job.customer_phone, job.customer_email, "job completed — please rate",
           f"{worker.name} marked “{job.package or job.title}” as done — you pay {due}. "
           f"{'Pay securely and ' if job.pay_url else ''}rate them here: {track}")
    return job


def _wallet(db, w: MWorker, amount: float, kind: str, ref: str, note: str, status: str = "done") -> MWalletTx:
    tx = MWalletTx(worker_id=w.id, amount=round(amount, 2), kind=kind, ref=ref, note=note[:300], status=status)
    if status == "done":
        w.wallet = round((w.wallet or 0) + amount, 2)
    db.add(tx)
    db.commit()
    return tx


def _book(db, job: MJob) -> None:
    from app.company.clients import to_usd
    if db.query(LedgerEntry.id).filter(LedgerEntry.ref == f"mjob:{job.id}").first():
        return
    db.add(LedgerEntry(kind="income", amount=round(to_usd(job.commission, job.currency), 2), source="kaamhub",
                       ref=f"mjob:{job.id}", category=f"{s.market_name} commission",
                       note=f"{job.title} — {money(job.price_final)} job, {money(job.commission)} commission"))
    db.commit()


def _book_offer(db, job: MJob, amount: float) -> None:
    from app.company.clients import to_usd
    if db.query(LedgerEntry.id).filter(LedgerEntry.ref == f"mjob:{job.id}:offer").first():
        return
    db.add(LedgerEntry(kind="expense", amount=round(to_usd(amount, job.currency), 2), source="kaamhub", ref=f"mjob:{job.id}:offer",
                       category="Launch offers", note=f"{money(amount)} off a first booking — {job.package or job.title}"))
    db.commit()


def launch_discount(db, phone: str, price: float) -> float:
    """A customer's first booking gets the launch offer, while the launch budget lasts."""
    if s.market_launch_discount <= 0 or price <= 0:
        return 0.0
    live = ("cancelled", "expired")
    if db.query(MJob.id).filter(MJob.customer_phone == phone, MJob.status.not_in(live)).first():
        return 0.0
    spent = db.query(func.coalesce(func.sum(MJob.discount), 0)).filter(MJob.status.not_in(live)).scalar() or 0
    left = s.market_launch_budget - float(spent)
    return round(max(0.0, min(s.market_launch_discount, price, left)), 2)


def remind(db, cap: int = 30) -> int:
    """'Time for your next pest control?' — repeat services bring customers back without spending on ads."""
    from app.market.catalog import REPEAT
    base = _base()
    if not base:
        return 0
    n = 0
    for job in db.query(MJob).filter(MJob.status == "done", MJob.category.in_(list(REPEAT)), MJob.done_at.is_not(None)) \
            .order_by(MJob.done_at).limit(500):
        if n >= cap:
            break
        if job.done_at > now() - timedelta(days=REPEAT[job.category]) or any(x["m"] == "Reminder sent" for x in job.log or []):
            continue
        again = db.query(MJob.id).filter(MJob.customer_phone == job.customer_phone, MJob.category == job.category,
                                         MJob.id != job.id, MJob.created_at > job.done_at,
                                         MJob.status.not_in(("cancelled", "expired"))).first()
        if again or db.get(Suppression, job.customer_phone) or (job.customer_email and db.get(Suppression, job.customer_email.lower())):
            _log(job, "Reminder sent")  # nothing to send: mark so we never ask again
            db.commit()
            continue
        biz = ""
        if job.business_id:
            from app.market.models import MBusiness
            b = db.get(MBusiness, job.business_id)
            biz = f"?b={b.slug}" if b else ""
        days = REPEAT[job.category]
        gap = f"{days // 30} months" if days >= 60 else f"{days} days"
        used = notify(job.customer_phone, job.customer_email, "time for the next one?",
                      f"Hi {job.customer_name.split()[0] if job.customer_name else 'there'}! It's been about {gap} since your "
                      f"“{job.package or job.title}”. Want to book the next one? Takes 1 minute: {base}/hub/s/{job.category}{biz}\n"
                      f"(Reply STOP and we won't remind you again.)")
        if used:
            _log(job, "Reminder sent")
            db.commit()
            n += 1
    return n


def rate(db, job: MJob, stars: int, review: str) -> None:
    if job.rating or job.status != "done":
        return
    job.rating, job.review = max(1, min(5, stars)), review[:1000]
    w = db.get(MWorker, job.worker_id) if job.worker_id else None
    if w:
        w.rating_sum += job.rating
        w.rating_n += 1
        if w.rating_n >= 5 and w.rating_sum / w.rating_n < 3.0 and w.status == "active":
            w.status = "paused"
            raise_alert(db, "client", f"{s.market_name}: {w.name} paused for low ratings",
                        f"Average {w.rating_sum / w.rating_n:.1f} over {w.rating_n} jobs. Review and reactivate if fair.",
                        "info", notify=True, ref=f"mworker:{w.id}", dedupe=f"lowrate:{w.id}")
    _log(job, f"Rated {job.rating}★")
    db.commit()


def dispute(db, job: MJob, text: str) -> None:
    job.status = "disputed"
    _log(job, "Customer raised a problem")
    db.commit()
    raise_alert(db, "complaint", f"{s.market_name} dispute: {job.title}", f"Customer {job.customer_name} (+{job.customer_phone}) "
                f"wrote: “{text[:800]}”", "urgent", ref=f"mjob:{job.id}", dedupe=f"dispute:{job.id}")


# ───────────────────────── money sync ─────────────────────────

def sync_payments(db) -> int:
    n = 0
    for job in db.query(MJob).filter(MJob.status == "done", MJob.pay_mode == "online", MJob.paid.is_(False),
                                     MJob.pay_ref != "").limit(100):
        if not payments.ready(job.pay_provider):
            continue
        try:
            db.commit()
            st = payments.payment_state(job.pay_provider, job.pay_ref)
        except ch.ChannelError:
            continue
        if st["paid"]:
            job.paid = True
            w = db.get(MWorker, job.worker_id)
            fee = sum(p.get("fee") or 0 for p in st["payments"])
            if w:
                _wallet(db, w, job.price_final - job.commission, "earning", f"mjob:{job.id}",
                        f"{job.title} — paid online, after {int(s.market_commission * 100)}% commission")
            _book(db, job)
            if fee:
                from app.company.clients import to_usd
                db.add(LedgerEntry(kind="expense", amount=round(to_usd(fee, job.currency), 2), source=job.pay_provider,
                                   ref=f"mjob:{job.id}:fee", category="Payment fees", note="KaamHub job payment fee"))
            _log(job, "Paid online")
            db.commit()
            n += 1
    for tx in db.query(MWalletTx).filter(MWalletTx.kind == "topup", MWalletTx.status == "pending", MWalletTx.pay_ref != "").limit(100):
        try:
            db.commit()
            st = payments.payment_state(tx.pay_provider, tx.pay_ref)
        except ch.ChannelError:
            continue
        if st["paid"]:
            w = db.get(MWorker, tx.worker_id)
            tx.status = "done"
            if w:
                w.wallet = round((w.wallet or 0) + tx.amount, 2)
            db.commit()
            n += 1
    return n


def topup_link(db, w: MWorker, amount: float) -> str:
    provider = payments.pick(w.currency)
    if not provider:
        raise ch.ChannelError(f"Please pay {money(amount, w.currency)} by UPI to {s.market_upi} and WhatsApp us the screenshot."
                              if s.market_upi else "Online payment isn't available yet — we'll WhatsApp you how to pay.")
    tx = _wallet(db, w, amount, "topup", "", f"Wallet top-up {money(amount, w.currency)}", status="pending")
    res = payments.create_payment(provider, name=f"{s.market_name} wallet top-up", amount=amount, currency=w.currency,
                                  ref=f"mtop:{tx.id}", return_url=f"{_base()}/hub/w" if _base() else "")
    tx.pay_provider, tx.pay_ref, tx.pay_url, tx.ref = provider, res["ref"], res["url"], f"mtop:{tx.id}"
    db.commit()
    return res["url"]


def request_payout(db, w: MWorker) -> float:
    amt = round(w.wallet or 0, 2)
    if amt < 100 or not w.payout_to:
        return 0.0
    _wallet(db, w, -amt, "payout", f"payout:{w.id}:{int(time.time())}", f"Payout to {w.payout_to}", status="pending")
    w.wallet = round(w.wallet - amt, 2)  # held now; the founder sends it and marks the payout paid
    db.commit()
    raise_alert(db, "payment", f"{s.market_name} payout: send {money(amt, w.currency)} to {w.name}",
                f"Pay to: {w.payout_to} (phone +{w.phone}). Then mark it paid in Marketplace → Payouts.", "money",
                ref=f"mworker:{w.id}", dedupe=f"payout:{w.id}:{int(time.time())}")
    return amt


# ───────────────────────── AI demand engine ─────────────────────────
# Workers on other apps wait for bookings. Here the AI finds businesses that need a local worker's skill and offers
# them a fixed-price package — but only where a matching worker is actually available nearby.

PACKAGES = [
    # (match on lead category, condition, service category, title, details, price)
    (r"restaurant|cafe|café|bakery|food", None, "photographer", "Food photos for your menu & Google",
     "A local food photographer shoots 20 edited photos of your dishes and place — ready for Zomato, Swiggy, Google and Instagram.", 3500),
    (r"restaurant|cafe|café|bakery|food", None, "graphic-design", "A new menu card design",
     "A designer creates a clean, readable menu card (print-ready PDF) with your dishes and prices.", 2500),
    (r"salon|beauty|spa|massage", None, "social-media", "Instagram reels for your salon (4 per month)",
     "A local creator shoots and edits 4 reels a month at your salon to bring in new customers.", 6000),
    (r"real estate|estate|property", None, "photographer", "Professional property photos",
     "A photographer shoots one property (25 edited wide-angle photos) for your listings.", 3000),
    (r".", "no_site", "website", "A simple website for your business",
     "A local web designer builds a mobile-friendly website with your photos, map and WhatsApp button.", 7000),
]


def propose(db, limit: int = 10) -> int:
    """Create AI offers for businesses in the launch city — only where a worker for that service exists."""
    import re as _re
    # city → skills that have an active marketplace pro there
    skills: dict[str, set] = {}
    for cats, wcity in db.query(MWorker.categories, MWorker.city).filter(MWorker.status == "active", MWorker.business_id.is_(None)):
        skills.setdefault((wcity or "").strip().lower(), set()).update(cats or [])
    skills.pop("", None)
    if not skills:
        return 0
    taken = {i for (i,) in db.query(MJob.lead_id).filter(MJob.lead_id.is_not(None))} | \
            {i for (i,) in db.query(Conversation.lead_id)}
    n = 0
    pool = ((city, have, lead) for city, have in skills.items()
            for lead in db.query(Lead).filter(func.lower(Lead.city).contains(city), func.json_array_length(Lead.emails) > 0,
                                              Lead.status == "new").order_by(Lead.score.desc()).limit(300))
    for city, have_skill, lead in pool:
        if n >= limit:
            break
        if lead.id in taken or db.get(Suppression, (lead.emails or [""])[0].lower()):
            continue
        for pat, cond, svc, title, details, price in PACKAGES:
            if svc not in have_skill or not _re.search(pat, lead.category or "", _re.I):
                continue
            if cond == "no_site" and lead.has_website:
                continue
            parsed = {"category": svc, "title": title, "details": details, "when_text": "", "urgent": False, "ai": True}
            job = create_job(db, text=details, name=lead.name, phone=(lead.phones or [""])[0], email=(lead.emails or [""])[0],
                             area=lead.address or lead.city, address=lead.address, city=(lead.city or city).title(),
                             source="ai", lead_id=lead.id, status="proposed", parsed=parsed)
            job.price_min = job.price_max = float(price)
            db.commit()
            n += 1
            break
    return n


def send_offers(db, cap: int = 10) -> int:
    """Email proposed offers (cold, so the normal guardrails apply: business hours, do-not-contact, a small daily cap)."""
    if not ch.email_ready() or not _base():
        return 0
    from app.company.sales import in_business_hours, policy
    st = kv_get(db, "market_offers")
    day = f"{now():%Y-%m-%d}"
    sent = st.get(day, 0)
    pol = policy()
    n = 0
    for job in db.query(MJob).filter(MJob.status == "proposed", MJob.source == "ai").order_by(MJob.id).limit(50):
        if sent + n >= cap:
            break
        if any(x["m"].startswith("Offer emailed") for x in job.log or []):
            continue
        lead = db.get(Lead, job.lead_id) if job.lead_id else None
        if not lead or not in_business_hours(lead, pol) or db.get(Suppression, job.customer_email.lower()):
            continue
        try:
            ch.send_email(job.customer_email, f"{job.title} — {money(job.price_max)}, done by a local pro",
                          f"Hi {lead.name} team,\n\n{job.details}\n\nFixed price: {money(job.price_max)} — you pay the "
                          f"professional after the work is done. Book in one click:\n{_base()}/hub/o/{job.token}\n\n"
                          f"{s.market_name} connects local businesses with verified local professionals in {s.market_city}.")
            _log(job, "Offer emailed")
            n += 1
        except ch.ChannelError as e:
            log.warning("Offer email failed: %s", e)
            if e.fatal:
                break
        db.commit()
    st[day] = sent + n
    kv_set(db, "market_offers", {day: st[day]})
    return n


# ───────────────────────── loop ─────────────────────────

def tick() -> dict:
    res = {}
    with SessionLocal() as db:
        res["offers"] = dispatch(db)
        if payments.ready():
            res["paid"] = sync_payments(db)
            st0 = kv_get(db, "market_loop")
            if time.time() - st0.get("biz_at", 0) > 300:
                from app.market import biz
                res["biz"] = biz.sync_all(db)
                from app.market import earn
                res["earn_premium"] = earn.sync_all(db)
                kv_set(db, "market_loop", {**st0, "biz_at": time.time()})
        st = kv_get(db, "market_loop")
        if time.time() - st.get("propose_at", 0) > 3600:
            res["proposed"] = propose(db)
            res["offers_sent"] = send_offers(db)
            res["reminders"] = remind(db)
            from app.market import pitch
            res["biz_pitched"] = pitch.step(db)
            from app.market import earn
            res["earn_nudged"] = earn.nudge(db)
            kv_set(db, "market_loop", {**st, "propose_at": time.time()})
    return res


async def run_forever() -> None:
    from app.market import ai
    with SessionLocal() as db:
        ai.seed(db)
    await asyncio.sleep(15)
    while True:
        try:
            res = await asyncio.to_thread(tick)
            if any(res.values()):
                log.info("KaamHub: %s", res)
        except Exception:  # noqa: BLE001
            log.exception("KaamHub tick failed")
        await asyncio.sleep(20)


def stats(db) -> dict:
    by = dict(db.query(MJob.status, func.count(MJob.id)).group_by(MJob.status).all())
    gmv = db.query(func.coalesce(func.sum(MJob.price_final), 0)).filter(MJob.status == "done").scalar() or 0
    com = db.query(func.coalesce(func.sum(MJob.commission), 0)).filter(MJob.status == "done").scalar() or 0
    return {"workers": db.query(func.count(MWorker.id)).scalar() or 0,
            "active": db.query(func.count(MWorker.id)).filter(MWorker.status == "active").scalar() or 0,
            "verified": db.query(func.count(MWorker.id)).filter(MWorker.verified.is_(True)).scalar() or 0,
            "jobs": by, "gmv": float(gmv), "commission": float(com), "currency": s.market_currency,
            "categories": db.query(func.count(MCategory.slug)).scalar() or 0,
            "owed": float(db.query(func.coalesce(func.sum(MWorker.wallet), 0)).filter(MWorker.wallet < 0).scalar() or 0),
            "payable": float(db.query(func.coalesce(func.sum(MWorker.wallet), 0)).filter(MWorker.wallet > 0).scalar() or 0)}
