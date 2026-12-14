"""One way to get paid, three providers: Razorpay (India: UPI, cards), PayPal (worldwide), Stripe (if you have it).

Everything the rest of the app needs goes through here:
  create_subscription / subscription_state / cancel_subscription   — monthly plans with an optional setup fee
  create_payment / payment_state                                   — one-off payments (studio orders)
Nothing is simulated: if no provider is configured, ready() is False and checkouts are not offered.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import time
from datetime import datetime, timezone

import httpx

from app.company import channels as ch
from app.company.channels import ChannelError
from app.config import get_settings
from app.db import SessionLocal, kv_get, kv_set

log = logging.getLogger("leadatlas.payments")
s = get_settings()
SYMBOL = {"USD": "$", "INR": "₹", "EUR": "€", "GBP": "£", "AUD": "A$", "AED": "AED "}
NAMES = {"razorpay": "Razorpay", "paypal": "PayPal", "stripe": "Stripe"}


def fmt(v: float, cur: str) -> str:
    return f"{SYMBOL.get(cur, cur + ' ')}{v:,.0f}"


def razorpay_ready() -> bool:
    return bool(s.razorpay_key_id and s.razorpay_key_secret)


def paypal_ready() -> bool:
    return bool(s.paypal_client_id and s.paypal_client_secret)


def ready(p: str = "") -> bool:
    if p:
        return {"razorpay": razorpay_ready, "paypal": paypal_ready, "stripe": ch.stripe_ready}.get(p, lambda: False)()
    return razorpay_ready() or paypal_ready() or ch.stripe_ready()


def available() -> list[str]:
    return [p for p in ("razorpay", "paypal", "stripe") if ready(p)]


def currency_for(country: str) -> str:
    return "INR" if (country or "").strip().lower() == "india" else "USD"


def pick(currency: str) -> str:
    """INR → Razorpay; everything else → Stripe or PayPal. Falls back to whatever is configured."""
    order = ["razorpay", "paypal", "stripe"] if currency == "INR" else ["stripe", "paypal", "razorpay"]
    for p in order:
        if ready(p):
            return p
    return ""


def _ts(v) -> datetime | None:
    if not v:
        return None
    if isinstance(v, (int, float)):
        return datetime.utcfromtimestamp(v)
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).astimezone(timezone.utc).replace(tzinfo=None)
    except ValueError:
        return None


def _cache(key: str) -> dict:
    with SessionLocal() as db:
        return kv_get(db, key)


def _cache_put(key: str, k: str, v: str) -> None:
    with SessionLocal() as db:
        d = kv_get(db, key)
        d[k] = v
        kv_set(db, key, d)


# ───────────────────────── Razorpay ─────────────────────────

def _rzp(method: str, path: str, **kw) -> dict:
    try:
        r = httpx.request(method, f"https://api.razorpay.com/v1/{path}", auth=(s.razorpay_key_id, s.razorpay_key_secret),
                          timeout=30, **kw)
    except httpx.HTTPError as e:
        raise ChannelError(f"Razorpay unreachable: {e}") from e
    if r.status_code == 401:
        raise ChannelError("Razorpay keys rejected", fatal=True)
    if r.status_code >= 400:
        raise ChannelError(f"Razorpay error {r.status_code}: {r.text[:300]}")
    return r.json() if r.content else {}


def _rzp_plan(name: str, monthly: float, cur: str) -> str:
    key = f"{int(round(monthly * 100))}:{cur}"
    hit = _cache("rzp_plans").get(key)
    if hit:
        return hit
    p = _rzp("POST", "plans", json={"period": "monthly", "interval": 1,
                                    "item": {"name": name[:80], "amount": int(round(monthly * 100)), "currency": cur}})
    _cache_put("rzp_plans", key, p["id"])
    return p["id"]


def _rzp_fee(payment_id: str) -> float:
    if not payment_id:
        return 0.0
    try:
        return round((_rzp("GET", f"payments/{payment_id}").get("fee") or 0) / 100, 2)
    except ChannelError:
        return 0.0


def verify_razorpay(body: bytes, sig: str) -> bool:
    if not s.razorpay_webhook_secret:
        return False
    expected = hmac.new(s.razorpay_webhook_secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, sig or "")


# ───────────────────────── PayPal ─────────────────────────

_pp_token: dict = {}


def _pp_base() -> str:
    return "https://api-m.sandbox.paypal.com" if s.paypal_mode == "sandbox" else "https://api-m.paypal.com"


def _pp(method: str, path: str, **kw) -> dict:
    if not _pp_token or _pp_token["exp"] < time.time():
        try:
            r = httpx.post(f"{_pp_base()}/v1/oauth2/token", auth=(s.paypal_client_id, s.paypal_client_secret),
                           data={"grant_type": "client_credentials"}, timeout=30)
        except httpx.HTTPError as e:
            raise ChannelError(f"PayPal unreachable: {e}") from e
        if r.status_code in (400, 401):
            raise ChannelError("PayPal credentials rejected", fatal=True)
        d = r.json()
        _pp_token.update(tok=d["access_token"], exp=time.time() + int(d.get("expires_in", 3000)) - 120)
    try:
        r = httpx.request(method, f"{_pp_base()}{path}", timeout=30, headers={
            "Authorization": f"Bearer {_pp_token['tok']}", "Content-Type": "application/json",
            "Prefer": "return=representation"}, **kw)
    except httpx.HTTPError as e:
        raise ChannelError(f"PayPal unreachable: {e}") from e
    if r.status_code == 401:
        _pp_token.clear()
        raise ChannelError("PayPal auth failed", fatal=True)
    if r.status_code >= 400:
        raise ChannelError(f"PayPal error {r.status_code}: {r.text[:300]}")
    return r.json() if r.content else {}


def _pp_money(v: float, cur: str) -> dict:
    return {"value": f"{v:.2f}", "currency_code": cur}


def _pp_plan(name: str, setup: float, monthly: float, cur: str) -> str:
    key = f"{s.paypal_mode}:{monthly:.2f}:{setup:.2f}:{cur}"
    hit = _cache("pp_plans").get(key)
    if hit:
        return hit
    prod = _cache("pp_plans").get(f"{s.paypal_mode}:product")
    if not prod:
        prod = _pp("POST", "/v1/catalogs/products", json={"name": f"{s.agency_name} — website plan"[:120],
                                                          "type": "SERVICE", "category": "SOFTWARE"})["id"]
        _cache_put("pp_plans", f"{s.paypal_mode}:product", prod)
    body = {"product_id": prod, "name": name[:120], "status": "ACTIVE",
            "billing_cycles": [{"frequency": {"interval_unit": "MONTH", "interval_count": 1}, "tenure_type": "REGULAR",
                                "sequence": 1, "total_cycles": 0,
                                "pricing_scheme": {"fixed_price": _pp_money(monthly, cur)}}],
            "payment_preferences": {"auto_bill_outstanding": True, "payment_failure_threshold": 3,
                                    "setup_fee_failure_action": "CANCEL",
                                    **({"setup_fee": _pp_money(setup, cur)} if setup > 0 else {})}}
    plan = _pp("POST", "/v1/billing/plans", json=body)["id"]
    _cache_put("pp_plans", key, plan)
    return plan


def _link(d: dict, rel: str) -> str:
    return next((x["href"] for x in d.get("links", []) if x.get("rel") == rel), "")


# ───────────────────────── subscriptions ─────────────────────────

def create_subscription(provider: str, *, name: str, setup: float, monthly: float, currency: str, ref: str,
                        return_url: str = "") -> dict:
    """→ {ref, url}: send the client to url; ref identifies the subscription (or checkout) at the provider."""
    if provider == "razorpay":
        body = {"plan_id": _rzp_plan(f"{name} — monthly", monthly, currency), "total_count": 120, "quantity": 1,
                "customer_notify": 1, "notes": {"ref": ref}}
        if setup > 0:
            body["addons"] = [{"item": {"name": "One-time setup", "amount": int(round(setup * 100)), "currency": currency}}]
        sub = _rzp("POST", "subscriptions", json=body)
        return {"ref": sub["id"], "url": sub["short_url"]}
    if provider == "paypal":
        ctx = {"brand_name": s.agency_name[:120], "user_action": "SUBSCRIBE_NOW", "shipping_preference": "NO_SHIPPING"}
        if return_url:
            ctx.update(return_url=return_url, cancel_url=return_url.rsplit("/", 1)[0])
        sub = _pp("POST", "/v1/billing/subscriptions", json={"plan_id": _pp_plan(f"{name} — monthly", setup, monthly, currency),
                                                             "custom_id": ref[:120], "application_context": ctx})
        return {"ref": sub["id"], "url": _link(sub, "approve")}
    if provider == "stripe":
        sid = int(ref.split(":")[1]) if ref.startswith("site:") else 0
        link = ch.create_site_link(setup, monthly, currency, name, sid, return_url)
        return {"ref": link["id"], "url": link["url"]}
    raise ChannelError("No payment provider configured", fatal=True)


def subscription_state(provider: str, ref: str) -> dict:
    """→ {status: pending|active|past_due|halted|cancelled, ref, customer, period_end, payments: [...]}"""
    out = {"status": "pending", "ref": ref, "customer": "", "period_end": None, "payments": []}
    if provider == "razorpay":
        sub = _rzp("GET", f"subscriptions/{ref}")
        st = sub.get("status", "")
        out["status"] = {"active": "active", "pending": "past_due", "halted": "halted", "paused": "halted",
                         "cancelled": "cancelled", "completed": "cancelled", "expired": "cancelled"}.get(st, "pending")
        out["customer"] = sub.get("customer_id") or ""
        out["period_end"] = _ts(sub.get("current_end"))
        invs = _rzp("GET", "invoices", params={"subscription_id": ref, "count": 50}).get("items", [])
        paid = sorted([i for i in invs if i.get("status") == "paid"], key=lambda i: i.get("paid_at") or 0)
        for n, i in enumerate(paid):
            out["payments"].append({"id": i["id"], "amount": (i.get("amount_paid") or i.get("amount") or 0) / 100,
                                    "currency": i.get("currency", "INR"), "fee": _rzp_fee(i.get("payment_id", "")),
                                    "at": _ts(i.get("paid_at")), "first": n == 0})
        if paid and out["status"] == "pending":
            out["status"] = "active"
        return out
    if provider == "paypal":
        sub = _pp("GET", f"/v1/billing/subscriptions/{ref}")
        st = sub.get("status", "")
        bi = sub.get("billing_info") or {}
        out["status"] = {"ACTIVE": "active", "SUSPENDED": "halted", "CANCELLED": "cancelled", "EXPIRED": "cancelled"}.get(st, "pending")
        if out["status"] == "active" and (bi.get("failed_payments_count") or 0) > 0:
            out["status"] = "past_due"
        out["customer"] = ((sub.get("subscriber") or {}).get("email_address")) or ""
        out["period_end"] = _ts(bi.get("next_billing_time"))
        if st not in ("APPROVAL_PENDING", "APPROVED"):
            start = (sub.get("create_time") or "2024-01-01T00:00:00Z")
            end = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
            tx = _pp("GET", f"/v1/billing/subscriptions/{ref}/transactions", params={"start_time": start, "end_time": end})
            done = sorted([t for t in tx.get("transactions", []) if t.get("status") == "COMPLETED"], key=lambda t: t.get("time", ""))
            for n, t in enumerate(done):
                b = t.get("amount_with_breakdown") or {}
                out["payments"].append({"id": t["id"], "amount": float((b.get("gross_amount") or {}).get("value") or 0),
                                        "currency": (b.get("gross_amount") or {}).get("currency_code", "USD"),
                                        "fee": float((b.get("fee_amount") or {}).get("value") or 0),
                                        "at": _ts(t.get("time")), "first": n == 0})
        return out
    if provider == "stripe":
        if ref.startswith("plink_"):
            for sess in ch.paid_sessions(ref):
                if sess.get("subscription"):
                    ch.deactivate_link(ref)
                    ref = sess["subscription"]
                    out["ref"] = ref
                    break
            else:
                return out
        sub = ch.subscription(ref)
        st = sub.get("status", "")
        out["status"] = {"active": "active", "trialing": "active", "past_due": "past_due", "unpaid": "halted",
                         "incomplete_expired": "cancelled", "canceled": "cancelled"}.get(st, "pending")
        out["customer"] = sub.get("customer") or ""
        out["period_end"] = _ts(sub.get("current_period_end"))
        for inv in ch.paid_invoices(ref):
            out["payments"].append({"id": inv["id"], "amount": inv["amount"], "currency": inv["currency"], "fee": inv["fee"],
                                    "at": _ts(inv.get("paid_at")), "first": inv["reason"] == "subscription_create"})
        return out
    raise ChannelError(f"Unknown provider {provider}")


def cancel_subscription(provider: str, ref: str) -> datetime | None:
    """Stop future charges. Returns the end of the period already paid for (the client keeps the service until then)."""
    if provider == "razorpay":
        sub = _rzp("POST", f"subscriptions/{ref}/cancel", json={"cancel_at_cycle_end": 1})
        return _ts(sub.get("current_end"))
    if provider == "paypal":
        sub = _pp("GET", f"/v1/billing/subscriptions/{ref}")
        _pp("POST", f"/v1/billing/subscriptions/{ref}/cancel", json={"reason": "Cancelled by customer request"})
        return _ts((sub.get("billing_info") or {}).get("next_billing_time"))
    if provider == "stripe":
        sub = ch.cancel_subscription(ref)
        return _ts(sub.get("current_period_end"))
    return None


# ───────────────────────── one-off payments ─────────────────────────

def create_payment(provider: str, *, name: str, amount: float, currency: str, ref: str, return_url: str = "") -> dict:
    if provider == "razorpay":
        body = {"amount": int(round(amount * 100)), "currency": currency, "description": name[:2000],
                "reference_id": f"{ref}-{int(time.time())}"[:40], "notes": {"ref": ref}, "reminder_enable": True}
        if return_url:
            body.update(callback_url=return_url, callback_method="get")
        d = _rzp("POST", "payment_links", json=body)
        return {"ref": d["id"], "url": d["short_url"]}
    if provider == "paypal":
        ctx = {"brand_name": s.agency_name[:120], "user_action": "PAY_NOW", "shipping_preference": "NO_SHIPPING"}
        if return_url:
            ctx.update(return_url=return_url, cancel_url=return_url)
        d = _pp("POST", "/v2/checkout/orders", json={"intent": "CAPTURE", "application_context": ctx, "purchase_units": [
            {"amount": _pp_money(amount, currency), "description": name[:127], "custom_id": ref[:127]}]})
        return {"ref": d["id"], "url": _link(d, "approve")}
    if provider == "stripe":
        d = ch.create_payment_link(amount, currency, name, 0, 0)
        return {"ref": d["id"], "url": d["url"]}
    raise ChannelError("No payment provider configured", fatal=True)


def payment_state(provider: str, ref: str) -> dict:
    """→ {paid: bool, payments: [{id, amount, currency, fee}]}. PayPal orders are captured here once approved."""
    if provider == "razorpay":
        d = _rzp("GET", f"payment_links/{ref}")
        pays = [p for p in (d.get("payments") or []) if p.get("status") == "captured"]
        return {"paid": d.get("status") == "paid" or bool(pays), "payments": [
            {"id": p["payment_id"], "amount": (p.get("amount") or 0) / 100, "currency": d.get("currency", "INR"),
             "fee": _rzp_fee(p["payment_id"])} for p in pays]}
    if provider == "paypal":
        d = _pp("GET", f"/v2/checkout/orders/{ref}")
        if d.get("status") == "APPROVED":
            d = _pp("POST", f"/v2/checkout/orders/{ref}/capture", json={})
        caps = [c for u in d.get("purchase_units", []) for c in ((u.get("payments") or {}).get("captures") or [])
                if c.get("status") == "COMPLETED"]
        return {"paid": d.get("status") == "COMPLETED" and bool(caps), "payments": [
            {"id": c["id"], "amount": float(c["amount"]["value"]), "currency": c["amount"]["currency_code"],
             "fee": float(((c.get("seller_receivable_breakdown") or {}).get("paypal_fee") or {}).get("value") or 0)} for c in caps]}
    if provider == "stripe":
        sess = ch.paid_sessions(ref)
        return {"paid": bool(sess), "payments": [
            {"id": x["id"], "amount": (x.get("amount_total") or 0) / 100, "currency": (x.get("currency") or "usd").upper(),
             "fee": ch.stripe_fee(x.get("payment_intent") or "")} for x in sess]}
    raise ChannelError(f"Unknown provider {provider}")


def test(provider: str) -> dict:
    try:
        if not ready(provider):
            return {"ok": False, "detail": "Not configured"}
        if provider == "razorpay":
            _rzp("GET", "payments", params={"count": 1})
            return {"ok": True, "detail": f"Connected ({'test' if s.razorpay_key_id.startswith('rzp_test') else 'live'} mode)"}
        if provider == "paypal":
            _pp_token.clear()
            _pp("GET", "/v1/catalogs/products", params={"page_size": 1})
            return {"ok": True, "detail": f"Connected ({s.paypal_mode})"}
        return ch.test_channel("stripe")
    except ChannelError as e:
        return {"ok": False, "detail": str(e)}
