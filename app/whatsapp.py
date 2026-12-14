"""WhatsApp reachability for leads.

WhatsApp works on mobile numbers. Most "phones" found on maps and websites are office landlines,
toll-free or shared numbers, so a wa.me link to them goes nowhere. We classify every number and give
each lead one status:

  confirmed  the business itself links WhatsApp (wa.me / api.whatsapp.com on its site or OSM listing),
             or a configured WhatsApp gateway confirmed the number is registered
  likely     at least one valid MOBILE number (WhatsApp is usable on it in most of the world)
  unknown    numbering plan can't tell mobile from landline (US/Canada and a few others) — verify first
  unlikely   only landline / toll-free / invalid numbers
  none       no phone at all

Optional live check: point WA_GATEWAY_URL at a self-hosted WAHA (https://waha.devlike.pro) instance
(`GET /api/contacts/check-exists?phone=...&session=...`). Numbers it checks become confirmed / unlikely.
"""
from __future__ import annotations

import asyncio
import logging
import re

import httpx
import phonenumbers
from phonenumbers import NumberParseException, PhoneNumberType

from app.config import get_settings

log = logging.getLogger("leadatlas.whatsapp")
settings = get_settings()

STATUSES = ["confirmed", "likely", "unknown", "unlikely", "none"]

COUNTRY_CODES = {
    "Argentina": "AR", "Australia": "AU", "Austria": "AT", "Bahrain": "BH", "Bangladesh": "BD", "Belgium": "BE",
    "Brazil": "BR", "Canada": "CA", "Chile": "CL", "Colombia": "CO", "Czechia": "CZ", "Denmark": "DK", "Egypt": "EG",
    "Finland": "FI", "France": "FR", "Germany": "DE", "Ghana": "GH", "Greece": "GR", "Hong Kong": "HK", "India": "IN",
    "Indonesia": "ID", "Ireland": "IE", "Israel": "IL", "Italy": "IT", "Japan": "JP", "Kenya": "KE", "Kuwait": "KW",
    "Malaysia": "MY", "Mexico": "MX", "Morocco": "MA", "Nepal": "NP", "Netherlands": "NL", "New Zealand": "NZ",
    "Nigeria": "NG", "Norway": "NO", "Oman": "OM", "Pakistan": "PK", "Peru": "PE", "Philippines": "PH",
    "Poland": "PL", "Portugal": "PT", "Qatar": "QA", "Saudi Arabia": "SA", "Singapore": "SG",
    "South Africa": "ZA", "South Korea": "KR", "Spain": "ES", "Sri Lanka": "LK", "Sweden": "SE",
    "Switzerland": "CH", "Thailand": "TH", "Turkey": "TR", "Türkiye": "TR", "United Arab Emirates": "AE",
    "UAE": "AE", "United Kingdom": "GB", "UK": "GB", "United States": "US", "USA": "US", "Vietnam": "VN",
    "Viet Nam": "VN", "China": "CN", "Russia": "RU", "Ukraine": "UA", "Romania": "RO", "Hungary": "HU",
}

TYPE_NAMES = {
    PhoneNumberType.MOBILE: "mobile", PhoneNumberType.FIXED_LINE: "landline",
    PhoneNumberType.FIXED_LINE_OR_MOBILE: "mobile_or_landline", PhoneNumberType.TOLL_FREE: "toll_free",
    PhoneNumberType.PREMIUM_RATE: "premium", PhoneNumberType.SHARED_COST: "shared_cost",
    PhoneNumberType.VOIP: "voip", PhoneNumberType.PERSONAL_NUMBER: "personal", PhoneNumberType.PAGER: "pager",
    PhoneNumberType.UAN: "uan", PhoneNumberType.VOICEMAIL: "voicemail", PhoneNumberType.UNKNOWN: "unknown",
}
WA_CAPABLE = {"mobile", "personal", "voip"}
AMBIGUOUS = {"mobile_or_landline", "uan", "unknown"}  # US/CA etc.: can't tell from the number


RULES_VERSION = 2


def classify(raw: str, country: str = "") -> dict:
    """{raw, e164, type, wa_capable, valid}"""
    raw = (raw or "").strip()
    region = COUNTRY_CODES.get((country or "").strip())
    cand = raw
    digits = re.sub(r"\D", "", raw)
    if not raw.startswith("+") and digits.startswith("00"):
        cand = "+" + digits[2:]
    try:
        n = phonenumbers.parse(cand, None if cand.startswith("+") else region)
    except NumberParseException:
        n = None
    if n is None and digits and not raw.startswith("+"):
        try:  # "97143253447" — international number without the plus
            n = phonenumbers.parse("+" + digits, None)
        except NumberParseException:
            n = None
    if n is None or not phonenumbers.is_valid_number(n):
        return {"raw": raw, "e164": "", "type": "invalid", "wa_capable": False, "valid": False}
    t = TYPE_NAMES.get(phonenumbers.number_type(n), "unknown")
    return {"raw": raw, "e164": phonenumbers.format_number(n, phonenumbers.PhoneNumberFormat.E164),
            "type": t, "wa_capable": t in WA_CAPABLE, "ambiguous": t in AMBIGUOUS, "valid": True}


def _site_wa_number(lead) -> str:
    link = (lead.socials or {}).get("whatsapp") or ""
    m = re.search(r"(?:wa\.me/|phone=)\+?(\d{8,15})", link)
    return "+" + m.group(1) if m else ""


def apply(lead) -> None:
    """Classify the lead's phones and set wa_status / wa_number / phone_info. Keeps gateway verdicts."""
    info, seen = [], set()
    for p in lead.phones or []:
        c = classify(p, lead.country)
        key = c["e164"] or c["raw"]
        if key in seen:
            continue
        seen.add(key)
        info.append(c)
    checked = dict((lead.phone_info or {}).get("checked") or {})  # e164 -> bool from gateway
    for c in info:
        if c["e164"] in checked:
            c["wa_registered"] = checked[c["e164"]]

    site_num = _site_wa_number(lead)
    has_site_wa = bool((lead.socials or {}).get("whatsapp"))
    registered = [c for c in info if c.get("wa_registered")]
    mobiles = [c for c in info if c["wa_capable"] and c.get("wa_registered") is not False]

    if site_num or registered or has_site_wa:
        status = "confirmed"
        number = site_num or (registered[0]["e164"] if registered else (mobiles[0]["e164"] if mobiles else ""))
    elif mobiles:
        status, number = "likely", mobiles[0]["e164"]
    elif any(c.get("ambiguous") and c.get("wa_registered") is not False for c in info):
        status = "unknown"
        number = next(c["e164"] for c in info if c.get("ambiguous") and c.get("wa_registered") is not False)
    elif info:
        status, number = "unlikely", ""
    else:
        status, number = "none", ""
    lead.phone_info = {"numbers": info, "checked": checked, "source": "site" if (site_num or has_site_wa) else
                       ("gateway" if registered else "number_type")}
    lead.wa_status, lead.wa_number = status, number


def link(number: str) -> str:
    return f"https://wa.me/{re.sub(r'[^0-9]', '', number)}" if number else ""


# ───────────── optional live verification (WAHA gateway) ─────────────

def gateway_enabled() -> bool:
    return bool(settings.wa_gateway_url)


async def check_number(client: httpx.AsyncClient, e164: str) -> bool | None:
    """True/False if the gateway answered, None on error."""
    url = settings.wa_gateway_url.rstrip("/") + "/api/contacts/check-exists"
    headers = {"X-Api-Key": settings.wa_gateway_key} if settings.wa_gateway_key else {}
    try:
        r = await client.get(url, params={"phone": e164.lstrip("+"), "session": settings.wa_gateway_session},
                             headers=headers, timeout=20)
        if r.status_code != 200:
            return None
        return bool(r.json().get("numberExists"))
    except Exception as e:  # noqa: BLE001
        log.warning("WhatsApp gateway check failed: %s", e)
        return None


async def verify_lead(lead_id: int) -> dict:
    from app.db import Lead, SessionLocal
    with SessionLocal() as db:
        lead = db.get(Lead, lead_id)
        if not lead:
            return {}
        apply(lead)
        targets = [c["e164"] for c in lead.phone_info["numbers"] if c["valid"] and c["type"] not in ("toll_free", "premium")]
    checked = {}
    async with httpx.AsyncClient() as client:
        for e in targets[:4]:
            res = await check_number(client, e)
            if res is not None:
                checked[e] = res
            await asyncio.sleep(1.5)  # be gentle with the gateway / WhatsApp
    with SessionLocal() as db:
        lead = db.get(Lead, lead_id)
        pi = dict(lead.phone_info or {})
        pi["checked"] = {**(pi.get("checked") or {}), **checked}
        lead.phone_info = pi
        apply(lead)
        db.commit()
        return {"wa_status": lead.wa_status, "wa_number": lead.wa_number, "checked": checked}


def backfill_all(batch: int = 2000) -> int:
    """Classify every lead that has never been classified. Offline + fast."""
    from app.db import Lead, SessionLocal
    total = 0
    from app.db import kv_get, kv_set
    with SessionLocal() as db:  # re-classify everything when the rules change
        if kv_get(db, "wa_rules").get("v") != RULES_VERSION:
            db.query(Lead).update({Lead.wa_status: ""}, synchronize_session=False)
            db.commit()
            kv_set(db, "wa_rules", {"v": RULES_VERSION})
    while True:
        with SessionLocal() as db:
            rows = db.query(Lead).filter(Lead.wa_status == "").limit(batch).all()
            if not rows:
                return total
            for l in rows:
                apply(l)
                if l.wa_status == "":
                    l.wa_status = "none"
            db.commit()
            total += len(rows)


async def verify_forever() -> None:
    """If a gateway is configured, slowly verify 'likely' leads, best score first."""
    from app.db import Lead, SessionLocal
    tried: set[int] = set()
    while True:
        await asyncio.sleep(60)
        if not gateway_enabled():
            continue
        try:
            with SessionLocal() as db:
                ids = [i for (i,) in db.query(Lead.id).filter(Lead.wa_status.in_(["likely", "unknown"]))
                       .filter(Lead.id.notin_(tried or {0})).order_by(Lead.score.desc()).limit(10)]
            for i in ids:
                tried.add(i)
                await verify_lead(i)
        except Exception:  # noqa: BLE001
            log.exception("WhatsApp verify loop failed")
