"""Visit a lead's website: pull emails / phones / socials and audit the site for pitch signals."""
import json
import re
import time
from datetime import datetime
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from app.sources import BROWSER_UA

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,24}")
PHONE_RE = re.compile(r"(?:\+|00)\d[\d\s\-().]{7,17}\d")
JUNK_EMAIL = re.compile(
    r"(\.(png|jpe?g|gif|svg|webp|css|js)$)|example\.|sentry|wixpress|domain\.com|email\.com|yourdomain|"
    r"yoursite|godaddy|@2x|u003e|noreply|no-reply|donotreply|privacy@|abuse@|webmaster@|postmaster@|"
    r"^(sample|test|user|name|email|your|someone|john|jane|username|mail)@", re.I)
FREE_MAIL = re.compile(r"@(gmail|googlemail|yahoo|ymail|outlook|hotmail|live|icloud|me|aol|proton|protonmail|zoho|"
                       r"gmx|mail|yandex|rediffmail|qq|163)\.", re.I)
SOCIAL_HOSTS = {"facebook.com": "facebook", "instagram.com": "instagram", "linkedin.com": "linkedin",
                "twitter.com": "twitter", "x.com": "twitter", "youtube.com": "youtube", "wa.me": "whatsapp",
                "api.whatsapp.com": "whatsapp", "tiktok.com": "tiktok"}
CMS_MARKERS = [("wordpress", "wp-content"), ("wix", "wixstatic"), ("shopify", "cdn.shopify"),
               ("squarespace", "squarespace"), ("webflow", "webflow"), ("godaddy", "godaddy"),
               ("weebly", "weebly"), ("joomla", "joomla"), ("drupal", "drupal"), ("framer", "framer"),
               ("next.js", "__next"), ("react", "react")]
BOOKING = re.compile(r"calendly|book (an |a )?(appointment|table|now|online)|reserve|booking|schedule (a )?(call|visit)|opentable|fresha|setmore|zocdoc|practo", re.I)
CHAT = re.compile(r"tawk\.to|intercom|drift\.com|crisp\.chat|livechat|hubspot|zendesk|tidio|freshchat|wa\.me|whatsapp", re.I)
ANALYTICS = re.compile(r"googletagmanager|google-analytics|gtag\(|clarity\.ms|hotjar|plausible|segment\.com", re.I)
PIXEL = re.compile(r"fbq\(|connect\.facebook\.net|snap\.licdn|linkedin insight|tiktok pixel|ttq\.", re.I)
CONTACT_HINT = re.compile(r"contact|about|reach|get-in-touch|enquir|inquir|support|location", re.I)


def normalize_url(u: str) -> str:
    u = (u or "").strip()
    if not u:
        return ""
    if not re.match(r"^https?://", u, re.I):
        u = "http://" + u
    p = urlparse(u)
    return f"{p.scheme.lower()}://{p.netloc.lower()}" + (p.path.rstrip("/") if p.path not in ("", "/") else "")


def domain_of(u: str) -> str:
    return urlparse(normalize_url(u)).netloc.lower().removeprefix("www.")


def _decode_cf(hexstr: str) -> str:
    try:
        key = int(hexstr[:2], 16)
        return "".join(chr(int(hexstr[i:i + 2], 16) ^ key) for i in range(2, len(hexstr), 2))
    except ValueError:
        return ""


def _clean_email(e: str) -> str:
    return e.strip().strip(".").lower()


def extract_contacts(html: str, base: str) -> tuple[set[str], set[str], dict[str, str], list[str]]:
    soup = BeautifulSoup(html, "html.parser")
    emails, phones, socials, links = set(), set(), {}, []

    for a in soup.find_all("a", href=True):
        h = a["href"].strip()
        hl = h.lower()
        if hl.startswith("mailto:"):
            emails.add(_clean_email(h[7:].split("?")[0]))
        elif hl.startswith("tel:"):
            phones.add(re.sub(r"[^\d+]", "", h[4:]))
        elif "/cdn-cgi/l/email-protection#" in hl:
            emails.add(_clean_email(_decode_cf(h.split("#", 1)[1])))
        else:
            full = urljoin(base, h)
            host = urlparse(full).netloc.lower().removeprefix("www.")
            for sh, name in SOCIAL_HOSTS.items():
                if host == sh or host.endswith("." + sh):
                    path = urlparse(full).path.strip("/")
                    if path and not path.startswith(("sharer", "share", "intent", "plugins", "dialog")):
                        socials.setdefault(name, full)
            if host == urlparse(base).netloc.lower().removeprefix("www.") and CONTACT_HINT.search(h + " " + a.get_text(" ")):
                links.append(full.split("#")[0])

    for el in soup.select("[data-cfemail]"):
        emails.add(_clean_email(_decode_cf(el["data-cfemail"])))

    for s in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(s.string or "")
        except (ValueError, TypeError):
            continue
        for item in data if isinstance(data, list) else [data]:
            if isinstance(item, dict):
                for g in item.get("@graph", [item]):
                    if isinstance(g, dict):
                        if g.get("telephone"):
                            phones.add(re.sub(r"[^\d+]", "", str(g["telephone"])))
                        if g.get("email"):
                            emails.add(_clean_email(str(g["email"]).replace("mailto:", "")))

    text = soup.get_text(" ")
    emails |= {_clean_email(e) for e in EMAIL_RE.findall(text)}
    phones |= {re.sub(r"[^\d+]", "", p) for p in PHONE_RE.findall(text)}

    emails = {e for e in emails if EMAIL_RE.fullmatch(e) and not JUNK_EMAIL.search(e) and len(e) < 80}
    phones = {p for p in phones if 8 <= len(re.sub(r"\D", "", p)) <= 15}
    return emails, phones, socials, links


def audit(html: str, final_url: str, load_ms: int) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    low = html.lower()
    title = (soup.title.get_text(strip=True) if soup.title else "")[:200]
    desc_tag = soup.find("meta", attrs={"name": re.compile("^description$", re.I)})
    years = [int(y) for y in re.findall(r"(?:©|&copy;|copyright)\s*(?:\d{4}\s*[-–]\s*)?(\d{4})", low)]
    return {
        "reachable": True,
        "final_url": final_url,
        "https": final_url.startswith("https://"),
        "load_ms": load_ms,
        "size_kb": round(len(html) / 1024),
        "title": title,
        "meta_description": bool(desc_tag and desc_tag.get("content", "").strip()),
        "mobile_friendly": bool(soup.find("meta", attrs={"name": re.compile("^viewport$", re.I)})),
        "cms": next((name for name, mark in CMS_MARKERS if mark in low), ""),
        "copyright_year": max(years) if years else None,
        "has_form": bool(soup.find("form")),
        "has_booking": bool(BOOKING.search(low)),
        "has_chat": bool(CHAT.search(low)),
        "has_analytics": bool(ANALYTICS.search(low)),
        "has_pixel": bool(PIXEL.search(low)),
        "has_ecommerce": bool(re.search(r"add to cart|add-to-cart|woocommerce|cdn\.shopify|checkout", low)),
        "parked": bool(re.search(r"domain (is )?for sale|buy this domain|parked free|this domain may be for sale|coming soon|under construction", low)) and len(html) < 60000,
        "checked_at": datetime.utcnow().isoformat(timespec="seconds"),
    }


HEADERS = {"User-Agent": BROWSER_UA, "Accept-Language": "en-US,en;q=0.9",
           "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"}
BLOCKED_STATUSES = {401, 403, 406, 409, 429, 503}  # bot protection / rate limit: the site exists


async def _get(client: httpx.AsyncClient, url: str) -> tuple[httpx.Response | None, str]:
    """Returns (response, error_kind) where error_kind is '', 'ssl', 'dns' or 'error'."""
    try:
        return await client.get(url, headers=HEADERS, follow_redirects=True, timeout=15), ""
    except httpx.ConnectError as e:
        msg = str(e).lower()
        if "certificate" in msg or "ssl" in msg:
            return None, "ssl"
        if "getaddrinfo" in msg or "name or service" in msg or "nodename" in msg or "resolve" in msg:
            return None, "dns"
        return None, "error"
    except httpx.HTTPError:
        return None, "error"


def _site_name(html: str) -> str:
    """Business name from og:site_name / JSON-LD, which beats the <title>."""
    soup = BeautifulSoup(html[:400_000], "html.parser")
    og = soup.find("meta", attrs={"property": "og:site_name"})
    if og and og.get("content", "").strip():
        return og["content"].strip()[:120]
    for s in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(s.string or "")
        except (ValueError, TypeError):
            continue
        for item in data if isinstance(data, list) else [data]:
            for g in (item.get("@graph", [item]) if isinstance(item, dict) else []):
                if isinstance(g, dict) and g.get("name") and str(g.get("@type", "")) not in ("WebPage", "WebSite", "BreadcrumbList"):
                    return str(g["name"])[:120]
    return ""


async def enrich_website(client: httpx.AsyncClient, website: str) -> dict:
    """Returns {audit, emails, phones, socials, site_name}. Never raises."""
    empty = {"audit": {}, "emails": [], "phones": [], "socials": {}, "site_name": ""}
    url = normalize_url(website)
    if not url:
        return empty
    stamp = datetime.utcnow().isoformat(timespec="seconds")

    t0 = time.perf_counter()
    r, err = await _get(client, url)
    if (r is None or r.status_code >= 400) and url.startswith("http://") and err != "dns":
        r2, err2 = await _get(client, "https://" + url[7:])
        if r2 is not None:
            r, err = r2, ""
    ssl_broken = False
    if r is None and err == "ssl":
        # Broken certificate: the site exists, but visitors get a scary warning. Audit it anyway.
        async with httpx.AsyncClient(verify=False, timeout=15) as insecure:
            r, err = await _get(insecure, url.replace("https://", "http://", 1))
        ssl_broken = True
    load_ms = int((time.perf_counter() - t0) * 1000)

    if r is None and err == "error":
        # Connection reset / timeout: usually anti-bot or a flaky server, not proof the site is dead.
        r, err = await _get(client, url)
    if (r is not None and r.status_code in BLOCKED_STATUSES) or (r is None and err == "error"):
        return {**empty, "audit": {"reachable": True, "protected": True, "status": getattr(r, "status_code", None),
                                   "checked_at": stamp}}
    if r is None or r.status_code >= 400 or "html" not in r.headers.get("content-type", "html"):
        return {**empty, "audit": {"reachable": False, "status": getattr(r, "status_code", None),
                                   "error": err or "http", "checked_at": stamp}}

    html = r.text[:1_500_000]
    final = str(r.url)
    result_audit = audit(html, final, load_ms)
    result_audit["status"] = r.status_code
    if ssl_broken:
        result_audit["https"] = False
        result_audit["ssl_error"] = True
    emails, phones, socials, links = extract_contacts(html, final)
    # Listing / directory sites carry dozens of other businesses' numbers.
    result_audit["directory"] = len(phones) > 8 or len(emails) > 10

    # Contact / about pages: where the emails usually are.
    base = f"{urlparse(final).scheme}://{urlparse(final).netloc}"
    candidates = list(dict.fromkeys(links + [base + "/contact", base + "/contact-us"]))[:3]
    if len(emails) < 2 and not result_audit["directory"]:
        for link in candidates:
            sub, _ = await _get(client, link)
            if sub is not None and sub.status_code < 400:
                e2, p2, s2, _ = extract_contacts(sub.text[:1_000_000], str(sub.url))
                emails |= e2
                phones |= p2
                for k, v in s2.items():
                    socials.setdefault(k, v)
                if not result_audit["has_form"] and "<form" in sub.text.lower():
                    result_audit["has_form"] = True
            if len(emails) >= 2:
                break

    # Prefer emails on the business's own domain.
    dom = domain_of(final)
    base_dom = dom.split(".")[0]
    own = lambda e: e.split("@")[1].split(".")[0] == base_dom or e.endswith("." + dom)  # noqa: E731
    if any(own(e) for e in emails):
        # Off-domain business addresses are usually the web designer's credit — drop them.
        emails = {e for e in emails if own(e) or FREE_MAIL.search(e)}
    ranked = sorted(emails, key=lambda e: (not own(e), bool(FREE_MAIL.search(e)), len(e)))
    return {"audit": result_audit, "emails": ranked[:5], "phones": sorted(phones)[:4], "socials": socials,
            "site_name": _site_name(html)}
