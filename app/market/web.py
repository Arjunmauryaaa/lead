"""KaamHub public site (/hub): customers book any service, local pros join and take jobs. India-wide.

Customers need no account (their private booking link is the key; the browser remembers their bookings).
Pros log in with phone + PIN. Every form is a plain POST and works without JavaScript.
"""
from __future__ import annotations

import hmac
import re
import secrets
import time
from datetime import timedelta
from pathlib import Path
from urllib.parse import quote, urlparse

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from sqlalchemy import func

from app.company import channels as ch
from app.company.models import Suppression
from app.company.saas import _sign, check_pw, hash_pw
from app.config import get_settings
from app.db import SessionLocal, now
from app.market import engine
from app.market.catalog import CITIES, SLOTS, packages
from app.market.models import MBusiness, MCategory, MJob, MWalletTx, MWorker
from app.market.ui import APP_JS, CITY_COOKIE, E, ICON_SVG, SW_JS, city_of, icon, initials, shell, stars, tint

s = get_settings()
router = APIRouter(prefix="/hub", include_in_schema=False)
COOKIE = "kh_w"
BOOKINGS = "kh_c"
_DB_FILE = Path(s.database_url.replace("sqlite:///", "", 1)) if s.database_url.startswith("sqlite:///") else Path("x")
ID_DIR = _DB_FILE.parent / "market_ids"  # private: only the owner dashboard serves these
_hits: dict[str, list[float]] = {}
STATUS = {"proposed": ("Offer", "brand"), "open": ("Finding a pro", "warn"), "assigned": ("Pro assigned", "ok"),
          "started": ("Work in progress", "ok"), "done": ("Completed", "ok"), "cancelled": ("Cancelled", "bad"),
          "disputed": ("Under review", "bad"), "expired": ("No pro available", "bad")}
POPULAR = ["ac-repair", "deep-cleaning", "electrician", "plumber", "salon-women", "pest-control", "appliance-repair",
           "carpenter", "painter", "salon-men", "cook", "tutor", "massage", "movers", "photographer", "website"]
VERIFIED = "<span class='pill ok'>✓ ID verified</span>"
NEWPRO = "<span class='pill'>New pro</span>"
TODAY = "<span class='pill bad'>Today</span>"
PENDING = " <span class='pill warn'>pending</span>"


# ───────────────────────── helpers ─────────────────────────

def _ip(request: Request) -> str:
    return request.headers.get("cf-connecting-ip") or (request.client.host if request.client else "?")


def _limited(request: Request, key: str, n: int, per: int) -> bool:
    k, t = f"{key}:{_ip(request)}", time.time()
    _hits[k] = [x for x in _hits.get(k, []) if x > t - per]
    if len(_hits[k]) >= n:
        return True
    _hits[k].append(t)
    return False


def _same_origin(request: Request) -> bool:
    org = request.headers.get("origin") or request.headers.get("referer") or ""
    return not org or urlparse(org).netloc == request.headers.get("host", "")


def _secure(request: Request) -> bool:
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"


def phone_norm(p: str) -> str:
    d = re.sub(r"\D", "", p or "")
    if len(d) == 10 and s.market_country.lower() == "india":
        d = "91" + d
    return d if 10 <= len(d) <= 15 else ""


def money(v: float, cur: str = "") -> str:
    return engine.money(v, cur) if v else "Free"


def _wtoken(wid: int) -> str:
    exp = int(time.time()) + 60 * 86400
    return f"{wid}.{exp}.{_sign(f'w:{wid}.{exp}')}"


def current_worker(request: Request) -> int | None:
    parts = request.cookies.get(COOKIE, "").split(".")
    if len(parts) != 3 or not parts[1].isdigit() or int(parts[1]) < time.time() or \
            not hmac.compare_digest(_sign(f"w:{parts[0]}.{parts[1]}"), parts[2]):
        return None
    return int(parts[0])


def wcsrf(wid: int) -> str:
    return _sign(f"wcsrf:{wid}")[:32]


def _login(request: Request, wid: int, to: str = "/hub/w") -> RedirectResponse:
    r = RedirectResponse(to, 303)
    r.set_cookie(COOKIE, _wtoken(wid), max_age=60 * 86400, httponly=True, samesite="lax", secure=_secure(request))
    return r


def _remember(request: Request, resp: Response, token: str) -> None:
    toks = [t for t in request.cookies.get(BOOKINGS, "").split(".") if re.fullmatch(r"[\w-]{16,40}", t)]
    toks = [token] + [t for t in toks if t != token]
    resp.set_cookie(BOOKINGS, ".".join(toks[:25]), max_age=365 * 86400, httponly=True, samesite="lax", secure=_secure(request))


def cat_stats(db, city: str) -> dict:
    """Real numbers only: average rating (from completed, rated jobs) and pros available in this city, per service."""
    out: dict[str, dict] = {}
    for cat, avg, n in db.query(MJob.category, func.avg(MJob.rating), func.count(MJob.rating)).filter(
            MJob.rating.is_not(None)).group_by(MJob.category):
        out.setdefault(cat, {}).update(avg=float(avg or 0), n=int(n))
    c = city.strip().lower()
    for cats, wcity in db.query(MWorker.categories, MWorker.city).filter(MWorker.status == "active"):
        if (wcity or "").strip().lower() == c:
            for k in cats or []:
                d = out.setdefault(k, {})
                d["pros"] = d.get("pros", 0) + 1
    return out


def _pk(c: MCategory) -> list[dict]:
    return packages(c.slug, c.price_min, c.price_max, c.unit)


def from_price(c: MCategory) -> float:
    return min((p["price"] for p in _pk(c) if p["price"] > 0), default=c.price_min)


# ───────────────────────── app shell bits ─────────────────────────

@router.get("/app.js")
def app_js():
    return Response(APP_JS, media_type="application/javascript", headers={"Cache-Control": "public, max-age=3600"})


@router.get("/sw.js")
def sw_js():
    return Response(SW_JS, media_type="application/javascript", headers={"Service-Worker-Allowed": "/hub", "Cache-Control": "no-cache"})


@router.get("/icon.svg")
def icon_svg():
    return Response(ICON_SVG, media_type="image/svg+xml", headers={"Cache-Control": "public, max-age=86400"})


@router.get("/manifest.webmanifest")
def manifest(app: str = ""):
    pro = app == "pro"
    return JSONResponse({"name": f"{s.market_name}{' Pro' if pro else ''}", "short_name": f"{s.market_name}{' Pro' if pro else ''}",
                         "start_url": "/hub/w" if pro else "/hub", "scope": "/hub", "display": "standalone",
                         "background_color": "#ffffff", "theme_color": "#F05A1A",
                         "description": "Jobs near you" if pro else "Book any service near you",
                         "icons": [{"src": "/hub/icon.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "any maskable"}]},
                        media_type="application/manifest+json")


@router.get("/city/{name}")
def set_city(request: Request, name: str, next: str = "/hub"):
    city = name if name in CITIES else s.market_city
    to = next if next.startswith("/hub") and "//" not in next else "/hub"
    r = RedirectResponse(to, 303)
    r.set_cookie(CITY_COOKIE, city, max_age=365 * 86400, samesite="lax", secure=_secure(request))
    return r


# ───────────────────────── storefront ─────────────────────────

def _tile(c: MCategory, b: str = "") -> str:
    q = f"?b={quote(b)}" if b else ""
    return (f"<a class='tile' href='/hub/s/{E(c.slug)}{q}'><span class='ic' style='background:{tint(c.group)}'>{icon(c.slug)}</span>"
            f"<span>{E(c.name)}</span></a>")


def _svc_card(c: MCategory, st: dict, b: str = "") -> str:
    pk = next((p for p in _pk(c) if p["price"] > 0), _pk(c)[0])
    q = f"?b={quote(b)}" if b else ""
    return (f"<a class='card svc' href='/hub/s/{E(c.slug)}{q}'><div class='top'><span class='ic' style='background:{tint(c.group)}'>{icon(c.slug)}</span>"
            f"<div><b>{E(pk['name'])}</b><div class='muted small'>{E(c.name)}</div></div></div>{stars(st.get('avg'), st.get('n', 0))}"
            f"<div class='flex between'><span class='price'>{money(pk['price'])}</span><span class='btn ghost sm'>Book</span></div></a>")


@router.get("", response_class=HTMLResponse)
def home(request: Request):
    city = city_of(request)
    with SessionLocal() as db:
        cats = {c.slug: c for c in db.query(MCategory)}
        st = cat_stats(db, city)
        ranked = sorted(cats.values(), key=lambda c: (-(c.jobs or 0), POPULAR.index(c.slug) if c.slug in POPULAR else 99, c.name))
        top = [c for c in ranked if c.slug != "other"][:12]
        booked = [c for c in ranked if c.slug in POPULAR or (c.jobs or 0) > 0][:8]
        pros = db.query(func.count(MWorker.id)).filter(MWorker.status == "active", func.lower(MWorker.city) == city.lower()).scalar() or 0
        n_cats = len(cats)
    mosaic = [("deep-cleaning", "Cleaning", "Bathroom, kitchen, full home", "#E9F9EF"), ("ac-repair", "AC & appliances", "Service, repair, install", "#E8F3FF"),
              ("salon-women", "Salon at home", "Waxing, facial, haircut", "#FFEAF2"), ("electrician", "Repairs", "Electrician, plumber, carpenter", "#FFF1E6")]
    mos = "".join(f"<a href='/hub/s/{k}' style='background:{bg}'><span class='e'>{icon(k)}</span><span><b>{E(n)}</b><small>{E(d)}</small></span></a>"
                  for k, n, d, bg in mosaic)
    quick = "".join(f"<a href='/hub/find?q={quote(q)}'>{E(q)}</a>" for q in
                    ["AC not cooling", "Tap leaking", "Full home cleaning", "Haircut at home", "Maths tutor", "Shifting house", "Website for my shop"])
    supply = (f"<p class='muted small' style='margin-top:12px'>✓ {pros} verified pros in {E(city)}</p>" if pros >= 10 else
              f"<p class='muted small' style='margin-top:12px'>Now launching in {E(city)} — book now, we confirm a pro for your slot.</p>")
    body = f"""
<section class="hero"><div><h1>Home services &amp; any work,<br>at your doorstep</h1>
<p class="lead">Book trusted pros in {E(city)} in 60 seconds — from a leaking tap to a wedding photographer. Fixed prices, pay after the job.</p>
<form class="bigsearch" action="/hub/find"><input name="q" placeholder="What do you need? Any language — e.g. ‘bijli ka kaam’" aria-label="What do you need?" required>
<button class="btn">Search</button></form><div class="quick">{quick}</div>{supply}</div>
<div class="mosaic">{mos}</div></section>
<section class="sec tight"><div class="flex between"><h2>What are you looking for?</h2><a class="muted small" href="/hub/services">All {n_cats} services →</a></div>
<div class="tiles">{''.join(_tile(c) for c in top)}<a class='tile' href='/hub/services'><span class='ic' style='background:#F1F0F5'>➕</span><span>All services</span></a></div></section>
<section class="sec"><h2>Most booked services</h2><div class="rail">{''.join(_svc_card(c, st.get(c.slug, {})) for c in booked)}</div></section>
<section class="sec tight"><div class="trust">
<div><span class="e">🛡️</span><div><b>Verified pros</b><div class="muted small">ID-checked badge, real ratings from real jobs</div></div></div>
<div><span class="e">🏷️</span><div><b>Upfront prices</b><div class="muted small">Know the price before you book — no haggling</div></div></div>
<div><span class="e">💸</span><div><b>Pay after the job</b><div class="muted small">Cash, UPI or online — only when it's done</div></div></div>
<div><span class="e">🤝</span><div><b>We've got your back</b><div class="muted small">Problem? Report it and we sort it out</div></div></div></div></section>
<section class="sec"><h2>How it works</h2><div class="steps">
<div class="card"><div class="n">1</div><h3>Pick a service or just describe it</h3><p class="muted">Hindi, English, Hinglish — our AI finds the right pro for anything.</p></div>
<div class="card"><div class="n">2</div><h3>Choose a time slot</h3><p class="muted">The nearest top-rated pro accepts — like booking a cab.</p></div>
<div class="card"><div class="n">3</div><h3>Relax &amp; pay after</h3><p class="muted">Track your booking, call your pro, rate the work.</p></div></div></section>
<section class="sec"><div class="band dark"><div><span class="pill brand">For service businesses</span><h2 style="margin-top:12px">Run your whole service business on {E(s.market_name)}</h2>
<p class="muted">Cleaning company, AC service, salon, repair shop, tutoring centre — get your own booking page, a job app for your staff, automatic job
assignment and WhatsApp alerts. 0% commission on your own customers.</p><ul><li>Your booking page &amp; link to share</li><li>Staff app: accept, start, complete jobs</li>
<li>Extra jobs from the {E(s.market_name)} marketplace</li></ul></div>
<div class="plan"><span class="muted small">Plans from</span><div class="price">₹999<small>/month</small></div><p class="muted small">14-day free trial · no card needed</p>
<a class="btn block" href="/hub/business">See {E(s.market_name)} for Business</a></div></div></section>
<section class="sec"><div class="band warm"><div><h2>Have a skill? Earn with {E(s.market_name)}</h2><p style="color:var(--ink2)">Electrician, cook, beautician, tutor,
driver, designer — any skill, any language. Jobs near your home come on WhatsApp. Free to join.</p></div>
<div><a class="btn ink block" href="/hub/join">Become a pro — join in 2 minutes</a></div></div></section>
<section class="sec"><div class="band dark"><div><span class="pill brand">Free · any country · any language</span>
<h2 style="margin-top:12px">No job yet? Get your free earning plan</h2><p class="muted">Graduate, homemaker, student or between jobs — answer
6 questions and get a step-by-step plan to start earning from home or near you: real paths, real work, no fees to find work, ever.</p></div>
<div><a class="btn block" href="/hub/earn">Make my earning plan →</a></div></div></section>"""
    return shell(request, body)


@router.get("/services", response_class=HTMLResponse)
def all_services(request: Request):
    with SessionLocal() as db:
        cats = db.query(MCategory).order_by(MCategory.group, MCategory.name).all()
    groups: dict[str, list] = {}
    for c in cats:
        groups.setdefault(c.group, []).append(c)
    body = "<div class='crumb'><a href='/hub'>Home</a> › All services</div><h1>All services</h1>" + "".join(
        f"<section class='sec tight'><h2>{E(g)}</h2><div class='tiles'>{''.join(_tile(c) for c in cs)}</div></section>" for g, cs in groups.items())
    body += ("<div class='card' style='margin-top:20px'><b>Can't find it?</b> <span class='muted'>Describe anything — our AI creates the service "
             "and finds someone who can do it.</span><form class='bigsearch' action='/hub/find' style='margin-top:12px'><input name='q' "
             "placeholder='e.g. someone to assemble furniture and hang paintings' required><button class='btn'>Find a pro</button></form></div>")
    return shell(request, body, title=f"All services — {s.market_name}")


@router.get("/find")
def find(request: Request, q: str = ""):
    q = q.strip()[:500]
    if len(q) < 2 or _limited(request, "find", 40, 3600):
        return RedirectResponse("/hub/services", 303)
    from app.market import ai
    with SessionLocal() as db:
        slug = ai.parse_request(db, q)["category"] or "other"
    return RedirectResponse(f"/hub/s/{quote(slug)}?note={quote(q)}", 303)


def _days() -> list[tuple[str, str, str]]:
    out, today = [], now().date()
    for i in range(7):
        d = today + timedelta(days=i)
        out.append((d.isoformat(), "Today" if i == 0 else "Tomorrow" if i == 1 else f"{d:%a}", f"{d:%d %b}"))
    return out


@router.get("/s/{slug}", response_class=HTMLResponse)
def service(request: Request, slug: str, note: str = "", b: str = "", err: str = ""):
    city = city_of(request)
    with SessionLocal() as db:
        c = db.get(MCategory, slug)
        if not c:
            return shell(request, "<h1 style='margin-top:30px'>Service not found</h1><p><a href='/hub/services'>See all services →</a></p>")
        biz = db.query(MBusiness).filter(MBusiness.slug == b).first() if b else None
        if biz and slug not in (biz.categories or []):
            biz = None
        st = cat_stats(db, city).get(slug, {})
        pros = st.get("pros", 0)
        db.expunge_all()
    pks = _pk(c)
    pk_html = "".join(
        f"<label class='pk block'><input type='radio' name='package' value='{i}' data-name='{E(p['name'])}' data-price='{p['price']:.0f}' "
        f"{'checked' if i == 0 else ''}><div class='card'><div><b>{E(p['name'])}</b><div class='muted small'>{E(p['desc'])}</div>"
        f"<div class='price' style='margin-top:6px;font-size:17px'>{money(p['price'])}</div></div><span class='add'>Select</span></div></label>"
        for i, p in enumerate(pks))
    days = "".join(f"<label class='chip'><input type='radio' name='slot_date' value='{v}' data-label='{E(a)}' {'checked' if i == 0 else ''} required>"
                   f"<span>{E(a)}<small>{E(sub)}</small></span></label>" for i, (v, a, sub) in enumerate(_days()))
    slots = "".join(f"<label class='chip'><input type='radio' name='slot' value='{k}' data-label='{E(lab)}' required><span>{E(lab)}</span></label>"
                    for k, lab in SLOTS)
    if biz:
        avail = f"<span class='pill ok'>Booking with {E(biz.name)}</span>"
    elif pros:
        avail = f"<span class='pill ok'>✓ {pros} pros available in {E(city)}</span>"
    else:
        avail = f"<span class='pill warn'>New in {E(city)} — we'll confirm a pro for your slot</span>"
    biz_field = f"<input type='hidden' name='b' value='{E(biz.slug)}'>" if biz else ""
    cities = "".join(f"<option {'selected' if x == (biz.city if biz and biz.city in CITIES else city) else ''}>{E(x)}</option>" for x in CITIES)
    crumb = (f"<a href='/hub/b/{E(biz.slug)}'>{E(biz.name)}</a>" if biz else f"<a href='/hub'>Home</a> › <a href='/hub/services'>{E(c.group)}</a>")
    body = f"""<div class="crumb">{crumb} › {E(c.name)}</div>
<form method="post" action="/hub/book" data-book><input type="hidden" name="slug" value="{E(c.slug)}">{biz_field}
<div class="layout"><div>
<div class="svchead"><span class="ic" style="background:{tint(c.group)}">{icon(c.slug)}</span><div><h1 style="margin:0;font-size:clamp(26px,4vw,38px)">{E(c.name)}</h1>
<div class="flex" style="margin-top:6px">{stars(st.get('avg'), st.get('n', 0))}{avail}</div></div></div>
{f'<div class="note bad">{E(err)}</div>' if err else ''}{offer_note(biz)}
<h2 style="margin-top:26px"><span class="stepno">1</span>Choose a package</h2>{pk_html}
<p class="muted small">Prices are upfront for the job described. Spare parts or extra work are agreed with you before the pro starts.</p>
<h2 style="margin-top:26px"><span class="stepno">2</span>When should the pro come?</h2><div class="chips">{days}</div>
<div class="chips" style="margin-top:10px">{slots}</div>
<h2 style="margin-top:26px"><span class="stepno">3</span>Details &amp; address</h2>
<label class="f">Anything the pro should know? <small>· any language</small></label><textarea class="i" name="text" maxlength="1500"
placeholder="e.g. 2 split ACs, one is leaking water · दोनों AC में पानी टपक रहा है">{E(note)}</textarea>
<div class="row2"><div><label class="f">City</label><select class="i" name="city">{cities}</select></div>
<div><label class="f">Area / locality</label><input class="i" name="area" required maxlength="160" placeholder="e.g. Andheri West"></div></div>
<label class="f">Full address <small>· shared only with the pro who accepts</small></label><input class="i" name="address" required maxlength="400" placeholder="Flat / house no., building, street, landmark">
<div class="row2"><div><label class="f">Your name</label><input class="i" name="name" required maxlength="120"></div>
<div><label class="f">Mobile (WhatsApp)</label><input class="i" name="phone" required inputmode="tel" maxlength="20" placeholder="98XXXXXXXX"></div></div>
<label class="f">Email <small>· optional, for your receipt</small></label><input class="i" name="email" type="email" maxlength="200">
<h2 style="margin-top:26px"><span class="stepno">4</span>Payment</h2>
<div class="chips"><label class="chip"><input type="radio" name="pay_mode" value="cash" checked><span>💵 Cash / UPI after service</span></label>
<label class="chip"><input type="radio" name="pay_mode" value="online"><span>💳 Pay online after service</span></label></div>
</div>
<aside class="sticky"><div class="card sh sum"><h3>Booking summary</h3>
<div class="line"><span class="muted">Service</span><b id="sum-pk">{E(pks[0]['name'])}</b></div>
<div class="line"><span class="muted">When</span><span id="sum-when">Choose a slot</span></div>
<div class="line"><span class="muted">Pay</span><span>After the service</span></div>
<div class="tot"><span>Total</span><span id="sum-tot">{money(pks[0]['price'])}</span></div>
<button type="submit" class="btn block" style="margin-top:16px">Book now</button>
<p class="muted small" style="margin:10px 0 0">Free cancellation until a pro is on the way. You'll get updates on WhatsApp.
By booking you agree to our <a href="/hub/terms">Terms</a> and <a href="/hub/privacy">Privacy policy</a>.</p></div>
<div class="card" style="margin-top:12px"><div class="flex"><span>🛡️</span><b>Verified, rated pros</b></div><p class="muted small" style="margin:6px 0 0">
Every pro is rated after each job. Low-rated pros are removed from {E(s.market_name)}.</p></div></aside></div></form>"""
    return shell(request, body, title=f"{c.name} in {city} — book online | {s.market_name}",
                 desc=f"Book {c.name.lower()} in {city}. Upfront prices from {money(from_price(c))}, verified pros, pay after the service.")


@router.post("/book")
def book(request: Request, slug: str = Form(...), package: int = Form(0), slot_date: str = Form(""), slot: str = Form(""),
         text: str = Form(""), city: str = Form(""), area: str = Form(...), address: str = Form(""), name: str = Form(...),
         phone: str = Form(...), email: str = Form(""), pay_mode: str = Form("cash"), b: str = Form("")):
    back = f"/hub/s/{quote(slug)}" + (f"?b={quote(b)}&" if b else "?")
    if not _same_origin(request):
        return RedirectResponse("/hub", 303)
    if _limited(request, "book", 8, 3600):
        return RedirectResponse(back + "err=" + quote("Too many bookings from this device — please try again in an hour."), 303)
    ph = phone_norm(phone)
    if not ph:
        return RedirectResponse(back + "err=" + quote("Please enter a valid 10-digit mobile number.") + f"&note={quote(text[:300])}", 303)
    if slot_date not in {d for d, _, _ in _days()} or slot not in dict(SLOTS):
        return RedirectResponse(back + "err=" + quote("Please choose a day and a time slot.") + f"&note={quote(text[:300])}", 303)
    city = city if city in CITIES else s.market_city
    from app.market.biz import active as biz_active, notify_owner
    with SessionLocal() as db:
        c = db.get(MCategory, slug)
        if not c:
            return RedirectResponse("/hub/services", 303)
        biz = db.query(MBusiness).filter(MBusiness.slug == b).first() if b else None
        if biz and (slug not in (biz.categories or []) or not biz_active(biz)):
            biz = None
        pks = _pk(c)
        pk = pks[package] if 0 <= package < len(pks) else pks[0]
        parsed = {"category": c.slug, "title": f"{c.name}: {pk['name']}", "details": text.strip() or pk["desc"], "when_text": "",
                  "urgent": slot_date == now().date().isoformat(), "area": "", "ai": False}
        job = engine.create_job(db, text=text.strip() or pk["name"], name=name.strip(), phone=ph, email=email.strip().lower(),
                                area=area.strip(), address=address.strip(), city=city, pay_mode=pay_mode, parsed=parsed,
                                package=pk["name"], package_price=pk["price"], slot_date=slot_date, slot=slot,
                                business_id=biz.id if biz else None,
                                discount=0 if biz else engine.launch_discount(db, ph, pk["price"]))
        if biz:
            notify_owner(biz, job)
        engine.dispatch(db)
        r = RedirectResponse(f"/hub/j/{job.token}?new=1", 303)
        _remember(request, r, job.token)
        return r


@router.post("/request")  # the first version's free-text form: route it through the same AI search
def request_job(text: str = Form(...)):
    return RedirectResponse(f"/hub/find?q={quote(text[:400])}", 303)


# ───────────────────────── bookings ─────────────────────────

def _job(db, token: str) -> MJob | None:
    return db.query(MJob).filter(MJob.token == token).first() if token and 10 < len(token) <= 40 else None


def _timeline(job: MJob) -> str:
    st = job.status
    order = ["open", "assigned", "started", "done"]
    idx = order.index(st) if st in order else (3 if st == "disputed" else -1)
    steps = [("Booking confirmed", engine.when_label(job)), ("Pro assigned", "Your pro calls you before coming"),
             ("Work in progress", "Pay only after the job"), ("Completed", "Rate your pro")]
    out = []
    for i, (t, sub) in enumerate(steps):
        cls = "done" if i < idx or (i == idx and st == "done") else "now" if i == idx else ""
        out.append(f"<li class='{cls}'><span class='d'>{'✓' if cls == 'done' else ''}</span><b>{E(t)}</b><div class='muted small'>{E(sub)}</div></li>")
    return f"<ul class='tl'>{''.join(out)}</ul>"


def _pro_card(w: MWorker) -> str:
    langs = f"<div class='muted small'>Speaks {E(w.languages)}</div>" if w.languages else ""
    return (f"<div class='card'><div class='pro'><span class='av'>{initials(w.name)}</span><div class='grow'><b style='font-size:17px'>{E(w.name)}</b>"
            f"<div class='flex' style='margin-top:3px'>{VERIFIED if w.verified else NEWPRO}<span class='muted small'>{E(engine.worker_rating(w))}</span></div>"
            f"{langs}</div></div><div class='flex' style='margin-top:14px'><a class='btn ink sm' href='tel:+{E(w.phone)}'>📞 Call</a>"
            f"<a class='btn ghost sm' href='https://wa.me/{E(w.phone)}'>💬 WhatsApp</a></div></div>")


@router.get("/j/{token}", response_class=HTMLResponse)
def track(request: Request, token: str, msg: str = "", new: int = 0):
    with SessionLocal() as db:
        job = _job(db, token)
        if not job:
            return shell(request, "<h1 style='margin-top:30px'>Booking not found</h1><p><a href='/hub'>Book a service →</a></p>", tab="bookings")
        w = db.get(MWorker, job.worker_id) if job.worker_id else None
        biz = db.get(MBusiness, job.business_id) if job.business_id else None
        cat = db.get(MCategory, job.category)
        label, cls = STATUS.get(job.status, (job.status, ""))
        main = []
        if new:
            main.append("<div class='note ok'>🎉 Booked! We're assigning the best pro near you. You'll get a WhatsApp/email as soon as someone accepts.</div>")
        if msg:
            main.append(f"<div class='note ok'>{E(msg)}</div>")
        if job.status in ("open", "assigned", "started", "done", "disputed"):
            main.append(f"<div class='card'>{_timeline(job)}</div>")
        if job.status == "open":
            n = len(job.offered or [])
            main.append(f"<div class='note info'>⏳ <b>Finding your pro…</b> {'Sent to ' + str(n) + ' pros nearby. ' if n else ''}"
                        "This page updates by itself.</div>")
        if w and job.status in ("assigned", "started", "done", "disputed"):
            main.append(_pro_card(w))
        if job.status == "done":
            if job.pay_mode == "online" and job.pay_url and not job.paid:
                pay = f"<a class='btn block' href='{E(job.pay_url)}' rel='noopener'>Pay {money(job.price_final - min(job.discount or 0, job.price_final))} securely</a>"
            elif job.paid:
                pay = "<span class='pill ok'>✓ Paid — thank you</span>"
            else:
                pay = f"<span class='muted'>Pay {E(w.name if w else 'your pro')} directly by cash or UPI.</span>"
            off = min(job.discount or 0, job.price_final)
            offl = f"<div class='muted small'>{money(job.price_final)} − {money(off)} launch offer</div>" if off else ""
            main.append(f"<div class='card'><span class='muted small'>You pay</span><div class='price' style='font-size:28px'>{money(job.price_final - off)}</div>{offl}{pay}</div>")
            if not job.rating:
                opts = "".join(f"<label class='chip'><input type='radio' name='stars' value='{i}' {'checked' if i == 5 else ''}><span>{'★' * i}</span></label>"
                               for i in (5, 4, 3, 2, 1))
                main.append(f"<form class='card' method='post' action='/hub/j/{E(token)}/rate'><h3>How was {E(w.name.split()[0] if w else 'your pro')}?</h3>"
                            f"<div class='chips'>{opts}</div><label class='f'>Review <small>· optional</small></label>"
                            f"<textarea class='i' name='review' maxlength='1000' placeholder='What went well? What could be better?'></textarea>"
                            f"<button class='btn block' style='margin-top:12px'>Submit rating</button></form>")
            else:
                main.append(f"<div class='note ok'>You rated {'★' * job.rating}. Thank you!</div>")
        if job.status in ("expired", "cancelled"):
            main.append(f"<div class='card'><h3>{'Sorry — no pro was free for this slot.' if job.status == 'expired' else 'This booking was cancelled.'}</h3>"
                        f"<p class='muted'>You weren't charged anything.</p><a class='btn' href='/hub/s/{E(job.category)}'>Book again</a></div>")
        if job.status in ("assigned", "started", "done"):
            main.append(f"<details class='card'><summary><b>Need help with this booking?</b></summary><form method='post' action='/hub/j/{E(token)}/problem'>"
                        f"<textarea class='i' name='text' required maxlength='1500' style='margin-top:10px' placeholder='Tell us what went wrong — we read every one'></textarea>"
                        f"<button class='btn ghost block' style='margin-top:10px'>Report a problem</button></form></details>")
        provider = f"<div class='line'><span class='muted'>Provider</span><span>{E(biz.name)}</span></div>" if biz else ""
        cancel = (f"<form method='post' action='/hub/j/{E(token)}/cancel' style='margin-top:14px'><button class='btn ghost block'>Cancel booking</button></form>"
                  if job.status in ("open", "assigned") else "")
        side = (f"<div class='card sh sum'><div class='svc'><div class='top'><span class='ic' style='background:{tint(cat.group if cat else 'Other')}'>{icon(job.category)}</span>"
                f"<div><b>{E(job.package or job.title)}</b><div class='muted small'>{E(cat.name if cat else job.category)}</div></div></div></div>"
                f"<div class='line' style='margin-top:12px'><span class='muted'>Booking ID</span><span>#{job.id}</span></div>"
                f"<div class='line'><span class='muted'>When</span><span>{E(engine.when_label(job))}</span></div>"
                f"<div class='line'><span class='muted'>Where</span><span style='text-align:right'>{E(job.area)}{', ' + E(job.city) if job.city else ''}</span></div>"
                f"{provider}<div class='line'><span class='muted'>Payment</span><span>{'Online' if job.pay_mode == 'online' else 'Cash / UPI'} after service</span></div>"
                + (f"<div class='line'><span class='muted'>Launch offer</span><span style='color:var(--ok)'>− {money(job.discount)}</span></div>" if job.discount else "")
                + f"<div class='tot'><span>{'You pay' if job.discount else 'Total' if job.price_final else 'Price'}</span>"
                f"<span>{money(max(0, (job.price_final or job.price_max) - (job.discount or 0)))}</span></div>{cancel}</div>"
                "<p class='muted small'>Keep this link — it's your private page for this booking. It's also saved under <a href='/hub/bookings'>My bookings</a>.</p>")
        body = (f"<div class='crumb'><a href='/hub'>Home</a> › <a href='/hub/bookings'>My bookings</a> › #{job.id}</div>"
                f"<div class='flex' style='margin-bottom:12px'><h1 style='margin:0;font-size:clamp(24px,3.6vw,34px)'>{E(job.package or job.title)}</h1>"
                f"<span class='pill {cls}'>{E(label)}</span></div><div class='layout'><div>{''.join(main)}</div><aside class='sticky'>{side}</aside></div>")
        r = shell(request, body, title=f"Booking #{job.id} — {s.market_name}", tab="bookings",
                  refresh=20 if job.status in ("open", "assigned") else 0)
        _remember(request, r, job.token)
        return r


@router.post("/j/{token}/{action}")
def job_action(request: Request, token: str, action: str, stars: int = Form(5), review: str = Form(""), text: str = Form("")):
    if not _same_origin(request):
        return RedirectResponse("/hub", 303)
    with SessionLocal() as db:
        job = _job(db, token)
        if not job:
            return RedirectResponse("/hub", 303)
        msg = ""
        if action == "cancel" and job.status in ("open", "assigned"):
            w = db.get(MWorker, job.worker_id) if job.worker_id else None
            job.status = "cancelled"
            engine._log(job, "Cancelled by the customer")
            db.commit()
            if w:
                engine.notify(w.phone, w.email, "booking cancelled", f"The customer cancelled “{job.package or job.title}” ({engine.when_label(job)}).")
            msg = "Booking cancelled. You weren't charged."
        elif action == "rate":
            engine.rate(db, job, stars, review.strip())
            msg = "Thanks for rating!"
        elif action == "problem" and text.strip() and not _limited(request, "prob", 5, 3600):
            engine.dispute(db, job, text.strip())
            msg = "We got it. We'll call you shortly."
        return RedirectResponse(f"/hub/j/{token}?msg={quote(msg)}", 303)


@router.get("/bookings", response_class=HTMLResponse)
def my_bookings(request: Request):
    toks = [t for t in request.cookies.get(BOOKINGS, "").split(".") if t][:25]
    with SessionLocal() as db:
        jobs = db.query(MJob).filter(MJob.token.in_(toks)).order_by(MJob.id.desc()).all() if toks else []
        rows = "".join(
            f"<a class='card svc' href='/hub/j/{E(j.token)}' style='margin-bottom:10px'><div class='top'><span class='ic' style='background:#F5F0E8'>{icon(j.category)}</span>"
            f"<div class='grow'><b>{E(j.package or j.title)}</b><div class='muted small'>#{j.id} · {E(engine.when_label(j))} · {E(j.area)}</div></div>"
            f"<span class='pill {STATUS.get(j.status, ('', ''))[1]}'>{E(STATUS.get(j.status, (j.status,))[0])}</span></div></a>" for j in jobs)
    empty = ("<div class='card center' style='padding:40px'><div style='font-size:44px'>🧾</div><h3>No bookings yet</h3>"
             "<p class='muted'>Bookings made on this phone show up here.</p><a class='btn' href='/hub'>Book a service</a></div>")
    body = f"<div style='max-width:720px'><div class='crumb'><a href='/hub'>Home</a> › My bookings</div><h1>My bookings</h1>{rows or empty}</div>"
    return shell(request, body, title=f"My bookings — {s.market_name}", tab="bookings")


# ───────────────────────── AI offers to businesses ─────────────────────────

@router.get("/o/{token}", response_class=HTMLResponse)
def offer(request: Request, token: str):
    with SessionLocal() as db:
        job = _job(db, token)
        if not job or job.source != "ai":
            return shell(request, "<h1 style='margin-top:30px'>Offer not found</h1><p><a href='/hub'>See what we do →</a></p>")
        if job.status != "proposed":
            return RedirectResponse(f"/hub/j/{token}", 303)
        body = f"""<div style="max-width:720px;margin:20px auto"><span class="pill brand">Offer for {E(job.customer_name)}</span>
<div class="svchead" style="margin-top:14px"><span class="ic" style="background:#FFF1E6">{icon(job.category)}</span><h1 style="margin:0;font-size:clamp(26px,4vw,38px)">{E(job.title)}</h1></div>
<p style="font-size:17px;color:var(--ink2)">{E(job.details)}</p>
<div class="card sh"><div class="flex between"><div><span class="muted small">Fixed price</span><div class="price" style="font-size:30px">{money(job.price_max)}</div></div>
<span class="pill ok">Pay after the work</span></div><p class="muted small">Done by a verified local professional in {E(job.city)}. Nothing to pay upfront.</p></div>
<form class="card" method="post" action="/hub/o/{E(token)}/book" style="margin-top:14px"><h3>Book it</h3>
<div class="row2"><div><label class="f">Your name</label><input class="i" name="name" value="{E(job.customer_name)}" required maxlength="120"></div>
<div><label class="f">Mobile (WhatsApp)</label><input class="i" name="phone" value="{E(job.customer_phone)}" required maxlength="20"></div></div>
<label class="f">Address</label><input class="i" name="address" value="{E(job.address)}" maxlength="400">
<label class="f">A good time for you?</label><input class="i" name="when" maxlength="100" placeholder="e.g. Tuesday morning">
<button class="btn block" style="margin-top:16px">Book now</button></form>
<form method="post" action="/hub/o/{E(token)}/no" style="margin-top:10px"><button class="btn ghost sm">No thanks — don't contact me again</button></form></div>"""
        return shell(request, body, title=f"{job.title} — {s.market_name}")


@router.post("/o/{token}/{action}")
def offer_action(request: Request, token: str, action: str, name: str = Form(""), phone: str = Form(""),
                 address: str = Form(""), when: str = Form("")):
    if not _same_origin(request):
        return RedirectResponse("/hub", 303)
    with SessionLocal() as db:
        job = _job(db, token)
        if not job or job.status != "proposed":
            return RedirectResponse("/hub", 303)
        if action == "book":
            job.customer_name = name.strip()[:120] or job.customer_name
            job.customer_phone = phone_norm(phone) or job.customer_phone
            job.address = address.strip()[:400] or job.address
            job.when_text = when.strip()[:120]
            job.package = job.package or job.title
            job.status, job.created_at = "open", now()
            engine._log(job, "Booked by the business")
            db.commit()
            from app.company.alerts import raise_alert
            raise_alert(db, "client", f"{s.market_name}: {job.customer_name} booked “{job.title}”",
                        f"AI offer accepted — {money(job.price_max)}. Dispatching to pros now.", "money",
                        ref=f"mjob:{job.id}", dedupe=f"booked:{job.id}")
            engine.dispatch(db)
            r = RedirectResponse(f"/hub/j/{token}?new=1", 303)
            _remember(request, r, token)
            return r
        job.status = "cancelled"
        engine._log(job, "Business declined the offer")
        if job.customer_email and not db.get(Suppression, job.customer_email.lower()):
            db.add(Suppression(address=job.customer_email.lower(), reason="declined offer"))
        db.commit()
        return shell(request, "<div class='card center' style='max-width:520px;margin:40px auto'><h2>Done</h2><p class='muted'>We won't contact you again. Sorry for the bother.</p></div>")


# ───────────────────────── pros ─────────────────────────

def _join_form(request: Request, err: str = "", v: dict | None = None) -> HTMLResponse:
    v = v or {}
    g = lambda k: E(str(v.get(k, "")))  # noqa: E731
    city = v.get("city") or city_of(request)
    cities = "".join(f"<option {'selected' if x == city else ''}>{E(x)}</option>" for x in CITIES)
    body = f"""<div class="layout" style="margin-top:26px"><div>
<span class="pill brand">For professionals · पेशेवरों के लिए</span><h1 style="margin-top:12px">Earn with your skill<br><span style="color:var(--brand)">अपने हुनर से कमाएँ</span></h1>
<p style="font-size:17px;color:var(--ink2)">Plumber, cook, maid, beautician, tailor, driver, tutor, designer — any skill. Jobs near your home come on WhatsApp.</p>
<form class="card sh" method="post" action="/hub/join" enctype="multipart/form-data">{f'<div class="note bad">{E(err)}</div>' if err else ''}
<input type="hidden" name="e" value="{g('e')}">
<div class="row2"><div><label class="f">Full name · नाम</label><input class="i" name="name" required maxlength="120" value="{g('name')}"></div>
<div><label class="f">WhatsApp number · फ़ोन</label><input class="i" name="phone" required inputmode="tel" maxlength="20" value="{g('phone')}"></div></div>
<label class="f">What work do you do? <small>· आप क्या काम करते हैं? Write in any language</small></label>
<textarea class="i" name="skills" required maxlength="1500" placeholder="e.g. Electrician 10 years — fan, AC fitting, wiring · बिजली का सारा काम">{g('skills')}</textarea>
<div class="row2"><div><label class="f">City</label><select class="i" name="city">{cities}</select></div>
<div><label class="f">Your area · इलाका</label><input class="i" name="area" required maxlength="160" value="{g('area')}" placeholder="e.g. Kurla West"></div></div>
<div class="row2"><div><label class="f">How far will you travel? (km)</label><input class="i" name="radius" type="number" min="1" max="60" value="{g('radius') or 8}"></div>
<div><label class="f">Languages · भाषा</label><input class="i" name="languages" maxlength="120" value="{g('languages') or 'Hindi'}"></div></div>
<label class="f" style="display:flex;gap:8px;align-items:center;font-weight:500"><input type="checkbox" name="remote" value="1"{' checked' if v.get('remote') else ''}> I can also work online (design, tutoring, typing…)</label>
<div class="row2"><div><label class="f">UPI ID for payouts <small>· optional</small></label><input class="i" name="payout_to" maxlength="120" value="{g('payout_to')}" placeholder="name@upi"></div>
<div><label class="f">Email <small>· optional</small></label><input class="i" name="email" type="email" maxlength="200" value="{g('email')}"></div></div>
<label class="f">ID proof photo <small>· Aadhaar / PAN / licence. Gets you the “ID verified” badge and more jobs. Private.</small></label>
<input class="i" type="file" name="id_doc" accept="image/jpeg,image/png,application/pdf">
<div class="row2"><div><label class="f">Choose a 4-digit PIN · पिन</label><input class="i" name="pin" required inputmode="numeric" pattern="[0-9]{{4,6}}" maxlength="6" type="password"></div><div></div></div>
<button class="btn block" style="margin-top:18px">Join and get jobs · जुड़ें</button>
<p class="muted small center">By joining you agree to the <a href="/hub/terms">Terms</a> and <a href="/hub/privacy">Privacy policy</a>.</p>
<p class="muted small center">Already joined? <a href="/hub/login">Log in</a></p></form></div>
<aside class="sticky"><div class="card sh"><h3>Why pros choose {E(s.market_name)}</h3><ul class="tl" style="margin-top:12px">
<li class="done"><span class="d">✓</span><b>Free to join</b><div class="muted small">No joining fee, no monthly fee</div></li>
<li class="done"><span class="d">✓</span><b>Jobs near your home</b><div class="muted small">You choose how far you travel</div></li>
<li class="done"><span class="d">✓</span><b>Get paid directly</b><div class="muted small">Customer pays you. Only {int(s.market_commission * 100)}% commission per job</div></li>
<li class="done"><span class="d">✓</span><b>Your own time</b><div class="muted small">Go online or offline any time</div></li></ul></div></aside></div>"""
    return shell(request, body, title=f"Become a pro — {s.market_name}", tab="pro", app="pro", search=False)


def _earner_prefill(token: str) -> dict:
    from app.market.models import MEarner
    if not token or len(token) > 64:
        return {}
    with SessionLocal() as db:
        e = db.query(MEarner).filter(MEarner.token == token).first()
        if not e:
            return {}
        ph = e.phone or ""
        if ph.startswith("91") and len(ph) == 12:
            ph = ph[2:]
        return {"name": e.name, "phone": ph, "skills": ", ".join(x for x in (e.skills, e.experience) if x)[:1500],
                "city": e.city if e.city in CITIES else "", "email": e.email, "e": e.token,
                "remote": True}


@router.get("/join", response_class=HTMLResponse)
def join_page(request: Request, e: str = ""):
    return _join_form(request, v=_earner_prefill(e))


async def save_id(id_doc: UploadFile | None) -> tuple[str, str]:
    if id_doc is None or not id_doc.filename:
        return "", ""
    data = await id_doc.read(5_000_001)
    ext = {b"\xff\xd8\xff": "jpg", b"\x89PN": "png", b"%PD": "pdf"}.get(data[:3])
    if not ext or len(data) > 5_000_000:
        return "", "ID proof must be a JPG, PNG or PDF under 5 MB."
    ID_DIR.mkdir(exist_ok=True)
    doc = f"{secrets.token_hex(12)}.{ext}"
    (ID_DIR / doc).write_bytes(data)
    return doc, ""


def create_worker(*, name: str, phone: str, skills: str, city: str, area: str, pin: str, radius: float = 8, languages: str = "",
                  remote: bool = False, payout_to: str = "", email: str = "", id_doc: str = "", business_id: int | None = None) -> int | str:
    with SessionLocal() as db:
        if db.query(MWorker).filter(MWorker.phone == phone).first():
            return "This number is already registered — please log in."
        from app.market import ai
        cats = ai.parse_skills(db, skills)
        lat, lon = engine.geocode(f"{area.strip()}, {city}")
        w = MWorker(phone=phone, name=name.strip()[:120], email=email.strip().lower()[:200], pin_hash=hash_pw(pin),
                    skills_text=skills.strip()[:1500], categories=cats, city=city, area=area.strip()[:160], lat=lat, lon=lon,
                    radius_km=max(1.0, min(60.0, radius or 8)), languages=languages.strip()[:120], remote=remote, id_doc=id_doc,
                    payout_to=payout_to.strip()[:120], currency=s.market_currency, last_seen_at=now(), business_id=business_id)
        db.add(w)
        db.commit()
        from app.company.events import emit
        emit("coo", "received", f"{s.market_name}: new pro {w.name} ({', '.join(cats[:3])}) in {w.area}, {city}", ref=f"mworker:{w.id}")
        return w.id


@router.post("/join")
async def join(request: Request, name: str = Form(...), phone: str = Form(...), skills: str = Form(...), area: str = Form(...),
               pin: str = Form(...), city: str = Form(""), radius: float = Form(8), languages: str = Form(""),
               remote: str = Form(""), payout_to: str = Form(""), email: str = Form(""), id_doc: UploadFile | None = File(None),
               e: str = Form("")):
    import asyncio
    v = {"name": name, "phone": phone, "skills": skills, "area": area, "radius": radius, "languages": languages,
         "payout_to": payout_to, "email": email, "city": city, "e": e[:64], "remote": bool(remote)}
    if not _same_origin(request):
        return RedirectResponse("/hub/join", 303)
    if _limited(request, "join", 5, 3600):
        return _join_form(request, "Too many sign-ups from here. Please try again later.", v)
    ph = phone_norm(phone)
    if not ph:
        return _join_form(request, "Please enter a valid WhatsApp number.", v)
    if not re.fullmatch(r"\d{4,6}", pin or ""):
        return _join_form(request, "PIN must be 4 to 6 digits.", v)
    doc, err = await save_id(id_doc)
    if err:
        return _join_form(request, err, v)
    res = await asyncio.to_thread(create_worker, name=name, phone=ph, skills=skills, city=city if city in CITIES else s.market_city,
                                  area=area, pin=pin, radius=radius, languages=languages, remote=bool(remote),
                                  payout_to=payout_to, email=email, id_doc=doc)
    if isinstance(res, str):
        return _join_form(request, res, v)
    if e:
        from app.market.models import MEarner
        with SessionLocal() as db:
            er = db.query(MEarner).filter(MEarner.token == e[:64], MEarner.worker_id.is_(None)).first()
            if er:
                er.worker_id = res
                db.commit()
    return _login(request, res, "/hub/w?msg=" + quote("Welcome! You're live — new jobs near you will come on WhatsApp and show here."))


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request, err: str = ""):
    body = f"""<div class="auth"><div class="card sh"><h2>Pro login</h2><p class="muted">For professionals and business staff.</p>
<form method="post" action="/hub/login">{'<div class="note bad">Wrong number or PIN.</div>' if err else ''}
<label class="f">WhatsApp number</label><input class="i" name="phone" required inputmode="tel" maxlength="20">
<label class="f">PIN</label><input class="i" name="pin" required type="password" inputmode="numeric" maxlength="6">
<button class="btn block" style="margin-top:16px">Log in</button></form>
<p class="muted small">Forgot your PIN? WhatsApp us from your registered number (or ask your business owner) to reset it.</p>
<p class="small">New here? <a href="/hub/join">Become a pro →</a></p></div></div>"""
    return shell(request, body, title=f"Pro login — {s.market_name}", tab="pro", app="pro", search=False)


@router.post("/login")
def login(request: Request, phone: str = Form(...), pin: str = Form(...)):
    if _limited(request, "login", 10, 900):
        return RedirectResponse("/hub/login?err=1", 303)
    with SessionLocal() as db:
        w = db.query(MWorker).filter(MWorker.phone == phone_norm(phone)).first()
        if not w or not check_pw(pin, w.pin_hash):
            return RedirectResponse("/hub/login?err=1", 303)
        return _login(request, w.id)


def _jobs_for(db, w: MWorker) -> list[tuple[MJob, float | None]]:
    out = []
    for job in db.query(MJob).filter(MJob.status == "open", MJob.category.in_(w.categories or ["-"])).order_by(MJob.id.desc()).limit(80):
        for cw, d in engine.candidates(db, job, set()):
            if cw.id == w.id:
                out.append((job, d))
                break
    return out


def _my_job(j: MJob, hid: str) -> str:
    start = f"<form method='post' action='/hub/w/job/{j.id}/start'>{hid}<button class='btn ghost sm'>▶ Start job</button></form>" if j.status == "assigned" else ""
    finish = ""
    if j.status in ("assigned", "started"):
        finish = (f"<form method='post' action='/hub/w/job/{j.id}/done' class='flex' style='margin-top:12px'>{hid}"
                  f"<input class='i grow' name='price' type='number' min='0' required value='{j.price_max:.0f}' style='max-width:200px' aria-label='Final amount'>"
                  f"<button class='btn ok sm'>✓ Work done</button></form>"
                  f"<form method='post' action='/hub/w/job/{j.id}/release' style='margin-top:8px'>{hid}<button class='btn ghost sm'>I can't do this job</button></form>")
    return (f"<div class='card sh' style='margin-bottom:12px'><div class='flex between'><b style='font-size:17px'>{icon(j.category)} {E(j.package or j.title)}</b>"
            f"<span class='pill {STATUS[j.status][1]}'>{E(STATUS[j.status][0])}</span></div><p>{E(j.details)}</p>"
            f"<div class='sum'><div class='line'><span class='muted'>Customer</span><span>{E(j.customer_name)} · <a href='tel:+{E(j.customer_phone)}'>+{E(j.customer_phone)}</a></span></div>"
            f"<div class='line'><span class='muted'>Address</span><span style='text-align:right'>{E(j.address or j.area)}, {E(j.city)}</span></div>"
            f"<div class='line'><span class='muted'>When</span><span>{E(engine.when_label(j))}</span></div>"
            f"<div class='line'><span class='muted'>Price</span><span>{engine.price_label(j)} · {'paid online to us' if j.pay_mode == 'online' else 'collect from customer'}</span></div>"
            + (f"<div class='line'><span class='muted'>Launch offer</span><span>Customer pays {engine.money(j.discount)} less — "
               f"{s.market_name} adds it to your wallet</span></div>" if j.discount and j.pay_mode == "cash" else "") + "</div>"
            f"<div class='flex' style='margin-top:12px'><a class='btn ink sm' href='tel:+{E(j.customer_phone)}'>📞 Call</a>"
            f"<a class='btn ghost sm' href='https://wa.me/{E(j.customer_phone)}'>💬 WhatsApp</a>{start}</div>{finish}</div>")


def _offer_card(j: MJob, d: float | None, hid: str) -> str:
    dist = f" · {d:.1f} km" if d is not None else ""
    return (f"<div class='card' style='margin-bottom:10px'><div class='flex between'><b>{icon(j.category)} {E(j.package or j.title)}</b>"
            f"<span class='price' style='font-size:18px'>{engine.price_label(j)}</span></div><p class='muted' style='margin:6px 0'>{E(j.details[:300])}</p>"
            f"<div class='flex small'><span class='pill'>📍 {E(j.area or j.city)}{dist}</span><span class='pill'>🕒 {E(engine.when_label(j))}</span>"
            f"{TODAY if j.urgent else ''}</div><form method='post' action='/hub/w/job/{j.id}/accept' style='margin-top:12px'>{hid}"
            f"<button class='btn block'>Accept job · काम लें</button></form></div>")


@router.get("/w", response_class=HTMLResponse)
def dashboard(request: Request, msg: str = "", err: str = ""):
    wid = current_worker(request)
    if not wid:
        return RedirectResponse("/hub/login", 303)
    with SessionLocal() as db:
        w = db.get(MWorker, wid)
        if not w:
            return RedirectResponse("/hub/login", 303)
        w.last_seen_at = now()
        db.commit()
        biz = db.get(MBusiness, w.business_id) if w.business_id else None
        hid = f"<input type='hidden' name='csrf' value='{wcsrf(w.id)}'>"
        cats = [c.name for c in db.query(MCategory).filter(MCategory.slug.in_(w.categories or ["-"]))]
        st = {"active": "<span class='pill ok'>● Active</span>", "paused": "<span class='pill warn'>Paused — contact us</span>",
              "suspended": "<span class='pill bad'>Suspended</span>"}.get(w.status, w.status)
        team = f"<span class='pill'>Team: {E(biz.name)}</span>" if biz else ""
        earned = db.query(func.coalesce(func.sum(MJob.price_final), 0)).filter(MJob.worker_id == w.id, MJob.status == "done").scalar() or 0
        mine = db.query(MJob).filter(MJob.worker_id == w.id, MJob.status.in_(["assigned", "started", "disputed"])).order_by(MJob.id).all()
        offers = _jobs_for(db, w) if w.status == "active" else []
        rating = f"★ {w.rating_sum / w.rating_n:.1f}" if w.rating_n else "—"
        b = [f"<div class='flex between' style='margin:22px 0 14px'><div class='pro'><span class='av'>{initials(w.name)}</span><div>"
             f"<h2 style='margin:0'>Namaste, {E(w.name.split()[0])}</h2><div class='flex'>{st}{VERIFIED if w.verified else NEWPRO}{team}</div></div></div>"
             f"<form method='post' action='/hub/w/available'>{hid}<button class='btn {'ghost' if w.available else 'ok'} sm'>"
             f"{'🟢 Online — go offline' if w.available else '⚪ Offline — go online'}</button></form></div>"]
        if msg:
            b.append(f"<div class='note ok'>{E(msg)}</div>")
        if err:
            b.append(f"<div class='note bad'>{E(err)}</div>")
        b.append(f"<div class='kpis'><div class='card'><b>{len(offers)}</b><span class='muted small'>new jobs near you</span></div>"
                 f"<div class='card'><b>{w.jobs_done}</b><span class='muted small'>jobs done</span></div>"
                 f"<div class='card'><b>{engine.money(earned)}</b><span class='muted small'>earned so far</span></div>"
                 f"<div class='card'><b>{rating}</b><span class='muted small'>your rating</span></div></div>")
        if mine:
            b.append("<h2 style='margin-top:26px'>My jobs · मेरे काम</h2>" + "".join(_my_job(j, hid) for j in mine))
        b.append("<h2 style='margin-top:26px'>New jobs near you · नए काम</h2>")
        if not w.business_id and w.wallet <= s.market_wallet_floor:
            b.append(f"<div class='note bad'>Pay your pending commission ({engine.money(-w.wallet)}) to get new jobs.</div>")
        b.append("".join(_offer_card(j, d, hid) for j, d in offers) or
                 "<div class='card center muted'>No open jobs right now. We'll WhatsApp you the moment one comes in near you.</div>")
        if not w.business_id:
            txs = db.query(MWalletTx).filter(MWalletTx.worker_id == w.id).order_by(MWalletTx.id.desc()).limit(15).all()
            rows = "".join(f"<tr><td>{t.created_at:%d %b}</td><td>{E(t.note)}{PENDING if t.status == 'pending' else ''}</td>"
                           f"<td style='text-align:right'>{'+' if t.amount > 0 else ''}{engine.money(t.amount)}</td></tr>" for t in txs)
            b.append(f"<h2 style='margin-top:26px'>Wallet · बटुआ</h2><div class='card'><div class='price' style='font-size:28px'>{engine.money(w.wallet)}</div>"
                     f"<span class='muted small'>{'Commission you owe from cash jobs.' if w.wallet < 0 else 'Your earnings from online-paid jobs.'}</span>")
            if w.wallet < 0:
                if s.market_upi:
                    b.append(f"<p>Pay by UPI to <b>{E(s.market_upi)}</b> and WhatsApp the screenshot — or pay online:</p>")
                b.append(f"<form method='post' action='/hub/w/topup' style='margin-top:10px'>{hid}<button class='btn sm'>Pay {engine.money(-w.wallet)} online</button></form>")
            elif w.wallet >= 100:
                b.append(f"<form method='post' action='/hub/w/payout' style='margin-top:10px'>{hid}<button class='btn ok sm'>Withdraw to {E(w.payout_to or 'UPI')}</button></form>"
                         if w.payout_to else "<p class='muted small'>Add a UPI ID to withdraw (WhatsApp us).</p>")
            b.append(f"<table class='t' style='margin-top:12px'>{rows}</table></div>" if rows else "</div>")
        b.append(f"<p class='muted small' style='margin-top:20px'>Your skills: {E(', '.join(cats) or '—')} · {E(w.area)}, {E(w.city)} · {w.radius_km:.0f} km</p>"
                 f"<form method='post' action='/hub/w/logout'>{hid}<button class='btn ghost sm'>Log out</button></form>"
                 "<p class='muted small'>Tip: add this page to your home screen — it works like an app.</p>")
        return shell(request, "".join(b), title=f"My jobs — {s.market_name} Pro", tab="pro", app="pro", search=False,
                     refresh=60 if not mine else 0)


@router.post("/w/{action}")
@router.post("/w/job/{job_id}/{action}")
def worker_action(request: Request, action: str, job_id: int = 0, csrf: str = Form(""), price: float = Form(0)):
    wid = current_worker(request)
    if not wid or not hmac.compare_digest(csrf, wcsrf(wid)) or not _same_origin(request):
        return RedirectResponse("/hub/login", 303)
    if action == "logout":
        r = RedirectResponse("/hub", 303)
        r.delete_cookie(COOKIE)
        return r
    msg = err = ""
    with SessionLocal() as db:
        w = db.get(MWorker, wid)
        job = db.get(MJob, job_id) if job_id else None
        if action == "available":
            w.available = not w.available
            db.commit()
        elif action == "accept" and job:
            ok, e = engine.accept(db, job.id, w)
            msg, err = ("Job is yours! Call the customer now." if ok else "", e)
        elif job and job.worker_id == w.id:
            if action == "start" and job.status == "assigned":
                job.status = "started"
                engine._log(job, "Work started")
                db.commit()
            elif action == "done" and job.status in ("assigned", "started"):
                engine.complete(db, job, w, price)
                msg = ("Done! Great work." if job.business_id else
                       f"Done! {engine.money(job.commission)} commission added to your wallet." if job.pay_mode == "cash"
                       else "Done! You'll be credited when the customer pays online.")
            elif action == "release" and job.status in ("assigned", "started"):
                engine.release(db, job, w)
                msg = "Job released to other pros."
        elif action == "topup" and w.wallet < 0:
            try:
                return RedirectResponse(engine.topup_link(db, w, -w.wallet), 303)
            except ch.ChannelError as e:
                err = str(e)
        elif action == "payout":
            amt = engine.request_payout(db, w)
            msg, err = (f"Payout of {engine.money(amt)} requested — usually sent within 24 hours.", "") if amt else ("", "Minimum payout is ₹100 and a UPI ID is needed.")
    return RedirectResponse(f"/hub/w?msg={quote(msg)}&err={quote(err or '')}", 303)


def offer_note(biz) -> str:
    if biz or s.market_launch_discount <= 0:
        return ""
    return (f"<div class='note ok'>🎁 <b>Launch offer:</b> {engine.money(s.market_launch_discount)} off your first booking — "
            "applied automatically, you just pay less after the service.</div>")


# ───────────────────────── policies ─────────────────────────

def _contact() -> str:
    return E(s.owner_email) if s.owner_email else "the “Need help?” form on your booking page"


def _policy(title: str, sections: list[tuple[str, str]]) -> str:
    body = "".join(f"<h2 style='margin-top:26px'>{E(h)}</h2>{t}" for h, t in sections)
    return (f"<div style='max-width:760px;margin:24px auto'><h1>{E(title)}</h1><p class='muted small'>Last updated {now():%d %B %Y}</p>"
            f"<div class='card' style='line-height:1.7'>{body}</div></div>")


@router.get("/terms", response_class=HTMLResponse)
def terms(request: Request):
    n, pct = E(s.market_name), int(s.market_commission * 100)
    return shell(request, _policy("Terms of use", [
        ("What we are", f"<p>{n} is an online platform that connects customers with independent local professionals (“pros”) and "
                        "service businesses. Pros are not our employees; each pro is responsible for the work they agree to do.</p>"),
        ("Bookings and prices", "<p>Package prices are shown before you book. Spare parts, materials or extra work are agreed between you "
                                "and the pro before the work starts. You pay after the service — in cash/UPI to the pro, or online.</p>"),
        ("Launch offers", "<p>Launch discounts apply to a customer's first booking, while the offer budget lasts, and cannot be exchanged for cash.</p>"),
        ("Cancellations", "<p>You can cancel free of charge until a pro is on the way. Repeated no-shows by customers or pros may lead to the "
                          "account being blocked.</p>"),
        ("For pros", f"<p>Joining is free. {n} keeps a {pct}% commission on each completed marketplace job (0% on bookings from a business's "
                     "own booking page). Commission on cash jobs is collected through the pro wallet. Pros must give true identity details, "
                     "behave respectfully and do the work as agreed. Pros with low ratings or complaints may be paused or removed.</p>"),
        ("For businesses", "<p>Business plans are billed monthly after the free trial and can be cancelled any time; access continues until "
                           "the end of the paid month.</p>"),
        ("Ratings and reviews", "<p>Reviews must be honest and about the actual job. We may remove abusive or fake reviews.</p>"),
        ("Not allowed", "<p>Illegal services, harassment, discrimination, or asking for payment outside the agreed price.</p>"),
        ("Problems and complaints", f"<p>Report any problem from your booking page or write to {_contact()}. We aim to respond within "
                                    "48 hours and resolve complaints within 30 days.</p>"),
        ("Liability", f"<p>{n} is an intermediary. To the extent the law allows, we are not liable for the work, conduct or property damage of "
                      "independent pros, but we will help you resolve disputes, including by stopping the pro's access.</p>"),
        ("Law", "<p>These terms are governed by the laws of India.</p>"),
    ]), title=f"Terms — {s.market_name}")


@router.get("/privacy", response_class=HTMLResponse)
def privacy(request: Request):
    n = E(s.market_name)
    return shell(request, _policy("Privacy policy", [
        ("What we collect", "<p><b>Customers:</b> name, mobile number, optional email, the address and details of the job, ratings. "
                            "<b>Pros:</b> name, mobile number, skills, area, optional email, UPI ID and an optional ID document for verification. "
                            "<b>Businesses:</b> business and owner details, staff details. We use a cookie to remember your city, your bookings "
                            "on this device and your login.</p>"),
        ("Why we use it", "<p>To match your request with a pro, send booking updates (WhatsApp, SMS or email), process payments, "
                          "verify pros, prevent fraud and improve the service.</p>"),
        ("Who sees it", "<p>Your full address and phone number are shared only with the pro (or business) who accepts your job. Payment "
                        "details are handled by our payment partners (e.g. Razorpay/PayPal); we never see your card or UPI PIN. ID documents "
                        "are kept private and used only for verification. We do not sell personal data.</p>"),
        ("How long we keep it", "<p>Booking records are kept as long as needed for service, accounts and the law. ID documents are deleted "
                                "when a pro's account is closed, unless the law requires otherwise.</p>"),
        ("Your rights", f"<p>Under India's Digital Personal Data Protection Act, 2023 you can ask to see, correct or delete your data, or withdraw "
                        f"consent for messages. Write to {_contact()}. Reply STOP to any message to stop reminders.</p>"),
        ("Contact", f"<p>{n} — grievance and privacy contact: {_contact()}.</p>"),
    ]), title=f"Privacy — {s.market_name}")


@router.get("/refunds", response_class=HTMLResponse)
def refunds(request: Request):
    return shell(request, _policy("Cancellation & refund policy", [
        ("Pay after the service", "<p>You pay only after the job is done, so there is usually nothing to refund.</p>"),
        ("Online payments", "<p>If you paid online and the work was not done or not as agreed, report it from your booking page within "
                            "7 days. After review, a full or partial refund goes back to the original payment method within 5–7 working days.</p>"),
        ("Re-work", "<p>If something isn't right, report it within 7 days and we'll arrange for the pro (or another pro) to fix it.</p>"),
        ("Business plans", "<p>Monthly plans can be cancelled any time and stay active until the end of the paid month; partial months are "
                           "not refunded.</p>"),
    ]), title=f"Refunds — {s.market_name}")
