"""KaamHub for Business: service companies (cleaning, AC, salons, repair shops, tutoring centres…) pay a monthly plan to run
their bookings and staff here: their own booking page, a staff app, auto-assignment to their team, WhatsApp alerts.

Bookings from their own page: 0% commission (they pay the plan). Marketplace jobs their staff take: normal commission.
"""
from __future__ import annotations

import asyncio
import hmac
import logging
import re
import secrets
import time
from datetime import timedelta
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func

from app.company import channels as ch
from app.company import payments
from app.company.alerts import raise_alert
from app.company.saas import _sign, check_pw, hash_pw
from app.config import get_settings
from app.db import SessionLocal, now
from app.market import engine
from app.market.catalog import CITIES
from app.market.models import MBusiness, MCategory, MJob, MWorker
from app.market.ui import E, icon, shell, tint
from app.market.web import STATUS, _limited, _same_origin, _secure, phone_norm
from app.tunnel import public_base

log = logging.getLogger("leadatlas.market.biz")
s = get_settings()
router = APIRouter(prefix="/hub", include_in_schema=False)
COOKIE = "kh_b"
TRIAL_DAYS = 14
TRIAL_STAFF = 5
PLANS = {"starter": {"name": "Starter", "INR": 999, "USD": 15, "staff": 5},
         "growth": {"name": "Growth", "INR": 2499, "USD": 39, "staff": 25}}


# ───────────────────────── plan & auth ─────────────────────────

def active(b: MBusiness) -> bool:
    if b.plan in PLANS and (not b.paid_until or b.paid_until > now() - timedelta(days=3)):
        return True
    return b.plan == "trial" and bool(b.trial_ends_at) and b.trial_ends_at > now()


def staff_limit(b: MBusiness) -> int:
    return PLANS[b.plan]["staff"] if b.plan in PLANS else TRIAL_STAFF


def plan_price(plan: str) -> str:
    return payments.fmt(PLANS[plan]["INR"], "INR")


def _token(bid: int) -> str:
    exp = int(time.time()) + 30 * 86400
    return f"{bid}.{exp}.{_sign(f'b:{bid}.{exp}')}"


def current(request: Request) -> int | None:
    p = request.cookies.get(COOKIE, "").split(".")
    if len(p) != 3 or not p[1].isdigit() or int(p[1]) < time.time() or not hmac.compare_digest(_sign(f"b:{p[0]}.{p[1]}"), p[2]):
        return None
    return int(p[0])


def csrf(bid: int) -> str:
    return _sign(f"bcsrf:{bid}")[:32]


def _ok(request: Request, token: str) -> int | None:
    bid = current(request)
    return bid if bid and _same_origin(request) and hmac.compare_digest(token or "", csrf(bid)) else None


def _go(request: Request, bid: int, to: str = "/hub/biz") -> RedirectResponse:
    r = RedirectResponse(to, 303)
    r.set_cookie(COOKIE, _token(bid), max_age=30 * 86400, httponly=True, samesite="lax", secure=_secure(request))
    return r


def _slug(db, name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "business"
    slug, i = base, 2
    while db.query(MBusiness.id).filter(MBusiness.slug == slug).first():
        slug, i = f"{base}-{i}", i + 1
    return slug


def booking_link(b: MBusiness) -> str:
    return f"{public_base() or ''}/hub/b/{b.slug}"


def notify_owner(b: MBusiness, job: MJob) -> None:
    engine.notify(b.phone, b.email, f"new booking: {job.package or job.title}",
                  f"New booking on your {s.market_name} page: {job.package or job.title} for {job.customer_name} "
                  f"(+{job.customer_phone}) · {engine.when_label(job)} · {job.area}, {job.city} · {engine.price_label(job)}.\n"
                  f"Your team has been notified. Manage it: {public_base() or ''}/hub/biz")


# ───────────────────────── public pages ─────────────────────────

@router.get("/business", response_class=HTMLResponse)
def landing(request: Request):
    plans = "".join(f"""<div class="card sh"><b style="font-size:18px">{p['name']}</b><div class="price" style="font-size:34px;margin:8px 0">{plan_price(k)}<small>/month</small></div>
<p class="muted small">Up to {p['staff']} staff · unlimited bookings · 0% commission on your own customers</p>
<a class="btn block {'ink' if k == 'starter' else ''}" href="/hub/biz/signup?plan={k}">Start 14-day free trial</a></div>""" for k, p in PLANS.items())
    body = f"""<section class="hero"><div><span class="pill brand">{E(s.market_name)} for Business</span>
<h1 style="margin-top:14px">Run your service business from your phone</h1>
<p class="lead">Your own booking page, a job app for every staff member, automatic job assignment and WhatsApp alerts — for cleaning companies,
AC &amp; appliance services, salons, pest control, repair shops, tutoring centres and every local service business in India.</p>
<div class="flex"><a class="btn" href="/hub/biz/signup">Start free — 14 days</a><a class="btn ghost" href="/hub/biz/login">Log in</a></div>
<p class="muted small" style="margin-top:10px">No card needed for the trial. Set up in 3 minutes.</p></div>
<div class="card sh"><div class="sum"><h3>What you get</h3>
<div class="line"><span>📅 Booking page with your services &amp; prices</span><span>✓</span></div>
<div class="line"><span>📲 Staff app — accept, start, complete jobs</span><span>✓</span></div>
<div class="line"><span>⚡ Nearest free staff member gets each job</span><span>✓</span></div>
<div class="line"><span>💬 WhatsApp / email alerts for you &amp; customers</span><span>✓</span></div>
<div class="line"><span>⭐ Customer ratings for every job</span><span>✓</span></div>
<div class="line"><span>➕ Extra jobs from the {E(s.market_name)} marketplace</span><span>✓</span></div></div></div></section>
<section class="sec"><h2>Simple pricing</h2><div class="grid2">{plans}</div>
<p class="muted small">Marketplace jobs your staff take from {E(s.market_name)} customers carry the normal {int(s.market_commission * 100)}% commission. Cancel any time.</p></section>
<section class="sec"><h2>How it works</h2><div class="steps">
<div class="card"><div class="n">1</div><h3>Create your business</h3><p class="muted">Write your services in your own words — we build your menu with prices.</p></div>
<div class="card"><div class="n">2</div><h3>Add your staff</h3><p class="muted">Each gets a login on their phone. No app store needed.</p></div>
<div class="card"><div class="n">3</div><h3>Share your link</h3><p class="muted">On WhatsApp, Instagram, Google. Bookings go straight to your team.</p></div></div></section>"""
    return shell(request, body, title=f"{s.market_name} for Business — booking page & staff app for service businesses", tab="biz")


@router.get("/b/{slug}", response_class=HTMLResponse)
def storefront(request: Request, slug: str):
    with SessionLocal() as db:
        b = db.query(MBusiness).filter(MBusiness.slug == slug).first()
        if not b:
            return shell(request, "<h1 style='margin-top:30px'>Business not found</h1><p><a href='/hub'>Book any service →</a></p>")
        cats = db.query(MCategory).filter(MCategory.slug.in_(b.categories or ["-"])).all()
        team = db.query(func.count(MWorker.id)).filter(MWorker.business_id == b.id, MWorker.status == "active").scalar() or 0
        rated = db.query(func.avg(MJob.rating), func.count(MJob.rating)).filter(MJob.business_id == b.id, MJob.rating.is_not(None)).first()
        on = active(b)
    from app.market.ui import stars
    from app.market.web import _svc_card
    tiles = "".join(_svc_card(c, {}, b.slug) for c in cats)
    closed = "" if on else "<div class='note bad'>Online booking is paused for this business right now. Please call them directly.</div>"
    body = f"""<div class="card sh" style="margin-top:22px;padding:26px"><div class="pro"><span class="av" style="width:68px;height:68px;font-size:26px;
background:linear-gradient(135deg,#FF7A3D,#E2440A)">{E(b.name[:1].upper())}</span><div><h1 style="margin:0;font-size:clamp(26px,4vw,38px)">{E(b.name)}</h1>
<div class="flex" style="margin-top:4px">{stars(float(rated[0] or 0), int(rated[1] or 0))}<span class="pill">📍 {E(b.city)}</span>
{f"<span class='pill ok'>{team} professionals</span>" if team else ""}</div></div></div>
{f"<p style='color:var(--ink2);margin:14px 0 0'>{E(b.about)}</p>" if b.about else ""}</div>{closed}
<section class="sec tight"><h2>Book a service</h2><div class="grid3">{tiles if on else ''}</div></section>
<p class="muted small">Booking powered by <a href="/hub">{E(s.market_name)}</a> · pay after the service.</p>"""
    return shell(request, body, title=f"{b.name} — book online", desc=b.about or f"Book {b.name} online in {b.city}.")


# ───────────────────────── signup / login ─────────────────────────

def _signup_form(request: Request, err: str = "", v: dict | None = None) -> HTMLResponse:
    v = v or {}
    g = lambda k: E(str(v.get(k, "")))  # noqa: E731
    cities = "".join(f"<option {'selected' if c == v.get('city') else ''}>{E(c)}</option>" for c in CITIES)
    body = f"""<div class="auth" style="max-width:560px"><div class="card sh"><h2>Create your business</h2><p class="muted">14 days free · no card needed</p>
<form method="post" action="/hub/biz/signup">{f'<div class="note bad">{E(err)}</div>' if err else ''}
<label class="f">Business name</label><input class="i" name="name" required maxlength="120" value="{g('name')}" placeholder="e.g. Sparkle Home Services">
<label class="f">What services do you offer? <small>· in your own words</small></label>
<textarea class="i" name="services" required maxlength="1000" placeholder="e.g. Home deep cleaning, sofa cleaning, pest control">{g('services')}</textarea>
<label class="f">One line about you <small>· shown on your booking page</small></label><input class="i" name="about" maxlength="300" value="{g('about')}"
placeholder="e.g. Trained, uniformed staff. 8 years in Pune. 2,000+ homes cleaned.">
<div class="row2"><div><label class="f">City</label><select class="i" name="city">{cities}</select></div>
<div><label class="f">Your name</label><input class="i" name="owner" required maxlength="120" value="{g('owner')}"></div></div>
<div class="row2"><div><label class="f">Mobile (WhatsApp)</label><input class="i" name="phone" required inputmode="tel" maxlength="20" value="{g('phone')}"></div>
<div><label class="f">Email</label><input class="i" name="email" type="email" required maxlength="200" value="{g('email')}"></div></div>
<label class="f">Password <small>· 8+ characters</small></label><input class="i" name="password" type="password" required minlength="8" maxlength="200">
<button class="btn block" style="margin-top:18px">Start free trial</button></form>
<p class="muted small center">Have an account? <a href="/hub/biz/login">Log in</a></p></div></div>"""
    return shell(request, body, title=f"Create your business — {s.market_name}", tab="biz", search=False)


@router.get("/biz/signup", response_class=HTMLResponse)
def signup_page(request: Request):
    return _signup_form(request)


@router.post("/biz/signup")
async def signup(request: Request, name: str = Form(...), services: str = Form(...), city: str = Form(""), owner: str = Form(...),
                 phone: str = Form(...), email: str = Form(...), password: str = Form(...), about: str = Form("")):
    v = {"name": name, "services": services, "city": city, "owner": owner, "phone": phone, "email": email, "about": about}
    if not _same_origin(request):
        return RedirectResponse("/hub/biz/signup", 303)
    if _limited(request, "bizsignup", 5, 3600):
        return _signup_form(request, "Too many sign-ups from here — please try again later.", v)
    email = email.strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", email):
        return _signup_form(request, "Please enter a valid email.", v)
    if len(password) < 8:
        return _signup_form(request, "Password must be at least 8 characters.", v)
    ph = phone_norm(phone)
    if not ph:
        return _signup_form(request, "Please enter a valid mobile number.", v)

    def work() -> int | str:
        from app.market import ai
        with SessionLocal() as db:
            if db.query(MBusiness.id).filter(MBusiness.email == email).first():
                return "An account with this email already exists — please log in."
            cats = [c for c in ai.parse_skills(db, services) if c != "other"] or ["other"]
            b = MBusiness(slug=_slug(db, name), name=name.strip()[:120], owner=owner.strip()[:120], email=email, phone=ph,
                          pw_hash=hash_pw(password), city=city if city in CITIES else s.market_city, about=about.strip()[:300],
                          categories=cats, plan="trial", trial_ends_at=now() + timedelta(days=TRIAL_DAYS))
            db.add(b)
            db.commit()
            raise_alert(db, "client", f"{s.market_name} Business trial: {b.name} ({b.city})",
                        f"{b.owner} · +{b.phone} · {b.email} · services: {services[:200]}", "info", ref=f"mbiz:{b.id}",
                        dedupe=f"biz-new:{b.id}")
            return b.id
    res = await asyncio.to_thread(work)
    if isinstance(res, str):
        return _signup_form(request, res, v)
    return _go(request, res, "/hub/biz?msg=" + quote("Welcome! Add your staff, then share your booking link."))


@router.get("/biz/login", response_class=HTMLResponse)
def login_page(request: Request, err: str = ""):
    body = f"""<div class="auth"><div class="card sh"><h2>Business login</h2>
<form method="post" action="/hub/biz/login">{'<div class="note bad">Wrong email or password.</div>' if err else ''}
<label class="f">Email</label><input class="i" name="email" type="email" required><label class="f">Password</label>
<input class="i" name="password" type="password" required><button class="btn block" style="margin-top:16px">Log in</button></form>
<p class="muted small">Staff? Log in at <a href="/hub/login">Pro login</a> with your phone and PIN.</p>
<p class="small">New? <a href="/hub/biz/signup">Create your business →</a></p></div></div>"""
    return shell(request, body, title=f"Business login — {s.market_name}", tab="biz", search=False)


@router.post("/biz/login")
def login(request: Request, email: str = Form(...), password: str = Form(...)):
    if _limited(request, "bizlogin", 10, 900):
        return RedirectResponse("/hub/biz/login?err=1", 303)
    with SessionLocal() as db:
        b = db.query(MBusiness).filter(MBusiness.email == email.strip().lower()).first()
        if not b or not check_pw(password, b.pw_hash):
            return RedirectResponse("/hub/biz/login?err=1", 303)
        return _go(request, b.id)


# ───────────────────────── dashboard ─────────────────────────

@router.get("/biz", response_class=HTMLResponse)
def dashboard(request: Request, msg: str = "", err: str = ""):
    bid = current(request)
    if not bid:
        return RedirectResponse("/hub/biz/login", 303)
    with SessionLocal() as db:
        b = db.get(MBusiness, bid)
        if not b:
            return RedirectResponse("/hub/biz/login", 303)
        tok = csrf(b.id)
        hid = f"<input type='hidden' name='csrf' value='{tok}'>"
        staff = db.query(MWorker).filter(MWorker.business_id == b.id).order_by(MWorker.name).all()
        jobs = db.query(MJob).filter(MJob.business_id == b.id).order_by(MJob.id.desc()).limit(100).all()
        cats = db.query(MCategory).filter(MCategory.slug.in_(b.categories or ["-"])).all()
        month = now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        m_jobs = [j for j in jobs if j.created_at >= month]
        revenue = sum(j.price_final for j in m_jobs if j.status == "done")
        on = active(b)
        if b.plan == "trial":
            left = max(0, (b.trial_ends_at - now()).days) if b.trial_ends_at else 0
            plan = (f"<span class='pill warn'>Free trial · {left} days left</span>" if on else "<span class='pill bad'>Trial ended — choose a plan</span>")
        elif b.plan in PLANS:
            plan = f"<span class='pill ok'>{PLANS[b.plan]['name']} plan</span>"
        else:
            plan = "<span class='pill bad'>No active plan</span>"
        link = booking_link(b)
        staff_opts = "".join(f"<option value='{w.id}'>{E(w.name)}</option>" for w in staff if w.status == "active")
        rows = []
        for j in jobs:
            who = next((w.name for w in staff if w.id == j.worker_id), "—")
            act = ""
            if j.status in ("open", "assigned") and staff_opts:
                act = (f"<form method='post' action='/hub/biz/jobs/{j.id}/assign' class='flex'>{hid}<select class='i' name='worker_id' "
                       f"style='padding:6px;max-width:150px'>{staff_opts}</select><button class='btn ghost sm'>Assign</button></form>")
            if j.status in ("open", "assigned"):
                act += f"<form method='post' action='/hub/biz/jobs/{j.id}/cancel' style='margin-top:4px'>{hid}<button class='btn ghost sm'>Cancel</button></form>"
            rows.append(f"<tr><td><b>{icon(j.category)} {E(j.package or j.title)}</b><div class='muted small'>#{j.id} · {E(engine.when_label(j))}</div></td>"
                        f"<td>{E(j.customer_name)}<div class='muted small'>+{E(j.customer_phone)} · {E(j.area)}</div></td><td>{E(who)}</td>"
                        f"<td>{engine.money(j.price_final or j.price_max)}{(' · ' + '★' * j.rating) if j.rating else ''}</td>"
                        f"<td><span class='pill {STATUS.get(j.status, ('', ''))[1]}'>{E(STATUS.get(j.status, (j.status,))[0])}</span></td><td>{act}</td></tr>")
        staff_rows = "".join(
            f"<tr><td><b>{E(w.name)}</b><div class='muted small'>+{E(w.phone)} · {E(w.area)}</div></td><td>{w.jobs_done}</td>"
            f"<td>{(f'★ {w.rating_sum / w.rating_n:.1f}') if w.rating_n else '—'}</td>"
            f"<td><span class='pill {'ok' if w.status == 'active' else 'warn'}'>{'Active' if w.status == 'active' else 'Paused'}</span>{'' if w.available else ' <span class=pill>offline</span>'}</td>"
            f"<td><form method='post' action='/hub/biz/staff/{w.id}/toggle'>{hid}<button class='btn ghost sm'>{'Pause' if w.status == 'active' else 'Activate'}</button></form></td></tr>"
            for w in staff)
        plans = "".join(
            f"<div class='card'><b>{p['name']}</b> — {plan_price(k)}/month · up to {p['staff']} staff"
            + ("<span class='pill ok' style='margin-left:8px'>current</span>" if b.plan == k and b.sub_status == "active" else
               f"<form method='post' action='/hub/biz/billing' style='margin-top:10px'>{hid}<input type='hidden' name='plan' value='{k}'>"
               f"<button class='btn sm'>Choose {p['name']}</button></form>") + "</div>" for k, p in PLANS.items())
        svc_tiles = "".join(f"<span class='pill' style='background:{tint(c.group)}'>{icon(c.slug)} {E(c.name)}</span>" for c in cats)
        wa = quote(f"Book {b.name} online — pick a service and time slot, pay after the service: {link}")
        body = f"""<div class="flex between" style="margin:22px 0 10px"><div><h1 style="margin:0;font-size:clamp(26px,4vw,36px)">{E(b.name)}</h1>
<div class="flex" style="margin-top:6px">{plan}<span class="pill">📍 {E(b.city)}</span></div></div>
<form method="post" action="/hub/biz/logout">{hid}<button class="btn ghost sm">Log out</button></form></div>
{f'<div class="note ok">{E(msg)}</div>' if msg else ''}{f'<div class="note bad">{E(err)}</div>' if err else ''}
<div class="card sh"><b>Your booking link</b><div class="flex" style="margin-top:8px"><input class="i grow" value="{E(link)}" readonly aria-label="Booking link">
<a class="btn sm" href="/hub/b/{E(b.slug)}" target="_blank" rel="noopener">Open</a><a class="btn ghost sm" href="https://wa.me/?text={wa}" target="_blank" rel="noopener">Share on WhatsApp</a></div>
<p class="muted small">Put it in your WhatsApp status, Instagram bio and Google Business profile. Bookings go to your staff with 0% commission.</p></div>
<div class="kpis" style="margin-top:14px"><div class="card"><b>{len(m_jobs)}</b><span class="muted small">bookings this month</span></div>
<div class="card"><b>{sum(1 for j in m_jobs if j.status == 'done')}</b><span class="muted small">completed</span></div>
<div class="card"><b>{engine.money(revenue)}</b><span class="muted small">revenue this month</span></div>
<div class="card"><b>{len(staff)}/{staff_limit(b)}</b><span class="muted small">staff</span></div></div>
<section class="sec tight"><h2>Bookings</h2><div class="card" style="overflow:auto">{f"<table class='t'><thead><tr><th>Service</th><th>Customer</th><th>Staff</th><th>Amount</th><th>Status</th><th></th></tr></thead><tbody>{''.join(rows)}</tbody></table>" if rows else "<p class='muted'>No bookings yet — share your link to get the first one.</p>"}</div></section>
<div class="grid2"><section><h2>Staff</h2><div class="card">{f"<table class='t'><thead><tr><th>Name</th><th>Jobs</th><th>Rating</th><th>Status</th><th></th></tr></thead><tbody>{staff_rows}</tbody></table>" if staff_rows else "<p class='muted'>Add your first staff member — they get jobs on their phone.</p>"}
<form method="post" action="/hub/biz/staff" style="margin-top:14px">{hid}<b>Add staff</b><div class="row2"><div><label class="f">Name</label><input class="i" name="name" required maxlength="120"></div>
<div><label class="f">Mobile (WhatsApp)</label><input class="i" name="phone" required maxlength="20" inputmode="tel"></div></div>
<div class="row2"><div><label class="f">Area they cover</label><input class="i" name="area" required maxlength="160"></div>
<div><label class="f">Login PIN (4–6 digits)</label><input class="i" name="pin" required pattern="[0-9]{{4,6}}" maxlength="6" inputmode="numeric"></div></div>
<label class="f">Skills <small>· leave empty for all your services</small></label><input class="i" name="skills" maxlength="500">
<button class="btn sm" style="margin-top:12px">Add staff</button><p class="muted small">They log in at /hub/login with their phone and this PIN.</p></form></div></section>
<section><h2>Services</h2><div class="card"><div class="flex">{svc_tiles}</div>
<form method="post" action="/hub/biz/services" style="margin-top:12px">{hid}<label class="f">Change services <small>· in your own words</small></label>
<textarea class="i" name="services" maxlength="1000" required>{E(', '.join(c.name for c in cats))}</textarea><label class="f">About line</label>
<input class="i" name="about" maxlength="300" value="{E(b.about)}"><button class="btn ghost sm" style="margin-top:10px">Save</button></form></div>
<h2 style="margin-top:22px">Plan &amp; billing</h2>{plans}
{f"<form method='post' action='/hub/biz/billing/cancel'>{hid}<button class='btn ghost sm'>Cancel subscription</button></form>" if b.plan in PLANS and b.sub_status == 'active' else ''}
<p class="muted small">Billed monthly via Razorpay (UPI, cards). Cancel any time.</p></section></div>"""
        return shell(request, body, title=f"{b.name} — {s.market_name} Business", tab="biz", search=False)


def _back(msg: str = "", err: str = "") -> RedirectResponse:
    return RedirectResponse("/hub/biz?" + urlencode({"msg": msg, "err": err}), 303)


@router.post("/biz/logout")
def logout(request: Request, csrf_: str = Form("", alias="csrf")):
    r = RedirectResponse("/hub/business", 303)
    r.delete_cookie(COOKIE)
    return r


@router.post("/biz/staff")
async def add_staff(request: Request, csrf_: str = Form("", alias="csrf"), name: str = Form(...), phone: str = Form(...),
                    area: str = Form(...), pin: str = Form(...), skills: str = Form("")):
    bid = _ok(request, csrf_)
    if not bid:
        return RedirectResponse("/hub/biz/login", 303)
    ph = phone_norm(phone)
    if not ph or not re.fullmatch(r"\d{4,6}", pin):
        return _back(err="Check the mobile number and use a 4–6 digit PIN.")
    with SessionLocal() as db:
        b = db.get(MBusiness, bid)
        n = db.query(func.count(MWorker.id)).filter(MWorker.business_id == bid).scalar() or 0
        if n >= staff_limit(b):
            return _back(err=f"Your plan allows {staff_limit(b)} staff — upgrade below to add more.")
        cats = list(b.categories or [])
        city, biz_name = b.city, b.name
        names = ", ".join(c.name for c in db.query(MCategory).filter(MCategory.slug.in_(cats)))
    from app.market.web import create_worker
    res = await asyncio.to_thread(create_worker, name=name, phone=ph, skills=skills.strip() or names, city=city, area=area,
                                  pin=pin, radius=15, business_id=bid)
    if isinstance(res, str):
        return _back(err=res)
    if not skills.strip():  # all the business's services, exactly
        with SessionLocal() as db:
            db.get(MWorker, res).categories = cats
            db.commit()
    engine.notify(ph, "", "you're on the team", f"Namaste {name.split()[0]}! {biz_name} added you to their team on {s.market_name}. "
                  f"You'll get your jobs here — log in with this number and the PIN they gave you: {public_base() or ''}/hub/login")
    return _back(msg=f"{name} added. They can log in at /hub/login with their phone and PIN.")


@router.post("/biz/staff/{wid}/toggle")
def toggle_staff(request: Request, wid: int, csrf_: str = Form("", alias="csrf")):
    bid = _ok(request, csrf_)
    if not bid:
        return RedirectResponse("/hub/biz/login", 303)
    with SessionLocal() as db:
        w = db.get(MWorker, wid)
        if w and w.business_id == bid:
            w.status = "paused" if w.status == "active" else "active"
            db.commit()
    return _back()


def assign(db, job: MJob, w: MWorker) -> None:
    prev = db.get(MWorker, job.worker_id) if job.worker_id and job.worker_id != w.id else None
    job.status, job.worker_id, job.assigned_at = "assigned", w.id, now()
    engine._log(job, f"Assigned to {w.name} by the business")
    db.commit()
    if prev:
        engine.notify(prev.phone, prev.email, "job reassigned", f"“{job.package or job.title}” was moved to a colleague.")
    engine.notify(w.phone, w.email, f"new job: {job.package or job.title}",
                  f"You've been assigned: {job.package or job.title} · {engine.when_label(job)} · {job.customer_name} +{job.customer_phone} · "
                  f"{job.address or job.area}, {job.city}. Details: {public_base() or ''}/hub/w")
    engine.notify(job.customer_phone, job.customer_email, f"{w.name} is your pro",
                  f"{w.name} will do your “{job.package or job.title}” ({engine.when_label(job)}). Phone: +{w.phone}.")


@router.post("/biz/jobs/{jid}/{action}")
def job_action(request: Request, jid: int, action: str, csrf_: str = Form("", alias="csrf"), worker_id: int = Form(0)):
    bid = _ok(request, csrf_)
    if not bid:
        return RedirectResponse("/hub/biz/login", 303)
    with SessionLocal() as db:
        job = db.get(MJob, jid)
        if not job or job.business_id != bid or job.status not in ("open", "assigned"):
            return _back(err="This booking can't be changed now.")
        if action == "assign":
            w = db.get(MWorker, worker_id)
            if not w or w.business_id != bid:
                return _back(err="Pick one of your staff.")
            assign(db, job, w)
            return _back(msg=f"Assigned to {w.name}.")
        if action == "cancel":
            job.status = "cancelled"
            engine._log(job, "Cancelled by the business")
            db.commit()
            engine.notify(job.customer_phone, job.customer_email, "booking cancelled",
                          f"Sorry — your booking “{job.package or job.title}” was cancelled by the provider. You weren't charged.")
            return _back(msg="Booking cancelled and the customer was told.")
    return _back()


@router.post("/biz/services")
async def services(request: Request, csrf_: str = Form("", alias="csrf"), services: str = Form(...), about: str = Form("")):
    bid = _ok(request, csrf_)
    if not bid:
        return RedirectResponse("/hub/biz/login", 303)

    def work():
        from app.market import ai
        with SessionLocal() as db:
            b = db.get(MBusiness, bid)
            b.categories = [c for c in ai.parse_skills(db, services) if c != "other"] or b.categories
            b.about = about.strip()[:300]
            db.commit()
    await asyncio.to_thread(work)
    return _back(msg="Services updated.")


# ───────────────────────── billing ─────────────────────────

@router.post("/biz/billing")
async def billing(request: Request, csrf_: str = Form("", alias="csrf"), plan: str = Form(...)):
    bid = _ok(request, csrf_)
    if not bid or plan not in PLANS:
        return RedirectResponse("/hub/biz/login", 303)
    provider = payments.pick("INR")
    if not provider:
        return _back(err="Online payment isn't connected yet — WhatsApp us and we'll activate your plan by UPI.")

    def work() -> str:
        base = public_base() or str(request.base_url).rstrip("/")
        res = payments.create_subscription(provider, name=f"{s.market_name} Business {PLANS[plan]['name']}", setup=0,
                                           monthly=PLANS[plan]["INR"], currency="INR", ref=f"mbiz:{bid}",
                                           return_url=f"{base}/hub/biz/billing/return")
        with SessionLocal() as db:
            b = db.get(MBusiness, bid)
            b.provider, b.pay_ref, b.pay_url, b.pending_plan = provider, res["ref"], res["url"], plan
            db.commit()
        return res["url"]
    try:
        return RedirectResponse(await asyncio.to_thread(work), 303)
    except ch.ChannelError as e:
        log.warning("Business checkout failed: %s", e)
        return _back(err="Checkout is unavailable right now — please try again in a minute.")


@router.get("/biz/billing/return")
async def billing_return(request: Request):
    bid = current(request)
    if bid:
        def work():
            with SessionLocal() as db:
                sync_business(db, db.get(MBusiness, bid))
        try:
            await asyncio.to_thread(work)
        except ch.ChannelError:
            pass
    return _back(msg="Thanks! Your plan activates as soon as the payment is confirmed (usually seconds).")


@router.post("/biz/billing/cancel")
async def billing_cancel(request: Request, csrf_: str = Form("", alias="csrf")):
    bid = _ok(request, csrf_)
    if not bid:
        return RedirectResponse("/hub/biz/login", 303)

    def work():
        with SessionLocal() as db:
            b = db.get(MBusiness, bid)
            end = payments.cancel_subscription(b.provider, b.pay_ref) if b.pay_ref else None
            b.sub_status, b.paid_until = "cancelling", end or b.paid_until
            db.commit()
            raise_alert(db, "cancel", f"{s.market_name} Business cancelling: {b.name}", f"Plan {b.plan}", "money",
                        ref=f"mbiz:{b.id}", dedupe=f"biz-cancel:{b.id}:{now():%Y%m}")
    try:
        await asyncio.to_thread(work)
    except ch.ChannelError as e:
        return _back(err=f"Couldn't cancel automatically ({e}). WhatsApp us and we'll do it.")
    return _back(msg="Cancelled. You keep access until the end of the paid month.")


def sync_business(db, b: MBusiness) -> str:
    if not b or not b.pay_ref or not payments.ready(b.provider):
        return ""
    db.commit()
    st = payments.subscription_state(b.provider, b.pay_ref)
    b.pay_ref = st["ref"]
    changed = ""
    if st["status"] in ("active", "past_due"):
        if b.plan != (b.pending_plan or b.plan) or b.sub_status not in ("active", "cancelling"):
            b.plan, b.sub_status, changed = b.pending_plan or b.plan, "active", "activated"
            raise_alert(db, "payment", f"New {s.market_name} Business subscriber: {b.name}",
                        f"{PLANS[b.plan]['name']} — {plan_price(b.plan)}/month via {payments.NAMES.get(b.provider)}.", "money",
                        ref=f"mbiz:{b.id}", dedupe=f"biz-paid:{b.id}:{b.plan}")
        b.paid_until = st.get("period_end") or b.paid_until
    elif st["status"] in ("halted", "cancelled") and b.plan in PLANS and (not b.paid_until or b.paid_until < now()):
        b.plan, b.sub_status, changed = "cancelled", st["status"], "ended"
    db.commit()
    from app.company.clients import book_payments
    book_payments(db, st["payments"], who=f"{s.market_name} Business {b.name}", source=b.provider,
                  first_cat=f"{s.market_name} Business plans", next_cat=f"{s.market_name} Business plans")
    return changed


def sync_all(db) -> int:
    n = 0
    for b in db.query(MBusiness).filter(MBusiness.pay_ref != "").limit(500):
        try:
            n += bool(sync_business(db, b))
        except ch.ChannelError as e:
            db.rollback()
            log.warning("Business %s billing sync failed: %s", b.id, e)
    return n


def mrr_usd(db) -> float:
    from app.company.clients import to_usd
    return round(sum(to_usd(PLANS[p]["INR"], "INR") for (p,) in db.query(MBusiness.plan).filter(
        MBusiness.plan.in_(list(PLANS)), MBusiness.sub_status == "active")), 2)


def overview(db) -> dict:
    items = db.query(MBusiness).order_by(MBusiness.id.desc()).limit(200).all()
    return {"total": len(items), "trials": sum(1 for b in items if b.plan == "trial" and active(b)),
            "paying": sum(1 for b in items if b.plan in PLANS and b.sub_status == "active"), "mrr_usd": mrr_usd(db),
            "items": [{"id": b.id, "name": b.name, "city": b.city, "owner": b.owner, "phone": b.phone, "email": b.email, "plan": b.plan,
                       "active": active(b), "slug": b.slug, "staff": db.query(func.count(MWorker.id)).filter(MWorker.business_id == b.id).scalar() or 0,
                       "bookings": db.query(func.count(MJob.id)).filter(MJob.business_id == b.id).scalar() or 0,
                       "created_at": b.created_at.isoformat()} for b in items]}
