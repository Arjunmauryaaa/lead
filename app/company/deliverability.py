"""Keeps email landing in the inbox, and keeps your domain from being blacklisted.

  • sender domain check: MX, SPF, DKIM, DMARC (public DNS)        • warm-up: daily volume grows slowly from day one
  • recipient check before every send: the domain must accept mail • bounces → do-not-contact list, never retried
  • safety brake: too many bounces or complaints → outreach pauses itself for 48h at half volume, founder is told
"""
from __future__ import annotations

import logging
import re
import time
from datetime import datetime, timedelta

import httpx
from sqlalchemy import func

from app.company import channels as ch
from app.company.models import Conversation, Message, Suppression
from app.config import get_settings
from app.db import SessionLocal, kv_get, kv_set, now

log = logging.getLogger("leadatlas.deliver")
s = get_settings()
KEY = "deliverability"
FREE_MAIL = re.compile(r"@(gmail|googlemail|yahoo|outlook|hotmail|live|icloud|aol|proton|protonmail|zoho|gmx|yandex|mail)\.", re.I)
# day N since the first cold email → max new prospects that day (a common, conservative warm-up curve)
RAMP = [5, 8, 10, 12, 15, 18, 20, 24, 28, 32, 36, 40, 45, 50]
PERSONAL_CAP = 20  # a personal mailbox should never send more cold email than this per day
_dns_cache: dict[tuple[str, str], tuple[float, list[str]]] = {}


def dns(name: str, rtype: str) -> list[str]:
    """Public DNS over HTTPS (no extra dependency). Cached 6h; [] when nothing or on error."""
    k = (name.lower(), rtype)
    hit = _dns_cache.get(k)
    if hit and hit[0] > time.time():
        return hit[1]
    out: list[str] = []
    try:
        r = httpx.get("https://cloudflare-dns.com/dns-query", params={"name": name, "type": rtype},
                      headers={"accept": "application/dns-json"}, timeout=8)
        if r.status_code == 200:
            out = [str(a.get("data", "")).strip('"') for a in r.json().get("Answer", []) or []]
    except httpx.HTTPError:
        return []  # unknown, not cached
    _dns_cache[k] = (time.time() + 6 * 3600, out)
    if len(_dns_cache) > 20000:
        _dns_cache.clear()
    return out


def sender() -> str:
    return (s.smtp_from or s.smtp_user or "").lower()


def personal_mailbox() -> bool:
    return bool(FREE_MAIL.search(sender()))


def check_domain() -> dict:
    addr = sender()
    dom = addr.split("@")[-1] if "@" in addr else ""
    res = {"domain": dom, "personal": personal_mailbox(), "checked_at": now().isoformat(), "checks": []}
    if not dom:
        return res
    if res["personal"]:
        res["checks"] = [{"name": "Own domain", "ok": False,
                          "fix": "You're sending from a personal mailbox. Buy a separate domain for outreach (e.g. "
                                 "getsites-yourname.com), create hello@ on Google Workspace or Zoho, and put it in "
                                 "SMTP_FROM. Until then volume is capped at 20/day to protect your account."}]
        return res
    mx = dns(dom, "MX")
    spf = [t for t in dns(dom, "TXT") if t.lower().startswith("v=spf1")]
    dmarc = [t for t in dns(f"_dmarc.{dom}", "TXT") if t.lower().startswith("v=dmarc1")]
    dkim_sel = ""
    for sel in ("google", "default", "selector1", "selector2", "k1", "s1", "s2", "mail", "dkim", "zoho", "zmail", "mxvault"):
        if any("p=" in t for t in dns(f"{sel}._domainkey.{dom}", "TXT")):
            dkim_sel = sel
            break
    res["checks"] = [
        {"name": "MX (can receive replies)", "ok": bool(mx), "value": ", ".join(mx[:2]),
         "fix": "Add your mail provider's MX records at your domain registrar."},
        {"name": "SPF", "ok": bool(spf), "value": spf[0] if spf else "",
         "fix": "Add a TXT record on the root domain, e.g. v=spf1 include:_spf.google.com ~all (Google Workspace)."},
        {"name": "DKIM", "ok": bool(dkim_sel), "value": f"selector '{dkim_sel}'" if dkim_sel else "",
         "fix": "Turn on DKIM signing in your mail provider's admin console and publish the TXT record it gives you."},
        {"name": "DMARC", "ok": bool(dmarc), "value": dmarc[0] if dmarc else "",
         "fix": f"Add a TXT record at _dmarc.{dom}: v=DMARC1; p=none; rua=mailto:{addr}"},
    ]
    return res


def state() -> dict:
    with SessionLocal() as db:
        return kv_get(db, KEY)


def _first_cold_send(db) -> datetime | None:
    return db.query(func.min(Message.created_at)).filter(Message.channel == "email", Message.kind == "first",
                                                         Message.status == "sent").scalar()


def email_cap(db, policy_cap: int) -> dict:
    """Today's real limit for new email prospects, with the reason."""
    st = kv_get(db, KEY)
    first = _first_cold_send(db)
    day = (now() - first).days if first else 0
    ramp = RAMP[min(day, len(RAMP) - 1)] if day < len(RAMP) else 10_000
    cap, why = policy_cap, "your daily cap"
    if ramp < cap:
        cap, why = ramp, f"warm-up day {day + 1}"
    if personal_mailbox() and PERSONAL_CAP < cap:
        cap, why = PERSONAL_CAP, "personal mailbox limit"
    factor = float(st.get("factor", 1.0))
    if factor < 1:
        cap, why = max(2, int(cap * factor)), f"{why}, reduced ×{factor:g} after a safety pause"
    paused_until = st.get("paused_until")
    if paused_until and datetime.fromisoformat(paused_until) > now():
        return {"cap": 0, "why": f"paused until {paused_until[:16].replace('T', ' ')} UTC — {st.get('paused_reason', '')}",
                "paused": True}
    return {"cap": cap, "why": why, "paused": False, "day": day + 1}


ROLE_BAD = re.compile(r"^(no-?reply|donotreply|mailer-daemon|postmaster|abuse|privacy|gdpr|legal|webmaster|hostmaster|"
                      r"careers|jobs|recruit|press|media|billing|invoices?|accounts?payable)@", re.I)


def recipient_ok(address: str) -> tuple[bool, str]:
    a = (address or "").strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,24}", a):
        return False, "invalid address"
    if ROLE_BAD.match(a):
        return False, "role address that doesn't read sales mail"
    dom = a.split("@")[1]
    if dns(dom, "MX"):
        return True, ""
    if dns(dom, "A"):
        return True, ""  # no MX but an A record: mail may still be delivered (RFC 5321 fallback)
    return False, "domain doesn't accept email"


BOUNCE_FROM = re.compile(r"mailer-daemon|postmaster|mail delivery subsystem", re.I)
BOUNCE_SUBJ = re.compile(r"undeliver|delivery status notification|mail delivery failed|returned mail|failure notice|"
                         r"delivery has failed|could not be delivered|address not found", re.I)


def is_bounce(m: dict) -> bool:
    return bool(BOUNCE_FROM.search(m.get("from", "")) or BOUNCE_SUBJ.search(m.get("subject", "")))


def handle_bounce(db, m: dict) -> str:
    """Find which of our prospects bounced, suppress them forever, close the conversation."""
    body = m.get("body_raw") or m.get("body") or ""
    final = re.search(r"Final-Recipient:\s*rfc822;\s*([^\s<>]+@[^\s<>]+)", body, re.I)
    candidates = [final.group(1)] if final else re.findall(r"[\w.+-]+@[\w-]+\.[\w.-]+", body)
    me = sender()
    for addr in candidates:
        addr = addr.strip(".<>;").lower()
        if addr == me or BOUNCE_FROM.search(addr):
            continue
        conv = db.query(Conversation).filter(Conversation.channel == "email", Conversation.address == addr) \
            .order_by(Conversation.id.desc()).first()
        if conv:
            db.merge(Suppression(address=addr, reason="bounce"))
            if conv.stage in ("contacted",):
                conv.stage, conv.next_followup_at = "lost", None
            db.add(Message(conv_id=conv.id, direction="in", channel="email", body="[bounce] " + body[:500], kind="bounce",
                           provider_id=m.get("message_id", ""), status="received"))
            db.commit()
            return addr
    return ""


COMPLAINT_RE = re.compile(r"\b(spam|scam|report(ed)? you|lawyer|attorney|legal action|sue you|harass|police|"
                          r"how did you get (my|this)|gdpr|data protection|cease)\b", re.I)


def health(db) -> dict:
    since = now() - timedelta(days=7)
    sent = db.query(func.count(Message.id)).filter(Message.channel == "email", Message.direction == "out",
                                                   Message.status == "sent", Message.created_at >= since).scalar() or 0
    bounces = db.query(func.count(Message.id)).filter(Message.kind == "bounce", Message.created_at >= since).scalar() or 0
    complaints = db.query(func.count(Suppression.address)).filter(Suppression.reason == "complaint",
                                                                  Suppression.created_at >= since).scalar() or 0
    optouts = db.query(func.count(Suppression.address)).filter(Suppression.reason == "opt-out",
                                                               Suppression.created_at >= since).scalar() or 0
    return {"sent_7d": sent, "bounces_7d": bounces, "complaints_7d": complaints, "optouts_7d": optouts,
            "bounce_rate": round(bounces / sent, 3) if sent else None,
            "complaint_rate": round(complaints / sent, 4) if sent else None}


def safety_brake(db) -> str:
    """Pause outreach automatically when the numbers say we're hurting the domain. Returns the reason, if any."""
    st = kv_get(db, KEY)
    if st.get("paused_until") and datetime.fromisoformat(st["paused_until"]) > now():
        return ""
    h = health(db)
    reason = ""
    if h["sent_7d"] >= 20 and (h["bounce_rate"] or 0) > 0.05:
        reason = f"bounce rate {h['bounce_rate']:.0%} over the last 7 days (safe is under 5%)"
    elif h["sent_7d"] >= 20 and h["complaints_7d"] >= max(2, h["sent_7d"] * 0.003):
        reason = f"{h['complaints_7d']} complaints in 7 days"
    if not reason:
        if st.get("factor", 1.0) < 1 and st.get("paused_until") and \
                datetime.fromisoformat(st["paused_until"]) < now() - timedelta(days=5):
            st["factor"] = min(1.0, st["factor"] * 2)  # clean for 5 days after a pause → restore volume step by step
            kv_set(db, KEY, st)
        return ""
    st.update(paused_until=(now() + timedelta(hours=48)).isoformat(), paused_reason=reason,
              factor=max(0.25, float(st.get("factor", 1.0)) * 0.5), last_pause_at=now().isoformat())
    kv_set(db, KEY, st)
    from app.company.alerts import raise_alert
    raise_alert(db, "outreach", "Outreach paused itself for 48h", f"Reason: {reason}. It restarts automatically at half "
                "volume. Nothing to do unless this repeats — then check the email list quality and your domain setup.",
                "urgent", dedupe=f"brake:{now():%Y%m%d%H}")
    return reason


def resume(db) -> dict:
    st = kv_get(db, KEY)
    st.pop("paused_until", None)
    st["paused_reason"] = ""
    kv_set(db, KEY, st)
    return st


def refresh_domain(db) -> dict:
    if not ch.email_ready():
        return {}
    db.commit()
    res = check_domain()
    st = kv_get(db, KEY)
    st["domain_check"] = res
    kv_set(db, KEY, st)
    return res
