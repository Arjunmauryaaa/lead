"""The AI sells the KaamHub Business plan to Indian service businesses already in the lead vault (pest control, cleaning,
AC service, salons, tutors, movers…).

Same guardrails as every cold email: shared daily cap and warm-up, business hours, mailbox check, do-not-contact list,
one email per business, an opt-out line. Replies land in the founder inbox (and get a short helpful answer).
"""
from __future__ import annotations

import logging
import re

from sqlalchemy import func, or_

from app.company import channels as ch
from app.company.alerts import raise_alert
from app.company.events import emit
from app.company.models import Conversation, Message, Suppression
from app.config import get_settings
from app.db import Lead, now
from app.market.catalog import CITIES
from app.market.models import MBusiness, MJob
from app.tunnel import public_base

log = logging.getLogger("leadatlas.market.pitch")
s = get_settings()
VARIANT = "kaamhub-biz"
DAILY = 5  # of the shared daily email allowance
SERVICE_RE = re.compile(r"\b(?:pest|clean|air.?condition|\bac\b|hvac|plumb|electric|salon|spa\b|beauty|parlou?r|tutor|coaching|"
                        r"classes|academy|mover|packers|laundry|dry.?clean|car.?wash|carpent|painting|painter|interior|repair|"
                        r"appliance|security|caterer|catering|decorat|event|photograph|gym|fitness|yoga|tailor|boutique|"
                        r"service cent(?:er|re)|maintenance|housekeeping|facility)", re.I)


def _candidates(db, limit: int = 300):
    taken = select_ids(db)
    india = or_(func.lower(Lead.country).contains("india"), func.lower(Lead.city).in_([c.lower() for c in CITIES]))
    for lead in db.query(Lead).filter(Lead.status == "new", india, func.json_array_length(Lead.emails) > 0) \
            .order_by(Lead.score.desc()).limit(3000):
        if lead.id in taken or not SERVICE_RE.search(f"{lead.category} {lead.name}"):
            continue
        yield lead
        limit -= 1
        if limit <= 0:
            return


def select_ids(db) -> set[int]:
    return {i for (i,) in db.query(Conversation.lead_id)} | \
        {i for (i,) in db.query(MJob.lead_id).filter(MJob.lead_id.is_not(None))}


def compose(lead: Lead) -> str:
    base = public_base()
    trade = (lead.category or "service").lower()
    return (f"Hi {lead.name} team,\n\n"
            f"Quick one — {s.market_name} gives {trade} businesses like yours an online booking page (customers pick a service "
            f"and a time slot, and pay after), a simple job app for each of your staff, and a WhatsApp alert for every booking.\n\n"
            f"• 0% commission on your own customers\n• Extra jobs from customers who book on {s.market_name} in {lead.city or 'your city'}\n"
            f"• Set up in 3 minutes, free for 14 days, then from ₹999/month\n\n"
            f"Start here: {base}/hub/business\n\n"
            f"Happy to set it up for you — just reply with your services and prices.\n\n— {s.market_name}")


def step(db) -> int:
    """Send today's few pitches. Returns how many went out."""
    if not ch.email_ready() or not public_base():
        return 0
    from app.company import deliverability as dlv
    from app.company.sales import _send, in_business_hours, policy, sent_today
    pol = policy()
    info = dlv.email_cap(db, pol["email_daily_cap"])
    start = now().replace(hour=0, minute=0, second=0, microsecond=0)
    done_today = db.query(func.count(Conversation.id)).filter(Conversation.variant == VARIANT, Conversation.created_at >= start).scalar() or 0
    room = min(DAILY - done_today, info["cap"] - sent_today(db, "email"))
    n = 0
    for lead in _candidates(db):
        if n >= room:
            break
        address = (lead.emails or [""])[0].strip().lower()
        if not address or db.get(Suppression, address) or not in_business_hours(lead, pol) or \
                db.query(MBusiness.id).filter(MBusiness.email == address).first():
            continue
        db.commit()  # DNS lookup next: hold no write lock
        ok, _ = dlv.recipient_ok(address)
        if not ok:
            db.merge(Suppression(address=address, reason="undeliverable"))
            db.commit()
            continue
        conv = Conversation(lead_id=lead.id, channel="email", address=address, stage="contacted", variant=VARIANT,
                            subject=f"Online bookings for {lead.name} — free for 14 days")
        db.add(conv)
        db.flush()
        try:
            m = _send(conv, lead, compose(lead), "first", first=True)
        except ch.ChannelError:
            db.rollback()
            break
        db.add(m)
        lead.status = "contacted"
        db.commit()
        if m.status == "sent":
            n += 1
    if n:
        emit("sdr", "sent", f"Pitched the {s.market_name} Business plan to {n} service business(es)")
    return n


INTEREST_RE = re.compile(r"\b(yes|interested|ok|okay|sure|how|price|cost|demo|call|details|tell me more|haan|ha\b|kitna)\b", re.I)


def handle_reply(db, conv: Conversation, lead: Lead | None, text: str) -> None:
    """A business answered the pitch. Opt-outs are honoured; everything else goes to the founder with a helpful auto-answer."""
    from app.company.sales import NO_RE, STOP_RE, _send
    name = lead.name if lead else conv.address
    if STOP_RE.search(text) or NO_RE.search(text):
        db.merge(Suppression(address=conv.address, reason="opt-out"))
        conv.stage, conv.next_followup_at = "opted_out", None
        if lead:
            lead.status = "lost"
        db.commit()
        return
    conv.stage = "interested"
    db.commit()
    raise_alert(db, "client", f"{s.market_name} Business: {name} replied", f"“{text[:800]}”\nPhone: {', '.join((lead.phones or [])[:2]) if lead else ''}",
                "money", ref=f"conv:{conv.id}", dedupe=f"bizreply:{conv.id}")
    if db.query(Message.id).filter(Message.conv_id == conv.id, Message.direction == "out", Message.kind == "reply").first():
        return  # one automatic answer only; the founder takes it from here
    reply = (f"Thanks! Setting up takes 3 minutes: {public_base()}/hub/biz/signup — add your services (we build your price list), "
             f"add your staff, and share your booking link. It's free for 14 days.\n\n"
             f"If you'd like us to do it for you, reply with your services, prices and staff names and we'll set it up today.")
    try:
        db.add(_send(conv, lead, reply, "reply"))
        db.commit()
    except ch.ChannelError:
        db.rollback()
