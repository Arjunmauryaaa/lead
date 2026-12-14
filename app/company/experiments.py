"""The learning loop: every first message is an experiment, and the winners take over on their own.

Three things are tested at once on every new prospect — the angle of the first message, the subject line and the
price. Arms are picked by Thompson sampling: each arm's chance of being chosen follows how often it has actually won
(a real positive reply or a click on "Make it mine"), so better versions get used more while new ones still get tried.
"""
from __future__ import annotations

import random

from sqlalchemy import func

from app.company.models import Conversation, Site

# price arms: (setup fee, monthly)
PRICES = {"p0": (0, 49), "p149": (149, 29), "p299": (299, 29)}
# same arms in India, priced for the market (₹)
PRICES_INR = {"p0": (0, 999), "p149": (2999, 799), "p299": (4999, 799)}
SUBJECTS = {
    "demo": ["I built a new website for {name}", "{name} — your website preview is ready", "Made this for {name} (free preview)"],
    "audit": ["Quick idea for {name}", "A question about {name}'s website", "{name}: more bookings from your website"],
    "short": ["Quick question, {name}", "{name} + more customers online?"],
}
WIN_STAGES = ("engaged", "proposal", "won")


def _arms(db, prefix: str) -> dict[str, list[int]]:
    """arm -> [tries, wins] from real conversations."""
    out: dict[str, list[int]] = {}
    rows = db.query(Conversation.variant, Conversation.stage, Conversation.site_id).filter(
        Conversation.variant.like(f"%{prefix}:%")).all()
    claimed = {i for (i,) in db.query(Site.id).filter(Site.claim_clicks > 0)}
    for variant, stage, site_id in rows:
        for part in (variant or "").split("|"):
            if part.startswith(prefix + ":"):
                arm = part.split(":", 1)[1]
                t = out.setdefault(arm, [0, 0])
                t[0] += 1
                if stage in WIN_STAGES or (site_id and site_id in claimed):
                    t[1] += 1
    return out


PRIOR = {"demo": (4, 1)}  # before any data: a finished website is assumed to beat a plain message


def _thompson(stats: dict[str, list[int]], arms: list[str]) -> str:
    best, pick = -1.0, arms[0]
    for a in arms:
        tries, wins = stats.get(a, [0, 0])
        pa, pb = PRIOR.get(a, (1, 1))
        x = random.betavariate(pa + wins, pb + max(0, tries - wins))
        if x > best:
            best, pick = x, a
    return pick


def price_for(db, currency: str = "USD") -> tuple[float, float, str]:
    stats: dict[str, list[int]] = {}
    # price arm wins = sites at that price that were claimed or went live, out of sites actually sent
    sent_ids = {i for (i,) in db.query(Conversation.site_id).filter(Conversation.site_id.is_not(None))}
    for sid, content, clicks, status in db.query(Site.id, Site.content, Site.claim_clicks, Site.status):
        if sid not in sent_ids:
            continue
        arm = (content or {}).get("price_arm")
        if arm in PRICES:
            t = stats.setdefault(arm, [0, 0])
            t[0] += 1
            t[1] += 1 if (clicks or status in ("live", "claimed")) else 0
    arm = _thompson(stats, list(PRICES))
    setup, monthly = (PRICES_INR if currency == "INR" else PRICES)[arm]
    return float(setup), float(monthly), arm


def pick(db, has_demo: bool, has_weak: bool) -> tuple[str, int]:
    angles = (["demo"] if has_demo else []) + (["audit"] if has_weak else []) + ["short"]
    angle = _thompson(_arms(db, "angle"), angles)
    subj_stats = _arms(db, f"subj-{angle}")
    subj = _thompson(subj_stats, [str(i) for i in range(len(SUBJECTS[angle]))])
    return angle, int(subj)


def report(db) -> list[dict]:
    rows = []
    for prefix, label in (("angle", "Message angle"),):
        for arm, (t, w) in sorted(_arms(db, prefix).items()):
            rows.append({"test": label, "arm": arm, "tries": t, "wins": w, "rate": round(w / t, 3) if t else None})
    for angle, subs in SUBJECTS.items():
        for arm, (t, w) in sorted(_arms(db, f"subj-{angle}").items()):
            i = int(arm) if arm.isdigit() and int(arm) < len(subs) else 0
            rows.append({"test": f"Subject ({angle})", "arm": subs[i], "tries": t, "wins": w,
                         "rate": round(w / t, 3) if t else None})
    sent_ids = {i for (i,) in db.query(Conversation.site_id).filter(Conversation.site_id.is_not(None))}
    price: dict[str, list[int]] = {}
    for sid, content, clicks, status in db.query(Site.id, Site.content, Site.claim_clicks, Site.status):
        arm = (content or {}).get("price_arm")
        if sid in sent_ids and arm in PRICES:
            t = price.setdefault(arm, [0, 0, 0])
            t[0] += 1
            t[1] += 1 if clicks else 0
            t[2] += 1 if status == "live" else 0
    for arm, (t, w, paid) in sorted(price.items()):
        s, m = PRICES[arm]
        rows.append({"test": "Price", "arm": f"${s} setup + ${m}/mo", "tries": t, "wins": w, "paid": paid,
                     "rate": round(w / t, 3) if t else None})
    return rows


def subject(angle: str, i: int, name: str) -> str:
    subs = SUBJECTS.get(angle) or SUBJECTS["short"]
    return subs[i % len(subs)].format(name=name)[:200]


def count_sent(db) -> int:
    return db.query(func.count(Conversation.id)).filter(Conversation.variant != "").scalar() or 0
