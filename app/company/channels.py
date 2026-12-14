"""Real channels: SMTP/IMAP email, WhatsApp (official Cloud API or WAHA gateway), Stripe payments.

Nothing here simulates a send. If a channel isn't configured, `*_ready()` is False and the sales floor skips it.
"""
from __future__ import annotations

import email
import email.utils
import hashlib
import hmac
import imaplib
import logging
import re
import smtplib
import ssl
import time
from email.header import decode_header, make_header
from email.message import EmailMessage

import httpx

from app.config import get_settings

log = logging.getLogger("leadatlas.channels")
s = get_settings()


class ChannelError(Exception):
    """fatal=True means the channel itself is broken (auth/config) — stop using it this tick."""

    def __init__(self, msg, fatal=False):
        super().__init__(msg)
        self.fatal = fatal


# ───────────────────────── email ─────────────────────────

def email_ready() -> bool:
    return bool(s.smtp_host and s.smtp_user and s.smtp_password and (s.smtp_from or s.smtp_user))


def imap_ready() -> bool:
    return bool((s.imap_host or s.smtp_host) and (s.imap_user or s.smtp_user) and (s.imap_password or s.smtp_password))


def _from_addr() -> str:
    return s.smtp_from or s.smtp_user


def send_email(to: str, subject: str, body: str, in_reply_to: str = "", internal: bool = False) -> str:
    """Send one plain-text email. Returns the Message-ID. internal=True: a note to the founder (no opt-out footer)."""
    if not email_ready():
        raise ChannelError("Email is not configured (SMTP_HOST, SMTP_USER, SMTP_PASSWORD).", fatal=True)
    msg = EmailMessage()
    sender = _from_addr()
    msg["From"] = email.utils.formataddr((s.smtp_from_name or s.agency_name, sender))
    msg["To"] = to
    msg["Subject"] = subject
    mid = email.utils.make_msgid(domain=sender.split("@")[-1])
    msg["Message-ID"] = mid
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
        msg["References"] = in_reply_to
    footer = ""
    if not internal:
        msg["List-Unsubscribe"] = f"<mailto:{sender}?subject=unsubscribe>"
        footer = "\n\n—\nNot interested? Reply STOP and we won't email you again."
        if s.business_address:
            footer += f"\n{s.business_address}"
    msg.set_content(body + footer)
    try:
        if s.smtp_port == 465:
            with smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, context=ssl.create_default_context(), timeout=30) as srv:
                srv.login(s.smtp_user, s.smtp_password)
                srv.send_message(msg)
        else:
            with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=30) as srv:
                srv.starttls(context=ssl.create_default_context())
                srv.login(s.smtp_user, s.smtp_password)
                srv.send_message(msg)
    except smtplib.SMTPAuthenticationError as e:
        raise ChannelError(f"SMTP login failed: {e}", fatal=True) from e
    except smtplib.SMTPRecipientsRefused as e:
        raise ChannelError(f"Recipient refused: {to}") from e
    except (smtplib.SMTPException, OSError) as e:
        raise ChannelError(f"SMTP error: {e}", fatal=isinstance(e, OSError)) from e
    return mid


def _text_of(m) -> str:
    if m.is_multipart():
        for part in m.walk():
            if part.get_content_type() == "text/plain" and "attachment" not in str(part.get("Content-Disposition", "")):
                return part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "replace")
        for part in m.walk():
            if part.get_content_type() == "text/html":
                html = part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "replace")
                return re.sub(r"<[^>]+>", " ", html)
        return ""
    return m.get_payload(decode=True).decode(m.get_content_charset() or "utf-8", "replace")


def strip_quoted(text: str) -> str:
    out = []
    for line in text.splitlines():
        if re.match(r"^\s*>", line) or re.match(r"^\s*On .+wrote:\s*$", line) or line.strip() == "—" \
                or re.match(r"^-{2,}\s*Original Message", line, re.I) or re.match(r"^\s*From:\s", line):
            break
        out.append(line)
    return "\n".join(out).strip()[:4000]


def poll_inbox(limit: int = 50) -> list[dict]:
    """Unread emails → [{from, subject, body, message_id, in_reply_to}]. Marks them read."""
    if not imap_ready():
        return []
    host, user = s.imap_host or s.smtp_host.replace("smtp.", "imap."), s.imap_user or s.smtp_user
    out = []
    try:
        box = imaplib.IMAP4_SSL(host, s.imap_port, timeout=30)
        box.login(user, s.imap_password or s.smtp_password)
        box.select("INBOX")
        _, data = box.search(None, "UNSEEN")
        for num in (data[0].split() if data and data[0] else [])[:limit]:
            _, msg_data = box.fetch(num, "(RFC822)")
            m = email.message_from_bytes(msg_data[0][1])
            frm = email.utils.parseaddr(m.get("From", ""))[1].lower()
            raw = _text_of(m)
            out.append({"from": frm, "subject": str(make_header(decode_header(m.get("Subject", "")))),
                        "body": strip_quoted(raw), "body_raw": raw[:8000], "message_id": m.get("Message-ID", ""),
                        "in_reply_to": m.get("In-Reply-To", "")})
            box.store(num, "+FLAGS", "\\Seen")
        box.logout()
    except imaplib.IMAP4.error as e:
        raise ChannelError(f"IMAP error: {e}", fatal=True) from e
    except OSError as e:
        raise ChannelError(f"IMAP connection failed: {e}", fatal=True) from e
    return out


# ───────────────────────── WhatsApp ─────────────────────────

def whatsapp_ready() -> bool:
    if s.whatsapp_provider == "cloud":
        return bool(s.wa_cloud_token and s.wa_cloud_phone_id)
    if s.whatsapp_provider == "waha":
        return bool(s.wa_gateway_url)
    return False


def whatsapp_can_cold_message() -> bool:
    """Meta only allows business-initiated chats with an approved template."""
    if s.whatsapp_provider == "cloud":
        return whatsapp_ready() and bool(s.wa_cloud_template)
    return whatsapp_ready()


def _digits(n: str) -> str:
    return re.sub(r"\D", "", n or "")


def send_whatsapp(to: str, text: str, first_contact: bool = False, name: str = "") -> str:
    if not whatsapp_ready():
        raise ChannelError("WhatsApp is not configured (WHATSAPP_PROVIDER).", fatal=True)
    num = _digits(to)
    try:
        if s.whatsapp_provider == "cloud":
            url = f"https://graph.facebook.com/v21.0/{s.wa_cloud_phone_id}/messages"
            if first_contact:
                payload = {"messaging_product": "whatsapp", "to": num, "type": "template",
                           "template": {"name": s.wa_cloud_template, "language": {"code": s.wa_cloud_template_lang},
                                        "components": [{"type": "body", "parameters": [
                                            {"type": "text", "text": (name or "there")[:60]}]}]}}
            else:
                payload = {"messaging_product": "whatsapp", "to": num, "type": "text", "text": {"body": text[:4000]}}
            r = httpx.post(url, json=payload, headers={"Authorization": f"Bearer {s.wa_cloud_token}"}, timeout=30)
            if r.status_code in (401, 403):
                raise ChannelError(f"WhatsApp Cloud auth failed: {r.text[:200]}", fatal=True)
            if r.status_code >= 400:
                raise ChannelError(f"WhatsApp Cloud error {r.status_code}: {r.text[:300]}")
            return (r.json().get("messages") or [{}])[0].get("id", "")
        # WAHA
        headers = {"X-Api-Key": s.wa_gateway_key} if s.wa_gateway_key else {}
        base = s.wa_gateway_url.rstrip("/")
        chk = httpx.get(f"{base}/api/contacts/check-exists", params={"phone": num, "session": s.wa_gateway_session},
                        headers=headers, timeout=20)
        if chk.status_code in (401, 403):
            raise ChannelError("WAHA auth failed", fatal=True)
        if chk.status_code == 200 and chk.json().get("numberExists") is False:
            raise ChannelError(f"{to} is not on WhatsApp")
        r = httpx.post(f"{base}/api/sendText", headers=headers, timeout=30,
                       json={"chatId": f"{num}@c.us", "text": text[:4000], "session": s.wa_gateway_session})
        if r.status_code >= 400:
            raise ChannelError(f"WAHA error {r.status_code}: {r.text[:300]}", fatal=r.status_code >= 500)
        d = r.json() if r.content else {}
        return str((d.get("id") or {}).get("_serialized") if isinstance(d.get("id"), dict) else d.get("id", ""))
    except httpx.HTTPError as e:
        raise ChannelError(f"WhatsApp connection failed: {e}", fatal=True) from e


def parse_cloud_webhook(body: dict) -> list[dict]:
    out = []
    for entry in body.get("entry", []):
        for ch in entry.get("changes", []):
            for m in (ch.get("value") or {}).get("messages", []) or []:
                text = (m.get("text") or {}).get("body") or (m.get("button") or {}).get("text") or \
                       ((m.get("interactive") or {}).get("button_reply") or {}).get("title") or ""
                out.append({"from": _digits(m.get("from")), "body": text, "id": m.get("id", "")})
    return out


def parse_waha_webhook(body: dict) -> list[dict]:
    if body.get("event") not in ("message", "message.any"):
        return []
    p = body.get("payload") or {}
    if p.get("fromMe"):
        return []
    frm = str(p.get("from", ""))
    if "@g.us" in frm:  # ignore groups
        return []
    return [{"from": _digits(frm.split("@")[0]), "body": p.get("body", ""), "id": str(p.get("id", ""))}]


# ───────────────────────── Stripe ─────────────────────────

def stripe_ready() -> bool:
    return bool(s.stripe_secret_key)


STRIPE_VERSION = "2024-06-20"  # pinned for subscription/invoice calls so field names never shift under us


def _stripe(method: str, path: str, pin: bool = False, **kw) -> dict:
    headers = {"Stripe-Version": STRIPE_VERSION} if pin else {}
    r = httpx.request(method, f"https://api.stripe.com/v1/{path}", auth=(s.stripe_secret_key, ""), timeout=30,
                      headers=headers, **kw)
    if r.status_code == 401:
        raise ChannelError("Stripe key rejected", fatal=True)
    if r.status_code >= 400:
        raise ChannelError(f"Stripe error {r.status_code}: {r.text[:300]}")
    return r.json()


def create_payment_link(amount: float, currency: str, name: str, lead_id: int, conv_id: int) -> dict:
    price = _stripe("POST", "prices", data={"unit_amount": int(round(amount * 100)), "currency": currency.lower(),
                                             "product_data[name]": name[:250]})
    link = _stripe("POST", "payment_links", data={"line_items[0][price]": price["id"], "line_items[0][quantity]": 1,
                                                  "metadata[lead_id]": lead_id, "metadata[conv_id]": conv_id})
    return {"id": link["id"], "url": link["url"]}


def create_site_link(setup: float, monthly: float, currency: str, name: str, site_id: int, after_url: str = "") -> dict:
    """One checkout for a website: a one-time setup fee + a monthly hosting & care subscription."""
    cur = currency.lower()
    rec = _stripe("POST", "prices", pin=True, data={
        "unit_amount": int(round(monthly * 100)), "currency": cur, "recurring[interval]": "month",
        "product_data[name]": f"{name} — website hosting & care (monthly)"[:250]})
    data = {"line_items[0][price]": rec["id"], "line_items[0][quantity]": 1,
            "metadata[site_id]": site_id, "subscription_data[metadata][site_id]": site_id,
            "subscription_data[description]": f"Website hosting & care — {name}"[:400]}
    if setup > 0:
        one = _stripe("POST", "prices", pin=True, data={"unit_amount": int(round(setup * 100)), "currency": cur,
                                                        "product_data[name]": f"{name} — website setup (one-time)"[:250]})
        data.update({"line_items[1][price]": one["id"], "line_items[1][quantity]": 1})
    if after_url:
        data.update({"after_completion[type]": "redirect", "after_completion[redirect][url]": after_url})
    link = _stripe("POST", "payment_links", pin=True, data=data)
    return {"id": link["id"], "url": link["url"]}


def deactivate_link(link_id: str) -> None:
    try:
        _stripe("POST", f"payment_links/{link_id}", pin=True, data={"active": "false"})
    except ChannelError as e:
        log.warning("Could not deactivate payment link %s: %s", link_id, e)


def subscription(sub_id: str) -> dict:
    return _stripe("GET", f"subscriptions/{sub_id}", pin=True)


def cancel_subscription(sub_id: str) -> dict:
    """Cancel at the end of the period the client already paid for — never mid-month."""
    return _stripe("POST", f"subscriptions/{sub_id}", pin=True, data={"cancel_at_period_end": "true"})


def paid_invoices(sub_id: str) -> list[dict]:
    d = _stripe("GET", "invoices", pin=True, params={"subscription": sub_id, "status": "paid", "limit": 24,
                                                     "expand[]": "data.charge.balance_transaction"})
    out = []
    for inv in d.get("data", []):
        bt = ((inv.get("charge") or {}) if isinstance(inv.get("charge"), dict) else {}).get("balance_transaction") or {}
        out.append({"id": inv["id"], "amount": (inv.get("amount_paid") or 0) / 100, "currency": (inv.get("currency") or "usd").upper(),
                    "reason": inv.get("billing_reason") or "", "fee": round((bt.get("fee") or 0) / 100, 2) if isinstance(bt, dict) else 0.0,
                    "paid_at": ((inv.get("status_transitions") or {}).get("paid_at") or inv.get("created"))})
    return out


def paid_sessions(payment_link_id: str) -> list[dict]:
    d = _stripe("GET", "checkout/sessions", params={"payment_link": payment_link_id, "limit": 10})
    return [x for x in d.get("data", []) if x.get("payment_status") == "paid"]


def stripe_fee(payment_intent: str) -> float:
    if not payment_intent:
        return 0.0
    try:
        pi = _stripe("GET", f"payment_intents/{payment_intent}",
                     params={"expand[]": "latest_charge.balance_transaction"})
        bt = ((pi.get("latest_charge") or {}).get("balance_transaction") or {})
        return round((bt.get("fee") or 0) / 100, 2)
    except ChannelError:
        return 0.0


def verify_stripe_signature(payload: bytes, header: str) -> bool:
    if not s.stripe_webhook_secret:
        return False
    parts = dict(p.split("=", 1) for p in header.split(",") if "=" in p)
    t, sig = parts.get("t", ""), parts.get("v1", "")
    if not t or not sig or abs(time.time() - int(t)) > 600:
        return False
    expected = hmac.new(s.stripe_webhook_secret.encode(), f"{t}.".encode() + payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, sig)


# ───────────────────────── health ─────────────────────────

def test_channel(name: str) -> dict:
    """Live connectivity check. Never sends to a customer."""
    try:
        if name == "email":
            if not email_ready():
                return {"ok": False, "detail": "Not configured"}
            mid = send_email(_from_addr(), "LeadAtlas test", "Your sales floor can send email. ✓")
            return {"ok": True, "detail": f"Test email sent to {_from_addr()} ({mid})"}
        if name == "imap":
            if not imap_ready():
                return {"ok": False, "detail": "Not configured"}
            n = len(poll_inbox(limit=0))
            return {"ok": True, "detail": f"Inbox reachable{'' if not n else f', {n} new'}"}
        if name == "whatsapp":
            if not whatsapp_ready():
                return {"ok": False, "detail": "Not configured"}
            if s.whatsapp_provider == "cloud":
                r = httpx.get(f"https://graph.facebook.com/v21.0/{s.wa_cloud_phone_id}",
                              headers={"Authorization": f"Bearer {s.wa_cloud_token}"}, timeout=20)
                return {"ok": r.status_code == 200, "detail": r.json().get("display_phone_number", r.text[:200])}
            headers = {"X-Api-Key": s.wa_gateway_key} if s.wa_gateway_key else {}
            r = httpx.get(f"{s.wa_gateway_url.rstrip('/')}/api/sessions/{s.wa_gateway_session}", headers=headers, timeout=20)
            st = r.json().get("status") if r.status_code == 200 else r.text[:200]
            return {"ok": st == "WORKING", "detail": f"Session status: {st}"}
        if name == "stripe":
            if not stripe_ready():
                return {"ok": False, "detail": "Not configured"}
            b = _stripe("GET", "balance")
            avail = ", ".join(f"{x['amount'] / 100:,.2f} {x['currency'].upper()}" for x in b.get("available", []))
            return {"ok": True, "detail": f"Connected ({'live' if b.get('livemode') else 'test'} mode). Available: {avail or '0'}"}
    except ChannelError as e:
        return {"ok": False, "detail": str(e)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "detail": f"{type(e).__name__}: {e}"}
    return {"ok": False, "detail": "Unknown channel"}
