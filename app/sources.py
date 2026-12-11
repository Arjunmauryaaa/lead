"""Lead discovery sources.

maps    — OpenStreetMap via Nominatim (geocoding) + Overpass (businesses). Free, worldwide.
web     — Web search (DuckDuckGo HTML, Bing fallback): finds businesses that have websites.
serpapi — Google Maps results via SerpAPI (optional, needs SERPAPI_KEY).
places  — Google Places API (optional, needs GOOGLE_PLACES_API_KEY).

Every source returns plain dicts with the same shape (see _blank()).
"""
import asyncio
import logging
import re
from urllib.parse import parse_qs, quote_plus, unquote, urlparse

import httpx
from bs4 import BeautifulSoup

from app.catalog import CATEGORIES
from app.config import get_settings
from app.db import GeoCache, SessionLocal

log = logging.getLogger("sources")
settings = get_settings()

BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")

OVERPASS_URLS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
]

_nominatim_lock = asyncio.Lock()
_overpass_lock = asyncio.Lock()
_search_lock = asyncio.Lock()


class SourceError(Exception):
    pass


def _blank(**kw) -> dict:
    d = dict(name="", category="", address="", city="", country="", lat=None, lon=None, website="",
             emails=[], phones=[], socials={}, rating=None, reviews=None, source="", source_ref="")
    d.update(kw)
    return d


def available_sources() -> dict[str, bool]:
    return {
        "maps": True,
        "web": True,
        "serpapi": bool(settings.serpapi_key),
        "places": bool(settings.google_places_api_key),
    }


# ───────────────────────────── geocoding ─────────────────────────────

async def geocode(client: httpx.AsyncClient, location: str) -> dict:
    """Return {display, city, country, osm_type, osm_id, bbox:[s,w,n,e], lat, lon}. Cached."""
    key = location.strip().lower()
    with SessionLocal() as db:
        hit = db.get(GeoCache, key)
        if hit:
            return dict(hit.data)

    async with _nominatim_lock:  # Nominatim usage policy: max 1 request / second
        r = await client.get(
            "https://nominatim.openstreetmap.org/search",
            params={"q": location, "format": "jsonv2", "limit": 1, "addressdetails": 1},
            headers={"User-Agent": settings.user_agent, "Accept-Language": "en"},
        )
        await asyncio.sleep(1.1)
    r.raise_for_status()
    rows = r.json()
    if not rows:
        raise SourceError(f"Location not found: {location}")
    g = rows[0]
    addr = g.get("address", {})
    s, n, w, e = (float(x) for x in g["boundingbox"])
    data = {
        "display": g.get("display_name", location),
        "city": addr.get("city") or addr.get("town") or addr.get("state_district") or addr.get("state") or g.get("name") or location,
        "country": addr.get("country", ""),
        "osm_type": g.get("osm_type"),
        "osm_id": int(g.get("osm_id", 0)),
        "bbox": [s, w, n, e],
        "lat": float(g["lat"]),
        "lon": float(g["lon"]),
    }
    with SessionLocal() as db:
        db.merge(GeoCache(query=key, data=data))
        db.commit()
    return data


# ───────────────────────────── maps (OSM) ─────────────────────────────

def _overpass_query(geo: dict, category_key: str | None, keyword: str, limit: int) -> str:
    if geo["osm_type"] == "relation":
        scope_decl = f"area(id:{3600000000 + geo['osm_id']})->.a;"
        scope = "(area.a)"
    else:
        s, w, n, e = geo["bbox"]
        # Points/ways have tiny boxes; widen to ~city size.
        if (n - s) < 0.1:
            s, n, w, e = geo["lat"] - 0.15, geo["lat"] + 0.15, geo["lon"] - 0.2, geo["lon"] + 0.2
        scope_decl = ""
        scope = f"({s},{w},{n},{e})"

    parts = []
    if category_key:
        for k, v in CATEGORIES[category_key][2]:
            parts.append(f'nwr["{k}"="{v}"]["name"]{scope};')
    else:
        kw = re.sub(r'[\\"]', "", keyword)[:60]
        parts.append(f'nwr["name"~"{kw}",i][~"^(shop|office|amenity|craft|tourism|leisure|healthcare)$"~"."]{scope};')
    return f'[out:json][timeout:120];{scope_decl}({"".join(parts)});out center tags {limit};'


def _osm_to_lead(el: dict, geo: dict, category_label: str) -> dict | None:
    t = el.get("tags", {})
    name = t.get("name:en") or t.get("name")
    if not name:
        return None
    website = t.get("website") or t.get("contact:website") or t.get("url") or ""
    emails = [x.strip() for x in re.split(r"[;,]", t.get("email", "") + ";" + t.get("contact:email", "")) if "@" in x]
    phones = [x.strip() for x in re.split(r"[;,/]|\s(?=\+)", ";".join(
        t.get(k, "") for k in ("phone", "contact:phone", "contact:mobile", "mobile"))) if len(re.sub(r"\D", "", x)) >= 6]
    socials = {k.split(":")[1]: v for k, v in t.items()
               if k in ("contact:facebook", "contact:instagram", "contact:linkedin", "contact:twitter", "contact:youtube", "contact:whatsapp")}
    street = " ".join(x for x in (t.get("addr:housenumber", ""), t.get("addr:street", "")) if x)
    city = t.get("addr:city") or geo["city"]
    address = ", ".join(x for x in (street, t.get("addr:suburb", ""), city, t.get("addr:postcode", "")) if x)
    lat = el.get("lat") or (el.get("center") or {}).get("lat")
    lon = el.get("lon") or (el.get("center") or {}).get("lon")
    return _blank(name=name, category=category_label, address=address, city=city, country=geo["country"],
                  lat=lat, lon=lon, website=website, emails=emails, phones=phones, socials=socials,
                  source="maps", source_ref=f"osm:{el['type']}/{el['id']}")


async def search_maps(client: httpx.AsyncClient, geo: dict, category_key: str | None, keyword: str,
                      category_label: str, limit: int = 200) -> list[dict]:
    q = _overpass_query(geo, category_key, keyword, limit * 3)
    last_err = None
    async with _overpass_lock:
        for attempt, url in enumerate(OVERPASS_URLS * 2):
            try:
                r = await client.post(url, data={"data": q}, headers={"User-Agent": settings.user_agent},
                                      timeout=150)
                if r.status_code in (429, 504, 502, 503):
                    last_err = f"{url} busy ({r.status_code})"
                    await asyncio.sleep(5 + attempt * 5)
                    continue
                r.raise_for_status()
                elements = r.json().get("elements", [])
                break
            except (httpx.HTTPError, ValueError) as e:
                last_err = f"{url}: {e}"
                await asyncio.sleep(3)
        else:
            raise SourceError(f"Map server unavailable ({last_err})")
        await asyncio.sleep(2)  # be polite to the shared Overpass servers

    leads = [x for x in (_osm_to_lead(el, geo, category_label) for el in elements) if x]
    # Contactable first: website / email / phone
    leads.sort(key=lambda d: (bool(d["emails"]) + bool(d["phones"]) + bool(d["website"])), reverse=True)
    return leads[:limit]


# ───────────────────────────── web search ─────────────────────────────

DIRECTORY_DOMAINS = {
    "yelp", "tripadvisor", "facebook", "instagram", "linkedin", "twitter", "x.com", "youtube", "pinterest",
    "tiktok", "justdial", "indiamart", "sulekha", "yellowpages", "yell.com", "google", "wikipedia", "zomato",
    "swiggy", "practo", "booking.com", "expedia", "agoda", "hotels.com", "houzz", "thumbtack", "angi",
    "homeadvisor", "bbb.org", "mapquest", "foursquare", "glassdoor", "indeed", "clutch.co", "reddit", "quora",
    "amazon", "flipkart", "magicbricks", "99acres", "housing.com", "zillow", "realtor.com", "trustpilot",
    "yellow", "hotfrog", "cylex", "brownbook", "manta", "superpages", "nextdoor", "groupon", "opentable",
    "ubereats", "doordash", "deliveroo", "talabat", "medium.com", "blogspot", "wordpress.com", "apple.com",
    "bing.com", "duckduckgo", "lusha", "zoominfo", "crunchbase", "dnb.com", "tradeindia", "exportersindia",
    "upwork", "fiverr", "goodfirms", "designrush", "sortlist", "bark.com", "checkatrade", "trustatrader",
    "whatclinic", "zocdoc", "healthgrades", "lawyers.com", "avvo", "justia", "findlaw", "martindale",
    "timeout.com", "thrillist", "eater.com", "squarespace.com", "wix.com", "gov", "nic.in", "makemytrip",
    "goibibo", "urbancompany", "urbanclap", "nobroker", "dineout", "eazydiner", "magicpin", "asklaila",
    "grotal", "wanderlog", "restaurantguru", "sluurpy", "zaubacorp", "tofler", "ambitionbox",
    "lybrate", "docindia", "threebestrated", "medindia", "healthfinder", "365doctor", "credihealth",
    "clinicspots", "ratemds", "doctoranytime", "sehat", "mfine", "doctoralia", "topdoctors", "yably",
    "expertise.com", "birdeye", "chamberofcommerce", "loc8nearme", "allbiz", "infobel", "kompass",
    # property / classifieds portals
    "propertyfinder", "bayut", "dubizzle", "properstar", "expatslist", "rightmove", "zoopla", "onthemarket",
    "realestate.com.au", "domain.com.au", "idealista", "immobilienscout", "seloger", "funda.nl", "propertyguru",
    "99.co", "squareyards", "makaan", "commonfloor", "olx", "craigslist", "gumtree", "kijiji", "redfin",
    "trulia", "homes.com", "loopnet", "realtor.ca", "nestoria", "lamudi", "jiji", "sparefoot",
    # media / travel guides
    "cntraveller", "cntraveler", "fodors", "lonelyplanet", "culturetrip", "zagat", "michelin", "infatuation",
    "timesofindia", "hindustantimes", "ndtv", "indiatimes", "news18", "thehindu", "nytimes", "theguardian",
    "forbes", "cnn.com", "bbc.", "indiarestros", "restaurants.com", "burrp", "lbb.in", "whatshot",
}


LISTICLE = re.compile(r"\b(top|best)\s+\d+|\d+\s+(best|top)\b|\d[\d,]{2,}\s+\w+|\bguide\b|\bmagazine\b|\btravel(l)?er\b|"
                      r"\bnews\b|\bblog\b|\bwikipedia\b|\(\w+ 20\d\d\)|\breviews?\s*&|\bdirectory\b|"
                      r"\blist of\b|\bhow to choose\b|\bnear me\b.*\d|\b\d{2,}\+?\s+\w+s in\b|\bclinics in\b.*:|"
                      r"\bfind (the )?best\b|\bcompare\b", re.I)


def _is_directory(domain: str) -> bool:
    d = domain.lower()
    return any(x in d for x in DIRECTORY_DOMAINS)


def _clean_title(title: str) -> str:
    t = re.split(r"\s[|\-–—:·]\s", title)[0].strip()
    return t[:120] or title[:120]


async def _ddg(client: httpx.AsyncClient, q: str) -> list[tuple[str, str]]:
    r = await client.post("https://html.duckduckgo.com/html/", data={"q": q},
                          headers={"User-Agent": BROWSER_UA, "Referer": "https://html.duckduckgo.com/"})
    if r.status_code != 200:
        return []
    soup = BeautifulSoup(r.text, "html.parser")
    out = []
    for a in soup.select("a.result__a"):
        href = a.get("href", "")
        if "uddg=" in href:
            href = unquote(parse_qs(urlparse(href).query).get("uddg", [""])[0])
        if href.startswith("http"):
            out.append((href, a.get_text(" ", strip=True)))
    return out


async def _bing(client: httpx.AsyncClient, q: str, first: int = 1) -> list[tuple[str, str]]:
    r = await client.get(f"https://www.bing.com/search?q={quote_plus(q)}&first={first}&setlang=en",
                         headers={"User-Agent": BROWSER_UA, "Accept-Language": "en-US,en;q=0.9"})
    if r.status_code != 200:
        return []
    soup = BeautifulSoup(r.text, "html.parser")
    out = []
    for a in soup.select("li.b_algo h2 a"):
        href = a.get("href", "")
        if href.startswith("http") and "bing.com" not in href:
            out.append((href, a.get_text(" ", strip=True)))
    return out


async def search_web(client: httpx.AsyncClient, geo: dict, query_label: str, limit: int = 40) -> list[dict]:
    queries = [f"{query_label} in {geo['city']} {geo['country']}",
               f"best {query_label} {geo['city']} contact",
               f"{query_label} near {geo['city']} official website"]
    seen: set[str] = set()
    leads: list[dict] = []
    async with _search_lock:
        for q in queries:
            results = []
            try:
                results = await _ddg(client, q)
            except httpx.HTTPError as e:
                log.info("ddg failed: %s", e)
            if len(results) < 3:
                try:
                    results += await _bing(client, q)
                except httpx.HTTPError as e:
                    log.info("bing failed: %s", e)
            for url, title in results:
                host = urlparse(url).netloc.lower().removeprefix("www.")
                if not host or host in seen or _is_directory(host) or LISTICLE.search(title):
                    continue
                seen.add(host)
                leads.append(_blank(name=_clean_title(title), category=query_label,
                                    city=geo["city"], country=geo["country"],
                                    website=f"{urlparse(url).scheme}://{urlparse(url).netloc}",
                                    source="web", source_ref=f"web:{host}"))
            await asyncio.sleep(2.5)
            if len(leads) >= limit:
                break
    return leads[:limit]


# ───────────────────────────── optional: SerpAPI / Google Places ─────────────────────────────

async def search_serpapi(client: httpx.AsyncClient, geo: dict, query_label: str, limit: int = 60) -> list[dict]:
    leads = []
    for start in range(0, limit, 20):
        r = await client.get("https://serpapi.com/search.json", params={
            "engine": "google_maps", "type": "search", "q": f"{query_label} in {geo['city']}, {geo['country']}",
            "ll": f"@{geo['lat']},{geo['lon']},12z", "start": start, "api_key": settings.serpapi_key,
        }, timeout=60)
        if r.status_code != 200:
            raise SourceError(f"SerpAPI error {r.status_code}: {r.text[:200]}")
        rows = r.json().get("local_results", [])
        for x in rows:
            gps = x.get("gps_coordinates") or {}
            leads.append(_blank(
                name=x.get("title", ""), category=x.get("type") or query_label, address=x.get("address", ""),
                city=geo["city"], country=geo["country"], lat=gps.get("latitude"), lon=gps.get("longitude"),
                website=x.get("website", ""), phones=[x["phone"]] if x.get("phone") else [],
                rating=x.get("rating"), reviews=x.get("reviews"),
                source="serpapi", source_ref=f"gmaps:{x.get('place_id') or x.get('data_id') or x.get('title')}"))
        if len(rows) < 20:
            break
    return leads[:limit]


async def search_places(client: httpx.AsyncClient, geo: dict, query_label: str, limit: int = 40) -> list[dict]:
    r = await client.post(
        "https://places.googleapis.com/v1/places:searchText",
        json={"textQuery": f"{query_label} in {geo['city']}, {geo['country']}", "pageSize": min(limit, 20)},
        headers={"X-Goog-Api-Key": settings.google_places_api_key,
                 "X-Goog-FieldMask": "places.id,places.displayName,places.formattedAddress,places.location,"
                                     "places.websiteUri,places.internationalPhoneNumber,places.rating,"
                                     "places.userRatingCount,places.primaryTypeDisplayName"},
        timeout=30)
    if r.status_code != 200:
        raise SourceError(f"Google Places error {r.status_code}: {r.text[:200]}")
    leads = []
    for p in r.json().get("places", []):
        loc = p.get("location") or {}
        leads.append(_blank(
            name=(p.get("displayName") or {}).get("text", ""),
            category=(p.get("primaryTypeDisplayName") or {}).get("text") or query_label,
            address=p.get("formattedAddress", ""), city=geo["city"], country=geo["country"],
            lat=loc.get("latitude"), lon=loc.get("longitude"), website=p.get("websiteUri", ""),
            phones=[p["internationalPhoneNumber"]] if p.get("internationalPhoneNumber") else [],
            rating=p.get("rating"), reviews=p.get("userRatingCount"),
            source="places", source_ref=f"gplaces:{p.get('id')}"))
    return leads
