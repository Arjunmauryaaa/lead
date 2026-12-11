"""Pitch guide: decide what to sell each lead, in simple words.

Rule-based for every lead (free, instant). AI rewrite on demand when OPENAI/GROQ key is set.
"""
import json
import logging
from datetime import datetime

from app.catalog import CATEGORIES, resolve_category
from app.config import get_settings

log = logging.getLogger("pitch")
settings = get_settings()

# Verticals where an app (booking / ordering / loyalty) makes sense.
APP_VERTICALS = {"restaurant", "cafe", "bakery", "gym", "salon", "spa", "clinic", "dentist", "physio",
                 "hotel", "school", "coaching", "kindergarten", "pet_store", "car_repair", "cleaning",
                 "supermarket", "veterinary", "driving_school", "logistics"}
# Verticals that sell high-value services and live on enquiries → lead automation.
LEADGEN_VERTICALS = {"lawyer", "accountant", "real_estate", "insurance", "financial", "consultant", "architect",
                     "interior", "it_company", "marketing_agency", "recruitment", "travel_agency", "builder",
                     "hvac", "manufacturer", "logistics", "coaching", "school", "car_dealer", "event",
                     "dentist", "clinic", "physio", "plumber", "electrician", "photographer", "furniture"}
RETAIL_VERTICALS = {"clothing", "jewelry", "furniture", "electronics", "florist", "pet_store", "bakery"}

PITCH_TYPES = ["Website Build", "Website Rebuild", "Website Redesign", "Lead Automation",
               "Digital Marketing", "SEO & Google Presence", "App Development", "E-commerce Store"]


def _vertical(category: str) -> str | None:
    return resolve_category(category or "")


def build_pitch(lead) -> dict:
    """lead: object/dict with name, category, website, has_website, emails, phones, socials, site_audit, rating, reviews."""
    g = (lambda k, d=None: lead.get(k, d)) if isinstance(lead, dict) else (lambda k, d=None: getattr(lead, k, d))
    name = g("name") or "this business"
    cat = g("category") or "business"
    vert = _vertical(cat)
    a = g("site_audit") or {}
    has_site = bool(g("website"))
    emails, phones, socials = g("emails") or [], g("phones") or [], g("socials") or {}
    city = g("city") or "their city"
    year = datetime.utcnow().year
    cat_l = cat.lower()

    issues: list[str] = []
    services: list[str] = []
    points: list[str] = []

    if not has_site:
        ptype = "Website Build"
        services = ["Website design & build", "Google Business Profile setup", "Local SEO"]
        summary = (f"{name} has no website. People searching for {cat_l} in {city} can't find them online "
                   f"or see their services. Pitch a simple, mobile-friendly website that brings calls and enquiries.")
        points = [
            "No website found — customers who Google them land on competitors instead.",
            "Offer a fast, mobile-friendly site with services, photos, reviews and a click-to-call / WhatsApp button.",
            "Add Google Business Profile + local SEO so they show up on Maps searches.",
        ]
        if not socials:
            points.append("No social pages either — bundle basic Instagram/Facebook setup.")
            services.append("Social media setup")
        opener = (f"Hi {name} team — I searched for {cat_l} in {city} and couldn't find a website for you. "
                  f"We build simple websites that turn Google searches into calls. Can I show you a free mock-up?")
    elif a and (not a.get("reachable", True) or a.get("parked")):
        ptype = "Website Rebuild"
        services = ["Website rebuild", "Hosting & maintenance", "Local SEO"]
        summary = (f"{name} has a website listed, but it's broken or not live. Every visitor sees an error "
                   f"or a blank page. Pitch a quick rebuild and reliable hosting.")
        points = [
            "Their website doesn't load properly (down, parked or under construction).",
            "Customers who click it think the business is closed — they're losing enquiries daily.",
            "Offer a rebuild with hosting + maintenance so it never goes down again.",
        ]
        opener = (f"Hi {name} team — I tried to visit your website and it isn't loading. "
                  f"Customers may think you're closed. We can get a new site live within days — want a quick look?")
    else:
        if a.get("protected"):
            a = {}  # site blocks crawlers — we can't judge its quality, so pitch on vertical only
        if a.get("ssl_error"):
            issues.append("has a broken security certificate — browsers show a big warning page")
        elif a.get("reachable"):
            if not a.get("https"):
                issues.append("not secure (no HTTPS) — browsers show a 'Not secure' warning")
            if not a.get("mobile_friendly"):
                issues.append("not mobile-friendly — most visitors are on phones")
            if a.get("copyright_year") and a["copyright_year"] <= year - 3:
                issues.append(f"looks outdated (last updated around {a['copyright_year']})")
            if (a.get("load_ms") or 0) > 4000:
                issues.append(f"slow to load ({a['load_ms'] / 1000:.1f}s)")
            if a.get("cms") in ("wix", "weebly", "godaddy"):
                issues.append(f"built on a basic {a['cms'].title()} template")
        no_capture = a.get("reachable") and not (a.get("has_form") or a.get("has_booking") or a.get("has_chat"))
        no_tracking = a.get("reachable") and not (a.get("has_analytics") or a.get("has_pixel"))
        weak_seo = a.get("reachable") and (not a.get("meta_description") or len(a.get("title") or "") < 10)

        if len(issues) >= 2:
            ptype = "Website Redesign"
        elif vert in LEADGEN_VERTICALS and (no_capture or no_tracking):
            ptype = "Lead Automation"
        elif vert in RETAIL_VERTICALS and not a.get("has_ecommerce"):
            ptype = "E-commerce Store"
        elif no_capture:
            ptype = "Lead Automation"
        elif no_tracking:
            ptype = "Digital Marketing"
        elif weak_seo:
            ptype = "SEO & Google Presence"
        elif vert in APP_VERTICALS:
            ptype = "App Development"
        elif issues:
            ptype = "Website Redesign"
        else:
            ptype = "Lead Automation" if vert in LEADGEN_VERTICALS else "Digital Marketing"

        if issues:
            points.append("Website is " + "; ".join(issues) + ".")
        if no_capture:
            points.append("No enquiry form, booking or chat — visitors leave without contacting them.")
        if no_tracking:
            points.append("No Google Analytics / ad pixel — they can't run or measure ads properly.")
        if weak_seo:
            points.append("Weak Google basics (title/description missing) — hurts search ranking.")

        templates = {
            "Website Redesign": (["Website redesign", "Speed & mobile optimisation", "SEO"],
                                 f"{name} has a website, but it's {', '.join(issues[:2]) or 'dated'}. "
                                 f"Pitch a modern redesign that looks trustworthy and converts visitors into enquiries.",
                                 f"Hi {name} team — I had a look at your website and spotted a few quick wins "
                                 f"({issues[0] if issues else 'design and speed'}). We redesign sites to bring more enquiries. "
                                 f"Open to a free 2-minute audit video?"),
            "Lead Automation": (["Lead generation automation", "Enquiry forms & WhatsApp/CRM auto-follow-up",
                                 "Targeted prospect lists (lead extraction)"],
                                f"{name} ({cat_l}) is a business where every enquiry counts. Pitch lead automation: "
                                f"we find their ideal customers, reach out automatically and push replies into their inbox/CRM.",
                                f"Hi {name} team — we help businesses like yours get a steady flow of qualified enquiries "
                                f"on autopilot (targeted lead lists + automated follow-ups). Worth a 10-minute chat?"),
            "E-commerce Store": (["Online store (Shopify/WooCommerce)", "Product catalogue & payments", "Instagram/Google Shopping ads"],
                                 f"{name} sells products but has no online store. Pitch an e-commerce site so they can sell 24/7 beyond {city}.",
                                 f"Hi {name} team — your products would sell well online. We set up stores with payments "
                                 f"and delivery so you get orders 24/7. Can I send a sample?"),
            "Digital Marketing": (["Google & Meta ads", "Analytics & conversion tracking", "Social media management"],
                                  f"{name} has a decent website but isn't tracking or advertising. Pitch performance "
                                  f"marketing: ads that bring customers, with clear reporting on what each lead costs.",
                                  f"Hi {name} team — your website is good, but it isn't set up to track or run ads. "
                                  f"We run Google/Meta ads for businesses like yours with a clear cost per lead. Interested?"),
            "SEO & Google Presence": (["SEO", "Google Business Profile optimisation", "Content & reviews strategy"],
                                      f"{name}'s website is missing basic Google signals. Pitch SEO so they rank for "
                                      f"'{cat_l} in {city}' searches and get free traffic.",
                                      f"Hi {name} team — you're missing a few basic Google settings that stop you ranking "
                                      f"for '{cat_l} in {city}'. We fix that and grow organic enquiries. Want the list?"),
            "App Development": (["Mobile app (booking / ordering / loyalty)", "Customer WhatsApp automation", "Web app"],
                                f"{name} has a working website. The next step is an app — online booking, ordering or "
                                f"loyalty rewards — so customers come back more often.",
                                f"Hi {name} team — businesses like yours are getting more repeat customers with a simple "
                                f"booking/loyalty app. We build them fast. Can I show you a demo?"),
        }
        services, summary, opener = templates[ptype]
        services = list(services)
        if ptype != "Lead Automation" and vert in LEADGEN_VERTICALS:
            services.append("Lead generation automation")
        if ptype != "App Development" and vert in APP_VERTICALS:
            services.append("Booking / ordering app")
        if not points:
            points.append("Website is in good shape — lead with growth (more customers), not fixes.")

    if not emails and phones:
        points.append("No email found — reach out by phone/WhatsApp.")
    elif not emails and not phones:
        points.append("No direct contact found — try their social pages or contact form.")
    if g("rating") and g("reviews"):
        points.append(f"Rated {g('rating')}★ from {g('reviews')} reviews — mention their reputation.")

    return {"pitch_type": ptype, "pitch_services": services, "pitch_summary": summary,
            "pitch_points": points, "pitch_opener": opener, "score": score_lead(lead, ptype)}


def score_lead(lead, ptype: str) -> int:
    g = (lambda k, d=None: lead.get(k, d)) if isinstance(lead, dict) else (lambda k, d=None: getattr(lead, k, d))
    s = 0
    if g("emails"):
        s += 30
    if g("phones"):
        s += 20
    if g("socials"):
        s += 5
    s += {"Website Build": 30, "Website Rebuild": 30, "Website Redesign": 25, "Lead Automation": 22,
          "E-commerce Store": 20, "Digital Marketing": 15, "SEO & Google Presence": 15, "App Development": 12}.get(ptype, 10)
    if _vertical(g("category") or "") in LEADGEN_VERTICALS:
        s += 10
    if (g("reviews") or 0) >= 20:
        s += 5
    if not g("emails") and not g("phones"):
        s = min(s, 25)
    return max(0, min(100, s))


def _llm_client():
    from openai import OpenAI
    if settings.openai_api_key:
        return OpenAI(api_key=settings.openai_api_key), settings.openai_model
    if settings.groq_api_key:
        return OpenAI(api_key=settings.groq_api_key, base_url="https://api.groq.com/openai/v1"), settings.groq_model
    return None, None


def ai_available() -> bool:
    return bool(settings.openai_api_key or settings.groq_api_key)


def ai_pitch(lead) -> dict:
    """Rewrite the pitch with an LLM. Returns the same keys as build_pitch."""
    client, model = _llm_client()
    if not client:
        raise RuntimeError("Set OPENAI_API_KEY or GROQ_API_KEY in .env to use AI pitches.")
    base = build_pitch(lead)
    profile = {
        "name": lead.name, "category": lead.category, "city": lead.city, "country": lead.country,
        "website": lead.website or None, "emails_found": bool(lead.emails), "phones_found": bool(lead.phones),
        "socials": list((lead.socials or {}).keys()), "rating": lead.rating, "reviews": lead.reviews,
        "website_audit": lead.site_audit or None, "rule_based_suggestion": base["pitch_type"],
    }
    prompt = (
        f"You advise a digital marketing agency ({settings.agency_name}) that sells: website design/build, "
        "web & mobile app development, lead generation automation (prospect lists + automated outreach), SEO, "
        "Google/Meta ads, social media. Given this business profile, decide the single best thing to pitch and "
        "write a pitch guide in very simple, plain English a junior sales rep can use.\n\n"
        f"Profile: {json.dumps(profile, default=str)}\n\n"
        "Reply as JSON with keys: pitch_type (one of: " + ", ".join(PITCH_TYPES) + "), "
        "pitch_services (2-4 short items), pitch_summary (2-3 short sentences: what they lack and what to sell), "
        "pitch_points (3-5 short bullet strings: observations + how to pitch), "
        "pitch_opener (a friendly 2-sentence first message, no placeholders)."
    )
    resp = client.chat.completions.create(
        model=model, temperature=0.4, response_format={"type": "json_object"},
        messages=[{"role": "user", "content": prompt}],
    )
    data = json.loads(resp.choices[0].message.content)
    ptype = data.get("pitch_type") if data.get("pitch_type") in PITCH_TYPES else base["pitch_type"]
    return {
        "pitch_type": ptype,
        "pitch_services": [str(x) for x in data.get("pitch_services") or base["pitch_services"]][:5],
        "pitch_summary": str(data.get("pitch_summary") or base["pitch_summary"]),
        "pitch_points": [str(x) for x in data.get("pitch_points") or base["pitch_points"]][:6],
        "pitch_opener": str(data.get("pitch_opener") or base["pitch_opener"]),
        "score": score_lead(lead, ptype),
    }
