"""KaamHub Earn (/hub/earn): anyone who can't find work answers six questions (any language, any country) and gets a personal,
honest earning plan — the fastest legal ways for *them* to start earning, step by step — linked to real work on KaamHub and
to opportunities the founder has verified. Free for everyone; Premium adds a daily WhatsApp coach, an AI-written CV,
interview practice and a fresh plan every month.

Rules the AI must follow: legal work only, no MLM, never "pay to get a job", conservative earnings marked as estimates,
official programmes named but no invented links.
"""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
import re
import secrets
from datetime import timedelta
from urllib.parse import quote, urlencode, urlparse

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func

from app.company import brain, payments
from app.company import channels as ch
from app.company.alerts import raise_alert
from app.company.models import Suppression
from app.company.events import emit
from app.config import get_settings
from app.db import SessionLocal, now
from app.market import engine
from app.market.models import MCategory, MEarner, MJob, MOpportunity, MWorker
from app.market.ui import E, icon, shell, tint
from app.market.web import _limited, _same_origin, _secure, phone_norm
from app.tunnel import public_base

log = logging.getLogger("leadatlas.market.earn")
s = get_settings()
router = APIRouter(prefix="/hub/earn", include_in_schema=False)
COOKIE = "kh_e"
COUNTRIES = {"India": "INR", "Pakistan": "USD", "Bangladesh": "USD", "Nepal": "USD", "Sri Lanka": "USD", "United Arab Emirates": "AED",
             "Saudi Arabia": "USD", "Qatar": "USD", "Kuwait": "USD", "Oman": "USD", "United Kingdom": "GBP", "Ireland": "EUR",
             "Germany": "EUR", "France": "EUR", "Spain": "EUR", "Italy": "EUR", "Netherlands": "EUR", "Portugal": "EUR",
             "United States": "USD", "Canada": "USD", "Mexico": "USD", "Brazil": "USD", "Argentina": "USD", "Colombia": "USD",
             "Nigeria": "USD", "Kenya": "USD", "Ghana": "USD", "South Africa": "USD", "Egypt": "USD", "Morocco": "USD",
             "Indonesia": "USD", "Philippines": "USD", "Vietnam": "USD", "Malaysia": "USD", "Thailand": "USD", "Singapore": "USD",
             "Australia": "AUD", "New Zealand": "USD", "Turkey": "USD", "Other": "USD"}
LANGS = ["English", "हिन्दी (Hindi)", "मराठी (Marathi)", "বাংলা (Bengali)", "தமிழ் (Tamil)", "తెలుగు (Telugu)", "ગુજરાતી (Gujarati)",
         "اردو (Urdu)", "العربية (Arabic)", "Español", "Português", "Français", "Bahasa Indonesia", "Filipino", "Kiswahili"]
PREMIUM = {"INR": 99, "USD": 3}
JOB_SITES = {"India": "Naukri, LinkedIn, Apna, WorkIndia and Internshala", "United States": "LinkedIn, Indeed and ZipRecruiter",
             "United Kingdom": "LinkedIn, Indeed and Reed", "United Arab Emirates": "LinkedIn, Bayt and Naukrigulf",
             "Nigeria": "LinkedIn, Jobberman and MyJobMag", "Kenya": "LinkedIn, BrighterMonday and Fuzu",
             "Philippines": "LinkedIn, JobStreet and Kalibrr", "Pakistan": "LinkedIn, Rozee.pk and Mustakbil"}
COMMERCE = re.compile(r"\b(b\.?\s?com|bms|bba|mba|m\.?\s?com|commerce|account|finance|banking|ca\b|cma|cs\b|economics|tally|gst)", re.I)
GRAD = re.compile(r"\b(b\.?\s?a|b\.?\s?sc|b\.?\s?com|bms|bba|b\.?\s?tech|b\.?\s?e\b|graduate|degree|m\.?\s?a|m\.?\s?sc|mba|diploma|engineer)", re.I)
SCAMS = ["Anyone who asks you to pay a fee to get a job, a “registration” or “training” fee before work — real employers pay you.",
         "“Like videos / rate hotels / simple tasks” jobs on WhatsApp or Telegram that ask you to deposit money to unlock earnings.",
         "Chain schemes (MLM) where you earn mainly by recruiting others or must buy stock first.",
         "Requests for your bank OTP, UPI PIN, or to receive and forward money for someone — that is fraud, and can get you arrested."]


# ───────────────────────── helpers ─────────────────────────

def money(v: float, cur: str) -> str:
    return payments.fmt(v, cur)


def premium(e: MEarner) -> bool:
    return bool(e.premium_until and e.premium_until > now())


def _earner(db, token: str) -> MEarner | None:
    return db.query(MEarner).filter(MEarner.token == token).first() if token and 10 < len(token) <= 40 else None


def _remember(request: Request, resp, token: str) -> None:
    resp.set_cookie(COOKIE, token, max_age=365 * 86400, httponly=True, samesite="lax", secure=_secure(request))


def _steps(plan: dict) -> list[dict]:
    return [st for p in plan.get("paths", []) for st in p.get("steps", [])]


def badges(e: MEarner, jobs_done: int = 0) -> list[tuple[str, str]]:
    total, done = len(_steps(e.plan or {})), len(e.done or [])
    out = [("🗺️", "Plan ready")] if e.plan else []
    if done >= 1:
        out.append(("👣", "First step"))
    if done >= 5:
        out.append(("🔥", "5 steps done"))
    if total and done >= total / 2:
        out.append(("⛰️", "Halfway"))
    if total and done >= total:
        out.append(("🏆", "Plan complete"))
    if e.worker_id:
        out.append(("🧰", "KaamHub pro"))
    if jobs_done:
        out.append(("💸", "First money earned"))
    if premium(e):
        out.append(("⭐", "Premium"))
    return out


# ───────────────────────── the plan ─────────────────────────

def _cat_names(db, cats: list[str]) -> list[MCategory]:
    return db.query(MCategory).filter(MCategory.slug.in_([c for c in cats if c != "other"] or ["-"])).all()


def rules_plan(db, e: MEarner) -> dict:
    """Works with no AI: sensible, honest paths from the answers."""
    india = e.country == "India"
    cur = e.currency
    edu = f"{e.education} {e.skills} {e.experience}"
    cats = _cat_names(db, e.categories or [])
    laptop = e.device in ("laptop", "both")
    paths = []
    if cats:
        names = " & ".join(c.name.split(" / ")[0].split(" (")[0] for c in cats[:2])
        lo, hi = min(c.price_min for c in cats), max(c.price_max for c in cats)
        paths.append({"title": f"Take {names} jobs near you on {s.market_name}", "type": "kaamhub", "days": 3,
                      "earning": f"{money(lo, 'INR')}–{money(hi, 'INR')} per job (typical)" if india else "Per job, set by local prices",
                      "cost": "Free", "why": "You already have these skills — customers near you book them every day.",
                      "steps": [f"Join {s.market_name} as a pro with your skills and area (2 minutes)",
                                "Upload an ID proof to get the “ID verified” badge — verified pros get more jobs",
                                "Stay online 9 am–8 pm and accept new jobs within minutes",
                                "Ask every customer for a rating after the job",
                                f"Tell 20 neighbours and shopkeepers on WhatsApp that you're on {s.market_name}"]})
    if laptop or e.device == "phone":
        paths.append({"title": "Online work: data entry, typing, Excel reports, tele-calling", "type": "online", "days": 7,
                      "earning": "Small paid tasks at first, then steady clients (estimate varies)", "cost": "Free",
                      "why": "You can start from home with " + ("a laptop" if laptop else "your phone") + " and build a track record.",
                      "steps": [f"Join {s.market_name} and tick “I can also work online” — list data entry, typing, Excel or calling",
                                "Make 2 small sample files (a clean Excel sheet, a typed document) to show your quality",
                                "Create profiles on Upwork and Fiverr with those samples" if laptop else "Offer typing/data help to 10 local shops and offices",
                                "Apply to 5 small, well-described tasks a day — never pay to get a task",
                                "Deliver early and ask each client for a review"]})
    if COMMERCE.search(edu):
        if india:
            paths.append({"title": "Bookkeeping & GST filing for small shops", "type": "skill", "days": 21,
                          "earning": "₹1,500–₹5,000 per client per month (estimate)", "cost": "Tally + GST course: free–₹5,000",
                          "why": "Your commerce background fits — every small business needs GST returns and books.",
                          "steps": ["Learn Tally Prime basics and GST returns (free YouTube courses; GST portal has tutorials)",
                                    "Practise on a dummy company for 1 week", "Visit 5 local CA offices — they outsource work near GST due dates and in ITR season",
                                    "Offer your first 2 shops a discounted first month", f"List “Accounting / GST” on {s.market_name}"]})
            paths.append({"title": "Insurance advisor (IRDAI POSP) or mutual fund distributor (AMFI)", "type": "commission", "days": 30,
                          "earning": "Commission per policy / on money invested (grows over time)", "cost": "Exam fee only (small)",
                          "why": "Licensed, legal commission work you can do from home with your finance knowledge.",
                          "steps": ["Pick a licensed insurer or broker and complete the 15-hour POSP training and exam",
                                    "Or prepare for the NISM Series V-A exam to become an AMFI-registered mutual fund distributor",
                                    "Start with family and friends — explain honestly, never mis-sell", "Ask each happy client for 2 referrals"]})
        else:
            paths.append({"title": "Bookkeeping for small businesses", "type": "skill", "days": 21, "earning": "Monthly fee per client (estimate varies)",
                          "cost": "Free courses", "why": "Your finance background fits — small businesses need books kept.",
                          "steps": ["Learn the accounting software small firms in your country use (QuickBooks, Xero, Zoho Books — free trials and tutorials)",
                                    "Practise on a dummy company", "Offer 3 local shops a free first month", "Ask accountants' offices for overflow work"]})
    if india and e.can_travel and COMMERCE.search(edu):
        paths.append({"title": "Field verification / loan PD (per-case work)", "type": "agency", "days": 10,
                      "earning": "Paid per case visited (estimate varies by city)", "cost": "Two-wheeler helps",
                      "why": "Banks and finance companies outsource address checks and loan PD visits to agencies that hire freshers.",
                      "steps": ["Search for “FI / CPV verification agency” in your city", "Visit 5–10 agencies in person with your CV",
                                f"Join {s.market_name} under “Field verification / loan PD”", "Do every report on time — speed and accuracy get you more cases"]})
    if GRAD.search(edu):
        paths.append({"title": "Home or online tutoring", "type": "skill", "days": 7,
                      "earning": "Per student per month (estimate varies)", "cost": "Free",
                      "why": "Your education is enough to teach school students — parents everywhere look for tutors.",
                      "steps": ["Pick 2 subjects and 3 classes you can teach well", f"Join {s.market_name} under “Home tutor”",
                                "Offer one free demo class to 5 families nearby", "Ask parents for referrals after the first month"]})
    if e.can_travel and not cats:
        paths.append({"title": "Delivery & errands", "type": "local", "days": 3, "earning": "Per trip (estimate varies)", "cost": "Bicycle or two-wheeler",
                      "why": "Fastest way to first money if you can move around the city.",
                      "steps": [f"Join {s.market_name} under “Delivery / errands”", "Sign up with delivery apps that operate in your city",
                                "Work the busy hours (lunch and evening)"]})
    sites = JOB_SITES.get(e.country, "LinkedIn, Indeed and your country's main job site")
    paths.append({"title": "Job search sprint (30 days)", "type": "career", "days": 30, "earning": "A salaried job", "cost": "Free",
                  "why": "Run it alongside the faster paths — earning something now also improves your CV.",
                  "steps": ["Choose 2–3 job titles that fit your education", "Make your CV with the CV tool on this page",
                            f"Apply to 10 jobs a day on {sites}", "Message 5 people you know each week and ask for a referral",
                            "Practise answers to common interview questions out loud"]})
    paths.sort(key=lambda p: p["days"])
    sprint = paths.pop(next(i for i, p in enumerate(paths) if p["type"] == "career"))
    paths = paths[:5] + [sprint]  # the job search always stays in the plan
    roles = ["Accounts assistant", "Business analyst (junior)", "Credit / loan processing executive"] if COMMERCE.search(edu) else \
        ["Customer support executive", "Office / data assistant", "Sales executive"]
    return {"headline": f"{e.name.split()[0] if e.name else 'Your'} plan to start earning", "summary":
            "Start with the first path for quick money, and keep the job search running in parallel.",
            "paths": paths, "scams": SCAMS,
            "learn": [{"skill": "Excel", "where": "Microsoft Learn and free YouTube courses"},
                      {"skill": "Spoken English / communication", "where": "BBC Learning English (free)"},
                      {"skill": "Typing speed", "where": "free online typing tests — aim for 35+ words a minute"}],
            "roles": roles, "cv_summary": "", "ai": False}


def ai_plan(db, e: MEarner) -> dict | None:
    if not brain.available():
        return None
    cats = [c.name for c in _cat_names(db, e.categories or [])]
    profile = {"name": e.name, "country": e.country, "city": e.city, "education": e.education, "skills": e.skills,
               "experience": e.experience, "hours_per_day": e.hours, "device": e.device, "can_travel": e.can_travel,
               "monthly_goal": f"{e.goal:.0f} {e.currency}" if e.goal else "", "kaamhub_services_they_can_do": cats}
    system = (
        "You are an honest, practical income coach for people who cannot find work, anywhere in the world. Build a personal plan "
        "with 3-5 LEGAL ways this person can start earning, ranked by how fast the first money comes. Mix: something quick "
        "(local work or gigs), something online, something that builds a career, and a commission or own-business option only if it "
        f"fits. If they can do any of the listed services, include a path of type 'kaamhub' about taking those jobs on {s.market_name} "
        "(our local services marketplace). Use real programmes, platforms and exams that exist in their country, by name only — "
        "never invent links, phone numbers or companies. Never suggest MLM, paying to get a job, crypto trading, or anything illegal. "
        "Earnings must be conservative, in local currency, and say 'estimate'. Each step must be concrete and doable within a day. "
        f"Write everything in {e.language}.")
    try:
        db.commit()
        d = brain.ask_json(system, json.dumps(profile, ensure_ascii=False) + """
Return JSON: {"headline": "short", "summary": "2 sentences", "paths": [{"title": "", "type": "kaamhub|local|online|skill|commission|agency|career|business",
"days": 7, "earning": "", "cost": "", "why": "1 sentence", "steps": ["4-6 steps"]}], "scams": ["4 scams to avoid in their country"],
"learn": [{"skill": "", "where": "free resource name"}], "roles": ["3 job titles to apply for"], "cv_summary": "3-line CV profile summary"}""",
                           temperature=.4)
    except Exception as ex:  # noqa: BLE001
        log.info("AI plan failed: %s", ex)
        return None
    paths = [p for p in d.get("paths") or [] if isinstance(p, dict) and p.get("title") and p.get("steps")]
    if not paths:
        return None
    return {"headline": str(d.get("headline") or "")[:120], "summary": str(d.get("summary") or "")[:400],
            "paths": [{"title": str(p["title"])[:140], "type": str(p.get("type") or "skill")[:20], "days": int(p.get("days") or 30),
                       "earning": str(p.get("earning") or "")[:120], "cost": str(p.get("cost") or "")[:80], "why": str(p.get("why") or "")[:300],
                       "steps": [str(x)[:300] for x in p["steps"][:6]]} for p in paths[:5]],
            "scams": [str(x)[:300] for x in (d.get("scams") or SCAMS)[:5]],
            "learn": [{"skill": str(x.get("skill", ""))[:60], "where": str(x.get("where", ""))[:120]} for x in (d.get("learn") or []) if isinstance(x, dict)][:4],
            "roles": [str(x)[:60] for x in (d.get("roles") or [])][:3], "cv_summary": str(d.get("cv_summary") or "")[:500], "ai": True}


def make_plan(e_id: int) -> None:
    with SessionLocal() as db:
        e = db.get(MEarner, e_id)
        plan = ai_plan(db, e) or rules_plan(db, e)
        plan["paths"].sort(key=lambda p: p.get("days", 30))
        for i, p in enumerate(plan["paths"]):
            p["id"] = f"p{i}"
            p["steps"] = [{"id": f"p{i}s{j}", "text": t if isinstance(t, str) else t.get("text", "")} for j, t in enumerate(p["steps"])]
        plan["made_at"] = now().isoformat(timespec="seconds")
        e.plan, e.done, e.updated_at = plan, [], now()
        db.commit()


# ───────────────────────── pages ─────────────────────────

def _form(request: Request, err: str = "", v: dict | None = None) -> HTMLResponse:
    v = v or {}
    g = lambda k, d="": E(str(v.get(k, d)))  # noqa: E731
    country = v.get("country") or ("India" if s.market_country == "India" else "Other")
    countries = "".join(f"<option {'selected' if c == country else ''}>{E(c)}</option>" for c in COUNTRIES)
    langs = "".join(f"<option {'selected' if lg == v.get('language') else ''}>{E(lg)}</option>" for lg in LANGS)
    hours = "".join(f"<option {'selected' if h == v.get('hours') else ''}>{h}</option>" for h in ["1–2 hours", "3–4 hours", "5–6 hours", "Full day"])
    have = request.cookies.get(COOKIE, "")
    body = f"""<section class="hero"><div><span class="pill brand">Free · any country · any language</span>
<h1 style="margin-top:14px">No job? Get your personal plan to start earning.</h1>
<p class="lead">Answer 6 quick questions. Our AI looks at your education, skills, city and time, and shows you the fastest honest ways
<b>you</b> can earn — step by step — plus real work near you on {E(s.market_name)}.</p>
<div class="flex"><a class="btn" href="#start">Make my plan</a>{f'<a class="btn ghost" href="/hub/earn/{E(have)}">Open my plan</a>' if have else ''}</div>
<p class="muted small" style="margin-top:12px">No fees to find work. We never ask for money to give you a job.</p></div>
<div class="card sh"><div class="sum"><h3>What you get</h3>
<div class="line"><span>🗺️ 3–5 ways to earn, fastest first</span><span>Free</span></div>
<div class="line"><span>✅ Daily steps you can tick off</span><span>Free</span></div>
<div class="line"><span>🧰 Real jobs that match your skills</span><span>Free</span></div>
<div class="line"><span>📄 Simple CV you can print</span><span>Free</span></div>
<div class="line"><span>💬 Daily WhatsApp coach · AI CV · interview practice</span><span>Premium</span></div>
<div class="line"><span>🛡️ Scam warnings for your country</span><span>Free</span></div></div></div></section>
<form id="start" class="card sh" method="post" action="/hub/earn" style="max-width:820px;margin:10px auto 0">
<h2>Tell us about you</h2>{f'<div class="note bad">{E(err)}</div>' if err else ''}
<div class="row2"><div><label class="f">Your name</label><input class="i" name="name" required maxlength="120" value="{g('name')}"></div>
<div><label class="f">WhatsApp number <small>· for your daily steps</small></label><input class="i" name="phone" inputmode="tel" maxlength="20" value="{g('phone')}"></div></div>
<div class="row2"><div><label class="f">Country</label><select class="i" name="country">{countries}</select></div>
<div><label class="f">City / town</label><input class="i" name="city" required maxlength="80" value="{g('city')}"></div></div>
<label class="f">1 · Your education <small>· e.g. BMS, 12th pass, B.Tech, diploma</small></label><input class="i" name="education" required maxlength="200" value="{g('education')}">
<label class="f">2 · What can you do? <small>· skills, languages, anything — in your own words</small></label>
<textarea class="i" name="skills" required maxlength="1500" placeholder="e.g. Tally, Excel, good with people, Hindi/English/Marathi, can drive a bike">{g('skills')}</textarea>
<label class="f">3 · Any work experience? <small>· even small or unpaid</small></label><textarea class="i" name="experience" maxlength="1000" style="min-height:60px">{g('experience')}</textarea>
<div class="row2"><div><label class="f">4 · Time you can give each day</label><select class="i" name="hours">{hours}</select></div>
<div><label class="f">5 · You have</label><select class="i" name="device"><option value="phone">A smartphone</option><option value="laptop">A laptop / computer</option>
<option value="both" selected>Both</option></select></div></div>
<div class="row2"><div><label class="f">6 · Money you need each month <small>· roughly</small></label><input class="i" name="goal" type="number" min="0" value="{g('goal')}"></div>
<div><label class="f">Plan language</label><select class="i" name="language">{langs}</select></div></div>
<label class="f" style="display:flex;gap:8px;align-items:center;font-weight:500"><input type="checkbox" name="travel" value="1" checked> I can travel around my city for work</label>
<label class="f">Email <small>· optional</small></label><input class="i" name="email" type="email" maxlength="200" value="{g('email')}">
<button class="btn block" style="margin-top:18px">Make my earning plan</button>
<p class="muted small center">It takes about 20 seconds. By continuing you agree to the <a href="/hub/terms">Terms</a> and <a href="/hub/privacy">Privacy policy</a>.</p></form>"""
    return shell(request, body, title=f"Start earning — free personal plan | {s.market_name}",
                 desc="No job? Get a free personal plan with the fastest honest ways to start earning, plus real work near you.")


@router.get("", response_class=HTMLResponse)
def earn_home(request: Request):
    return _form(request)


@router.post("")
async def create(request: Request, name: str = Form(...), city: str = Form(...), education: str = Form(...), skills: str = Form(...),
                 phone: str = Form(""), country: str = Form("India"), experience: str = Form(""), hours: str = Form(""),
                 device: str = Form("both"), goal: float = Form(0), language: str = Form("English"), travel: str = Form(""),
                 email: str = Form("")):
    v = {"name": name, "city": city, "education": education, "skills": skills, "phone": phone, "country": country,
         "experience": experience, "hours": hours, "goal": goal, "language": language, "email": email}
    if not _same_origin(request):
        return RedirectResponse("/hub/earn", 303)
    if _limited(request, "earn", 6, 3600):
        return _form(request, "Too many plans from here — please try again in an hour.", v)
    ph = phone_norm(phone) if phone.strip() else ""
    if phone.strip() and not ph:
        return _form(request, "Please check your WhatsApp number (or leave it empty).", v)
    country = country if country in COUNTRIES else "Other"

    def work() -> str:
        from app.market import ai
        with SessionLocal() as db:
            e = MEarner(token=secrets.token_urlsafe(16), name=name.strip()[:120], phone=ph, email=email.strip().lower()[:200],
                        country=country, city=city.strip()[:80], education=education.strip()[:200], skills=skills.strip()[:1500],
                        experience=experience.strip()[:1000], hours=hours[:20], device=device if device in ("phone", "laptop", "both") else "both",
                        can_travel=bool(travel), language=language if language in LANGS else "English", goal=max(0.0, goal or 0),
                        currency=COUNTRIES.get(country, "USD"))
            e.categories = [c for c in ai.parse_skills(db, f"{skills} {experience}") if c != "other"]
            db.add(e)
            db.commit()
            eid, tok = e.id, e.token
        make_plan(eid)
        emit("cro", "received", f"{s.market_name} Earn: new plan for {name.strip()[:40]} ({city.strip()[:30]}, {country})", ref=f"mearn:{eid}")
        return tok
    tok = await asyncio.to_thread(work)
    r = RedirectResponse(f"/hub/earn/{tok}?new=1", 303)
    _remember(request, r, tok)
    return r


def _opps(db, e: MEarner) -> list[MOpportunity]:
    text = f"{e.education} {e.skills} {e.experience}".lower()
    out = []
    for o in db.query(MOpportunity).filter(MOpportunity.active.is_(True)).order_by(MOpportunity.id.desc()).limit(200):
        cs = [c.strip().lower() for c in o.countries.split(",") if c.strip()]
        ci = [c.strip().lower() for c in o.cities.split(",") if c.strip()]
        tags = [t.strip().lower() for t in o.tags.split(",") if t.strip()]
        if cs and e.country.lower() not in cs:
            continue
        if ci and e.city.strip().lower() not in ci:
            continue
        if tags and not any(t in text for t in tags):
            continue
        out.append(o)
    return out[:6]


def _jobs(db, e: MEarner) -> list[MJob]:
    if not e.categories:
        return []
    city = e.city.strip().lower()
    remote = {c.slug for c in db.query(MCategory).filter(MCategory.onsite.is_(False))}
    return [j for j in db.query(MJob).filter(MJob.status == "open", MJob.category.in_(e.categories)).order_by(MJob.id.desc()).limit(60)
            if (j.city or "").strip().lower() == city or j.category in remote][:5]


TYPE = {"kaamhub": ("🧰", "On KaamHub"), "local": ("📍", "Local work"), "online": ("💻", "Online"), "skill": ("🎓", "Skill"),
        "commission": ("🤝", "Commission"), "agency": ("🗂️", "Agency work"), "career": ("💼", "Career"), "business": ("🏪", "Own business")}


@router.get("/{token}", response_class=HTMLResponse)
def plan_page(request: Request, token: str, new: int = 0, msg: str = "", err: str = ""):
    with SessionLocal() as db:
        e = _earner(db, token)
        if not e:
            return shell(request, "<h1 style='margin-top:30px'>Plan not found</h1><p><a href='/hub/earn'>Make a new plan →</a></p>")
        plan = e.plan or {}
        steps = _steps(plan)
        done = set(e.done or [])
        pct = int(100 * len(done & {x["id"] for x in steps}) / len(steps)) if steps else 0
        w = db.get(MWorker, e.worker_id) if e.worker_id else None
        jobs_done = w.jobs_done if w else 0
        jobs = _jobs(db, e)
        opps = _opps(db, e)
        prem = premium(e)
        cards = []
        for p in plan.get("paths", []):
            ic, lab = TYPE.get(p.get("type", ""), ("✨", "Path"))
            sts = "".join(
                f"<form method='post' action='/hub/earn/{E(token)}/step/{E(st['id'])}' style='margin:0'><button class='stepbtn {'on' if st['id'] in done else ''}'>"
                f"<span class='box'>{'✓' if st['id'] in done else ''}</span><span>{E(st['text'])}</span></button></form>" for st in p["steps"])
            cta = ""
            if p.get("type") == "kaamhub":
                cta = (f"<a class='btn sm' href='/hub/w'>Open my pro app</a>" if w else
                       f"<a class='btn sm' href='/hub/join?e={E(token)}'>Join {E(s.market_name)} now — 2 minutes</a>")
            cards.append(f"<div class='card' style='margin-bottom:14px'><div class='flex between'><span class='pill'>{ic} {E(lab)}</span>"
                         f"<span class='pill ok'>First money in ~{int(p.get('days', 30))} days</span></div>"
                         f"<h3 style='margin-top:10px;font-size:19px'>{E(p['title'])}</h3><p class='muted' style='margin:4px 0 8px'>{E(p.get('why', ''))}</p>"
                         f"<div class='flex small' style='margin-bottom:10px'>{('<span class=pill>💰 ' + E(p['earning']) + '</span>') if p.get('earning') else ''}"
                         f"{('<span class=pill>🧾 Cost: ' + E(p['cost']) + '</span>') if p.get('cost') else ''}</div>{sts}"
                         f"{('<div style=margin-top:12px>' + cta + '</div>') if cta else ''}</div>")
        jobs_html = "".join(f"<div class='line'><span>{icon(j.category)} {E(j.package or j.title)} · {E(j.area or j.city)}</span>"
                            f"<b>{engine.price_label(j)}</b></div>" for j in jobs)
        opp_html = "".join(
            f"<div class='card' style='margin-bottom:10px'><b>{E(o.title)}</b><div class='muted small'>{E(o.org)}{(' · ' + E(o.pay)) if o.pay else ''}</div>"
            f"<p class='small' style='margin:6px 0'>{E(o.details[:300])}</p><div class='flex'>"
            + (f"<a class='btn sm' href='/hub/earn/go/{o.id}?e={E(token)}' rel='noopener'>Apply</a>" if o.url else "")
            + f"<form method='post' action='/hub/earn/{E(token)}/joined/{o.id}' style='margin:0'><button class='btn ghost sm'>I signed up</button></form></div></div>"
            for o in opps)
        badge_html = "".join(f"<span class='pill' title='{E(n)}'>{b} {E(n)}</span>" for b, n in badges(e, jobs_done))
        price = money(PREMIUM.get(e.currency, PREMIUM["USD"]), e.currency if e.currency in PREMIUM else "USD")
        prem_card = (
            "<div class='card' style='background:#16141D;color:#fff;border:0'><span class='pill brand'>⭐ Premium active</span>"
            f"<div class='flex' style='margin-top:12px'><a class='btn sm' href='/hub/earn/{E(token)}/cv'>AI CV</a>"
            f"<a class='btn ghost sm' href='/hub/earn/{E(token)}/interview'>Interview practice</a>"
            f"<form method='post' action='/hub/earn/{E(token)}/refresh' style='margin:0'><button class='btn ghost sm'>Refresh my plan</button></form></div>"
            "<p style='color:#B9B6C6;font-size:13px;margin:10px 0 0'>Your daily step comes on WhatsApp every morning.</p></div>") if prem else (
            f"<div class='card' style='background:#16141D;color:#fff;border:0'><b style='font-size:18px'>⭐ Premium — {price}/month</b>"
            "<ul style='margin:10px 0;padding-left:18px;color:#D9D6E3'><li>Daily WhatsApp coach with your next step</li><li>AI-written CV for your target jobs</li>"
            "<li>Interview practice with instant feedback</li><li>A fresh plan every month</li></ul>"
            f"<form method='post' action='/hub/earn/{E(token)}/premium'><button class='btn block'>Get Premium</button></form>"
            "<p style='color:#B9B6C6;font-size:12px;margin:8px 0 0'>Cancel any time. Everything else stays free.</p></div>")
        intro = ("<div class='note ok'>🎉 Your plan is ready. Tick off steps as you go — we'll remind you of the next one.</div>" if new else "")
        body = f"""{intro}{f'<div class="note ok">{E(msg)}</div>' if msg else ''}{f'<div class="note bad">{E(err)}</div>' if err else ''}
<div class="flex between" style="margin:20px 0 6px"><div><span class="muted small">Personal earning plan · {E(e.city)}, {E(e.country)}</span>
<h1 style="margin:4px 0 6px;font-size:clamp(26px,4vw,40px)">{E(plan.get('headline') or 'Your plan to start earning')}</h1>
<p class="muted" style="margin:0;max-width:680px">{E(plan.get('summary', ''))}</p></div></div>
<div class="card" style="margin:14px 0"><div class="flex between"><b>Your progress</b><span class="muted small">{len(done)} of {len(steps)} steps · {pct}%</span></div>
<div class="bar" style="height:10px;border-radius:9px;background:#F1EEE8;margin:10px 0;overflow:hidden"><i style="display:block;height:100%;width:{pct}%;background:var(--brand)"></i></div>
<div class="flex">{badge_html}</div></div>
<div class="layout"><div>{''.join(cards)}</div><aside>
{prem_card}
{f'<div class="card sum" style="margin-top:14px"><h3>🧰 Open jobs that match you</h3>{jobs_html}<a class="btn sm" style="margin-top:10px" href="/hub/w" >See all</a></div>' if jobs else ''}
{f'<div style="margin-top:14px"><h3>🤝 Verified opportunities</h3>{opp_html}</div>' if opps else ''}
<div class="card" style="margin-top:14px"><h3>📄 Your CV</h3><p class="muted small">A clean CV made from your answers — print it or save as PDF.</p>
<a class="btn ghost sm" href="/hub/earn/{E(token)}/cv">Open my CV</a></div>
<div class="card" style="margin-top:14px;border-color:#F5C2BE"><h3>🛡️ Avoid these scams</h3><ul style="margin:0;padding-left:18px" class="small">
{''.join(f'<li style="margin-bottom:6px">{E(x)}</li>' for x in plan.get('scams', SCAMS))}</ul></div>
{f'<div class="card" style="margin-top:14px"><h3>🎓 Learn for free</h3>' + ''.join(f'<p class="small" style="margin:4px 0"><b>{E(x["skill"])}</b> — {E(x["where"])}</p>' for x in plan.get('learn', [])) + '</div>' if plan.get('learn') else ''}
<p class="muted small" style="margin-top:14px">Bookmark this page — it's your private plan. {'' if e.nudges_off else f'<form method="post" action="/hub/earn/{E(token)}/stop" style="display:inline"><button class="btn ghost sm">Stop reminders</button></form>'}</p>
</aside></div>"""
        r = shell(request, STEP_CSS + body, title=f"{e.name}'s earning plan — {s.market_name}")
        _remember(request, r, token)
        return r


STEP_CSS = """<style>.stepbtn{display:flex;gap:10px;align-items:flex-start;width:100%;text-align:left;background:none;border:0;border-top:1px solid var(--line);
padding:10px 2px;font:inherit;color:inherit;cursor:pointer}.stepbtn .box{flex:none;width:22px;height:22px;border-radius:7px;border:2px solid #CFC9BE;display:grid;
place-items:center;font-size:13px;color:#fff;margin-top:1px}.stepbtn.on .box{background:var(--ok,#0F7B55);border-color:var(--ok,#0F7B55)}
.stepbtn.on span:last-child{color:var(--muted);text-decoration:line-through}.stepbtn:hover .box{border-color:var(--ink)}</style>"""


@router.post("/{token}/step/{sid}")
def toggle_step(request: Request, token: str, sid: str):
    if not _same_origin(request):
        return RedirectResponse("/hub/earn", 303)
    with SessionLocal() as db:
        e = _earner(db, token)
        if e and sid in {x["id"] for x in _steps(e.plan or {})}:
            d = list(e.done or [])
            e.done = [x for x in d if x != sid] if sid in d else d + [sid]
            e.updated_at = now()
            db.commit()
    return RedirectResponse(f"/hub/earn/{token}#{sid[:2]}", 303)


@router.post("/{token}/stop")
def stop(request: Request, token: str):
    with SessionLocal() as db:
        e = _earner(db, token)
        if e:
            e.nudges_off = True
            db.commit()
    return RedirectResponse(f"/hub/earn/{token}?msg={quote('Reminders stopped.')}", 303)


@router.get("/go/{oid}")
def go(oid: int, e: str = ""):
    with SessionLocal() as db:
        o = db.get(MOpportunity, oid)
        if not o or not o.active or urlparse(o.url).scheme not in ("http", "https"):
            return RedirectResponse(f"/hub/earn/{e}" if e else "/hub/earn", 303)
        o.clicks += 1
        db.commit()
        return RedirectResponse(o.url, 303)


@router.post("/{token}/joined/{oid}")
def joined(request: Request, token: str, oid: int):
    if not _same_origin(request):
        return RedirectResponse("/hub/earn", 303)
    with SessionLocal() as db:
        e, o = _earner(db, token), db.get(MOpportunity, oid)
        if e and o:
            o.joins += 1
            db.commit()
            raise_alert(db, "payment", f"{s.market_name} Earn: {e.name} signed up for “{o.title}”",
                        f"{o.org} · referral fee {o.referral_fee:g} — claim it from the partner. Contact: +{e.phone} {e.email}",
                        "money" if o.referral_fee else "info", ref=f"mearn:{e.id}", dedupe=f"optjoin:{e.id}:{o.id}")
    return RedirectResponse(f"/hub/earn/{token}?msg={quote('Great — good luck! Keep ticking off your steps.')}", 303)


# ───────────────────────── CV & interview practice ─────────────────────────

def _ai_cv(db, e: MEarner) -> dict:
    if e.cv.get("ai") or not brain.available():
        return e.cv or {}
    try:
        db.commit()
        d = brain.ask_json("Write a truthful one-page CV from this profile. Never invent employers, degrees or dates; turn what they "
                           "wrote into strong, honest bullet points and a short profile. Target the given job titles.",
                           json.dumps({"name": e.name, "education": e.education, "skills": e.skills, "experience": e.experience,
                                       "city": e.city, "country": e.country, "targets": (e.plan or {}).get("roles", [])}, ensure_ascii=False)
                           + '\nReturn {"title": "target job title", "summary": "3 lines", "skills": ["8 skills"], '
                             '"experience": ["bullet points"], "education": ["lines"], "extras": ["languages, certificates"]}', temperature=.3)
        return {"ai": True, **{k: d.get(k) for k in ("title", "summary", "skills", "experience", "education", "extras")}}
    except Exception as ex:  # noqa: BLE001
        log.info("AI CV failed: %s", ex)
        return e.cv or {}


@router.get("/{token}/cv", response_class=HTMLResponse)
def cv(request: Request, token: str):
    with SessionLocal() as db:
        e = _earner(db, token)
        if not e:
            return RedirectResponse("/hub/earn", 303)
        if premium(e) and not (e.cv or {}).get("ai"):
            e.cv = _ai_cv(db, e)
            db.commit()
        c = e.cv if (e.cv or {}).get("ai") and premium(e) else {
            "title": ((e.plan or {}).get("roles") or [""])[0], "summary": (e.plan or {}).get("cv_summary") or
            f"Motivated {e.education} graduate from {e.city}, ready to start work.",
            "skills": [x.strip() for x in re.split(r"[,;\n]", e.skills) if x.strip()][:10],
            "experience": [x.strip() for x in re.split(r"[\n;]", e.experience) if x.strip()][:6], "education": [e.education], "extras": []}
        li = lambda xs: "".join(f"<li>{E(str(x))}</li>" for x in (xs or []))  # noqa: E731
        contact = " · ".join(x for x in [f"+{e.phone}" if e.phone else "", e.email, f"{e.city}, {e.country}"] if x)
        upsell = "" if premium(e) else (f"<p class='muted small'>Want a stronger CV written for your target jobs? "
                                        f"<a href='/hub/earn/{E(token)}'>Premium</a> writes it with AI.</p>")
        body = f"""<style>@media print{{header.top,footer.foot,.tabbar,.noprint{{display:none!important}}body{{background:#fff}}.cvp{{border:0!important;box-shadow:none!important}}}}
.cvp h1{{font-size:30px;margin:0}}.cvp h3{{margin:18px 0 6px;text-transform:uppercase;font-size:12.5px;letter-spacing:.1em;color:var(--brand2,#D9480F)}}.cvp ul{{margin:0;padding-left:18px}}</style>
<div class="noprint flex between" style="margin:18px 0"><a href="/hub/earn/{E(token)}">← Back to my plan</a><button class="btn sm" data-print>Print / save as PDF</button></div>
<div class="card cvp" style="max-width:780px;margin:0 auto;padding:36px"><h1>{E(e.name)}</h1><div style="font-weight:600;margin-top:4px">{E(c.get('title') or '')}</div>
<div class="muted small">{E(contact)}</div><h3>Profile</h3><p style="margin:0">{E(c.get('summary') or '')}</p>
<h3>Skills</h3><ul>{li(c.get('skills'))}</ul>{f"<h3>Experience</h3><ul>{li(c.get('experience'))}</ul>" if c.get('experience') else ''}
<h3>Education</h3><ul>{li(c.get('education'))}</ul>{f"<h3>Other</h3><ul>{li(c.get('extras'))}</ul>" if c.get('extras') else ''}</div>
<div class="noprint" style="max-width:780px;margin:10px auto">{upsell}</div>"""
        return shell(request, body, title=f"CV — {e.name}")


@router.get("/{token}/interview", response_class=HTMLResponse)
def interview(request: Request, token: str, q: int = 0, fb: str = ""):
    with SessionLocal() as db:
        e = _earner(db, token)
        if not e:
            return RedirectResponse("/hub/earn", 303)
        if not premium(e):
            return RedirectResponse(f"/hub/earn/{token}?err={quote('Interview practice is part of Premium.')}", 303)
        role = ((e.plan or {}).get("roles") or ["the job you want"])[0]
        qs = (e.cv or {}).get("questions") or []
        if not qs:
            qs = [f"Tell me about yourself.", f"Why do you want to work as {role}?", "What are your strengths and one weakness?",
                  "Describe a time you solved a problem.", "Where do you see yourself in two years?"]
            if brain.available():
                try:
                    db.commit()
                    d = brain.ask_json("You are an interviewer.", f"Write 5 realistic interview questions for a fresher applying as {role} "
                                       f"in {e.country}. Return {{\"questions\": [\"...\"]}}", temperature=.5)
                    qs = [str(x)[:300] for x in d.get("questions") or []][:5] or qs
                except Exception:  # noqa: BLE001
                    pass
            e.cv = {**(e.cv or {}), "questions": qs}
            db.commit()
        q = max(0, min(q, len(qs) - 1))
        feedback = f"<div class='note info'><b>Feedback</b><p style='white-space:pre-line;margin:6px 0 0'>{E(fb)}</p></div>" if fb else ""
        nav = f"<a class='btn ghost sm' href='/hub/earn/{E(token)}/interview?q={q + 1}'>Next question →</a>" if q + 1 < len(qs) else \
            f"<a class='btn ghost sm' href='/hub/earn/{E(token)}'>Done — back to my plan</a>"
        body = f"""<div style="max-width:720px;margin:20px auto"><a href="/hub/earn/{E(token)}">← My plan</a>
<h1 style="font-size:32px;margin:14px 0 6px">Interview practice</h1><p class="muted">For: {E(role)} · question {q + 1} of {len(qs)}</p>
<div class="card sh"><h3 style="font-size:20px">{E(qs[q])}</h3>
<form method="post" action="/hub/earn/{E(token)}/interview?q={q}"><textarea class="i" name="answer" required maxlength="2000" style="min-height:140px"
placeholder="Type your answer as you would say it"></textarea><button class="btn" style="margin-top:12px">Get feedback</button></form></div>
{feedback}<div style="margin-top:12px">{nav}</div></div>"""
        return shell(request, body, title="Interview practice")


@router.post("/{token}/interview")
async def interview_answer(request: Request, token: str, q: int = 0, answer: str = Form(...)):
    if not _same_origin(request) or _limited(request, "iv", 40, 3600):
        return RedirectResponse(f"/hub/earn/{token}", 303)

    def work() -> str:
        with SessionLocal() as db:
            e = _earner(db, token)
            if not e or not premium(e):
                return ""
            qs = (e.cv or {}).get("questions") or [""]
            question = qs[max(0, min(q, len(qs) - 1))]
            if not brain.available():
                return "Good effort. Keep answers to 60–90 seconds: one line about you, one real example, and why it fits this job."
            try:
                db.commit()
                d = brain.ask_json(f"You are a kind but honest interview coach. Reply in {e.language}.",
                                   json.dumps({"question": question, "answer": answer[:2000]}, ensure_ascii=False)
                                   + '\nReturn {"score": 1-10, "good": "what was good", "improve": "2-3 concrete fixes", "better_answer": "a short model answer"}',
                                   temperature=.3)
                return (f"Score: {d.get('score')}/10\n✓ {d.get('good', '')}\n→ {d.get('improve', '')}\n\nA stronger answer:\n{d.get('better_answer', '')}")
            except Exception:  # noqa: BLE001
                return "Couldn't get feedback right now — please try again in a minute."
    fb = await asyncio.to_thread(work)
    return RedirectResponse(f"/hub/earn/{token}/interview?q={q}&fb={quote(fb[:1800])}", 303)


@router.post("/{token}/refresh")
async def refresh(request: Request, token: str):
    with SessionLocal() as db:
        e = _earner(db, token)
        if not e or not premium(e) or not _same_origin(request):
            return RedirectResponse(f"/hub/earn/{token}", 303)
        made = (e.plan or {}).get("made_at", "")
        if made and made > (now() - timedelta(days=7)).isoformat():
            return RedirectResponse(f"/hub/earn/{token}?err={quote('You can refresh your plan once a week.')}", 303)
        eid = e.id
    await asyncio.to_thread(make_plan, eid)
    return RedirectResponse(f"/hub/earn/{token}?msg={quote('Fresh plan ready.')}", 303)


# ───────────────────────── premium billing ─────────────────────────

@router.post("/{token}/premium")
async def buy_premium(request: Request, token: str):
    if not _same_origin(request):
        return RedirectResponse("/hub/earn", 303)
    with SessionLocal() as db:
        e = _earner(db, token)
        if not e:
            return RedirectResponse("/hub/earn", 303)
        cur = "INR" if e.currency == "INR" else "USD"
        eid = e.id
    provider = payments.pick(cur)
    if not provider:
        return RedirectResponse(f"/hub/earn/{token}?err={quote('Premium payments open very soon — your free plan keeps working meanwhile.')}", 303)

    def work() -> str:
        base = public_base() or str(request.base_url).rstrip("/")
        res = payments.create_subscription(provider, name=f"{s.market_name} Earn Premium", setup=0, monthly=PREMIUM[cur], currency=cur,
                                           ref=f"mearn:{eid}", return_url=f"{base}/hub/earn/{token}/premium/return")
        with SessionLocal() as db:
            e = db.get(MEarner, eid)
            e.provider, e.pay_ref = provider, res["ref"]
            db.commit()
        return res["url"]
    try:
        return RedirectResponse(await asyncio.to_thread(work), 303)
    except ch.ChannelError as ex:
        log.warning("Earn premium checkout failed: %s", ex)
        return RedirectResponse(f"/hub/earn/{token}?err={quote('Checkout is unavailable right now — please try again in a minute.')}", 303)


@router.get("/{token}/premium/return")
async def premium_return(token: str):
    def work():
        with SessionLocal() as db:
            e = _earner(db, token)
            if e:
                sync_one(db, e)
    try:
        await asyncio.to_thread(work)
    except ch.ChannelError:
        pass
    return RedirectResponse(f"/hub/earn/{token}?msg={quote('Thanks! Premium switches on as soon as the payment is confirmed.')}", 303)


def sync_one(db, e: MEarner) -> bool:
    if not e.pay_ref or not payments.ready(e.provider):
        return False
    db.commit()
    st = payments.subscription_state(e.provider, e.pay_ref)
    e.pay_ref = st["ref"]
    changed = False
    if st["status"] in ("active", "past_due"):
        first = e.sub_status != "active"
        e.sub_status = "active"
        e.premium_until = st.get("period_end") or (now() + timedelta(days=31))
        changed = first
        if first:
            raise_alert(db, "payment", f"New {s.market_name} Earn Premium: {e.name}", f"{e.city}, {e.country}", "money",
                        ref=f"mearn:{e.id}", dedupe=f"earnprem:{e.id}")
    elif st["status"] in ("halted", "cancelled"):
        e.sub_status = st["status"]
    db.commit()
    from app.company.clients import book_payments
    book_payments(db, st["payments"], who=f"{s.market_name} Earn {e.name}", source=e.provider,
                  first_cat=f"{s.market_name} Earn Premium", next_cat=f"{s.market_name} Earn Premium")
    return changed


def sync_all(db) -> int:
    n = 0
    for e in db.query(MEarner).filter(MEarner.pay_ref != "").limit(2000):
        try:
            n += sync_one(db, e)
        except ch.ChannelError:
            db.rollback()
    return n


def mrr_usd(db) -> float:
    from app.company.clients import to_usd
    return round(sum(to_usd(PREMIUM["INR" if c == "INR" else "USD"], "INR" if c == "INR" else "USD") for (c,) in
                     db.query(MEarner.currency).filter(MEarner.sub_status == "active", MEarner.premium_until > now())), 2)


# ───────────────────────── daily coach ─────────────────────────

def nudge(db, cap: int = 200) -> int:
    """Send each earner their next step: daily for Premium, every 3 days on the free plan. Morning hours only."""
    if not 3 <= now().hour <= 13:  # ~8:30 am–7 pm India; morning to afternoon in Europe/Africa
        return 0
    base = public_base()
    if not base:
        return 0
    n = 0
    for e in db.query(MEarner).filter(MEarner.nudges_off.is_(False)).order_by(MEarner.last_nudge_at.is_not(None), MEarner.last_nudge_at).limit(2000):
        if n >= cap:
            break
        gap = timedelta(days=1 if premium(e) else 3)
        if e.last_nudge_at and e.last_nudge_at > now() - gap:
            continue
        if not (e.phone or e.email) or e.created_at > now() - timedelta(hours=20):
            continue
        if (e.phone and db.get(Suppression, e.phone)) or (e.email and db.get(Suppression, e.email.lower())):
            e.nudges_off = True
            db.commit()
            continue
        nxt = next((x for x in _steps(e.plan or {}) if x["id"] not in set(e.done or [])), None)
        if not nxt:
            continue
        done = len(e.done or [])
        used = engine.notify(e.phone, e.email, "your next step",
                             f"{e.name.split()[0] if e.name else 'Hi'}, today's step: {nxt['text']}\n"
                             f"{'Great progress — ' + str(done) + (' step' if done == 1 else ' steps') + ' done! ' if done else ''}Tick it off here: {base}/hub/earn/{e.token}\n"
                             "(Reply STOP to stop these messages.)")
        e.last_nudge_at = now()
        db.commit()
        n += bool(used)
    return n


def overview(db) -> dict:
    total = db.query(func.count(MEarner.id)).scalar() or 0
    rows = db.query(MEarner).order_by(MEarner.id.desc()).limit(100).all()
    return {"total": total, "premium": db.query(func.count(MEarner.id)).filter(MEarner.premium_until > now()).scalar() or 0,
            "pros": db.query(func.count(MEarner.id)).filter(MEarner.worker_id.is_not(None)).scalar() or 0, "mrr_usd": mrr_usd(db),
            "countries": dict(db.query(MEarner.country, func.count(MEarner.id)).group_by(MEarner.country).order_by(func.count(MEarner.id).desc()).limit(8).all()),
            "items": [{"id": e.id, "name": e.name, "city": e.city, "country": e.country, "education": e.education, "phone": e.phone,
                       "steps": len(_steps(e.plan or {})), "done": len(e.done or []), "premium": premium(e), "pro": bool(e.worker_id),
                       "ai": bool((e.plan or {}).get("ai")), "token": e.token, "created_at": e.created_at.isoformat()} for e in rows],
            "opps": [{"id": o.id, "title": o.title, "org": o.org, "kind": o.kind, "countries": o.countries, "cities": o.cities, "tags": o.tags,
                      "pay": o.pay, "url": o.url, "referral_fee": o.referral_fee, "clicks": o.clicks, "joins": o.joins, "active": o.active}
                     for o in db.query(MOpportunity).order_by(MOpportunity.id.desc())]}
