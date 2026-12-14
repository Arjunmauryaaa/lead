"""The website studio: sell websites anywhere (Fiverr, Upwork, Instagram, WhatsApp, walk-ins) and let the software do the work.

  paste a business name + city, a Google Maps link or their current website → a finished website in about a minute
  → send the preview → take payment (Razorpay/PayPal link, or on Fiverr/Upwork) → deliver as a hosted site or a ZIP.
"""
from __future__ import annotations

import asyncio
import io
import ipaddress
import logging
import re
import socket
import zipfile
from urllib.parse import unquote_plus, urlparse

import httpx

from app.company import clients, payments, sitebuilder
from app.company import channels as ch
from app.company.alerts import raise_alert
from app.company.events import emit
from app.company.models import Order, Site
from app.config import get_settings
from app.db import Lead, SessionLocal, now
from app.pipeline import upsert

log = logging.getLogger("leadatlas.studio")
s = get_settings()
MAPS_PLACE = re.compile(r"/place/([^/@]+)/@(-?\d+\.\d+),(-?\d+\.\d+)")
MAPS_AT = re.compile(r"@(-?\d+\.\d+),(-?\d+\.\d+)")


def safe_public_url(url: str) -> str:
    """Only fetch real public websites (never this server or a private network)."""
    u = url.strip()
    if not re.match(r"^https?://", u, re.I):
        u = "https://" + u
    host = urlparse(u).hostname or ""
    if not host or "." not in host:
        raise ValueError("That doesn't look like a website address.")
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as e:
        raise ValueError("That website doesn't exist (no DNS record).") from e
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise ValueError("That address isn't a public website.")
    return u


async def _nominatim(client: httpx.AsyncClient, path: str, **params) -> list | dict:
    from app.sources import _nominatim_lock
    async with _nominatim_lock:
        r = await client.get(f"https://nominatim.openstreetmap.org/{path}", params={"format": "jsonv2", "addressdetails": 1, **params},
                             headers={"User-Agent": s.user_agent, "Accept-Language": "en"}, timeout=20)
        await asyncio.sleep(1.0)
    return r.json() if r.status_code == 200 else ([] if path == "search" else {})


def _from_place(p: dict, fallback_name: str = "") -> dict:
    a = p.get("address") or {}
    return {"name": p.get("name") or fallback_name or (p.get("display_name") or "").split(",")[0],
            "category": (p.get("type") or p.get("category") or "").replace("_", " ").title(),
            "address": p.get("display_name", "")[:480], "city": a.get("city") or a.get("town") or a.get("village") or a.get("state", ""),
            "country": a.get("country", ""), "lat": float(p["lat"]) if p.get("lat") else None,
            "lon": float(p["lon"]) if p.get("lon") else None}


async def find_business(text: str) -> dict:
    """→ lead dict for upsert(). Raises ValueError with a human message when nothing usable is found."""
    from app.enrich import enrich_website
    from app.sources import BROWSER_UA
    q = (text or "").strip()
    if len(q) < 3:
        raise ValueError("Type a business name and city, or paste a Google Maps link or their website.")
    base = {"source": "studio", "source_ref": q[:200], "emails": [], "phones": [], "socials": {}, "website": ""}
    async with httpx.AsyncClient(follow_redirects=True, timeout=20, headers={"User-Agent": BROWSER_UA}) as client:
        if re.match(r"^https?://", q) and re.search(r"google\.[^/]+/maps|maps\.app\.goo\.gl|goo\.gl/maps", q):
            url = q
            if "goo.gl" in q:
                url = str((await client.get(q)).url)
            m = MAPS_PLACE.search(url)
            at = MAPS_AT.search(url)
            name = unquote_plus(m.group(1)) if m else ""
            lat, lon = (float(m.group(2)), float(m.group(3))) if m else ((float(at.group(1)), float(at.group(2))) if at else (None, None))
            if not name and lat is None:
                raise ValueError("Couldn't read that Google Maps link — open the business in Maps and copy the link from the address bar.")
            d = {**base, "name": name, "lat": lat, "lon": lon}
            if lat is not None:
                rev = await _nominatim(client, "reverse", lat=lat, lon=lon, zoom=18)
                if rev:
                    d.update({k: v for k, v in _from_place(rev, name).items() if v not in (None, "") and k != "name"})
            if not d.get("name"):
                raise ValueError("Couldn't find the business name in that link.")
            return d
        if re.match(r"^(https?://)?[\w-]+(\.[\w-]+)+(/.*)?$", q) and " " not in q:
            url = safe_public_url(q)
            e = await enrich_website(client, url)
            if not (e.get("audit") or {}).get("reachable"):
                raise ValueError("That website didn't load. Check the address, or type the business name and city instead.")
            name = e.get("site_name") or urlparse(url).hostname.replace("www.", "").split(".")[0].title()
            d = {**base, "name": name, "website": url, "emails": e.get("emails", []), "phones": e.get("phones", []),
                 "socials": e.get("socials", {})}
            hits = await _nominatim(client, "search", q=name, limit=1)
            if hits:
                d.update({k: v for k, v in _from_place(hits[0], name).items() if v not in (None, "") and k != "name"})
            d["_audit"] = e.get("audit") or {}
            return d
    with SessionLocal() as db:
        like = q.split(",")[0].strip()
        hit = db.query(Lead).filter(Lead.name.ilike(f"%{like}%")).order_by(Lead.score.desc()).first()
        if hit and len(like) >= 4:
            return {"_lead_id": hit.id}
    async with httpx.AsyncClient(timeout=20) as client:
        hits = await _nominatim(client, "search", q=q, limit=1)
    if not hits:
        raise ValueError("Couldn't find that business on the map. Try “Name, City”, a Google Maps link or their website.")
    return {**base, **_from_place(hits[0], q.split(",")[0].strip())}


def _symbol(cur: str) -> str:
    return payments.SYMBOL.get(cur, cur + " ")


async def create_order(text: str, *, channel: str, client_name: str, client_email: str, amount: float, monthly: float,
                       currency: str, notes: str = "") -> dict:
    d = await find_business(text)

    def work():
        with SessionLocal() as db:
            if d.get("_lead_id"):
                lead = db.get(Lead, d["_lead_id"])
            else:
                audit = d.pop("_audit", None)
                lead, _ = upsert(db, d)
                if audit:
                    lead.site_audit, lead.enriched = audit, True
                db.commit()
            if lead.status == "new":
                lead.status = "studio"  # sold by hand: keep the outreach engine away from them
            site = db.query(Site).filter(Site.lead_id == lead.id, Site.account_id.is_(None)).first()
            if site and site.status in ("live", "paused"):
                raise ValueError(f"{lead.name} is already a paying client.")
            if not site:
                db.commit()
                site = sitebuilder.build(db, lead)
            site.setup_fee, site.monthly, site.currency = float(amount), float(monthly), currency
            o = Order(kind="website", client_name=client_name or lead.name, client_email=client_email, channel=channel,
                      site_id=site.id, amount=amount, monthly=monthly, currency=currency, notes=notes, status="draft")
            db.add(o)
            db.commit()
            emit("eng", "deliver", f"Studio: built {lead.name}'s website for a {channel} order", ref=f"order:{o.id}")
            return order_out(db, o)
    return await asyncio.to_thread(work)


def order_out(db, o: Order) -> dict:
    site = db.get(Site, o.site_id) if o.site_id else None
    lead = db.get(Lead, site.lead_id) if site else None
    return {"id": o.id, "channel": o.channel, "client_name": o.client_name, "client_email": o.client_email,
            "business": lead.name if lead else "", "city": lead.city if lead else "", "amount": o.amount, "monthly": o.monthly,
            "currency": o.currency, "provider": o.provider, "pay_url": o.pay_url, "status": o.status, "notes": o.notes,
            "site_id": o.site_id, "slug": site.slug if site else "", "site_status": site.status if site else "",
            "preview": f"/s/{site.slug}?internal=1" if site else "", "public_url": sitebuilder.public_url(site) if site else "",
            "created_at": o.created_at.isoformat() + "Z", "paid_at": o.paid_at.isoformat() + "Z" if o.paid_at else None,
            "changes": (site.changes or [])[-5:] if site else []}


def payment_link(oid: int) -> dict:
    """Create the client's checkout: one-time (setup) or subscription (if monthly > 0)."""
    with SessionLocal() as db:
        o = db.get(Order, oid)
        site = db.get(Site, o.site_id)
        lead = db.get(Lead, site.lead_id)
        if o.pay_url:
            return order_out(db, o)
        if o.monthly > 0:
            url = clients.claim_link(db, site)
            o.provider, o.pay_ref, o.pay_url = site.pay_provider, site.pay_ref, url
        else:
            provider = payments.pick(o.currency)
            if not provider:
                raise ch.ChannelError("Connect Razorpay or PayPal first (Money machine → checklist).")
            db.commit()
            res = payments.create_payment(provider, name=f"Website for {lead.name}", amount=o.amount, currency=o.currency,
                                          ref=f"order:{o.id}", return_url=sitebuilder.public_url(site, "/thanks"))
            o.provider, o.pay_ref, o.pay_url = provider, res["ref"], res["url"]
        o.status = "sent"
        db.commit()
        return order_out(db, o)


def mark_paid(oid: int, amount: float | None = None) -> dict:
    """Paid on Fiverr/Upwork/cash/bank: record the real amount you received (after the platform's cut)."""
    with SessionLocal() as db:
        o = db.get(Order, oid)
        site = db.get(Site, o.site_id) if o.site_id else None
        got = float(amount if amount is not None else o.amount)
        clients.book_payments(db, [{"id": f"order:{o.id}:manual", "amount": got, "currency": o.currency, "first": True}],
                              lead_id=site.lead_id if site else None, who=o.client_name, source=o.channel,
                              first_cat=f"Website order ({o.channel})")
        _deliver(db, o, site)
        return order_out(db, o)


def _deliver(db, o: Order, site: Site | None) -> None:
    o.status, o.paid_at = "paid", o.paid_at or now()
    if site and site.status in ("demo", "claimed") and o.monthly <= 0:
        site.status, site.live_at, site.paid_at = "live", now(), now()
    db.commit()
    raise_alert(db, "payment", f"Order paid: {o.client_name} — {_symbol(o.currency)}{o.amount:,.0f} ({o.channel})",
                "Deliver from Sell online → Orders: send the live link or the ZIP.", "money", ref=f"order:{o.id}",
                dedupe=f"order-paid:{o.id}")


def sync_orders(db) -> int:
    n = 0
    for o in db.query(Order).filter(Order.status == "sent", Order.pay_ref != "", Order.monthly <= 0).limit(100):
        if not payments.ready(o.provider):
            continue
        try:
            db.commit()
            st = payments.payment_state(o.provider, o.pay_ref)
        except ch.ChannelError as e:
            log.warning("Order %s payment check failed: %s", o.id, e)
            continue
        if st["paid"]:
            site = db.get(Site, o.site_id) if o.site_id else None
            clients.book_payments(db, [{**p, "first": True} for p in st["payments"]], lead_id=site.lead_id if site else None,
                                  who=o.client_name, source=o.provider, first_cat="Website order")
            _deliver(db, o, site)
            n += 1
    # subscription orders follow their site
    for o in db.query(Order).filter(Order.status == "sent", Order.monthly > 0).limit(100):
        site = db.get(Site, o.site_id) if o.site_id else None
        if site and site.status == "live":
            o.status, o.paid_at = "paid", site.paid_at or now()
            db.commit()
            n += 1
    return n


def zip_site(site_id: int) -> tuple[str, bytes]:
    """The finished site as files — for Fiverr/Upwork delivery or any host (Netlify, cPanel, GitHub Pages)."""
    with SessionLocal() as db:
        site = db.get(Site, site_id)
        lead = db.get(Lead, site.lead_id)
        html = sitebuilder.render(site, lead, final=True)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("index.html", html)
            z.writestr("README.txt", f"Website for {lead.name}\n\nUpload index.html to any web host (Netlify Drop, "
                                     "cPanel, GitHub Pages, Hostinger…). Photos load from the business's own website.\n")
        return f"{re.sub(r'[^a-z0-9]+', '-', lead.name.lower()).strip('-') or 'website'}.zip", buf.getvalue()


# ───────────────────────── ready-to-paste sales copy ─────────────────────────

def gig_kit(brand: str) -> dict:
    b = brand if brand and brand.lower() != "our agency" else "I"
    who = "We" if b != "I" else "I"
    return {
        "fiverr": {
            "title": "I will build a modern business website in 24 hours",
            "packages": [
                {"name": "Basic", "price": "$40", "detail": "1-page website: hero, about, services, contact, map, WhatsApp button. Delivered as files (ZIP). 1 revision."},
                {"name": "Standard", "price": "$90", "detail": "Everything in Basic + your photos and copy polished + hosted live link + 3 revisions."},
                {"name": "Premium", "price": "$180", "detail": "Everything in Standard + SEO title/description, Google-ready, 1 month of free changes, unlimited revisions."},
            ],
            "description": (f"Need a clean, fast website for your business — without the wait?\n\n{who} build mobile-friendly "
                            "one-page websites for restaurants, cafés, salons, spas, real-estate agents and local services. "
                            "Send me your business name (or Google Maps link) and you'll see a first version within hours.\n\n"
                            "✔ Mobile-friendly and fast\n✔ Click-to-call, WhatsApp and map built in\n✔ Your photos, "
                            "your words — or I write them\n✔ Delivered as files or a live link\n\nMessage me before "
                            "ordering with your business name — I'll show you a preview first."),
            "faq": [("Do I need hosting?", "No — the Standard and Premium packages include a live link. You can also take the files to any host."),
                    ("Can I change things later?", "Yes. Send the changes in plain words and they're done quickly."),
                    ("What do you need from me?", "Your business name or Google Maps link. Logo and photos are optional.")],
        },
        "upwork": {
            "title": "Website for local businesses — first version in 24 hours",
            "proposal": ("Hi {client},\n\nI read your brief. To save us both time, I already made a first version of your "
                         "website — have a look: {link}\n\nIt's mobile-friendly, loads fast and has click-to-call, map and "
                         "contact built in. I can adjust wording, photos and colours today. The price for the finished site is "
                         "{price}.\n\nWant me to go ahead?\n\n— " + (brand if b != "I" else "")),
        },
        "instagram": {
            "bio": "Websites for local businesses in 24h ⚡ Free preview before you pay 👇",
            "dm": ("Hi {name}! 👋 Love your page. I noticed you don't have a website link in your bio, so I made you a free "
                   "preview: {link}\n\nIf you like it, it can go live today for {price}. No pressure at all 🙂"),
            "post_ideas": ["Before/after: a local café's old site vs the new one (with permission)",
                           "“I build a website for a local business in 60 seconds” screen recording",
                           "3 things every restaurant website needs (menu, map, WhatsApp button)"],
        },
        "whatsapp": {
            "message": ("Hi {name}, I'm a web designer. I made a free preview of a website for your business: {link}\n"
                        "If you like it, it goes live for {price}. Happy to change anything!"),
        },
    }
