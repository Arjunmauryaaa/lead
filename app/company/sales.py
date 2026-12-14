"""The sales floor: runs the full revenue loop with no human in it.

  find (Autopilot) → first message → follow-ups → read replies → answer / qualify → payment link
  → payment detected → won + income booked + onboarding message → Stripe fee + AI cost booked as expenses

Guardrails (always on, configurable): daily caps per channel, lead's local business hours, do-not-contact list,
opt-out handling on every channel, max follow-ups. They keep your domain and WhatsApp number from being banned.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import phonenumbers
from phonenumbers import timezone as pn_tz
from sqlalchemy import func

from app.company import brain
from app.company import channels as ch
from app.company import payments
from app.tunnel import public_base
from app.company.context import get_profile
from app.company.events import emit
from app.company.models import Conversation, CTask, LedgerEntry, Message, Site, Suppression
from app.db import Lead, SessionLocal, kv_get, kv_set, now
from app.whatsapp import COUNTRY_CODES

log = logging.getLogger("leadatlas.sales")
POLICY_KEY = "autonomy"
DEFAULT_POLICY = {
    "mode": "autonomous",        # autonomous | approval
    "outreach": True,            # send first messages
    "email_daily_cap": 40,       # new conversations per day per channel
    "whatsapp_daily_cap": 20,
    "hours_start": 9,            # lead's local time
    "hours_end": 18,
    "weekdays_only": True,
    "followup_days": 3,
    "max_followups": 2,
    "auto_payment_links": True,
    "min_score": 40,
}
STAGE_TO_LEAD = {"contacted": "contacted", "engaged": "replied", "proposal": "meeting", "won": "won",
                 "lost": "lost", "opted_out": "lost"}


def policy() -> dict:
    with SessionLocal() as db:
        return {**DEFAULT_POLICY, **kv_get(db, POLICY_KEY)}


def save_policy(**kw) -> dict:
    with SessionLocal() as db:
        p = {**DEFAULT_POLICY, **kv_get(db, POLICY_KEY), **kw}
        kv_set(db, POLICY_KEY, p)
        return p


def autonomous() -> bool:
    return policy()["mode"] == "autonomous"


def floor_state() -> dict:
    with SessionLocal() as db:
        return kv_get(db, "sales_floor")


def _set_floor(db=None, **kw):
    """Pass the caller's session when it may hold an open write: a second session would lock against it."""
    if db is not None:
        kv_set(db, "sales_floor", {**kv_get(db, "sales_floor"), **kw})
        return
    with SessionLocal() as s:
        kv_set(s, "sales_floor", {**kv_get(s, "sales_floor"), **kw})


# ───────────────────────── helpers ─────────────────────────

def lead_tz(lead: Lead) -> ZoneInfo:
    try:
        n = phonenumbers.parse(lead.wa_number) if lead.wa_number else \
            phonenumbers.example_number(COUNTRY_CODES.get(lead.country, "US"))
        zones = pn_tz.time_zones_for_number(n) if n else ()
        if zones and zones[0] != "Etc/Unknown":
            return ZoneInfo(zones[0])
    except Exception:  # noqa: BLE001
        pass
    return ZoneInfo("UTC")


def in_business_hours(lead: Lead, pol: dict) -> bool:
    t = datetime.now(lead_tz(lead))
    if pol["weekdays_only"] and t.weekday() >= 5:
        # Gulf countries work Sun–Thu
        if not (lead.country in ("Saudi Arabia", "Kuwait", "Qatar", "Oman", "Bahrain", "Egypt") and t.weekday() == 6):
            return False
    return pol["hours_start"] <= t.hour < pol["hours_end"]


def suppressed(db, address: str) -> bool:
    return db.get(Suppression, address.lower()) is not None


def _addr(channel: str, value: str) -> str:
    return re.sub(r"\D", "", value) if channel == "whatsapp" else value.strip().lower()


def money(v, cur):
    return payments.fmt(v, cur)


def sent_today(db, channel: str) -> int:
    start = now() - timedelta(hours=24)
    return db.query(func.count(Conversation.id)).filter(Conversation.channel == channel,
                                                        Conversation.created_at >= start).scalar() or 0


def _send(conv: Conversation, lead: Lead, text: str, kind: str, first=False) -> Message:
    """Send on the conversation's channel and log the message (sent or failed)."""
    m = Message(conv_id=conv.id, direction="out", channel=conv.channel, body=text, kind=kind)
    try:
        if conv.channel == "email":
            from sqlalchemy.orm import object_session
            sess = object_session(conv)
            last_in = sess.query(Message.provider_id).filter(Message.conv_id == conv.id, Message.direction == "in") \
                .order_by(Message.id.desc()).first() if sess else None
            subj = conv.subject or f"Quick idea for {lead.name}"
            m.provider_id = ch.send_email(conv.address, subj if kind == "first" else f"Re: {subj}", text,
                                          last_in[0] if last_in else "")
        else:
            m.provider_id = ch.send_whatsapp(conv.address, text, first_contact=first, name=lead.name)
        m.status = "sent"
        conv.last_out_at = now()
        who = "sdr" if kind in ("first", "followup") else "cs"
        verb = {"first": "First message", "followup": "Follow-up", "offer": "Payment link", "onboarding": "Onboarding"}.get(kind, "Reply")
        emit(who, "sent", f"{verb} → {lead.name if lead else conv.address} via {conv.channel}", ref=f"conv:{conv.id}")
    except ch.ChannelError as e:
        m.status, m.error = "failed", str(e)
        emit("sdr", "error", f"Send to {conv.address} failed: {e}", ref=f"conv:{conv.id}")
        if e.fatal:
            from sqlalchemy.orm import object_session
            _set_floor(object_session(conv), **{f"{conv.channel}_error": str(e), f"{conv.channel}_error_at": now().isoformat()})
            raise
    return m


# ───────────────────────── composing ─────────────────────────

def compose_first(lead: Lead, prof: dict, angle: str = "short", site: Site | None = None) -> str:
    from app.company.sitebuilder import public_url, weaknesses
    url = public_url(site) if site else ""
    cur = (lambda v: money(v, site.currency)) if site else None
    weak = weaknesses(lead.site_audit) if lead.has_website else []
    if angle == "demo" and site and url:
        what = ("a fresh version of your website" if site.kind == "redesign" else "a website for you")
        why = (f" — your current one {weak[0]}" if weak else "") if site.kind == "redesign" else \
            " — I noticed you don't have one yet, and most customers look online before they visit"
        price = (f"{cur(site.setup_fee)} once + {cur(site.monthly)}/month" if site.setup_fee else f"{cur(site.monthly)}/month, no setup fee")
        return (f"Hi {lead.name} team,\n\nI went ahead and built {what}{why}. It's a free preview, made just for you:\n{url}\n\n"
                f"If you like it, it can go live today for {price} — hosting, updates and any changes included, cancel "
                "anytime. If not, no problem at all.\n\nWhat do you think?")
    if angle == "audit" and weak:
        return (f"Hi {lead.name} team — I had a look at your website and noticed it {weak[0]}"
                f"{' and ' + weak[1] if len(weak) > 1 else ''}. That usually costs local businesses customers who "
                "search on their phone. I can show you a fixed version, free — want me to send it over?")
    if brain.available():
        from sqlalchemy.orm import object_session
        if object_session(lead):
            object_session(lead).commit()  # release our write lock before brain books its usage
        try:
            d = brain.ask_json(
                f"You write first-touch sales messages for {prof['name']} ({prof['offer']}). Max 70 words, warm, "
                "specific to the business, one concrete observation, no fake claims, end with one simple question.",
                json.dumps({"business": lead.name, "category": lead.category, "city": lead.city, "country": lead.country,
                            "what_they_lack": lead.pitch_summary, "pitch": lead.pitch_type}) + '\nReturn {"message": "..."}')
            if d.get("message"):
                return str(d["message"]).strip()
        except Exception as e:  # noqa: BLE001
            log.warning("AI first message failed: %s", e)
    return lead.pitch_opener or f"Hi {lead.name} team — we help businesses like yours get more customers online. Open to a quick idea?"


def compose_followup(lead: Lead, n: int, url: str = "") -> str:
    if url:
        if n == 1:
            return (f"Hi {lead.name} team, just checking you saw the website preview I made for you: {url}\n"
                    "Happy to change anything — wording, photos, colours. Want me to?")
        return (f"Last note from me, {lead.name} team — the preview stays up for a few more days: {url}\n"
                "If now isn't the time, no worries at all.")
    if n == 1:
        return (f"Hi {lead.name} team, just bumping this in case it got buried. Happy to send 2–3 quick, free ideas "
                "to get you more enquiries — want me to?")
    return (f"Last note from me, {lead.name} team — if growing online isn't a priority right now, no problem at all. "
            "If it is, just reply 'yes' and I'll send the details.")


STOP_RE = re.compile(r"\b(stop|unsubscribe|remove me|opt.?out|do not (contact|message)|don'?t (contact|message))\b", re.I)
NO_RE = re.compile(r"\b(not interested|no thanks|no thank you|we('re| are) (good|fine|ok)|already have)\b", re.I)
BUY_RE = re.compile(r"\b(send (the |me )?(payment |invoice |)link|invoice|let'?s (do|go|start)|go ahead|proceed|"
                    r"how (do|can) (i|we) pay|ready to (start|pay)|deal|book it)\b", re.I)
YES_RE = re.compile(r"^\s*(yes|yeah|yep|sure|ok(ay)?|interested|sounds good|please do|tell me more)\b", re.I)
INFO_RE = re.compile(r"\b(price|cost|how much|quote|details|more info|interested|portfolio|examples|call|meet)\b", re.I)


def classify(text: str, stage: str) -> str:
    if STOP_RE.search(text):
        return "opt_out"
    if NO_RE.search(text):
        return "not_interested"
    if BUY_RE.search(text) or (stage in ("engaged", "proposal") and YES_RE.search(text)):
        return "buy"
    if YES_RE.search(text) or INFO_RE.search(text):
        return "interested"
    return "other"


def ai_reply(db, conv: Conversation, lead: Lead, prof: dict, history: list[Message], text: str) -> dict | None:
    if not brain.available():
        return None
    db.commit()  # release our write lock before brain books its usage
    try:
        return brain.ask_json(
            f"You are the sales rep for {prof['name']} ({prof['offer']}). Goal: turn this conversation into a paid "
            f"first project at about {money(prof['avg_deal'], prof['currency'])}. Be brief (max 90 words), human, honest. "
            "Never invent case studies, discounts or guarantees. If they want to proceed or ask how to pay, set "
            "send_payment_link true. If they ask to stop, intent=opt_out.",
            json.dumps({"business": {"name": lead.name, "category": lead.category, "city": lead.city,
                                     "what_they_lack": lead.pitch_summary, "recommended": lead.pitch_type,
                                     "services": lead.pitch_services},
                        "booking_link": ch.s.booking_url or None, "stage": conv.stage,
                        "history": [{"from": "us" if m.direction == "out" else "them", "text": m.body[:800]}
                                    for m in history[-10:]], "their_new_message": text})
            + '\nReturn {"intent": "opt_out|not_interested|interested|buy|other", "reply": "...", '
              '"send_payment_link": true|false}', temperature=.4)
    except Exception as e:  # noqa: BLE001
        log.warning("AI reply failed: %s", e)
        return None


def rules_reply(intent: str, lead: Lead, prof: dict, has_link: bool, site: Site | None = None) -> str:
    if site and intent in ("buy", "interested", "other"):
        from app.company.sitebuilder import public_url
        p = (f"{money(site.setup_fee, site.currency)} once + {money(site.monthly, site.currency)}/month" if site.setup_fee
             else f"{money(site.monthly, site.currency)}/month with no setup fee")
        if intent == "buy":
            return (f"Brilliant! Here's the secure checkout ({p}): {{LINK}}\n\nThe moment it's done your site goes live, "
                    "and you can ask for changes any time by replying here.") if has_link else \
                "Brilliant! I'll send the secure checkout link shortly."
        return (f"Thanks for getting back to me! The site is {p} — that covers hosting, security, backups and any "
                f"changes you want (just reply with them). Cancel anytime. Preview again: {public_url(site)}\n\n"
                "Shall I make it live? Reply 'yes' and I'll send the secure checkout link.")
    price = money(prof["avg_deal"], prof["currency"])
    svc = ", ".join((lead.pitch_services or [])[:3]) or prof["offer"]
    if intent == "opt_out":
        return "Understood — you won't hear from us again. All the best!"
    if intent == "not_interested":
        return "No problem at all, thanks for letting me know. Wishing you a great season!"
    if intent == "buy":
        return (f"Brilliant! Here's the secure link to get started ({price}): {{LINK}}\n\nAs soon as it's done we'll "
                "send a short onboarding checklist and kick off within 2 business days.") if has_link else \
            "Brilliant! I'll get the paperwork over to you shortly."
    if intent == "interested":
        book = f" If a quick call is easier, grab any slot here: {ch.s.booking_url}." if ch.s.booking_url else ""
        return (f"Thanks for getting back to me! For {lead.name} I'd recommend: {svc}. A typical first project is "
                f"around {price}, delivered in 1–2 weeks.{book} Reply 'yes' and I'll send the link to get started.")
    return ("Thanks for the reply! Would it help if I sent a short summary of what we'd do for you and the price? "
            "Just reply 'yes'.")


# ───────────────────────── the loop steps ─────────────────────────

def step_outbound(db, pol: dict, prof: dict) -> dict:
    sent = {"email": 0, "whatsapp": 0, "skipped_hours": 0}
    if not pol["outreach"]:
        return sent
    channels = []
    if ch.whatsapp_can_cold_message():
        channels.append("whatsapp")
    if ch.email_ready():
        channels.append("email")
    from app.company import deliverability as dlv
    from app.company import experiments
    from app.company.sitebuilder import public_url
    for channel in channels:
        cap = pol[f"{channel}_daily_cap"]
        if channel == "email":
            info = dlv.email_cap(db, cap)
            cap = info["cap"]
            _set_floor(db, email_cap_today=cap, email_cap_why=info["why"])
        room = cap - sent_today(db, channel)
        if room <= 0:
            continue
        from app.market.models import MJob
        busy = {a for (a,) in db.query(Conversation.lead_id)} | \
            {a for (a,) in db.query(MJob.lead_id).filter(MJob.lead_id.is_not(None))}
        q = db.query(Lead).filter(Lead.status == "new", Lead.score >= pol["min_score"])
        if channel == "whatsapp":
            q = q.filter(Lead.wa_status.in_(["confirmed", "likely"]), Lead.wa_number != "")
        else:
            q = q.filter(func.json_array_length(Lead.emails) > 0)
        # finished demo sites go first: a ready website is the strongest first message we have
        with_site = q.join(Site, Site.lead_id == Lead.id).filter(Site.status == "demo", Site.account_id.is_(None)).order_by(Site.id).limit(room * 3 + 10).all() \
            if public_base() else []
        rest = q.order_by((Lead.wa_status == "confirmed").desc(), Lead.score.desc()).limit(room * 6 + len(busy) + 30).all()
        seen: set[int] = set()
        batch = 0
        for lead in [x for x in with_site + rest if not (x.id in seen or seen.add(x.id))]:
            if batch >= min(room, 5):  # at most 5 per channel per tick → natural pacing
                break
            if lead.id in busy:
                continue
            if not in_business_hours(lead, pol):
                sent["skipped_hours"] += 1
                continue
            address = _addr(channel, lead.wa_number if channel == "whatsapp" else lead.emails[0])
            if suppressed(db, address):
                continue
            if channel == "email":
                db.commit()  # DNS lookup next: hold no write lock
                ok, why = dlv.recipient_ok(address)
                if not ok:
                    db.merge(Suppression(address=address, reason="undeliverable"))
                    db.commit()
                    continue
            site = db.query(Site).filter(Site.lead_id == lead.id, Site.account_id.is_(None)).first()
            has_demo = bool(site and site.status == "demo" and public_url(site))
            from app.company.sitebuilder import weaknesses
            angle, si = experiments.pick(db, has_demo, bool(weaknesses(lead.site_audit)) if lead.has_website else False)
            price_arm = (site.content or {}).get("price_arm", "") if site else ""
            conv = Conversation(lead_id=lead.id, channel=channel, address=address, stage="contacted",
                                subject=experiments.subject(angle, si, lead.name),
                                variant=f"angle:{angle}|subj-{angle}:{si}" + (f"|price:{price_arm}" if angle == "demo" and price_arm else ""),
                                site_id=site.id if site and site.status == "demo" else None)
            db.add(conv)
            db.flush()
            text = compose_first(lead, prof, angle, site if angle == "demo" else None)
            try:
                m = _send(conv, lead, text, "first", first=True)
            except ch.ChannelError:
                db.rollback()
                break
            db.add(m)
            if m.status == "sent":
                lead.status = "contacted"
                conv.next_followup_at = now() + timedelta(days=pol["followup_days"])
                sent[channel] += 1
                batch += 1
            else:
                conv.stage = "lost"
            db.commit()
    return sent


def step_followups(db, pol: dict) -> int:
    n = 0
    due = db.query(Conversation).filter(Conversation.stage == "contacted", Conversation.last_in_at.is_(None),
                                        Conversation.next_followup_at <= now()).limit(10).all()
    for conv in due:
        lead = db.get(Lead, conv.lead_id)
        if not lead or suppressed(db, conv.address):
            continue
        if conv.followups >= pol["max_followups"]:
            conv.stage, conv.next_followup_at = "lost", None
            lead.status = "lost"
            db.commit()
            continue
        if not in_business_hours(lead, pol):
            continue
        if conv.channel == "whatsapp" and ch.s.whatsapp_provider == "cloud":
            # Outside the 24h window Meta only allows templates; don't spam the template — just close out.
            conv.next_followup_at = None
            db.commit()
            continue
        try:
            site = db.get(Site, conv.site_id) if conv.site_id else None
            from app.company.sitebuilder import public_url
            url = public_url(site) if site and site.status in ("demo", "claimed") else ""
            m = _send(conv, lead, compose_followup(lead, conv.followups + 1, url), "followup")
        except ch.ChannelError:
            db.rollback()
            break
        db.add(m)
        conv.followups += 1
        conv.next_followup_at = now() + timedelta(days=pol["followup_days"] + 1)
        db.commit()
        n += 1
    return n


def handle_inbound(db, channel: str, address: str, text: str, provider_id: str = "") -> bool:
    """A real reply arrived. Log it, decide, answer. Returns True if it matched a conversation."""
    address = _addr(channel, address)
    if provider_id and db.query(Message.id).filter(Message.provider_id == provider_id, Message.direction == "in").first():
        return True  # duplicate webhook
    conv = (db.query(Conversation).filter(Conversation.channel == channel, Conversation.address == address)
            .order_by(Conversation.id.desc()).first())
    if not conv:
        return False
    lead = db.get(Lead, conv.lead_id)
    db.add(Message(conv_id=conv.id, direction="in", channel=channel, body=text, kind="reply", provider_id=provider_id,
                   status="received"))
    emit("cs", "received", f"Reply from {lead.name if lead else address}: “{text[:120]}”", ref=f"conv:{conv.id}")
    conv.last_in_at, conv.next_followup_at = now(), None
    db.flush()
    from app.company.deliverability import COMPLAINT_RE
    if conv.stage == "won" and conv.site_id and not STOP_RE.search(text):
        site = db.get(Site, conv.site_id)
        if site:
            db.commit()
            from app.company.clients import handle_client_message
            handle_client_message(db, conv, site, text)
            return True
    if COMPLAINT_RE.search(text) and conv.stage != "won":
        db.merge(Suppression(address=address, reason="complaint"))
        conv.stage, conv.next_followup_at = "opted_out", None
        if lead:
            lead.status = "lost"
        db.commit()
        from app.company.alerts import raise_alert
        raise_alert(db, "complaint", f"Complaint from {lead.name if lead else address}",
                    f"They wrote: “{text[:800]}”\nThey're on the do-not-contact list now and got a short apology.",
                    "urgent", ref=f"conv:{conv.id}", dedupe=f"complaint:{conv.id}")
        try:
            db.add(_send(conv, lead, "Sorry for the unwanted message — you've been removed and won't hear from us again.", "reply"))
            db.commit()
        except ch.ChannelError:
            db.rollback()
        return True
    if (conv.variant or "").startswith("kaamhub-biz"):  # a reply to the KaamHub Business-plan pitch
        from app.market.pitch import handle_reply
        handle_reply(db, conv, lead, text)
        return True
    if conv.stage in ("opted_out", "won") and not STOP_RE.search(text):
        # Won clients and opted-out contacts are handled by humans/CS, not the sales bot.
        db.add(CTask(title=f"Reply from {lead.name if lead else address}", detail=text[:1000], assignee="cs",
                     created_by="sales-floor", priority="high", dedupe=f"inbound:{conv.id}:{now():%Y%m%d%H}"))
        db.commit()
        return True
    prof = get_profile(db)
    history = db.query(Message).filter(Message.conv_id == conv.id).order_by(Message.id).all()
    ai = ai_reply(db, conv, lead, prof, history, text)
    intent = (ai or {}).get("intent") or classify(text, conv.stage)
    if STOP_RE.search(text):
        intent = "opt_out"  # never let the model override an opt-out
    want_link = intent == "buy" or bool((ai or {}).get("send_payment_link"))
    site_ = db.get(Site, conv.site_id) if conv.site_id else None
    reply = (ai or {}).get("reply") or rules_reply(intent, lead, prof, want_link and (payments.ready() if site_ else ch.stripe_ready()), site_)

    if intent == "opt_out":
        db.merge(Suppression(address=address, reason="opt-out"))
        conv.stage = "opted_out"
    elif intent == "not_interested":
        conv.stage = "lost"
    elif want_link and conv.site_id and payments.ready() and db.get(Site, conv.site_id):
        from app.company.sitebuilder import public_url
        site = db.get(Site, conv.site_id)
        url = public_url(site, "/claim")
        if url:
            reply = reply.replace("{LINK}", url) if "{LINK}" in reply else f"{reply}\n\nMake it yours here: {url}"
            conv.stage = "proposal"
        else:
            conv.stage = "engaged"
    elif want_link and policy()["auto_payment_links"] and ch.stripe_ready():
        if not conv.payment_link_id:
            try:
                link = ch.create_payment_link(prof["avg_deal"], prof["currency"],
                                              f"{prof['name']} — {lead.pitch_type or 'Project'} for {lead.name}",
                                              lead.id, conv.id)
                conv.payment_link_id, conv.payment_url, conv.amount = link["id"], link["url"], prof["avg_deal"]
            except ch.ChannelError as e:
                log.warning("Payment link failed: %s", e)
        if conv.payment_url:
            reply = reply.replace("{LINK}", conv.payment_url) if "{LINK}" in reply else f"{reply}\n\n{conv.payment_url}"
            conv.stage = "proposal"
        else:
            conv.stage = "engaged"
    else:
        conv.stage = "engaged" if conv.stage == "contacted" else conv.stage
    if want_link and not payments.ready() and intent != "opt_out":
        from app.company.alerts import raise_alert
        raise_alert(db, "setup", f"{lead.name if lead else address} wants to buy — connect a payment method",
                    f"They wrote: “{text[:500]}”. Without Razorpay or PayPal the agents can't send a checkout link. "
                    "Connect one (Money machine → checklist) and the agents follow up on their own.", "money", ref=f"conv:{conv.id}",
                    dedupe=f"nostripe:{conv.id}")
    reply = reply.replace("{LINK}", conv.payment_url or "")
    if lead:
        lead.status = STAGE_TO_LEAD.get(conv.stage, lead.status)
    try:
        db.add(_send(conv, lead, reply, "offer" if conv.stage == "proposal" else "reply"))
    except ch.ChannelError as e:
        log.warning("Reply send failed: %s", e)
    db.commit()
    return True


def step_inbox(db) -> int:
    if not ch.imap_ready():
        return 0
    try:
        mails = ch.poll_inbox()
    except ch.ChannelError as e:
        _set_floor(db, imap_error=str(e), imap_error_at=now().isoformat())
        return 0
    from app.company import deliverability as dlv
    n = 0
    for m in mails:
        if dlv.is_bounce(m):
            addr = dlv.handle_bounce(db, m)
            if addr:
                emit("sdr", "error", f"Bounced: {addr} — added to do-not-contact")
            continue
        if m["body"] and handle_inbound(db, "email", m["from"], m["body"], m["message_id"]):
            n += 1
    return n


def record_payment(db, conv: Conversation, amount: float, fee: float, ref: str, currency: str) -> bool:
    if db.query(LedgerEntry.id).filter(LedgerEntry.ref == ref).first():
        return False
    lead = db.get(Lead, conv.lead_id)
    db.add(LedgerEntry(kind="income", amount=amount, category="Client work", source="stripe", ref=ref,
                       lead_id=conv.lead_id, note=f"Stripe payment — {lead.name if lead else conv.address}"))
    if fee:
        db.add(LedgerEntry(kind="expense", amount=fee, category="Payment fees", source="stripe", ref=f"{ref}:fee",
                           note="Stripe fee"))
    conv.stage = "won"
    if lead:
        lead.status = "won"
    prof = get_profile(db)
    try:
        db.add(_send(conv, lead, (f"Payment received — thank you, {lead.name if lead else ''}! 🎉 Next step: reply with "
                                  "your logo, 3–5 photos and anything you'd like us to include, and we'll start within "
                                  "2 business days."), "onboarding"))
    except ch.ChannelError:
        pass
    db.add(CTask(title=f"Deliver: {lead.pitch_type if lead else 'project'} for {lead.name if lead else conv.address}",
                 detail=f"Paid {money(amount, prof['currency'])}. Contact: {conv.address} ({conv.channel}).",
                 assignee="coo", created_by="sales-floor", priority="high", dedupe=f"deliver:{conv.id}"))
    db.commit()
    log.info("💰 Payment %s from conversation %s", amount, conv.id)
    emit("cfo", "payment", f"Payment received: {money(amount, prof['currency'])} from {lead.name if lead else conv.address}",
         ref=f"conv:{conv.id}")
    return True


def step_payments(db) -> int:
    if not ch.stripe_ready():
        return 0
    n = 0
    for conv in db.query(Conversation).filter(Conversation.stage == "proposal", Conversation.payment_link_id != "").limit(30):
        try:
            for sess in ch.paid_sessions(conv.payment_link_id):
                amount = (sess.get("amount_total") or 0) / 100
                if record_payment(db, conv, amount, ch.stripe_fee(sess.get("payment_intent") or ""), sess["id"],
                                  (sess.get("currency") or "usd").upper()):
                    n += 1
        except ch.ChannelError as e:
            _set_floor(db, stripe_error=str(e))
            if e.fatal:
                break
    return n


def run_once() -> dict:
    pol = policy()
    res = {}
    with SessionLocal() as db:
        prof = get_profile(db)
        res["inbox"] = step_inbox(db)
        res["payments"] = step_payments(db)
        res["followups"] = step_followups(db, pol)
        res.update(step_outbound(db, pol, prof))
    _set_floor(last_tick=now().isoformat(), last_result=res)
    return res


async def run_forever() -> None:
    from app.company import engine
    while True:
        await asyncio.sleep(60)
        try:
            if not engine.get_state().get("running") or not autonomous():
                continue
            if not (ch.email_ready() or ch.whatsapp_ready() or payments.ready()):
                continue
            res = await asyncio.to_thread(run_once)
            if any(v for k, v in res.items() if k != "skipped_hours"):
                log.info("Sales floor: %s", res)
        except Exception:  # noqa: BLE001
            log.exception("Sales floor tick failed")


def stats(db) -> dict:
    start = now() - timedelta(hours=24)
    stages = dict(db.query(Conversation.stage, func.count(Conversation.id)).group_by(Conversation.stage).all())
    out_24 = dict(db.query(Message.channel, func.count(Message.id)).filter(
        Message.direction == "out", Message.status == "sent", Message.created_at >= start).group_by(Message.channel).all())
    in_24 = db.query(func.count(Message.id)).filter(Message.direction == "in", Message.kind != "bounce",
                                                    Message.created_at >= start).scalar()
    failed_24 = db.query(func.count(Message.id)).filter(Message.status == "failed", Message.created_at >= start).scalar()
    total = sum(stages.values())
    replied = sum(stages.get(k, 0) for k in ("engaged", "proposal", "won", "lost", "opted_out")) - \
        db.query(func.count(Conversation.id)).filter(Conversation.stage == "lost", Conversation.last_in_at.is_(None)).scalar()
    revenue = db.query(func.coalesce(func.sum(LedgerEntry.amount), 0.0)).filter(
        LedgerEntry.kind == "income", LedgerEntry.source == "stripe").scalar()
    pol = policy()
    return {"stages": stages, "conversations": total, "sent_24h": out_24, "received_24h": in_24, "failed_24h": failed_24,
            "reply_rate": round(replied / total, 3) if total else None, "stripe_revenue": float(revenue or 0),
            "caps": {"email": [sent_today(db, "email"), pol["email_daily_cap"]],
                     "whatsapp": [sent_today(db, "whatsapp"), pol["whatsapp_daily_cap"]]},
            "suppressed": db.query(func.count(Suppression.address)).scalar()}


def channels_status() -> dict:
    s = ch.s
    fl = floor_state()
    return {
        "email": {"ready": ch.email_ready(), "from": ch._from_addr() if ch.email_ready() else "",
                  "error": fl.get("email_error", ""), "env": ["SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD",
                                                              "SMTP_FROM", "SMTP_FROM_NAME", "BUSINESS_ADDRESS"]},
        "inbox": {"ready": ch.imap_ready(), "error": fl.get("imap_error", ""),
                  "env": ["IMAP_HOST", "IMAP_PORT", "IMAP_USER", "IMAP_PASSWORD"]},
        "whatsapp": {"ready": ch.whatsapp_ready(), "cold": ch.whatsapp_can_cold_message(),
                     "provider": s.whatsapp_provider or "", "error": fl.get("whatsapp_error", ""),
                     "env": ["WHATSAPP_PROVIDER=cloud", "WA_CLOUD_TOKEN", "WA_CLOUD_PHONE_ID", "WA_CLOUD_TEMPLATE",
                             "— or —", "WHATSAPP_PROVIDER=waha", "WA_GATEWAY_URL", "WA_GATEWAY_KEY"],
                     "webhooks": {"cloud": "/api/hooks/whatsapp", "waha": "/api/hooks/waha"}},
        "stripe": {"ready": ch.stripe_ready(), "error": fl.get("stripe_error", ""),
                   "env": ["STRIPE_SECRET_KEY", "STRIPE_WEBHOOK_SECRET (optional — payments are also polled)"],
                   "webhook": "/api/hooks/stripe"},
        "ai": {"ready": brain.available(), "provider": brain.provider(), "error": brain.last_error().get("message", ""),
               "env": ["OPENAI_API_KEY", "— or —", "GROQ_API_KEY", "— or —", "LLM_BASE_URL + LLM_MODEL (Ollama)"]},
        "booking": {"ready": bool(s.booking_url), "url": s.booking_url, "env": ["BOOKING_URL"]},
        "floor": fl,
    }
