"""The money machine's heartbeat: builds sites, syncs billing, serves clients, guards the domain, backs up, reports.

Runs every minute, 24/7, next to the agents and the sales floor. Each job has its own interval so nothing hammers
Stripe, DNS or the database.
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import timedelta
from pathlib import Path

from sqlalchemy import func

from app.tunnel import public_base as tunnel_base
from app.company import alerts, brain, clients, deliverability, payments, sitebuilder
from app.company import channels as ch
from app.company.models import Site
from app.config import ROOT, get_settings
from app.db import SessionLocal, engine, kv_get, kv_set, now

log = logging.getLogger("leadatlas.revenue")
s = get_settings()
KEY = "money_machine"
_DB_FILE = Path(s.database_url.replace("sqlite:///", "", 1)) if s.database_url.startswith("sqlite:///") else ROOT / "x"
BACKUPS = _DB_FILE.parent / "backups"  # next to the database, so it lives on the same (persistent) volume
_last: dict[str, float] = {}


def _due(job: str, every_s: float) -> bool:
    t = time.time()
    if t - _last.get(job, 0) >= every_s:
        _last[job] = t
        return True
    return False


def backup() -> str:
    """Consistent hot copy of the whole database (SQLite VACUUM INTO). Keeps the last N days."""
    if not s.database_url.startswith("sqlite"):
        return ""
    BACKUPS.mkdir(exist_ok=True)
    dest = BACKUPS / f"leadatlas-{now():%Y%m%d}.db"
    if dest.exists():
        return ""
    tmp = dest.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    with engine.connect() as c:
        c.exec_driver_sql(f"VACUUM INTO '{tmp.as_posix()}'")
    tmp.replace(dest)
    for old in sorted(BACKUPS.glob("leadatlas-*.db"))[:-max(1, s.backup_keep_days)]:
        old.unlink(missing_ok=True)
    return str(dest)


def backups() -> list[dict]:
    if not BACKUPS.exists():
        return []
    return [{"file": p.name, "mb": round(p.stat().st_size / 1e6, 1)} for p in sorted(BACKUPS.glob("leadatlas-*.db"))[::-1]]


def target_buffer(db) -> int:
    from app.company.sales import policy
    pol = policy()
    if not (ch.email_ready() or ch.whatsapp_can_cold_message()):
        return 24  # no channel yet: keep a showcase ready so day one starts with finished sites
    cap = deliverability.email_cap(db, pol["email_daily_cap"])["cap"] if ch.email_ready() else 0
    cap += pol["whatsapp_daily_cap"] if ch.whatsapp_can_cold_message() else 0
    return max(10, min(150, cap * 2))


def tick() -> dict:
    res: dict = {}
    with SessionLocal() as db:
        st = kv_get(db, KEY)
        if _due("build", 120):
            res["built"] = sitebuilder.step_build(db, target_buffer(db))
        if payments.ready() and _due("billing", 300):
            res["billing"] = clients.sync_all(db)
            from app.company import saas, studio
            res["orders"] = studio.sync_orders(db)
            res["subscribers"] = saas.sync_accounts(db)
        if _due("inbound", 600):
            from app.company import check
            res["inbound_sent"] = check.retry_pending(db)
        if _due("brake", 900):
            r = deliverability.safety_brake(db)
            if r:
                res["paused"] = r
        if ch.email_ready() and _due("dns", 6 * 3600):
            deliverability.refresh_domain(db)
        if _due("reports", 3600):
            res["reports"] = clients.monthly_reports(db)
        day = f"{now():%Y-%m-%d}"
        if st.get("backup_day") != day and _due("backup", 600):
            try:
                path = backup()
                st["backup_day"], st["backup_last"] = day, path or st.get("backup_last", "")
            except Exception as e:  # noqa: BLE001
                log.exception("Backup failed")
                alerts.raise_alert(db, "setup", "Daily backup failed", str(e)[:500], "urgent", dedupe=f"backup:{day}")
        if now().hour == s.digest_hour_utc and st.get("digest_day") != day and \
                (alerts.telegram_ready() or alerts.owner_email_ready()):
            st["digest_day"] = day
            kv_set(db, KEY, {**kv_get(db, KEY), **st})
            db.commit()
            alerts.send_digest()
        st["last_tick"] = now().isoformat()
        kv_set(db, KEY, {**kv_get(db, KEY), **st})
    return res


async def run_forever() -> None:
    await asyncio.sleep(25)
    while True:
        try:
            res = await asyncio.to_thread(tick)
            if any(res.values()):
                log.info("Money machine: %s", res)
        except Exception:  # noqa: BLE001
            log.exception("Money machine tick failed")
        await asyncio.sleep(60)


# ───────────────────────── overview for the dashboard ─────────────────────────

def checklist() -> list[dict]:
    """What's connected, and exactly what to do for what isn't. Never returns secret values."""
    from app.tunnel import public_base
    from app.tunnel import state as tunnel_state
    pub = public_base()
    dom = deliverability.state().get("domain_check") or {}
    personal = deliverability.personal_mailbox() if ch.email_ready() else False
    brand = (s.agency_name or "").strip()
    return [
        {"key": "brand", "label": "Your brand name", "ok": bool(brand) and brand.lower() != "our agency",
         "detail": brand if brand and brand.lower() != "our agency" else "Not set — previews say “made by our agency”.",
         "how": "Set AGENCY_NAME (and SMTP_FROM_NAME) in .env to the name clients will see, e.g. “Arjun Web Studio”."},
        {"key": "email", "label": "Outreach email", "ok": ch.email_ready() and not personal, "warn": ch.email_ready() and personal,
         "detail": ("Connected, but from a personal mailbox — capped at 20/day to protect it." if personal else
                    "Connected.") if ch.email_ready() else "Not connected — nothing can be sent.",
         "how": "Buy a separate domain for outreach, create hello@ on Google Workspace or Zoho, then set SMTP_HOST, "
                "SMTP_USER, SMTP_PASSWORD (an app password), SMTP_FROM, SMTP_FROM_NAME and BUSINESS_ADDRESS in .env."},
        {"key": "domain", "label": "Domain authentication (SPF · DKIM · DMARC)",
         "ok": bool(dom.get("checks")) and all(c["ok"] for c in dom["checks"]), "warn": bool(dom.get("checks")),
         "detail": ", ".join(f"{c['name'].split(' ')[0]} {'✓' if c['ok'] else '✗'}" for c in dom.get("checks", [])) or "Checked once email is connected.",
         "how": "Shown below under Deliverability, with the exact record to add for anything missing."},
        {"key": "inbox", "label": "Reply inbox (IMAP)", "ok": ch.imap_ready(), "detail": "Reading replies." if ch.imap_ready() else "Replies can't be read.",
         "how": "Set IMAP_HOST / IMAP_USER / IMAP_PASSWORD (Gmail & Workspace: same app password)."},
        {"key": "public", "label": "Public address", "ok": pub.startswith("https://") and bool(s.public_base_url),
         "warn": bool(pub) and not s.public_base_url,
         "detail": (pub + (" (free tunnel — changes on restart)" if not s.public_base_url else "")) if pub else
                   (tunnel_state["error"] or "Not set — demo-site links can't be sent and checkouts can't return."),
         "how": "Free, from this PC: run `winget install Cloudflare.cloudflared` once and set TUNNEL=cloudflare in .env. "
                "Permanent: rent a small server, follow deploy/README.md and set PUBLIC_BASE_URL=https://your-domain."},
        {"key": "payments", "label": "Get paid (Razorpay · PayPal)", "ok": payments.ready(),
         "warn": payments.ready() and not (payments.ready("razorpay") and (payments.ready("paypal") or ch.stripe_ready())),
         "detail": ("Connected: " + ", ".join(payments.NAMES[p] for p in payments.available())) if payments.ready()
                   else "Not connected — clients can't pay.",
         "how": "Razorpay (India — UPI & cards): dashboard.razorpay.com → sign up with PAN + bank → Account & Settings → "
                "API Keys → set RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET. Turn on Subscriptions in the dashboard. "
                "PayPal (clients abroad): developer.paypal.com → Apps & Credentials → Live → Create app → set "
                "PAYPAL_CLIENT_ID and PAYPAL_CLIENT_SECRET (needs a PayPal Business account, free)."},
        {"key": "ai", "label": "AI writing", "ok": brain.available(),
         "detail": "Working." if brain.available() else "Off — sites and messages use proven templates instead.",
         "how": "Enable a model for your OpenAI project (Settings → Limits → model access) or set GROQ_API_KEY."},
        {"key": "alerts", "label": "Alerts to your phone", "ok": alerts.telegram_ready() or alerts.owner_email_ready(),
         "detail": ", ".join(x for x, ok in (("Telegram", alerts.telegram_ready()), ("email", alerts.owner_email_ready())) if ok) or "Off — alerts only show here.",
         "how": "Telegram: message @BotFather → /newbot → set TELEGRAM_BOT_TOKEN; send your bot a message, then set "
                "TELEGRAM_CHAT_ID. Or set OWNER_EMAIL."},
    ]


def overview(db) -> dict:
    from app.company import experiments
    from app.company.context import finance
    from app.company.models import Alert, Conversation
    from app.company.sales import policy
    q = lambda *f: db.query(func.count(Site.id)).filter(Site.account_id.is_(None), *f).scalar() or 0  # noqa: E731
    sent_sites = q(Site.id.in_(db.query(Conversation.site_id).filter(Conversation.site_id.is_not(None))))
    fin = finance(db)
    st = kv_get(db, KEY)
    pol = policy()
    return {
        "checklist": checklist(),
        "funnel": {"leads": None, "built": q(), "sent": sent_sites, "viewed": q(Site.views > 0),
                   "claimed": q(Site.claim_clicks > 0), "live": q(Site.status == "live"),
                   "cancelled": q(Site.status == "cancelled"), "paused": q(Site.status == "paused")},
        "mrr": fin["mrr"], "site_mrr": clients.mrr(db), "finance": fin,
        "deliverability": {**deliverability.state(), "cap": deliverability.email_cap(db, pol["email_daily_cap"]) if ch.email_ready() else None,
                           "health": deliverability.health(db), "personal": deliverability.personal_mailbox() if ch.email_ready() else None},
        "experiments": experiments.report(db),
        "alerts_open": alerts.open_count(db),
        "alerts": [{"id": a.id, "kind": a.kind, "severity": a.severity, "title": a.title, "body": a.body, "ref": a.ref,
                    "status": a.status, "notified": a.notified, "at": a.created_at.isoformat() + "Z"}
                   for a in db.query(Alert).order_by((Alert.status == "open").desc(), Alert.id.desc()).limit(60)],
        "backups": backups()[:5], "backup_last": st.get("backup_last", ""), "last_tick": st.get("last_tick"),
        "public_base_url": tunnel_base(),
        "buffer": sitebuilder.demo_buffer(db), "buffer_target": target_buffer(db),
        "prices": {k: {"setup": v[0], "monthly": v[1]} for k, v in experiments.PRICES.items()},
    }
