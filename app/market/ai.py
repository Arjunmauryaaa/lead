"""Understand what people write, in their own words and language: customer requests and worker skills.

With the AI model available it reads anything (Hindi, Marathi, typos) and can invent a new category on the spot.
Without it, a word-matcher over every category's aliases does the job for the common cases.
"""
from __future__ import annotations

import json
import logging
import re

from app.company import brain
from app.market.catalog import SEED
from app.market.models import MCategory
from app.db import now

log = logging.getLogger("leadatlas.market.ai")
URGENT = re.compile(r"\b(urgent|urgently|asap|right now|now|immediately|today|aaj|abhi|jaldi|emergency|turant)\b", re.I)
WHEN = re.compile(r"\b(today|tonight|tomorrow|day after tomorrow|this (morning|evening|afternoon|week|weekend)|next week|"
                  r"aaj|kal|parso|morning|evening|afternoon|weekend|monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
                  r"\d{1,2}\s?(am|pm)|\d{1,2}(st|nd|rd|th)?\s(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*)\b", re.I)


def seed(db) -> None:
    have = {c for (c,) in db.query(MCategory.slug)}
    for slug, name, group, onsite, pmin, pmax, unit, aliases in SEED:
        if slug not in have:
            db.add(MCategory(slug=slug, name=name, group=group, onsite=onsite, price_min=pmin, price_max=pmax, unit=unit,
                             aliases=aliases, source="seed"))
    db.commit()


def _norm(t: str) -> str:
    return " " + re.sub(r"[^\w\s/+]", " ", (t or "").lower()) + " "


def match_categories(db, text: str, limit: int = 3) -> list[tuple[str, float]]:
    t = _norm(text)
    scores: dict[str, float] = {}
    for c in db.query(MCategory).all():
        for a in [c.name.lower(), *(c.aliases or [])]:
            a = a.lower().strip()
            if a and f" {a} " in t:
                scores[c.slug] = scores.get(c.slug, 0) + 1 + len(a) / 10
    return sorted(scores.items(), key=lambda x: -x[1])[:limit]


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:50] or "other"


def ensure_category(db, name: str, group: str = "Other", onsite: bool = True, pmin: float = 0, pmax: float = 0,
                    aliases: list | None = None, source: str = "ai") -> str:
    slug = _slug(name)
    c = db.get(MCategory, slug)
    if not c:
        other = db.get(MCategory, "other")
        db.add(MCategory(slug=slug, name=name[:80], group=group[:40] or "Other", onsite=onsite,
                         price_min=pmin or (other.price_min if other else 0), price_max=pmax or (other.price_max if other else 0),
                         aliases=[a.lower()[:40] for a in (aliases or [])][:12], source=source, created_at=now()))
        db.commit()
    return slug


def parse_request(db, text: str) -> dict:
    """→ {category, title, details, when_text, urgent, area, ai}"""
    text = (text or "").strip()[:1500]
    out = {"category": "", "title": "", "details": text, "when_text": "", "urgent": bool(URGENT.search(text)),
           "area": "", "ai": False}
    w = WHEN.search(text)
    out["when_text"] = w.group(0) if w else ""
    if brain.available():
        cats = {c.slug: c.name for c in db.query(MCategory).all()}
        try:
            db.commit()
            d = brain.ask_json(
                "You route service requests on a local services marketplace. The text may be in any language or Hinglish. "
                "Pick the best existing category slug; if nothing fits, set category to 'new' and propose a short "
                "English category name, its group and a fair price range in INR for Mumbai.",
                json.dumps({"categories": cats, "request": text}, ensure_ascii=False)
                + '\nReturn {"category": "slug or new", "new_name": "", "group": "", "onsite": true, "price_min": 0, '
                  '"price_max": 0, "title": "max 8 words, English", "details": "1-2 sentences, English", '
                  '"when": "", "urgent": false, "area": "neighbourhood if mentioned"}', temperature=.1)
            slug = str(d.get("category") or "")
            if slug == "new" and d.get("new_name"):
                slug = ensure_category(db, str(d["new_name"]), str(d.get("group") or "Other"), bool(d.get("onsite", True)),
                                       float(d.get("price_min") or 0), float(d.get("price_max") or 0), [str(d["new_name"])])
            if slug in cats or db.get(MCategory, slug):
                out.update(category=slug, title=str(d.get("title") or "")[:200], details=str(d.get("details") or text)[:1500],
                           when_text=str(d.get("when") or out["when_text"])[:120], urgent=bool(d.get("urgent")) or out["urgent"],
                           area=str(d.get("area") or "")[:160], ai=True)
                return out
        except Exception as e:  # noqa: BLE001
            log.info("AI routing skipped: %s", e)
    m = match_categories(db, text, 1)
    out["category"] = m[0][0] if m else "other"
    cat = db.get(MCategory, out["category"])
    out["title"] = (cat.name if cat and out["category"] != "other" else text[:60]).strip()
    return out


def parse_skills(db, text: str) -> list[str]:
    found = [slug for slug, _ in match_categories(db, text, 8)]
    if brain.available():
        try:
            db.commit()
            cats = {c.slug: c.name for c in db.query(MCategory).all()}
            d = brain.ask_json("A worker describes their skills in their own words (any language). List every matching "
                               "category slug; add new short English category names for skills that fit none.",
                               json.dumps({"categories": cats, "skills": text[:1500]}, ensure_ascii=False)
                               + '\nReturn {"categories": ["slug"], "new": ["Category name"]}', temperature=.1)
            for sl in d.get("categories") or []:
                if sl in cats and sl not in found:
                    found.append(sl)
            for name in (d.get("new") or [])[:3]:
                found.append(ensure_category(db, str(name), source="worker", aliases=[str(name)]))
        except Exception as e:  # noqa: BLE001
            log.info("AI skills parse skipped: %s", e)
    if not found and text.strip():
        found = ["other"]
    return list(dict.fromkeys(found))
