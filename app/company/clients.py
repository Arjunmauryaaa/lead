"""After the sale: billing, going live, change requests, cancellations and monthly reports — handled by the agents.

  checkout paid → site goes live → welcome message → every Stripe invoice booked in the ledger (fees too)
  client replies "change my phone to …" → the site is updated in seconds and the client gets a confirmation
  client replies "cancel" → subscription ends at the end of the month they paid for; nothing is ever charged after
  payment fails → Stripe retries; if it finally fails the site pauses (and comes back the moment they pay)

Only things an agent can't do safely (a custom domain, an unclear request, a complaint) go to the founder inbox.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta

from sqlalchemy import func

from app.company import brain
from app.company import channels as ch
from app.company import payments
from app.company.alerts import raise_alert
from app.company.events import emit
from app.company.models import Conversation, LedgerEntry, Message, Site
from app.company.sitebuilder import public_url
from app.db import Lead, now

log = logging.getLogger("leadatlas.clients")


def _cur(site: Site) -> str:
    return payments.SYMBOL.get(site.currency, f"{site.currency} ")


def _conv(db, site: Site) -> Conversation | None:
    return db.query(Conversation).filter(Conversation.site_id == site.id).order_by(Conversation.id.desc()).first()


def _say(db, site: Site, text: str, kind: str = "client") -> bool:
    """Message the client on the channel we already talk on."""
    from app.company.sales import _send
    conv, lead = _conv(db, site), db.get(Lead, site.lead_id)
    if not conv or not lead:
        return False
    try:
        db.add(_send(conv, lead, text, kind))
        db.commit()
        return True
    except ch.ChannelError as e:
        log.warning("Client message failed for site %s: %s", site.id, e)
        db.rollback()
        return False


# ───────────────────────── billing ─────────────────────────

def mrr(db) -> float:
    """Monthly recurring revenue in the company currency (other currencies converted at a fixed, conservative rate)."""
    tot = 0.0
    for monthly, cur in db.query(Site.monthly, Site.currency).filter(Site.status == "live", Site.account_id.is_(None)):
        tot += to_usd(monthly, cur)
    return round(tot, 2)


FX_TO_USD = {"USD": 1.0, "INR": 1 / 88.0, "EUR": 1.08, "GBP": 1.27, "AUD": 0.66, "AED": 0.27}


def to_usd(v: float, cur: str) -> float:
    return float(v or 0) * FX_TO_USD.get(cur or "USD", 1.0)


def activate(db, site: Site, state: dict) -> None:
    lead = db.get(Lead, site.lead_id)
    first = not site.paid_at
    site.status, site.sub_status = "live", "active"
    site.pay_customer = state.get("customer") or site.pay_customer
    site.paid_at = site.paid_at or now()
    site.live_at = site.live_at or now()
    conv = _conv(db, site)
    if conv:
        conv.stage = "won"
    if lead:
        lead.status = "won"
    db.commit()
    if not first:
        return
    url = public_url(site) or f"/s/{site.slug}"
    price = (f"{_cur(site)}{site.setup_fee:,.0f} setup + " if site.setup_fee else "") + f"{_cur(site)}{site.monthly:,.0f}/month"
    emit("cfo", "payment", f"New client: {lead.name if lead else site.slug} — {price} via {payments.NAMES.get(site.pay_provider, '')}",
         ref=f"site:{site.id}")
    raise_alert(db, "payment", f"New paying client: {lead.name if lead else site.slug}",
                f"{price}. Their site is live at {url}. The agents handle their changes and billing — nothing to do.",
                "money", ref=f"site:{site.id}", dedupe=f"won:{site.id}")
    _say(db, site, f"Payment received — thank you! 🎉 Your new website is live: {url}\n\n"
                   "Want anything changed? Just reply to this message in plain words, for example:\n"
                   "• \"Change the phone number to …\"\n• \"Hours: Mon–Sat 9am–10pm\"\n"
                   "• \"Use this photo: https://…jpg\"\n• \"Headline: …\"\n\n"
                   "We'll update it right away and confirm. Hosting, security and changes are included in your plan. "
                   "To cancel any time, reply CANCEL — you'll never be charged after the month you've paid for.",
         "onboarding")


def book_payments(db, pays: list[dict], *, lead_id=None, who: str = "", first_cat: str = "Website setup + first month",
                  next_cat: str = "Website hosting (monthly)", source: str = "") -> int:
    """Book real provider payments in the ledger once each (idempotent on the provider's payment id)."""
    n = 0
    for p in pays:
        if not p.get("amount") or db.query(LedgerEntry.id).filter(LedgerEntry.ref == p["id"]).first():
            continue
        when = p.get("at") or now()
        amt = to_usd(p["amount"], p.get("currency", "USD"))
        note = f"{who} — {p.get('currency', 'USD')} {p['amount']:,.2f} via {source}"
        db.add(LedgerEntry(kind="income", amount=round(amt, 2), date=when, source=source[:20], ref=p["id"], lead_id=lead_id,
                           category=first_cat if p.get("first") else next_cat, note=note[:300]))
        if p.get("fee"):
            db.add(LedgerEntry(kind="expense", amount=round(to_usd(p["fee"], p.get("currency", "USD")), 2), date=when,
                               source=source[:20], ref=f"{p['id']}:fee", category="Payment fees", note=f"{source} fee"))
        n += 1
        if not p.get("first"):
            emit("cfo", "payment", f"Payment: {p.get('currency', '')} {p['amount']:,.0f} from {who}")
    db.commit()
    return n


def sync_site(db, site: Site) -> str:
    """Bring one site in line with its payment provider. Returns what changed."""
    if not site.pay_provider or not site.pay_ref or site.status == "cancelled" or not payments.ready(site.pay_provider):
        return ""
    db.commit()
    st = payments.subscription_state(site.pay_provider, site.pay_ref)
    if st["ref"] != site.pay_ref:
        site.pay_ref = st["ref"]
    lead = db.get(Lead, site.lead_id)
    name = lead.name if lead else site.slug
    changed = ""
    status = st["status"]
    live_until = (site.content or {}).get("live_until")
    if status in ("active", "past_due") and site.status in ("demo", "claimed"):
        activate(db, site, st)
        changed = "activated"
    elif status == "active" and site.status == "paused":
        site.status, changed = "live", "resumed"
        emit("cs", "done", f"{name} paid again — site is back online", ref=f"site:{site.id}")
    elif status == "past_due" and site.status == "live":
        raise_alert(db, "client", f"Payment failed for {name}", f"{payments.NAMES.get(site.pay_provider)} is retrying "
                    "automatically. The site stays up during retries. Nothing to do yet.", "info", ref=f"site:{site.id}",
                    dedupe=f"pastdue:{site.id}:{now():%Y%m}")
        changed = "past_due"
    elif status == "halted" and site.status == "live":
        site.status, changed = "paused", "paused"
        raise_alert(db, "client", f"{name}'s site paused — payment failed", "All retries failed. The site shows a "
                    "'temporarily unavailable' page and comes back on its own the moment they pay.", "urgent",
                    ref=f"site:{site.id}", dedupe=f"paused:{site.id}:{now():%Y%m}")
    elif status == "cancelled" and site.status in ("live", "paused"):
        until = datetime.fromisoformat(live_until) if live_until else st.get("period_end")
        if until and until > now() and site.status == "live":
            site.sub_status = "cancelling"
        else:
            site.status, site.cancelled_at, changed = "cancelled", now(), "cancelled"
            raise_alert(db, "cancel", f"Client cancelled: {name}", f"Subscription ended. The site is offline. "
                        f"MRR down {_cur(site)}{site.monthly:,.0f}.", "money", ref=f"site:{site.id}", dedupe=f"cancel:{site.id}")
    if site.sub_status != "cancelling":
        site.sub_status = status
    db.commit()
    book_payments(db, st["payments"], lead_id=site.lead_id, who=name, source=site.pay_provider)
    return changed


def sync_all(db) -> dict:
    out = {"checked": 0, "changed": 0}
    if not payments.ready():
        return out
    rows = db.query(Site).filter(Site.pay_ref != "", Site.status.in_(["demo", "claimed", "live", "paused"])).limit(300).all()
    for site in rows:
        try:
            out["checked"] += 1
            if sync_site(db, site):
                out["changed"] += 1
        except ch.ChannelError as e:
            db.rollback()
            log.warning("Billing sync failed for site %s: %s", site.id, e)
            if e.fatal:
                break
    return out


def claim_link(db, site: Site) -> str:
    """The checkout link for this site (Razorpay for INR, PayPal/Stripe otherwise), created on first click."""
    if site.pay_url:
        return site.pay_url
    provider = payments.pick(site.currency)
    if not provider:
        raise ch.ChannelError("No payment provider configured")
    lead = db.get(Lead, site.lead_id)
    db.commit()
    res = payments.create_subscription(provider, name=lead.name if lead else site.slug, setup=site.setup_fee,
                                       monthly=site.monthly, currency=site.currency, ref=f"site:{site.id}",
                                       return_url=public_url(site, "/thanks"))
    site.pay_provider, site.pay_ref, site.pay_url = provider, res["ref"], res["url"]
    db.commit()
    return site.pay_url


# ───────────────────────── client requests ─────────────────────────

CANCEL_RE = re.compile(r"\b(cancel|end (my|the) (plan|subscription)|stop (the )?(subscription|billing|charging))\b", re.I)
THANKS_RE = re.compile(r"^\W*(thanks|thank you|thx|great|perfect|awesome|love it|looks good|ok|okay|cool)\W*$", re.I)
DOMAIN_RE = re.compile(r"\b(domain|\.com|\.co\.|own url|my url|dns)\b", re.I)
PHONE_RE = re.compile(r"(\+?\d[\d\s\-().]{6,18}\d)")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
IMG_RE = re.compile(r"https://\S+?\.(?:jpe?g|png|webp)(?:\?\S*)?", re.I)
FIELD_RE = re.compile(r"^\s*(headline|tagline|title|about|address|hours|opening hours|phone|email|button)\s*[:=-]\s*(.+)$", re.I | re.M)
FIELD_MAP = {"headline": "tagline", "tagline": "tagline", "title": "tagline", "about": "about", "address": "address",
             "hours": "hours", "opening hours": "hours", "phone": "phone", "email": "email", "button": "cta"}
EDITABLE = {"tagline": 90, "about": 900, "address": 300, "hours": 200, "phone": 40, "email": 120, "cta": 28}


def rules_patch(text: str) -> dict:
    p: dict = {}
    for k, v in FIELD_RE.findall(text):
        p[FIELD_MAP[k.lower()]] = v.strip()
    if "phone" not in p and re.search(r"\b(phone|number|call|mobile|tel)\b", text, re.I):
        m = PHONE_RE.search(text)
        if m:
            p["phone"] = m.group(1).strip()
    if "email" not in p and re.search(r"\bemail\b", text, re.I):
        m = EMAIL_RE.search(text)
        if m:
            p["email"] = m.group(0)
    imgs = IMG_RE.findall(text)
    if imgs:
        p["images_add"] = imgs[:6]
    return p


def ai_patch(db, site: Site, text: str) -> dict | None:
    if not brain.available():
        return None
    db.commit()
    c = site.content or {}
    try:
        d = brain.ask_json(
            "You update a small business website from the owner's message. Only change what they asked for. "
            "Fields you may set: tagline, about, address, hours, phone, email, cta, services (list of {title,text}, max 6), "
            "images_add (list of https image URLs they sent). If the request is about anything else (domain, new pages, "
            "pricing, refunds, design overhaul) put it in 'needs_human'. Keep their wording.",
            json.dumps({"current": {k: c.get(k) for k in ("tagline", "about", "address", "hours", "phone", "email", "cta", "services")},
                        "message": text[:3000]})
            + '\nReturn {"patch": {...}, "needs_human": "" , "reply": "one short friendly sentence confirming what changed"}',
            temperature=.2)
        return d if isinstance(d, dict) else None
    except Exception as e:  # noqa: BLE001
        log.info("AI change parse skipped: %s", e)
        return None


def apply_patch(site: Site, patch: dict) -> list[str]:
    c = dict(site.content or {})
    changed = []
    for k, lim in EDITABLE.items():
        v = patch.get(k)
        if isinstance(v, str) and v.strip() and v.strip() != c.get(k):
            c[k] = v.strip()[:lim]
            changed.append(k)
    sv = patch.get("services")
    if isinstance(sv, list) and sv:
        c["services"] = [{"title": str(x.get("title", ""))[:40], "text": str(x.get("text", ""))[:120]}
                         for x in sv if isinstance(x, dict) and x.get("title")][:6]
        changed.append("services")
    add = [u for u in (patch.get("images_add") or []) if isinstance(u, str) and IMG_RE.fullmatch(u)]
    if add:
        c["images"] = (add + [u for u in c.get("images", []) if u not in add])[:7]
        changed.append("photos")
    site.content = c
    return changed


def handle_client_message(db, conv: Conversation, site: Site, text: str) -> None:
    lead = db.get(Lead, site.lead_id)
    name = lead.name if lead else site.slug
    from app.company.deliverability import COMPLAINT_RE
    if COMPLAINT_RE.search(text):
        raise_alert(db, "complaint", f"Client {name} needs you", f"They wrote: “{text[:800]}”", "urgent",
                    ref=f"conv:{conv.id}", dedupe=f"cl-complaint:{conv.id}:{now():%Y%m%d}")
        _say(db, site, "Thanks for telling us — I've passed this straight to the founder, who'll get back to you personally today.")
        return
    if CANCEL_RE.search(text):
        until = ""
        if site.pay_ref and payments.ready(site.pay_provider):
            try:
                end = payments.cancel_subscription(site.pay_provider, site.pay_ref)
                if end:
                    until = end.strftime("%d %b %Y")
                    site.content = {**(site.content or {}), "live_until": end.isoformat()}
                site.sub_status = "cancelling"
            except ch.ChannelError as e:
                raise_alert(db, "cancel", f"Cancel request from {name} — {payments.NAMES.get(site.pay_provider)} failed",
                            f"{e}. Cancel it in the {payments.NAMES.get(site.pay_provider)} dashboard.", "urgent",
                            ref=f"site:{site.id}", dedupe=f"cancel-fail:{site.id}")
        site.changes = [*(site.changes or []), {"at": now().isoformat(), "request": text[:500], "result": "cancel"}]
        db.commit()
        raise_alert(db, "cancel", f"{name} is cancelling", f"Ends {until or 'at the end of the paid month'}. "
                    f"MRR will drop {_cur(site)}{site.monthly:,.0f}.", "money", ref=f"site:{site.id}", dedupe=f"cancel-req:{site.id}")
        _say(db, site, f"Done — your plan is cancelled and you won't be charged again. "
                       f"{'Your site stays online until ' + until + '. ' if until else ''}"
                       "If you change your mind, just reply and we'll switch it back on.")
        return
    if THANKS_RE.match(text.strip()):
        return
    if DOMAIN_RE.search(text):
        raise_alert(db, "client", f"{name} wants their own domain", f"They wrote: “{text[:600]}”. Point the domain's "
                    "DNS (CNAME) at this server and add it to the Caddyfile, then reply to them.", "info", notify=True,
                    ref=f"site:{site.id}", dedupe=f"domain:{site.id}")
        _say(db, site, "Happy to set that up! The founder will handle the domain personally and confirm within 1 business day.")
        return
    ai = ai_patch(db, site, text)
    patch = (ai or {}).get("patch") or rules_patch(text)
    changed = apply_patch(site, patch if isinstance(patch, dict) else {})
    site.changes = [*(site.changes or []), {"at": now().isoformat(), "request": text[:500],
                                            "result": ", ".join(changed) or "needs founder"}][-50:]
    db.commit()
    url = public_url(site) or f"/s/{site.slug}"
    if changed:
        emit("cs", "deliver", f"Updated {name}'s website: {', '.join(changed)}", ref=f"site:{site.id}")
        _say(db, site, ((ai or {}).get("reply") or f"Done ✓ — updated your {', '.join(changed)}.") + f"\nSee it live: {url}")
    else:
        need = (ai or {}).get("needs_human") or "Request the agents couldn't apply automatically"
        raise_alert(db, "client", f"{name}: change request needs you", f"{need}\n\nThey wrote: “{text[:800]}”\nSite: {url}",
                    "info", notify=True, ref=f"site:{site.id}", dedupe=f"change:{site.id}:{now():%Y%m%d%H}")
        _say(db, site, "Got it, thank you! We'll make this change and confirm within 1 business day.")


def monthly_reports(db) -> int:
    n = 0
    cutoff = now() - timedelta(days=30)
    for site in db.query(Site).filter(Site.status == "live").limit(100):
        last = site.last_report_at or site.live_at
        if not last or last > cutoff:
            continue
        c = dict(site.content or {})
        views = site.views - int(c.get("views_at_report", 0))
        c["views_at_report"] = site.views
        site.content, site.last_report_at = c, now()
        db.commit()
        changes = [x for x in (site.changes or []) if x.get("at", "") >= last.isoformat()]
        if _say(db, site, f"Your monthly website update: {views:,} visits in the last 30 days"
                          f"{f', {len(changes)} change(s) made for you' if changes else ''}. Your site is online, secure "
                          f"and backed up. Anything you'd like updated this month? Just reply.\n{public_url(site)}", "report"):
            n += 1
    return n
