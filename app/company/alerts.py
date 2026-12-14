"""Founder alerts: the short list of things that need a human, pushed to the phone and inbox.

Everything else (sales, building, billing, client changes) the agents handle. An alert is raised only for money in,
money at risk, complaints/legal words, a broken channel, or outreach paused for safety.
"""
from __future__ import annotations

import logging
from datetime import timedelta

import httpx

from app.company import channels as ch
from app.company.events import emit
from app.company.models import Alert
from app.config import get_settings
from app.db import SessionLocal, now

log = logging.getLogger("leadatlas.alerts")
s = get_settings()
ICON = {"money": "💰", "urgent": "🚨", "info": "ℹ️"}


def telegram_ready() -> bool:
    return bool(s.telegram_bot_token and s.telegram_chat_id)


def owner_email_ready() -> bool:
    return bool(s.owner_email and ch.email_ready())


def push(title: str, body: str, severity: str = "info") -> list[str]:
    """Send one notification to the founder on every configured channel. Returns where it went."""
    sent = []
    text = f"{ICON.get(severity, '')} {title}\n\n{body}".strip()
    if telegram_ready():
        try:
            r = httpx.post(f"https://api.telegram.org/bot{s.telegram_bot_token}/sendMessage",
                           json={"chat_id": s.telegram_chat_id, "text": text[:4000], "disable_web_page_preview": True},
                           timeout=15)
            if r.status_code == 200:
                sent.append("telegram")
            else:
                log.warning("Telegram alert failed: %s %s", r.status_code, r.text[:200])
        except httpx.HTTPError as e:
            log.warning("Telegram alert failed: %s", e)
    if owner_email_ready():
        try:
            ch.send_email(s.owner_email, f"[{s.agency_name}] {title}", body, internal=True)
            sent.append("email")
        except ch.ChannelError as e:
            log.warning("Owner email alert failed: %s", e)
    return sent


def raise_alert(db, kind: str, title: str, body: str = "", severity: str = "info", ref: str = "",
                dedupe: str = "", notify: bool | None = None) -> Alert | None:
    """Create an alert once (dedupe) and push money/urgent ones. Commits."""
    if dedupe and db.query(Alert.id).filter(Alert.dedupe == dedupe).first():
        return None
    a = Alert(kind=kind, severity=severity, title=title[:300], body=body[:4000], ref=ref, dedupe=dedupe)
    db.add(a)
    db.commit()
    emit("coo", "insight" if severity == "info" else "decision", f"Founder alert: {title}", ref=f"alert:{a.id}")
    if notify if notify is not None else severity in ("money", "urgent"):
        db.commit()  # never hold a write while talking to the network
        a.notified = ",".join(push(title, body, severity))
        db.commit()
    return a


def open_count(db) -> dict:
    from sqlalchemy import func
    rows = db.query(Alert.severity, func.count(Alert.id)).filter(Alert.status == "open").group_by(Alert.severity).all()
    return dict(rows)


def digest(db) -> str:
    """Yesterday in numbers, from the database."""
    from sqlalchemy import func

    from app.company.context import finance
    from app.company.models import Conversation, LedgerEntry, Message, Site
    since = now() - timedelta(hours=24)
    q = lambda *f: db.query(func.count()).select_from(f[0]).filter(*f[1:]).scalar() or 0  # noqa: E731
    sent = q(Message, Message.direction == "out", Message.status == "sent", Message.created_at >= since)
    replies = q(Message, Message.direction == "in", Message.kind != "bounce", Message.created_at >= since)
    built = q(Site, Site.created_at >= since)
    viewed = q(Site, Site.last_view_at >= since)
    live = q(Site, Site.status == "live")
    new_convs = q(Conversation, Conversation.created_at >= since)
    income = db.query(func.coalesce(func.sum(LedgerEntry.amount), 0.0)).filter(
        LedgerEntry.kind == "income", LedgerEntry.date >= since).scalar() or 0
    fin = finance(db)
    open_ = db.query(Alert).filter(Alert.status == "open", Alert.severity != "info").order_by(Alert.id.desc()).limit(5).all()
    lines = [f"Last 24 hours at {s.agency_name}:",
             f"• {built} demo websites built, {viewed} viewed by the business owner",
             f"• {new_convs} new prospects contacted, {sent} messages sent, {replies} replies",
             f"• Money in: {fin['currency']} {income:,.0f} · MRR {fin['currency']} {fin['mrr']:,.0f} · {live} paying site clients",
             f"• Cash: {fin['currency']} {fin['cash']:,.0f}"]
    if open_:
        lines.append("\nNeeds you:")
        lines += [f"• {a.title}" for a in open_]
    else:
        lines.append("\nNothing needs you today.")
    return "\n".join(lines)


def send_digest() -> bool:
    with SessionLocal() as db:
        text = digest(db)
    return bool(push("Daily digest", text, "info"))
