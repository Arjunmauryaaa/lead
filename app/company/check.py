"""Free public website check (/check): business owners test their own site, see what's costing them customers, and
ask for a free improved version — inbound leads who asked to be contacted. The agents build their site and email it.
"""
from __future__ import annotations

import asyncio
import html
import logging
import re
import time
from collections import defaultdict, deque

import httpx
from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse

from app.company import sitebuilder
from app.company.studio import safe_public_url
from app.config import get_settings
from app.db import Lead, SessionLocal, now

log = logging.getLogger("leadatlas.check")
s = get_settings()
E = html.escape
router = APIRouter(include_in_schema=False)
_hits: dict[str, deque] = defaultdict(deque)


def _limited(ip: str, n: int = 12, per: int = 3600) -> bool:
    q = _hits[ip]
    t = time.time()
    while q and q[0] < t - per:
        q.popleft()
    if len(q) >= n:
        return True
    q.append(t)
    if len(_hits) > 5000:
        _hits.clear()
    return False


def score(audit: dict) -> tuple[int, list[tuple[str, str, bool]]]:
    """0-100 + checks [(label, why it matters, passed)]."""
    a = audit or {}
    load = a.get("load_ms") or 0
    checks = [
        ("Secure (https)", "Browsers show 'Not secure' and people leave.", a.get("https") is not False),
        ("Works on phones", "Most local searches happen on a phone.", a.get("mobile_friendly") is not False),
        (f"Loads fast ({load / 1000:.1f}s)" if load else "Loads fast", "Every extra second loses visitors.", 0 < load <= 3500),
        ("Google description", "What people read under your name in Google.", a.get("meta_description") is not False),
        ("Easy to book or order", "A visible way to book turns visits into customers.", bool(a.get("has_booking") or a.get("has_form"))),
        ("Chat / WhatsApp button", "Many customers prefer to message.", bool(a.get("has_chat"))),
        ("Visitor tracking", "Without it you can't tell what's working.", bool(a.get("has_analytics"))),
        ("Up to date", "An old © year makes a business look closed.", not (a.get("copyright_year") and a["copyright_year"] < now().year - 2)),
    ]
    weights = [16, 18, 14, 10, 14, 8, 8, 12]
    return sum(w for w, c in zip(weights, checks) if c[2]), checks


CSS = """body{margin:0;font:16px/1.6 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:#F4F2EC;color:#1d1d1d}
.w{max-width:760px;margin:0 auto;padding:48px 22px}h1{font:800 clamp(30px,5vw,44px)/1.1 Georgia,serif;margin:0 0 12px}
.sub{color:#555;font-size:18px;margin:0 0 28px}form.f{display:flex;gap:10px;flex-wrap:wrap}input{font:inherit;padding:14px 16px;
border:1px solid #d6d2c6;border-radius:12px;flex:1;min-width:240px;background:#fff}button{font:inherit;font-weight:700;padding:14px 22px;
border:0;border-radius:12px;background:#0E7A6E;color:#fff;cursor:pointer}.card{background:#fff;border-radius:18px;padding:28px;
margin-top:22px;box-shadow:0 10px 40px rgba(0,0,0,.06)}.score{display:flex;align-items:center;gap:22px}.ring{width:110px;height:110px;
border-radius:50%;display:grid;place-items:center;font:800 34px system-ui;color:#fff;flex:none}.row{display:flex;gap:12px;padding:12px 0;
border-bottom:1px solid #eee}.row b{display:block}.row small{color:#666}.ok{color:#1F9254;font-weight:800}.no{color:#D6453D;font-weight:800}
.err{background:#FDECEA;color:#8a1c12;padding:12px 16px;border-radius:12px;margin-top:16px}.muted{color:#777;font-size:13px}
label.c{display:flex;gap:8px;align-items:flex-start;font-size:14px;color:#444;margin:12px 0}label.c input{flex:none;min-width:0;margin-top:4px}"""


def _page(body: str, title: str = "Free website check") -> HTMLResponse:
    brand = s.agency_name if s.agency_name.lower() != "our agency" else "LeadAtlas"
    return HTMLResponse(f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{E(title)} — {E(brand)}</title><meta name="description" content="Check your business website in 20 seconds: speed, phones, Google, bookings. Free.">
<style>{CSS}</style></head><body><div class="w">{body}<p class="muted" style="margin-top:40px">Free tool by {E(brand)}.</p></div></body></html>""")


FORM = """<form class="f" method="get" action="/check"><input name="url" placeholder="yourbusiness.com" value="{v}" required>
<button>Check my website</button></form>"""


@router.get("/check", response_class=HTMLResponse)
async def check_page(request: Request, url: str = ""):
    head = ("<h1>Is your website losing you customers?</h1><p class='sub'>Free check in 20 seconds — speed, phones, "
            "Google, bookings. No sign-up.</p>")
    if not url:
        return _page(head + FORM.format(v=""))
    ip = request.client.host if request.client else "?"
    if _limited(ip):
        return _page(head + FORM.format(v=E(url)) + "<div class='err'>Too many checks from your network — try again in an hour.</div>")
    try:
        target = await asyncio.to_thread(safe_public_url, url)
    except ValueError as e:
        return _page(head + FORM.format(v=E(url)) + f"<div class='err'>{E(str(e))}</div>")
    from app.enrich import enrich_website
    async with httpx.AsyncClient(follow_redirects=True, timeout=20) as client:
        res = await enrich_website(client, target)
    audit = res.get("audit") or {}
    if not audit.get("reachable"):
        return _page(head + FORM.format(v=E(url)) + "<div class='err'>We couldn't open that website. Check the address "
                     "— or if you don't have a website yet, ask us for a free one below.</div>" + _ask(url, ""))
    if audit.get("protected"):
        return _page(head + FORM.format(v=E(url)) + "<div class='err'>That site blocks automated checks, so we can't "
                     "test it from here.</div>")
    sc, checks = score(audit)
    color = "#1F9254" if sc >= 80 else "#E8A317" if sc >= 55 else "#D6453D"
    bad = [c for c in checks if not c[2]]
    rows = "".join(f"<div class='row'><span class='{'ok' if ok else 'no'}'>{'✓' if ok else '✗'}</span><div><b>{E(lbl)}</b>"
                   f"<small>{E(why)}</small></div></div>" for lbl, why, ok in checks)
    verdict = ("Great work — your site covers the basics." if sc >= 80 else
               f"{len(bad)} things are likely costing you customers." if bad else "")
    return _page(head + FORM.format(v=E(url)) +
                 f"<div class='card'><div class='score'><div class='ring' style='background:{color}'>{sc}</div><div>"
                 f"<b style='font-size:20px'>{E(audit.get('final_url') or target)}</b><p style='margin:6px 0 0'>{E(verdict)}</p></div></div>"
                 f"<div style='margin-top:14px'>{rows}</div></div>" + (_ask(target, res.get("site_name", "")) if bad else ""),
                 f"Website score {sc}/100")


def _ask(url: str, name: str) -> str:
    return f"""<div class="card"><h2 style="font:800 26px Georgia,serif;margin:0 0 8px">Want a fixed version — free?</h2>
<p style="margin:0 0 14px;color:#555">We'll build an improved version of your website and email you the link. No payment, no obligation.</p>
<form method="post" action="/check/request"><input type="hidden" name="url" value="{E(url)}">
<div class="f" style="display:flex;gap:10px;flex-wrap:wrap"><input name="name" placeholder="Business name" value="{E(name)}" required>
<input name="email" type="email" placeholder="Your email" required></div>
<label class="c"><input type="checkbox" name="consent" value="1" required> Email me the free preview and occasional follow-ups about it. I can unsubscribe any time.</label>
<button>Send me my free preview</button></form></div>"""


@router.post("/check/request", response_class=HTMLResponse)
async def check_request(request: Request, url: str = Form(""), name: str = Form(""), email: str = Form(""), consent: str = Form("")):
    ip = request.client.host if request.client else "?"
    email = email.strip().lower()
    if _limited("req:" + ip, n=5) or not consent or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,24}", email) or len(name.strip()) < 2:
        return _page("<h1>Hmm, that didn't work</h1><p class='sub'>Please go back and fill in your business name, a valid "
                     "email and tick the box.</p>")
    asyncio.create_task(asyncio.to_thread(_fulfil, url[:300], name.strip()[:200], email))
    return _page(f"<h1>On it! ✉️</h1><p class='sub'>We're building an improved website for {E(name)} now. The link "
                 f"will arrive at {E(email)} within the hour — check your spam folder just in case.</p>")


def _fulfil(url: str, name: str, email: str) -> None:
    """Inbound request: they asked for it — build the site and email it straight away."""
    from app.company import channels as ch
    from app.company.alerts import raise_alert
    from app.company.models import Conversation, Message, Order, Site, Suppression
    from app.company.sales import _send
    from app.enrich import normalize_url
    from app.pipeline import upsert
    try:
        with SessionLocal() as db:
            if db.get(Suppression, email):
                return
            lead, _ = upsert(db, {"name": name, "website": normalize_url(url) if url else "", "emails": [email],
                                  "phones": [], "socials": {}, "source": "inbound", "source_ref": url[:200]})
            db.commit()
            if url and not lead.enriched:
                from app.enrich import enrich_website

                async def run():
                    async with httpx.AsyncClient(follow_redirects=True, timeout=20) as c:
                        return await enrich_website(c, url)
                e = asyncio.run(run())
                lead.site_audit, lead.enriched = e.get("audit") or {}, True
                lead.phones = list(dict.fromkeys((lead.phones or []) + e.get("phones", [])))[:4]
                db.commit()
            lead.status = "inbound"
            site = db.query(Site).filter(Site.lead_id == lead.id, Site.account_id.is_(None)).first() or sitebuilder.build(db, lead)
            if site.status in ("live", "paused", "cancelled"):
                raise_alert(db, "client", f"{name} used the website check", f"{email} — already a client (site {site.status}). "
                            "Reply personally if needed.", "info", notify=True, dedupe=f"inbound-client:{email}")
                return
            db.add(Order(kind="inbound", client_name=name, client_email=email, channel="inbound", site_id=site.id,
                         amount=site.setup_fee, monthly=site.monthly, currency=site.currency, status="draft",
                         notes=f"From the free website check: {url}"))
            conv = Conversation(lead_id=lead.id, channel="email", address=email, stage="engaged", site_id=site.id,
                                subject=f"Your free website preview — {name}", variant="angle:inbound")
            db.add(conv)
            db.commit()
            link = sitebuilder.public_url(site)
            raise_alert(db, "client", f"Inbound lead: {name} asked for a free preview", f"{email} · {url or 'no website'}\n"
                        f"The site is built{' and emailed' if ch.email_ready() and link else ''} automatically.", "info",
                        notify=True, ref=f"site:{site.id}", dedupe=f"inbound:{email}")
            if ch.email_ready() and link:
                db.add(_send(conv, lead, _welcome(name, site, link), "first"))
                db.commit()
            else:
                db.add(Message(conv_id=conv.id, direction="out", channel="email", body="(waiting: email or public address not connected)",
                               kind="first", status="failed", error="channel not ready"))
                db.commit()
    except Exception:  # noqa: BLE001
        log.exception("Inbound request failed for %s", email)


def _welcome(name: str, site, link: str) -> str:
    from app.company.payments import fmt
    if site.monthly > 0:
        price = (f"{fmt(site.setup_fee, site.currency)} + " if site.setup_fee else "") + f"{fmt(site.monthly, site.currency)}/month"
    else:
        price = f"{fmt(site.setup_fee, site.currency)} one-time"
    return (f"Hi {name},\n\nThanks for using the website check! Here's the improved version we built for you:\n{link}\n\n"
            f"If you'd like it live, it's {price} — hosting, updates and any changes included. Just reply with anything "
            "you'd like changed.")


def retry_pending(db) -> int:
    """Inbound requests that arrived before email/public address were connected: send them now."""
    from app.company import channels as ch
    from app.company.models import Conversation, Message, Site
    from app.company.sales import _send
    if not ch.email_ready():
        return 0
    n = 0
    for conv in db.query(Conversation).filter(Conversation.variant == "angle:inbound").limit(50):
        if db.query(Message.id).filter(Message.conv_id == conv.id, Message.status == "sent").first():
            continue
        site, lead = db.get(Site, conv.site_id), db.get(Lead, conv.lead_id)
        link = sitebuilder.public_url(site) if site else ""
        if not (site and lead and link):
            continue
        try:
            db.add(_send(conv, lead, _welcome(lead.name, site, link), "first"))
            db.commit()
            n += 1
        except Exception:  # noqa: BLE001
            db.rollback()
            break
    return n
