"""LeadAtlas as a product: freelancers and agencies pay a monthly plan to use the lead finder, the website-preview
builder and the website check. Lives at /app (sign-up, login, search, CSV export, previews, billing).

Billing is real (Razorpay in India, PayPal elsewhere) and synced every few minutes; plans unlock only when paid.
"""
from __future__ import annotations

import asyncio
import csv
import hashlib
import hmac
import html
import io
import logging
import re
import secrets
from datetime import datetime, timedelta
from urllib.parse import urlencode, urlparse

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import func, or_

from app.company import payments
from app.company import channels as ch
from app.company.alerts import raise_alert
from app.company.events import emit
from app.company.models import Account, Site
from app.config import get_settings
from app.db import Lead, SearchJob, SessionLocal, kv_get, kv_set, now
from app.tunnel import public_base

log = logging.getLogger("leadatlas.saas")
s = get_settings()
E = html.escape
router = APIRouter(prefix="/app", include_in_schema=False)
COOKIE = "la_app"
WA_PILL = ' <span class="pill on">WA</span>'
TRIAL = {"name": "Free trial", "exports": 50, "sites": 3, "searches": 2, "days": 7}
PLANS = {
    "starter": {"name": "Starter", "USD": 19, "INR": 999, "exports": 1000, "sites": 30, "searches": 10},
    "pro": {"name": "Pro", "USD": 49, "INR": 2499, "exports": 5000, "sites": 200, "searches": 50},
}


# ───────────────────────── auth ─────────────────────────

def _secret() -> bytes:
    with SessionLocal() as db:
        d = kv_get(db, "saas_secret")
        if not d.get("k"):
            d = {"k": secrets.token_hex(32)}
            kv_set(db, "saas_secret", d)
        return d["k"].encode()


def hash_pw(pw: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    return f"{salt}${hashlib.pbkdf2_hmac('sha256', pw.encode(), salt.encode(), 240_000).hex()}"


def check_pw(pw: str, stored: str) -> bool:
    salt = stored.split("$", 1)[0]
    return hmac.compare_digest(hash_pw(pw, salt), stored)


def _sign(v: str) -> str:
    return hmac.new(_secret(), v.encode(), hashlib.sha256).hexdigest()


def _token(aid: int) -> str:
    exp = int((now() + timedelta(days=30)).timestamp())
    return f"{aid}.{exp}.{_sign(f'{aid}.{exp}')}"


def current(request: Request) -> Account | None:
    tok = request.cookies.get(COOKIE, "")
    parts = tok.split(".")
    if len(parts) != 3 or not hmac.compare_digest(_sign(f"{parts[0]}.{parts[1]}"), parts[2]):
        return None
    if int(parts[1]) < now().timestamp():
        return None
    with SessionLocal() as db:
        a = db.get(Account, int(parts[0]))
        if a:
            db.expunge(a)
        return a


def csrf(a: Account) -> str:
    return _sign(f"csrf:{a.id}")[:32]


def _same_origin(request: Request) -> bool:
    org = request.headers.get("origin") or request.headers.get("referer") or ""
    return not org or urlparse(org).netloc == request.headers.get("host", "")


def _login_response(aid: int, request: Request, to: str = "/app") -> RedirectResponse:
    r = RedirectResponse(to, 303)
    r.set_cookie(COOKIE, _token(aid), max_age=30 * 86400, httponly=True, samesite="lax",
                 secure=request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https")
    return r


# ───────────────────────── plans & limits ─────────────────────────

def limits(a: Account) -> dict:
    if a.plan in PLANS and (not a.paid_until or a.paid_until > now() - timedelta(days=3)):
        return {**PLANS[a.plan], "active": True}
    if a.plan == "trial" and a.trial_ends_at and a.trial_ends_at > now():
        return {**TRIAL, "active": True}
    return {**TRIAL, "name": "Expired", "exports": 0, "sites": 0, "searches": 0, "active": False}


def usage(db, a: Account) -> dict:
    month = f"{now():%Y-%m}"
    start = datetime(now().year, now().month, 1)
    return {"exports": a.exported if a.exports_month == month else 0,
            "sites": db.query(func.count(Site.id)).filter(Site.account_id == a.id, Site.created_at >= start).scalar() or 0,
            "searches": db.query(func.count(SearchJob.id)).filter(SearchJob.kind == f"saas:{a.id}", SearchJob.created_at >= start).scalar() or 0}


def mrr(db) -> float:
    from app.company.clients import to_usd
    tot = 0.0
    for plan, cur in db.query(Account.plan, Account.currency).filter(Account.plan.in_(list(PLANS)), Account.sub_status == "active"):
        tot += to_usd(PLANS[plan].get(cur, PLANS[plan]["USD"]), cur)
    return round(tot, 2)


def price(plan: str, cur: str) -> str:
    return payments.fmt(PLANS[plan].get(cur, PLANS[plan]["USD"]), cur)


# ───────────────────────── pages ─────────────────────────

CSS = """*{box-sizing:border-box}body{margin:0;font:15px/1.55 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:#0B0D12;color:#E9ECF2}
a{color:#C8F560}.w{max-width:1120px;margin:0 auto;padding:28px 22px}nav{display:flex;justify-content:space-between;align-items:center;margin-bottom:26px}
.logo{font:800 20px system-ui;color:#fff;text-decoration:none}.logo i{color:#C8F560;font-style:normal}
.btn{display:inline-block;font:inherit;font-weight:700;padding:11px 18px;border-radius:11px;border:0;background:#C8F560;color:#10130A;
cursor:pointer;text-decoration:none}.btn.g{background:#1A1E28;color:#E9ECF2;border:1px solid #2A2F3B}.btn.sm{padding:7px 12px;font-size:13px}
h1{font:800 clamp(32px,5vw,54px)/1.05 system-ui;letter-spacing:-1.5px;margin:30px 0 14px}h2{margin:0 0 12px}
.lead{font-size:19px;color:#A8AFBF;max-width:720px}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:14px;margin:26px 0}
.card{background:#12151D;border:1px solid #222734;border-radius:16px;padding:22px}.card b{font-size:17px}.muted{color:#8B91A1}
.price{font:800 38px system-ui;margin:8px 0}.price small{font-size:15px;color:#8B91A1;font-weight:500}
input,select{font:inherit;padding:11px 13px;border-radius:10px;border:1px solid #2A2F3B;background:#0B0D12;color:#E9ECF2;width:100%}
form.s{display:grid;grid-template-columns:2fr 2fr auto auto auto auto;gap:10px;align-items:center}
label.t{display:flex;gap:6px;align-items:center;white-space:nowrap;font-size:13px;color:#A8AFBF}label.t input{width:auto}
table{width:100%;border-collapse:collapse;font-size:13.5px}th{text-align:left;color:#8B91A1;font-size:11.5px;text-transform:uppercase;
letter-spacing:.06em;padding:9px 10px;border-bottom:1px solid #222734}td{padding:10px;border-bottom:1px solid #1A1E28;vertical-align:top}
.pill{display:inline-block;padding:2px 9px;border-radius:99px;background:#1A1E28;font-size:12px;color:#A8AFBF}.pill.on{background:rgba(200,245,96,.14);color:#C8F560}
.bar{height:6px;border-radius:9px;background:#1A1E28;overflow:hidden;margin-top:6px}.bar i{display:block;height:100%;background:#C8F560}
.err{background:rgba(255,92,108,.12);color:#FF8F9A;padding:11px 14px;border-radius:10px;margin:12px 0}
.auth{max-width:420px;margin:40px auto}.auth input{margin-bottom:12px}@media(max-width:860px){form.s{grid-template-columns:1fr 1fr}}"""


def _page(body: str, a: Account | None = None, title: str = "LeadAtlas") -> HTMLResponse:
    right = (f"<span class='muted' style='margin-right:12px'>{E(a.email)}</span><a class='btn g sm' href='/app/billing'>Plan</a> "
             f"<form method='post' action='/app/logout' style='display:inline'><input type='hidden' name='csrf' value='{csrf(a)}'>"
             f"<button class='btn g sm'>Log out</button></form>") if a else \
        "<a class='btn g sm' href='/app/login'>Log in</a> <a class='btn sm' href='/app/signup'>Start free</a>"
    return HTMLResponse(f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{E(title)}</title><meta name="description" content="Find local businesses that need a website, with emails and phones — and send them a ready-made website preview."><style>{CSS}</style></head>
<body><div class="w"><nav><a class="logo" href="/app">Lead<i>Atlas</i></a><div>{right}</div></nav>{body}
<p class="muted" style="margin-top:50px;font-size:12px">Business contact data from public sources (maps and business websites). You are responsible
for contacting businesses lawfully (e.g. GDPR, CAN-SPAM) and honouring opt-outs. <a href="/check">Free website check</a></p></div></body></html>""")


def landing(cur: str) -> str:
    cards = "".join(f"<div class='card'><b>{p['name']}</b><div class='price'>{price(k, cur)}<small>/month</small></div>"
                    f"<div class='muted'>{p['exports']:,} lead exports · {p['sites']} website previews · {p['searches']} new-area "
                    f"searches a month</div></div>" for k, p in PLANS.items())
    return (f"<h1>Find businesses that need you.<br>Send them their new website.</h1><p class='lead'>Search local businesses worldwide "
            "— with emails, phones and WhatsApp — filter the ones with no website or a weak one, and build each a ready-to-send "
            "website preview in one click. Built for freelancers and agencies.</p>"
            "<p><a class='btn' href='/app/signup'>Start 7-day free trial</a> <a class='btn g' href='/check'>Try the free website check</a></p>"
            f"<div class='grid'><div class='card'><b>🔎 Lead finder</b><p class='muted'>Restaurants, cafés, salons, clinics, agents… "
            "by city or country. Website status, speed and mobile checks included.</p></div><div class='card'><b>⚡ Website previews</b>"
            "<p class='muted'>One click builds a modern site from the business's own details — send the link, close the deal.</p></div>"
            "<div class='card'><b>⬇️ CSV export</b><p class='muted'>Take your leads into any CRM or mail tool.</p></div></div>"
            f"<h2>Pricing</h2><div class='grid'><div class='card'><b>Free trial</b><div class='price'>0<small> for 7 days</small></div>"
            f"<div class='muted'>{TRIAL['exports']} exports · {TRIAL['sites']} previews · no card</div></div>{cards}</div>")


@router.get("", response_class=HTMLResponse)
def home(request: Request, what: str = "", where: str = "", email: int = 0, nosite: int = 0, wa: int = 0, msg: str = ""):
    a = current(request)
    if not a:
        cur = "INR" if "IN" in (request.headers.get("cf-ipcountry", "") or request.headers.get("accept-language", "")[:5].upper()) else "USD"
        return _page(landing(cur), title="LeadAtlas — find businesses that need a website")
    with SessionLocal() as db:
        lim, use = limits(a), usage(db, a)
        rows, total = [], 0
        if what or where:
            q = _search(db, what, where, email, nosite, wa)
            total = q.count()
            rows = q.limit(50).all()
        mine = db.query(Site).filter(Site.account_id == a.id).order_by(Site.id.desc()).limit(12).all()
        names = {l.id: l.name for l in db.query(Lead).filter(Lead.id.in_([m.lead_id for m in mine]))} if mine else {}
    meter = lambda k: (f"<div class='card'><span class='muted'>{k.title()} this month</span><b style='display:block;font-size:22px'>"  # noqa: E731
                       f"{use[k]:,} / {lim[k]:,}</b><div class='bar'><i style='width:{min(100, int(use[k] / max(1, lim[k]) * 100))}%'></i></div></div>")
    banner = ""
    if not lim["active"]:
        banner = "<div class='err'>Your trial has ended. <a href='/app/billing'>Choose a plan</a> to keep searching.</div>"
    elif a.plan == "trial":
        banner = f"<div class='card' style='margin-bottom:14px'>Free trial — {max(0, (a.trial_ends_at - now()).days)} days left. <a href='/app/billing'>See plans</a></div>"
    qs = urlencode({"what": what, "where": where, "email": email, "nosite": nosite, "wa": wa})
    tok = csrf(a)
    table = ""
    if what or where:
        if rows:
            table = (f"<div class='card' style='margin-top:14px;padding:0;overflow:auto'><div style='display:flex;justify-content:space-between;"
                     f"padding:16px 18px'><b>{total:,} businesses</b><a class='btn sm' href='/app/export?{qs}'>⬇ Export CSV</a></div><table><thead><tr>"
                     "<th>Business</th><th>Where</th><th>Website</th><th>Email</th><th>Phone</th><th></th></tr></thead><tbody>" +
                     "".join(f"<tr><td><b>{E(l.name)}</b><br><span class='muted'>{E(l.category)}</span></td><td>{E(l.city)}<br>"
                             f"<span class='muted'>{E(l.country)}</span></td><td>{'<span class=pill>none</span>' if not l.website else E(l.website[:40])}"
                             f"{'' if not l.site_audit or not l.website else '<br><span class=muted>' + ('mobile ✗ ' if (l.site_audit or {}).get('mobile_friendly') is False else '') + ('slow ' if ((l.site_audit or {}).get('load_ms') or 0) > 3500 else '') + '</span>'}</td>"
                             f"<td>{E((l.emails or [''])[0])}</td><td>{E((l.phones or [''])[0])}{WA_PILL if l.wa_status in ('confirmed', 'likely') else ''}</td>"
                             f"<td><form method='post' action='/app/build'><input type='hidden' name='csrf' value='{tok}'><input type='hidden' name='lead_id' value='{l.id}'>"
                             f"<button class='btn g sm'>⚡ Preview</button></form></td></tr>" for l in rows) + "</tbody></table></div>")
        else:
            table = (f"<div class='card' style='margin-top:14px'><b>No businesses here yet.</b><p class='muted'>We can collect this area for you "
                     f"— it takes about 10–30 minutes.</p><form method='post' action='/app/collect'><input type='hidden' name='csrf' value='{tok}'>"
                     f"<input type='hidden' name='what' value='{E(what)}'><input type='hidden' name='where' value='{E(where)}'>"
                     f"<button class='btn'>Collect “{E(what)}” in {E(where)}</button></form></div>")
    sites = "".join(f"<tr><td>{E(names.get(m.lead_id, ''))}</td><td><a href='/s/{m.slug}' target='_blank'>{E(public_base() + '/s/' + m.slug if public_base() else '/s/' + m.slug)}</a></td>"
                    f"<td>{m.views} views</td></tr>" for m in mine)
    body = (banner + (f"<div class='err'>{E(msg)}</div>" if msg else "") +
            f"<div class='grid'>{meter('exports')}{meter('sites')}{meter('searches')}</div>"
            f"<form class='s' method='get' action='/app'><input name='what' placeholder='What? e.g. restaurants, salons, dentists' value='{E(what)}'>"
            f"<input name='where' placeholder='Where? e.g. Dubai, London, India' value='{E(where)}'>"
            f"<label class='t'><input type='checkbox' name='email' value='1' {'checked' if email else ''}> has email</label>"
            f"<label class='t'><input type='checkbox' name='nosite' value='1' {'checked' if nosite else ''}> no website</label>"
            f"<label class='t'><input type='checkbox' name='wa' value='1' {'checked' if wa else ''}> WhatsApp</label><button class='btn'>Search</button></form>"
            + table + (f"<div class='card' style='margin-top:14px'><b>Your website previews</b><table style='margin-top:8px'>{sites}</table>"
                       "<p class='muted'>Send the link to the business owner. The banner shows your brand and email.</p></div>" if mine else ""))
    return _page(body, a, "LeadAtlas — dashboard")


def _search(db, what, where, email, nosite, wa):
    q = db.query(Lead).filter(Lead.status.notin_(["studio", "inbound"]))
    for w in [x for x in re.split(r"\s*,\s*|\s+", what.strip()) if len(x) > 2][:3]:
        stem = w[:-1] if w.lower().endswith("s") else w
        q = q.filter(or_(Lead.category.ilike(f"%{stem}%"), Lead.name.ilike(f"%{stem}%")))
    if where.strip():
        like = f"%{where.strip()}%"
        q = q.filter(or_(Lead.city.ilike(like), Lead.country.ilike(like), Lead.address.ilike(like)))
    if email:
        q = q.filter(func.json_array_length(Lead.emails) > 0)
    if nosite:
        q = q.filter(Lead.has_website.is_(False))
    if wa:
        q = q.filter(Lead.wa_status.in_(["confirmed", "likely"]))
    return q.order_by(Lead.score.desc())


@router.get("/export")
def export(request: Request, what: str = "", where: str = "", email: int = 0, nosite: int = 0, wa: int = 0):
    a = current(request)
    if not a:
        return RedirectResponse("/app/login", 303)
    with SessionLocal() as db:
        acc = db.get(Account, a.id)
        lim, use = limits(acc), usage(db, acc)
        room = lim["exports"] - use["exports"]
        if room <= 0:
            return RedirectResponse("/app?" + urlencode({"what": what, "where": where, "msg": "Export limit reached for this month — upgrade your plan for more."}), 303)
        rows = _search(db, what, where, email, nosite, wa).limit(min(room, 5000)).all()
        month = f"{now():%Y-%m}"
        acc.exported = (acc.exported if acc.exports_month == month else 0) + len(rows)
        acc.exports_month = month
        db.commit()
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["name", "category", "address", "city", "country", "website", "has_website", "emails", "phones", "whatsapp",
                    "rating", "reviews", "mobile_friendly", "https", "load_ms", "opportunity"])
        for l in rows:
            au = l.site_audit or {}
            w.writerow([l.name, l.category, l.address, l.city, l.country, l.website, l.has_website, "; ".join(l.emails or []),
                        "; ".join(l.phones or []), l.wa_number if l.wa_status in ("confirmed", "likely") else "", l.rating or "",
                        l.reviews or "", au.get("mobile_friendly", ""), au.get("https", ""), au.get("load_ms", ""), l.pitch_summary])
    fn = re.sub(r"[^a-z0-9]+", "-", f"leads {what} {where}".lower()).strip("-")[:60] or "leads"
    return Response(buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{fn}.csv"'})


@router.post("/build")
async def build(request: Request, lead_id: int = Form(...), csrf_: str = Form("", alias="csrf")):
    a = current(request)
    if not a or not _same_origin(request) or not hmac.compare_digest(csrf_, csrf(a)):
        return RedirectResponse("/app/login", 303)

    def work():
        from app.company import sitebuilder
        with SessionLocal() as db:
            acc = db.get(Account, a.id)
            if usage(db, acc)["sites"] >= limits(acc)["sites"]:
                return None, "Website-preview limit reached for this month — upgrade your plan for more."
            lead = db.get(Lead, lead_id)
            if not lead:
                return None, "Business not found."
            site = db.query(Site).filter(Site.lead_id == lead.id, Site.account_id == acc.id).first() or sitebuilder.build(db, lead, acc)
            return site.slug, ""
    slug, err = await asyncio.to_thread(work)
    return RedirectResponse(f"/s/{slug}" if slug else "/app?" + urlencode({"msg": err}), 303)


@router.post("/collect")
async def collect(request: Request, what: str = Form(""), where: str = Form(""), csrf_: str = Form("", alias="csrf")):
    a = current(request)
    if not a or not _same_origin(request) or not hmac.compare_digest(csrf_, csrf(a)):
        return RedirectResponse("/app/login", 303)
    with SessionLocal() as db:
        acc = db.get(Account, a.id)
        if usage(db, acc)["searches"] >= limits(acc)["searches"] or len(what.strip()) < 2 or len(where.strip()) < 2:
            return RedirectResponse("/app?" + urlencode({"what": what, "where": where, "msg": "New-area search limit reached for this month."}), 303)
    from app.pipeline import create_job, run_search
    from app.sources import available_sources
    srcs = [x for x in ("maps", "web") if available_sources().get(x)] or ["maps"]
    jid = create_job(what.strip()[:120], where.strip()[:160], srcs, kind=f"saas:{a.id}")
    asyncio.create_task(run_search(jid, what.strip()[:120], where.strip()[:160], srcs, 100, True))
    emit("growth", "step", f"Subscriber asked for “{what}” in {where} — lead engine collecting")
    return RedirectResponse("/app?" + urlencode({"what": what, "where": where, "msg": "Collecting now — refresh in 10–30 minutes."}), 303)


# ───────────────────────── sign-up / login ─────────────────────────

def _auth_form(kind: str, err: str = "", email: str = "") -> str:
    extra = ("<input name='name' placeholder='Your name' required><input name='brand' placeholder='Your agency / brand name (shown on previews)'>"
             "<select name='currency'><option value='USD'>Pay in USD (PayPal)</option><option value='INR'>Pay in ₹ INR (UPI / cards)</option></select>"
             "<label class='t' style='margin:10px 0'><input type='checkbox' name='terms' value='1' required> I'll contact businesses lawfully and honour opt-outs.</label>") if kind == "signup" else ""
    title = "Start your free 7-day trial" if kind == "signup" else "Log in"
    return (f"<div class='auth card'><h2>{title}</h2>{f'<div class=err>{E(err)}</div>' if err else ''}<form method='post' action='/app/{kind}'>"
            f"<input name='email' type='email' placeholder='Email' value='{E(email)}' required>"
            f"<input name='password' type='password' placeholder='Password (8+ characters)' minlength='8' required>{extra}"
            f"<button class='btn' style='width:100%'>{'Create account' if kind == 'signup' else 'Log in'}</button></form>"
            + ("<p class='muted'>Have an account? <a href='/app/login'>Log in</a></p>" if kind == "signup" else
               "<p class='muted'>New here? <a href='/app/signup'>Start free</a></p>") + "</div>")


@router.get("/signup", response_class=HTMLResponse)
def signup_page():
    return _page(_auth_form("signup"), title="Sign up — LeadAtlas")


@router.post("/signup")
def signup(request: Request, email: str = Form(...), password: str = Form(...), name: str = Form(""), brand: str = Form(""),
           currency: str = Form("USD"), terms: str = Form("")):
    email = email.strip().lower()
    if not _same_origin(request):
        return RedirectResponse("/app/signup", 303)
    if not terms or len(password) < 8 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,24}", email):
        return _page(_auth_form("signup", "Please use a valid email, an 8+ character password and accept the terms.", email))
    with SessionLocal() as db:
        if db.query(Account.id).filter(Account.email == email).first():
            return _page(_auth_form("signup", "That email already has an account — log in instead.", email))
        a = Account(email=email, name=name.strip()[:120], brand=brand.strip()[:120], pw_hash=hash_pw(password),
                    currency="INR" if currency == "INR" else "USD", plan="trial", trial_ends_at=now() + timedelta(days=TRIAL["days"]),
                    last_login_at=now())
        db.add(a)
        db.commit()
        raise_alert(db, "client", f"New LeadAtlas trial: {email}", f"{name} · {brand or 'no brand'} · pays in {a.currency}", "info",
                    ref=f"acct:{a.id}", dedupe=f"signup:{a.id}")
        emit("cro", "received", f"New subscriber trial: {brand or name or email}")
        return _login_response(a.id, request)


@router.get("/login", response_class=HTMLResponse)
def login_page():
    return _page(_auth_form("login"), title="Log in — LeadAtlas")


_fails: dict[str, list[float]] = {}


@router.post("/login")
def login(request: Request, email: str = Form(...), password: str = Form(...)):
    email = email.strip().lower()
    ip = request.client.host if request.client else "?"
    t = now().timestamp()
    f = [x for x in _fails.get(ip, []) if x > t - 900]
    if len(f) >= 8:
        return _page(_auth_form("login", "Too many attempts — try again in 15 minutes.", email))
    with SessionLocal() as db:
        a = db.query(Account).filter(Account.email == email).first()
        if not a or not check_pw(password, a.pw_hash):
            _fails[ip] = [*f, t]
            return _page(_auth_form("login", "Wrong email or password.", email))
        a.last_login_at = now()
        db.commit()
        return _login_response(a.id, request)


@router.post("/logout")
def logout():
    r = RedirectResponse("/app", 303)
    r.delete_cookie(COOKIE)
    return r


# ───────────────────────── billing ─────────────────────────

@router.get("/billing", response_class=HTMLResponse)
def billing_page(request: Request, msg: str = ""):
    a = current(request)
    if not a:
        return RedirectResponse("/app/login", 303)
    tok = csrf(a)
    cards = "".join(f"<div class='card'><b>{p['name']}</b><div class='price'>{price(k, a.currency)}<small>/month</small></div>"
                    f"<div class='muted'>{p['exports']:,} exports · {p['sites']} previews · {p['searches']} new-area searches</div>"
                    + ("<p><span class='pill on'>Your plan</span></p>" if a.plan == k and a.sub_status == "active" else
                       f"<form method='post' action='/app/billing' style='margin-top:14px'><input type='hidden' name='csrf' value='{tok}'>"
                       f"<input type='hidden' name='plan' value='{k}'><button class='btn' style='width:100%'>Choose {p['name']}</button></form>")
                    + "</div>" for k, p in PLANS.items())
    cancel = ""
    if a.plan in PLANS and a.sub_status == "active":
        cancel = (f"<form method='post' action='/app/billing/cancel'><input type='hidden' name='csrf' value='{tok}'>"
                  "<button class='btn g sm'>Cancel subscription</button></form><p class='muted'>You keep access until the end of the paid month.</p>")
    lim = limits(a)
    return _page(f"<h2>Your plan: {E(lim['name'])}</h2>{f'<div class=err>{E(msg)}</div>' if msg else ''}"
                 f"<p class='muted'>Billed in {a.currency} via {'Razorpay (UPI, cards)' if a.currency == 'INR' else 'PayPal or card'}. Cancel any time.</p>"
                 f"<div class='grid'>{cards}</div>{cancel}", a, "Billing — LeadAtlas")


@router.post("/billing")
async def billing_start(request: Request, plan: str = Form(...), csrf_: str = Form("", alias="csrf")):
    a = current(request)
    if not a or plan not in PLANS or not _same_origin(request) or not hmac.compare_digest(csrf_, csrf(a)):
        return RedirectResponse("/app/login", 303)
    provider = payments.pick(a.currency)
    if not provider:
        return RedirectResponse("/app/billing?" + urlencode({"msg": "Payments are being set up — please try again soon."}), 303)

    def work():
        base = public_base() or str(request.base_url).rstrip("/")
        res = payments.create_subscription(provider, name=f"LeadAtlas {PLANS[plan]['name']}", setup=0,
                                           monthly=PLANS[plan].get(a.currency, PLANS[plan]["USD"]), currency=a.currency,
                                           ref=f"acct:{a.id}", return_url=f"{base}/app/billing/return")
        with SessionLocal() as db:
            acc = db.get(Account, a.id)
            acc.provider, acc.pay_ref, acc.pay_url, acc.pending_plan = provider, res["ref"], res["url"], plan
            db.commit()
        return res["url"]
    try:
        url = await asyncio.to_thread(work)
    except ch.ChannelError as e:
        log.warning("SaaS checkout failed: %s", e)
        return RedirectResponse("/app/billing?" + urlencode({"msg": "Checkout is unavailable right now — please try again in a minute."}), 303)
    return RedirectResponse(url, 303)


@router.get("/billing/return")
async def billing_return(request: Request):
    a = current(request)
    if a:
        def work():
            with SessionLocal() as db:
                sync_account(db, db.get(Account, a.id))
        try:
            await asyncio.to_thread(work)
        except ch.ChannelError:
            pass
    return RedirectResponse("/app/billing?" + urlencode({"msg": "Thanks! Your plan activates as soon as the payment is confirmed (usually seconds)."}), 303)


@router.post("/billing/cancel")
async def billing_cancel(request: Request, csrf_: str = Form("", alias="csrf")):
    a = current(request)
    if not a or not _same_origin(request) or not hmac.compare_digest(csrf_, csrf(a)):
        return RedirectResponse("/app/login", 303)

    def work():
        with SessionLocal() as db:
            acc = db.get(Account, a.id)
            end = payments.cancel_subscription(acc.provider, acc.pay_ref) if acc.pay_ref else None
            acc.sub_status = "cancelling"
            acc.paid_until = end or acc.paid_until
            db.commit()
            raise_alert(db, "cancel", f"Subscriber cancelling: {acc.email}", f"Plan {acc.plan}, ends {end:%d %b %Y}" if end else "",
                        "money", ref=f"acct:{acc.id}", dedupe=f"acct-cancel:{acc.id}:{now():%Y%m}")
    try:
        await asyncio.to_thread(work)
    except ch.ChannelError as e:
        return RedirectResponse("/app/billing?" + urlencode({"msg": f"Couldn't cancel automatically ({e}). Reply to any email from us and we'll do it."}), 303)
    return RedirectResponse("/app/billing?" + urlencode({"msg": "Cancelled. You keep access until the end of the paid month."}), 303)


def sync_account(db, a: Account) -> str:
    if not a or not a.pay_ref or not payments.ready(a.provider):
        return ""
    db.commit()
    st = payments.subscription_state(a.provider, a.pay_ref)
    a.pay_ref = st["ref"]
    changed = ""
    if st["status"] in ("active", "past_due"):
        if a.plan != (a.pending_plan or a.plan) or a.sub_status not in ("active", "cancelling"):
            first = a.plan not in PLANS
            a.plan, a.sub_status, changed = a.pending_plan or a.plan, "active", "activated"
            raise_alert(db, "payment", f"{'New' if first else 'Changed'} LeadAtlas subscriber: {a.email}",
                        f"{PLANS[a.plan]['name']} — {price(a.plan, a.currency)}/month via {payments.NAMES.get(a.provider)}.",
                        "money", ref=f"acct:{a.id}", dedupe=f"acct-paid:{a.id}:{a.plan}")
        a.paid_until = st.get("period_end") or a.paid_until
    elif st["status"] in ("halted", "cancelled") and a.plan in PLANS:
        if not a.paid_until or a.paid_until < now():
            a.plan, a.sub_status, changed = "cancelled", st["status"], "ended"
    db.commit()
    from app.company.clients import book_payments
    book_payments(db, st["payments"], who=f"LeadAtlas {a.email}", source=a.provider,
                  first_cat="LeadAtlas subscriptions", next_cat="LeadAtlas subscriptions")
    return changed


def sync_accounts(db) -> int:
    n = 0
    for a in db.query(Account).filter(Account.pay_ref != "").limit(500):
        try:
            if sync_account(db, a):
                n += 1
        except ch.ChannelError as e:
            db.rollback()
            log.warning("Account %s billing sync failed: %s", a.id, e)
    return n


def overview(db) -> dict:
    rows = db.query(Account).order_by(Account.id.desc()).limit(100).all()
    return {"mrr": mrr(db), "total": db.query(func.count(Account.id)).scalar() or 0,
            "paying": db.query(func.count(Account.id)).filter(Account.plan.in_(list(PLANS)), Account.sub_status == "active").scalar() or 0,
            "trials": db.query(func.count(Account.id)).filter(Account.plan == "trial", Account.trial_ends_at > now()).scalar() or 0,
            "items": [{"id": a.id, "email": a.email, "brand": a.brand, "plan": a.plan, "currency": a.currency,
                       "sub_status": a.sub_status, "exported": a.exported, "created_at": a.created_at.isoformat() + "Z",
                       "last_login_at": a.last_login_at.isoformat() + "Z" if a.last_login_at else None} for a in rows]}
