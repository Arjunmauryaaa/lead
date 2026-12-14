"""Builds a real website for a business before we ever talk to them — the product sells itself.

  lead (from the vault) → read their current site if they have one → structured content (AI-written when the model
  is available, otherwise from the business's own data + a category kit) → a complete one-page site served at
  /s/<slug>. Before payment it carries a clear "preview" banner and a Claim button; after payment it goes live as is.

Nothing on a page is invented: name, address, phone, email, map and photos come from the lead record or the business's
own website. Copy written for them is generic, honest and editable by the client by simply replying to our email.
"""
from __future__ import annotations

import html
import json
import logging
import re
import secrets
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup
from sqlalchemy import func, select

from app.company import brain
from app.company.context import get_profile
from app.company.events import emit
from app.company.models import Conversation, Site, Suppression
from app.config import get_settings
from app.db import Lead, SessionLocal, now
from app.sources import BROWSER_UA

log = logging.getLogger("leadatlas.sites")
s = get_settings()
E = html.escape

# ───────────────────────── category kits ─────────────────────────
# Honest, generic copy that fits every business in the category. The AI pass (when available) personalises it.
KITS = {
    "restaurant": {
        "match": r"restaurant|food|grill|kitchen|bistro|diner|pizz|burger|eatery|steak|sushi|bar\b",
        "theme": "terracotta", "emoji": "🍽️",
        "tagline": "Good food, warm welcome — right here in {city}",
        "about": "{name} is a {cat_l} in {city}. Come in for a relaxed meal with friends and family, or call ahead and "
                 "we'll have a table ready for you.",
        "services": [("Book a table", "Call us and we'll keep a table ready for you."),
                     ("Eat with us", "A relaxed place for lunch, dinner and catching up."),
                     ("Groups & celebrations", "Planning something special? Ask us what we can arrange."),
                     ("Find us easily", "Directions, phone and opening details — all in one place.")],
        "cta": "Book a table",
    },
    "cafe": {
        "match": r"caf[eé]|coffee|bakery|tea|espresso|patisserie|brunch",
        "theme": "coffee", "emoji": "☕",
        "tagline": "Your neighbourhood café in {city}",
        "about": "{name} is a {cat_l} in {city} — a good spot to slow down, meet up or grab something on the way. "
                 "Drop by any time we're open.",
        "services": [("Coffee & drinks", "Made fresh, the way you like it."),
                     ("Something to eat", "Ask what's fresh today."),
                     ("Meet & work", "A comfortable place to catch up or get things done."),
                     ("Take it with you", "In a hurry? Call ahead and we'll have it ready.")],
        "cta": "Call us",
    },
    "spa": {
        "match": r"spa|massage|wellness|thai|therapy|sauna",
        "theme": "sage", "emoji": "🌿",
        "tagline": "Relax, recharge and feel your best in {city}",
        "about": "{name} is a {cat_l} in {city}. Take an hour for yourself — get in touch to book a treatment at a "
                 "time that suits you.",
        "services": [("Massage", "Ease tension and leave lighter."),
                     ("Treatments", "Ask us which treatment suits you best."),
                     ("Gift a visit", "A thoughtful present for someone who needs a break."),
                     ("Easy booking", "Call or message us to choose your time.")],
        "cta": "Book a treatment",
    },
    "salon": {
        "match": r"salon|beauty|hair|barber|nail|lash|brow|makeup",
        "theme": "rose", "emoji": "✂️",
        "tagline": "Look good, feel great — {name}, {city}",
        "about": "{name} is a {cat_l} in {city}. Book your next appointment in a minute and walk out feeling like "
                 "yourself again.",
        "services": [("Appointments", "Choose a time that works for you."),
                     ("Hair & styling", "Ask us about cuts, colour and styling."),
                     ("Beauty treatments", "Treatments to help you look and feel your best."),
                     ("Special occasions", "Getting ready for a big day? Plan it with us.")],
        "cta": "Book an appointment",
    },
    "realestate": {
        "match": r"real estate|realtor|property|estate agent|homes|letting|realty",
        "theme": "navy", "emoji": "🏡",
        "tagline": "Buy, sell or rent with local experts in {city}",
        "about": "{name} is a {cat_l} in {city}. Tell us what you're looking for — or what you'd like to sell — and "
                 "we'll take it from there.",
        "services": [("Buying", "Tell us what you need and we'll find matching properties."),
                     ("Selling", "Get a clear view of your property's value and a plan to sell."),
                     ("Renting", "Homes to rent, and help for landlords."),
                     ("Free consultation", "A no-pressure chat about your next move.")],
        "cta": "Get in touch",
    },
}
GENERIC = {"theme": "teal", "emoji": "★",
           "tagline": "{name} — proudly serving {city}",
           "about": "{name} is a local {cat_l} in {city}. Get in touch and we'll be happy to help.",
           "services": [("What we do", "Ask us anything — we'll point you in the right direction."),
                        ("Local & trusted", "A local business serving {city}."),
                        ("Easy to reach", "Call, email or drop by."),
                        ("Find us", "Address and directions below.")],
           "cta": "Contact us"}
THEMES = {  # primary, dark, soft
    "terracotta": ("#B3412E", "#5A1E14", "#FBEFE9"), "coffee": ("#7A5236", "#3B2619", "#F6EFE8"),
    "sage": ("#4E7D6B", "#22382F", "#EEF4F1"), "rose": ("#B0577A", "#4E2234", "#FBEEF3"),
    "navy": ("#1F4E79", "#0E2238", "#EDF3F9"), "teal": ("#0E7A6E", "#08433D", "#EAF5F3"),
}


def kit_for(category: str) -> tuple[str, dict]:
    for key, k in KITS.items():
        if re.search(k["match"], category or "", re.I):
            return key, k
    return "generic", GENERIC


def _cat_l(category: str) -> str:
    c = (category or "local business").strip().lower()
    c = re.sub(r"\s*&.*$", "", c)
    return c[:-1] if c.endswith("s") and not c.endswith("ss") else c


# ───────────────────────── who gets a site ─────────────────────────

WEAK_SQL = ("(CASE WHEN json_extract(site_audit,'$.https') = 0 THEN 1 ELSE 0 END"
            " + CASE WHEN json_extract(site_audit,'$.mobile_friendly') = 0 THEN 1 ELSE 0 END"
            " + CASE WHEN json_extract(site_audit,'$.load_ms') > 3500 THEN 1 ELSE 0 END"
            " + CASE WHEN json_extract(site_audit,'$.meta_description') = 0 THEN 1 ELSE 0 END"
            " + CASE WHEN json_extract(site_audit,'$.copyright_year') < 2021 THEN 1 ELSE 0 END"
            " + CASE WHEN json_extract(site_audit,'$.has_booking') = 0 THEN 1 ELSE 0 END)")


def weaknesses(audit: dict) -> list[str]:
    a = audit or {}
    out = []
    if a.get("https") is False:
        out.append("isn't secure (no https) — browsers warn visitors away")
    if a.get("mobile_friendly") is False:
        out.append("doesn't fit phone screens")
    if (a.get("load_ms") or 0) > 3500:
        out.append(f"takes {a['load_ms'] / 1000:.1f}s to load")
    if a.get("meta_description") is False:
        out.append("is missing the Google description, so it shows up poorly in search")
    if a.get("copyright_year") and a["copyright_year"] < 2021:
        out.append(f"still says © {a['copyright_year']}")
    if a.get("has_booking") is False:
        out.append("has no easy way to book")
    return out


def candidates(db, limit: int, need_email: bool = True, need_wa: bool = False) -> list[Lead]:
    """Best leads to build for: reachable, never contacted, and a site would clearly help them."""
    from app.company.sales import policy
    pol = policy()
    from app.market.models import MJob
    have = select(Site.lead_id)
    talked = select(Conversation.lead_id)
    offered = select(MJob.lead_id).where(MJob.lead_id.is_not(None))
    base = db.query(Lead).filter(Lead.status == "new", Lead.score >= pol["min_score"], Lead.id.not_in(have),
                                 Lead.id.not_in(talked), Lead.id.not_in(offered))
    reach = []
    if need_email:
        reach.append(func.json_array_length(Lead.emails) > 0)
    if need_wa:
        reach.append(Lead.wa_status.in_(["confirmed", "likely"]) & (Lead.wa_number != ""))
    if reach:
        from sqlalchemy import or_
        base = base.filter(or_(*reach))
    no_site = base.filter(Lead.has_website.is_(False)).order_by(Lead.score.desc()).limit(limit).all()
    if len(no_site) >= limit:
        return no_site
    from sqlalchemy import text
    weak = (base.filter(Lead.has_website.is_(True), text("json_extract(site_audit,'$.reachable') = 1"),
                        text("COALESCE(json_extract(site_audit,'$.parked'),0) = 0"),
                        text("COALESCE(json_extract(site_audit,'$.directory'),0) = 0"),
                        text(f"{WEAK_SQL} >= 2"))
            .order_by(text(f"{WEAK_SQL} DESC"), Lead.score.desc()).limit(limit - len(no_site)).all())
    out = []
    for lead in no_site + weak:
        addrs = [e.lower() for e in (lead.emails or [])[:1]]
        if addrs and db.get(Suppression, addrs[0]):
            continue
        out.append(lead)
    return out


# ───────────────────────── reading their current site ─────────────────────────

IMG_OK = re.compile(r"\.(jpe?g|png|webp)(\?|$)", re.I)
IMG_BAD = re.compile(r"logo|icon|sprite|avatar|badge|flag|pixel|placeholder|loader|spinner|svg|gif|emoji|payment|"
                     r"facebook|instagram|twitter|whatsapp|google|tripadvisor|arrow|button|thumb", re.I)


def _https(u: str) -> str:
    if not u:
        return ""
    if u.startswith("//"):
        u = "https:" + u
    p = urlparse(u)
    return u if p.scheme == "https" and p.netloc else ""


def read_site(url: str) -> dict:
    """Take what the business already published: their words and their photos. Best-effort, 12s max."""
    if not url:
        return {}
    try:
        r = httpx.get(url if url.startswith("http") else f"https://{url}", timeout=12, follow_redirects=True,
                      headers={"User-Agent": BROWSER_UA, "Accept-Language": "en;q=0.9"})
        if r.status_code >= 400 or "html" not in r.headers.get("content-type", "html"):
            return {}
    except httpx.HTTPError:
        return {}
    base = str(r.url)
    soup = BeautifulSoup(r.text[:600_000], "html.parser")
    for t in soup(["script", "style", "noscript", "svg", "form", "nav", "footer", "header"]):
        t.decompose()
    meta = lambda **kw: ((soup.find("meta", attrs=kw) or {}).get("content") or "").strip()  # noqa: E731
    title = (soup.title.string if soup.title and soup.title.string else "").strip()
    paras = []
    for p in soup.find_all(["p", "li"]):
        t = re.sub(r"\s+", " ", p.get_text(" ", strip=True))
        if 60 <= len(t) <= 600 and not re.search(r"cookie|privacy|©|copyright|all rights|javascript", t, re.I):
            paras.append(t)
        if len(paras) >= 8:
            break
    heads = [re.sub(r"\s+", " ", h.get_text(" ", strip=True)) for h in soup.find_all(["h1", "h2", "h3"])]
    heads = [h for h in heads if 3 <= len(h) <= 80][:12]
    imgs = []
    og = _https(urljoin(base, meta(property="og:image")))
    if og and not IMG_BAD.search(og):
        imgs.append(og)
    for im in soup.find_all("img"):
        src = im.get("src") or im.get("data-src") or im.get("data-lazy-src") or ""
        if (im.get("srcset") or "") and not IMG_OK.search(src):
            src = im["srcset"].split(",")[-1].strip().split(" ")[0]
        u = _https(urljoin(base, src))
        try:
            w = int(re.sub(r"\D", "", str(im.get("width") or "0")) or 0)
        except ValueError:
            w = 0
        if u and IMG_OK.search(u) and not IMG_BAD.search(u) and (w == 0 or w >= 300) and u not in imgs:
            imgs.append(u)
        if len(imgs) >= 7:
            break
    return {"title": title[:160], "description": (meta(name="description") or meta(property="og:description"))[:400],
            "headings": heads, "paragraphs": paras, "images": imgs, "url": base}


# ───────────────────────── content ─────────────────────────

def _fill(t: str, lead: Lead) -> str:
    return t.format(name=lead.name, city=lead.city or "your area", cat_l=_cat_l(lead.category))


def compose(lead: Lead, scraped: dict) -> tuple[dict, bool]:
    key, kit = kit_for(lead.category)
    wa = lead.wa_number if lead.wa_status in ("confirmed", "likely") else ""
    phone = (lead.phones or [""])[0] or (f"+{wa}" if wa else "")
    socials = {k: v for k, v in (lead.socials or {}).items() if k in ("facebook", "instagram", "tiktok", "linkedin", "youtube")
               and _https(v)}
    c = {
        "name": lead.name, "category": lead.category, "kit": key, "emoji": kit["emoji"],
        "city": lead.city, "country": lead.country, "address": lead.address,
        "phone": phone, "email": (lead.emails or [""])[0], "whatsapp": wa,
        "socials": socials, "lat": lead.lat, "lon": lead.lon,
        "rating": lead.rating, "reviews": lead.reviews, "old_site": lead.website,
        "tagline": _fill(kit["tagline"], lead), "about": _fill(kit["about"], lead),
        "services": [{"title": _fill(a, lead), "text": _fill(b, lead)} for a, b in kit["services"]],
        "cta": kit["cta"], "images": (scraped.get("images") or [])[:6], "hours": "",
        "seo_title": f"{lead.name} — {lead.category} in {lead.city}".strip(" —in"),
        "seo_description": "",
    }
    if scraped.get("description") and len(scraped["description"]) > 40:
        c["about"] = scraped["description"]
    elif scraped.get("paragraphs"):
        c["about"] = scraped["paragraphs"][0]
    c["seo_description"] = (c["about"][:155]).rsplit(" ", 1)[0] if len(c["about"]) > 155 else c["about"]
    ai = False
    if brain.available():
        try:
            d = brain.ask_json(
                "You write website copy for a small local business. Use ONLY facts given (their own site text, "
                "category, city). Never invent awards, years in business, prices, menu items, staff names, reviews or "
                "guarantees. Warm, plain English, short sentences.",
                json.dumps({"business": lead.name, "category": lead.category, "city": lead.city, "country": lead.country,
                            "their_site_text": {k: scraped.get(k) for k in ("title", "description", "headings", "paragraphs")}})
                + '\nReturn {"tagline": "max 9 words", "about": "50-80 words", "services": [{"title": "2-4 words", '
                  '"text": "max 14 words"}] (exactly 4, only things their text or category clearly supports), '
                  '"cta": "2-3 word button text", "seo_description": "max 150 chars"}', temperature=.5)
            if d.get("tagline") and d.get("about"):
                c["tagline"], c["about"] = str(d["tagline"])[:90], str(d["about"])[:700]
                sv = [x for x in (d.get("services") or []) if isinstance(x, dict) and x.get("title")][:4]
                if len(sv) >= 3:
                    c["services"] = [{"title": str(x["title"])[:40], "text": str(x.get("text", ""))[:120]} for x in sv]
                c["cta"] = str(d.get("cta") or c["cta"])[:28]
                c["seo_description"] = str(d.get("seo_description") or c["seo_description"])[:160]
                ai = True
        except Exception as e:  # noqa: BLE001
            log.info("AI site copy skipped: %s", e)
    return c, ai


def _slug(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "site"
    return f"{base}-{secrets.token_hex(3)}"


def build(db, lead: Lead, account=None) -> Site | None:
    """Build the site for one lead (ours, or for a LeadAtlas subscriber when `account` is given). Commits."""
    if db.query(Site.id).filter(Site.lead_id == lead.id,
                                Site.account_id == account.id if account else Site.account_id.is_(None)).first():
        return None
    db.commit()  # never hold a write lock across the network
    audit = lead.site_audit or {}
    kind = "redesign" if lead.has_website and audit.get("reachable") else "new"
    scraped = read_site(lead.website) if kind == "redesign" else {}
    content, ai = compose(lead, scraped)
    content["weak_points"] = weaknesses(audit) if kind == "redesign" else []
    from app.company import experiments
    prof = get_profile(db)
    from app.company.payments import currency_for
    currency = currency_for(lead.country) if prof["currency"] == "USD" else prof["currency"]
    setup, monthly, arm = experiments.price_for(db, currency)
    content["price_arm"] = arm
    if account:
        content["by"] = {"brand": account.brand or account.name or account.email, "email": account.email}
        setup = monthly = 0.0
    site = Site(lead_id=lead.id, slug=_slug(lead.name), kind=kind, status="demo", content=content,
                theme=kit_for(lead.category)[1]["theme"], ai=ai, setup_fee=setup, monthly=monthly,
                currency=currency, account_id=account.id if account else None)
    db.add(site)
    db.commit()
    if account:
        return site
    emit("eng", "deliver", f"Built a {'redesign preview' if kind == 'redesign' else 'first website'} for {lead.name} "
                           f"({lead.city}) — {len(content['images'])} of their photos, {'AI' if ai else 'kit'} copy",
         ref=f"site:{site.id}")
    return site


def public_url(site: Site, path: str = "") -> str:
    from app.tunnel import public_base
    base = public_base()
    return f"{base}/s/{site.slug}{path}" if base else ""


# ───────────────────────── rendering ─────────────────────────

CSS = """
*{box-sizing:border-box}html{scroll-behavior:smooth}body{margin:0;font:16px/1.6 system-ui,-apple-system,"Segoe UI",Roboto,
sans-serif;color:#1c1c1c;background:#fff}a{color:var(--p)}img{max-width:100%;display:block}
.wrap{max-width:1080px;margin:0 auto;padding:0 22px}
.pv{position:sticky;top:0;z-index:50;background:#111;color:#fff;font-size:14px}.pv .wrap{display:flex;gap:14px;
align-items:center;justify-content:space-between;padding:10px 22px;flex-wrap:wrap}.pv b{color:#FFD27A}.pv span{flex:1 1 520px}
.pv a.claim{background:#FFD27A;color:#111;text-decoration:none;font-weight:700;padding:8px 16px;border-radius:999px;white-space:nowrap}
nav.top{display:flex;align-items:center;justify-content:space-between;padding:18px 0}.brand{font:700 20px Georgia,serif;
color:var(--d);text-decoration:none;display:flex;gap:10px;align-items:center}.brand i{font-style:normal;width:38px;height:38px;
border-radius:10px;background:var(--p);color:#fff;display:grid;place-items:center;font-size:19px}
nav.top .links a{margin-left:20px;color:#333;text-decoration:none;font-weight:500}
.btn{display:inline-block;background:var(--p);color:#fff!important;text-decoration:none;font-weight:650;padding:13px 24px;
border-radius:999px}.btn.ghost{background:transparent;color:var(--d)!important;border:2px solid var(--d)}
.hero{background:linear-gradient(135deg,var(--d),var(--p));color:#fff;position:relative;overflow:hidden}
.hero.img{background:linear-gradient(90deg,rgba(0,0,0,.72),rgba(0,0,0,.25)),var(--hero) center/cover}
.hero .wrap{padding:110px 22px 120px;position:relative}.hero h1{font:700 clamp(34px,6vw,60px)/1.08 Georgia,serif;margin:0 0 16px;
max-width:760px}.hero p{font-size:20px;opacity:.92;max-width:600px;margin:0 0 30px}.hero .btn{background:#fff;color:var(--d)!important}
.hero .btn.ghost{background:transparent;color:#fff!important;border-color:#fff;margin-left:10px}
.stars{display:inline-flex;gap:8px;align-items:center;background:rgba(255,255,255,.14);padding:6px 14px;border-radius:999px;margin-bottom:18px}
section{padding:84px 0}section h2{font:700 clamp(28px,4vw,38px)/1.15 Georgia,serif;margin:0 0 14px;color:var(--d)}
.lead{font-size:19px;color:#444;max-width:720px}.soft{background:var(--s)}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:20px;margin-top:34px}
.card{background:#fff;border-radius:16px;padding:26px;box-shadow:0 1px 2px rgba(0,0,0,.05),0 8px 28px rgba(0,0,0,.06)}
.card b{display:block;font-size:18px;margin-bottom:6px;color:var(--d)}.card span{color:#555}
.card .n{width:40px;height:40px;border-radius:12px;background:var(--s);color:var(--p);display:grid;place-items:center;font-weight:800;margin-bottom:14px}
.gal{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:14px;margin-top:30px}.gal img{width:100%;
height:240px;object-fit:cover;border-radius:14px}
.contact{display:grid;grid-template-columns:1fr 1fr;gap:30px;align-items:stretch}.contact .info div{display:flex;gap:12px;
padding:14px 0;border-bottom:1px solid #eee}.contact .info div em{font-style:normal;width:26px}.map{border:0;width:100%;
min-height:340px;border-radius:16px}.cta-band{background:var(--d);color:#fff;text-align:center}.cta-band h2{color:#fff}
footer{background:#0f0f0f;color:#aaa;padding:34px 0;font-size:14px}footer .wrap{display:flex;justify-content:space-between;gap:20px;flex-wrap:wrap}
footer a{color:#ddd;margin-right:14px}.wa{position:fixed;right:20px;bottom:20px;background:#25D366;color:#fff;width:58px;height:58px;
border-radius:50%;display:grid;place-items:center;font-size:28px;text-decoration:none;box-shadow:0 8px 24px rgba(0,0,0,.25);z-index:40}
@media(max-width:760px){nav.top .links{display:none}.contact{grid-template-columns:1fr}.hero .wrap{padding:70px 22px 80px}
.hero .btn.ghost{margin:10px 0 0}section{padding:60px 0}}
"""


def _tel(p: str) -> str:
    return "tel:" + re.sub(r"[^\d+]", "", p)


def render(site: Site, lead: Lead | None, internal: bool = False, final: bool = False) -> str:
    c = site.content or {}
    p, d, sf = THEMES.get(site.theme, THEMES["teal"])
    name = c.get("name", "")
    imgs = [u for u in (c.get("images") or []) if _https(u)]
    hero = imgs[0] if imgs else ""
    phone, email, wa = c.get("phone", ""), c.get("email", ""), c.get("whatsapp", "")
    cta_href = _tel(phone) if phone else (f"https://wa.me/{wa}" if wa else (f"mailto:{email}" if email else "#contact"))
    live = site.status == "live" or final
    by = c.get("by") or {}
    from app.company.payments import SYMBOL
    cur = SYMBOL.get(site.currency, f"{site.currency} ")
    banner = ""
    price = (f"{cur}{site.setup_fee:,.0f} + {cur}{site.monthly:,.0f}/month" if site.setup_fee
             else f"{cur}{site.monthly:,.0f}/month, no setup fee")
    if not live and by:
        banner = (f'<div class="pv"><div class="wrap"><span>👋 <b>Free preview</b> made for {E(name)} by {E(by.get("brand", ""))}. '
                  f'Not public yet — like it? Get in touch and it can go live today.</span>'
                  f'<a class="claim" href="mailto:{E(by.get("email", ""))}?subject={E("Website for " + name)}">Contact {E(by.get("brand", ""))} →</a></div></div>')
    elif not live:
        banner = (f'<div class="pv"><div class="wrap"><span>👋 <b>Free preview</b> made for {E(name)} by {E(s.agency_name)}. '
                  f'Not public yet — like it? It goes live today for {price} '
                  f'(hosting, updates & changes included, cancel anytime).</span>'
                  f'<a class="claim" href="/s/{E(site.slug)}/claim{"?internal=1" if internal else ""}">Make it mine →</a></div></div>')
    stars = ""
    if c.get("rating") and c.get("reviews"):
        stars = f'<div class="stars">★ {c["rating"]:.1f} · {int(c["reviews"]):,} reviews</div>'
    services = "".join(f'<div class="card"><div class="n">{i + 1}</div><b>{E(x["title"])}</b><span>{E(x.get("text", ""))}</span></div>'
                       for i, x in enumerate(c.get("services") or []))
    gallery = "".join(f'<img src="{E(u)}" alt="{E(name)}" loading="lazy" referrerpolicy="no-referrer">' for u in imgs[1:7])
    info = []
    if c.get("address"):
        info.append(f'<div><em>📍</em><span>{E(c["address"])}</span></div>')
    if phone:
        info.append(f'<div><em>📞</em><a href="{E(_tel(phone))}">{E(phone)}</a></div>')
    if email:
        info.append(f'<div><em>✉️</em><a href="mailto:{E(email)}">{E(email)}</a></div>')
    if c.get("hours"):
        info.append(f'<div><em>🕒</em><span>{E(c["hours"])}</span></div>')
    for k, u in (c.get("socials") or {}).items():
        if _https(u):
            info.append(f'<div><em>🔗</em><a href="{E(u)}" rel="noopener" target="_blank">{E(k.title())}</a></div>')
    mp = ""
    if c.get("lat") is not None and c.get("lon") is not None:
        la, lo = float(c["lat"]), float(c["lon"])
        bbox = f"{lo - .006},{la - .004},{lo + .006},{la + .004}"
        mp = (f'<iframe class="map" loading="lazy" title="Map" src="https://www.openstreetmap.org/export/embed.html?'
              f'bbox={bbox}&amp;layer=mapnik&amp;marker={la},{lo}"></iframe>')
    robots = "index,follow" if live else "noindex,nofollow"
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="{robots}">
<title>{E(c.get("seo_title") or name)}</title><meta name="description" content="{E(c.get("seo_description", ""))}">
<meta property="og:title" content="{E(name)}">{f'<meta property="og:image" content="{E(hero)}">' if hero else ""}
<style>:root{{--p:{p};--d:{d};--s:{sf}}}{CSS}</style></head><body>
{banner}
<div class="wrap"><nav class="top"><a class="brand" href="#top"><i>{E(c.get("emoji", "★"))}</i>{E(name)}</a>
<div class="links"><a href="#about">About</a><a href="#services">What we offer</a><a href="#contact">Contact</a>
<a class="btn" style="padding:9px 18px;margin-left:20px" href="{E(cta_href)}">{E(c.get("cta", "Contact us"))}</a></div></nav></div>
<header class="hero {"img" if hero else ""}" id="top" {f'style="--hero:url({E(hero)})"' if hero else ""}><div class="wrap">
{stars}<h1>{E(c.get("tagline", name))}</h1><p>{E(_cat_l(c.get("category", "")).capitalize())}{" in " + E(c.get("city", "")) if c.get("city") else ""}</p>
<a class="btn" href="{E(cta_href)}">{E(c.get("cta", "Contact us"))}</a><a class="btn ghost" href="#contact">Find us</a></div></header>
<section id="about"><div class="wrap"><h2>About {E(name)}</h2><p class="lead">{E(c.get("about", ""))}</p>
{f'<div class="gal">{gallery}</div>' if gallery else ""}</div></section>
<section class="soft" id="services"><div class="wrap"><h2>What we offer</h2><div class="grid">{services}</div></div></section>
<section id="contact"><div class="wrap"><h2>Visit or get in touch</h2><div class="contact" style="margin-top:28px">
<div class="info">{"".join(info) or "<p>Contact details coming soon.</p>"}</div>{mp or "<div></div>"}</div></div></section>
<section class="cta-band"><div class="wrap"><h2>We'd love to see you</h2><p style="opacity:.85;margin:0 0 26px">
{E(c.get("city") or "")}</p><a class="btn" style="background:#fff;color:var(--d)!important" href="{E(cta_href)}">{E(c.get("cta", "Contact us"))}</a></div></section>
<footer><div class="wrap"><span>© {now().year} {E(name)}</span><span>{("Website by " + E(by.get("brand") or s.agency_name)) if live else
"Preview — not affiliated with or published by " + E(name) + " yet"}</span></div></footer>
{f'<a class="wa" href="https://wa.me/{E(wa)}" aria-label="WhatsApp">💬</a>' if wa else ""}
</body></html>"""


def page(title: str, body: str, status_note: str = "") -> str:
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex"><title>{E(title)}</title><style>body{{margin:0;font:17px/1.6 system-ui,sans-serif;background:#F6F5F1;
color:#222;display:grid;place-items:center;min-height:100vh}}.b{{background:#fff;max-width:520px;margin:20px;padding:40px;border-radius:18px;
box-shadow:0 10px 40px rgba(0,0,0,.08)}}h1{{font:700 28px Georgia,serif;margin:0 0 12px}}a{{color:#0E7A6E}}</style></head>
<body><div class="b"><h1>{E(title)}</h1>{body}{f'<p style="color:#888;font-size:14px">{E(status_note)}</p>' if status_note else ""}</div></body></html>"""


# ───────────────────────── loop step ─────────────────────────

def demo_buffer(db) -> int:
    """Demo sites built but not yet sent to anyone."""
    sent = select(Conversation.site_id).where(Conversation.site_id.is_not(None))
    return db.query(func.count(Site.id)).filter(Site.status == "demo", Site.account_id.is_(None),
                                                Site.id.not_in(sent)).scalar() or 0


def step_build(db, target_buffer: int, per_tick: int = 3) -> int:
    from app.company import channels as ch
    room = min(per_tick, target_buffer - demo_buffer(db))
    if room <= 0:
        return 0
    n = 0
    for lead in candidates(db, room, need_email=True, need_wa=ch.whatsapp_can_cold_message()):
        try:
            if build(db, lead):
                n += 1
        except Exception:  # noqa: BLE001
            db.rollback()
            log.exception("Site build failed for lead %s", lead.id)
    return n


def build_now(lead_id: int) -> dict:
    with SessionLocal() as db:
        lead = db.get(Lead, lead_id)
        if not lead:
            return {"ok": False, "detail": "Lead not found"}
        old = db.query(Site).filter(Site.lead_id == lead_id, Site.account_id.is_(None)).first()
        if old and old.status == "demo":
            db.delete(old)
            db.commit()
        elif old:
            return {"ok": False, "detail": f"This business already has a {old.status} site"}
        site = build(db, lead)
        return {"ok": bool(site), "id": site.id if site else None, "slug": site.slug if site else None}
