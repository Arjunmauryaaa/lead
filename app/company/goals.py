"""Company goals (OKR-style), set and reviewed by management in meetings.

Every goal is bound to a metric computed from the live database: leads, conversations, ledger, ideas, tasks,
search jobs. Targets are derived from today's real numbers and real capacity (daily send caps, lead-engine
throughput), and progress is re-measured every review, so a goal can only turn green when the data moves.
"""
from __future__ import annotations

import math
from datetime import timedelta

from sqlalchemy import func

from app.company.context import finance, pipeline
from app.company.models import Conversation, CTask, Goal, Idea, LedgerEntry, Message, Site
from app.db import Lead, SearchJob, now

ACTIVE = ("on_track", "at_risk", "behind")


# ───────────────────────── metrics (all read from the DB) ─────────────────────────

def _reachable(db, since=None) -> int:
    q = db.query(func.count(Lead.id)).filter(
        (Lead.wa_status.in_(["confirmed", "likely"])) | (func.json_array_length(Lead.emails) > 0))
    if since is not None:
        q = q.filter(Lead.created_at >= since)
    return int(q.scalar() or 0)


def _replies(db) -> int:
    return int(db.query(func.count(func.distinct(Message.conv_id))).filter(Message.direction == "in", Message.kind != "bounce").scalar() or 0)


def _search_success(db) -> float:
    since = now() - timedelta(hours=24)
    done = db.query(func.count(SearchJob.id)).filter(SearchJob.status == "done", SearchJob.created_at >= since).scalar() or 0
    failed = db.query(func.count(SearchJob.id)).filter(SearchJob.status == "failed", SearchJob.created_at >= since).scalar() or 0
    return round(100 * done / (done + failed), 1) if done + failed else 100.0


METRICS = {
    # key: (label, unit, fn)
    # a deal closed by the sales floor marks both the conversation and the lead as won: count it once
    "clients_won": ("paying clients", "", lambda db: max(pipeline(db)["by_status"]["won"],
                    db.query(func.count(Conversation.id)).filter(Conversation.stage == "won").scalar() or 0)),
    "mrr": ("monthly recurring revenue", "$", lambda db: finance(db)["mrr"]),
    "revenue": ("total revenue", "$", lambda db: float(db.query(func.coalesce(func.sum(LedgerEntry.amount), 0.0))
                                                     .filter(LedgerEntry.kind == "income").scalar() or 0)),
    "cash": ("cash in the bank", "$", lambda db: finance(db)["cash"]),
    "conversations": ("sales conversations started", "", lambda db: db.query(func.count(Conversation.id)).scalar() or 0),
    "replies": ("prospects who replied", "", _replies),
    "leads_total": ("leads in the vault", "", lambda db: db.query(func.count(Lead.id)).scalar() or 0),
    "leads_reachable": ("leads reachable on WhatsApp or email", "", _reachable),
    "ideas_validated": ("ideas tested by QA", "", lambda db: db.query(func.count(Idea.id)).filter(Idea.verdict != "untested").scalar() or 0),
    "ideas_build": ("ideas validated to build", "", lambda db: db.query(func.count(Idea.id)).filter(Idea.verdict == "build").scalar() or 0),
    "tasks_done": ("tasks completed", "", lambda db: db.query(func.count(CTask.id)).filter(CTask.status == "done").scalar() or 0),
    "search_success": ("lead-search success rate (24h)", "%", _search_success),
    "demo_sites": ("demo websites built", "", lambda db: db.query(func.count(Site.id)).scalar() or 0),
    "sites_viewed": ("demo websites viewed by the owner", "", lambda db: db.query(func.count(Site.id)).filter(Site.views > 0).scalar() or 0),
    "live_sites": ("paying website clients", "", lambda db: db.query(func.count(Site.id)).filter(Site.status == "live").scalar() or 0),
}


def value(db, metric: str) -> float:
    return float(METRICS[metric][2](db))


def fmt(metric: str, v: float) -> str:
    unit = METRICS[metric][1]
    if unit == "$":
        return f"${v:,.0f}"
    if unit == "%":
        return f"{v:.0f}%"
    return f"{v:,.0f}"


# ───────────────────────── progress ─────────────────────────

def progress(g: Goal) -> float:
    if g.kind == "hold":
        return 1.0 if g.current >= g.target else max(0.0, g.current / g.target) if g.target else 1.0
    span = g.target - g.baseline
    return 1.0 if span <= 0 else max(0.0, min(1.0, (g.current - g.baseline) / span))


def expected(g: Goal) -> float:
    total = (g.due_at - g.created_at).total_seconds()
    return 1.0 if total <= 0 else max(0.0, min(1.0, (now() - g.created_at).total_seconds() / total))


def evaluate(db, g: Goal) -> str:
    """Re-measure from the DB and set status. Returns the previous status."""
    prev = g.status
    if g.status not in ACTIVE:
        return prev
    g.current = value(db, g.metric)
    h = list(g.history or [])
    if not h or h[-1][1] != g.current or (now() - _parse(h[-1][0])).total_seconds() > 3600:
        h.append([now().isoformat(timespec="seconds"), g.current])
        g.history = h[-240:]
    p, e, overdue = progress(g), expected(g), now() >= g.due_at
    if g.kind == "hold":
        if overdue:
            g.status = "achieved" if g.current >= g.target else "missed"
        else:
            g.status = "on_track" if g.current >= g.target else "behind"
    elif p >= 1:
        g.status = "achieved"
    elif overdue:
        g.status = "missed"
    elif p >= e - 0.15:
        g.status = "on_track"
    elif p >= e * 0.5:
        g.status = "at_risk"
    else:
        g.status = "behind"
    if g.status in ("achieved", "missed") and not g.closed_at:
        g.closed_at = now()
    return prev


def _parse(s):
    from datetime import datetime
    return datetime.fromisoformat(s)


def evaluate_all(db) -> list[tuple[Goal, str]]:
    out = []
    for g in db.query(Goal).filter(Goal.status.in_(ACTIVE)).all():
        out.append((g, evaluate(db, g)))
    return out


def active(db, level: str | None = None) -> list[Goal]:
    q = db.query(Goal).filter(Goal.status.in_(ACTIVE))
    if level:
        q = q.filter(Goal.level == level)
    return q.order_by(Goal.level, Goal.id).all()


def describe(g: Goal) -> str:
    left = g.due_at - now()
    days = max(0, left.days) + (1 if left.seconds > 0 and left.days < 1 else 0)
    if g.kind == "hold":
        return f"{fmt(g.metric, g.current)} vs floor {fmt(g.metric, g.target)}"
    return (f"{fmt(g.metric, g.current)} of {fmt(g.metric, g.target)} ({progress(g) * 100:.0f}% done, "
            f"{expected(g) * 100:.0f}% of time used, {days}d left)")


def out(g: Goal) -> dict:
    return {"id": g.id, "title": g.title, "owner": g.owner, "level": g.level, "parent_id": g.parent_id,
            "metric": g.metric, "metric_label": METRICS.get(g.metric, (g.metric,))[0], "unit": METRICS.get(g.metric, ("", ""))[1],
            "kind": g.kind, "baseline": g.baseline, "target": g.target, "current": g.current, "status": g.status,
            "progress": round(progress(g), 3), "expected": round(expected(g), 3), "why": g.why, "plan": g.plan or [],
            "history": (g.history or [])[-60:], "set_in": g.set_in,
            "due_at": g.due_at.isoformat() + "Z", "created_at": g.created_at.isoformat() + "Z",
            "closed_at": g.closed_at.isoformat() + "Z" if g.closed_at else None}


# ───────────────────────── proposing goals from real numbers ─────────────────────────

def proposals(db, snap: dict, sales_stats: dict, channels: dict) -> list[dict]:
    """What management should commit to, given today's numbers. Each spec: title, owner, level, metric, target,
    days, why, plan [{step, owner, action, title}] and `parent` (metric of the company goal it serves)."""
    fin, pipe, stage, prof = snap["finance"], snap["pipeline"], snap["stage"], snap["profile"]
    won = value(db, "clients_won")
    reach_now = value(db, "leads_reachable")
    reach_24h = _reachable(db, now() - timedelta(hours=24))
    leads_now = value(db, "leads_total")
    leads_24h = snap["ops"].get("leads_added_24h") or 0
    convs = value(db, "conversations")
    caps = sales_stats.get("caps", {})
    daily_cap = (caps.get("email", [0, 0])[1] if channels.get("email") else 0) + \
                (caps.get("whatsapp", [0, 0])[1] if channels.get("whatsapp") else 0)
    top_country = (snap["top_countries"] or [{"key": ""}])[0]["key"]
    specs = []

    # ── company goals (CEO) ──
    if won < 1:
        specs.append({"title": "Win the first paying customer", "owner": "ceo", "level": "company", "metric": "clients_won",
                      "target": won + 1, "days": 14,
                      "why": f"Stage “{stage['name']}”: nothing else matters until one business pays. "
                             f"{snap['reach']['hot_uncontacted']:,} hot leads are still untouched."})
    elif stage.get("next_threshold"):
        specs.append({"title": f"Reach ${stage['next_threshold']:,.0f} monthly recurring revenue", "owner": "ceo",
                      "level": "company", "metric": "mrr", "target": float(stage["next_threshold"]), "days": 90,
                      "why": f"MRR is ${fin['mrr']:,.0f}; the next stage starts at ${stage['next_threshold']:,.0f}."})
    conv_target = convs + (daily_cap * 5 if daily_cap else 25)
    specs.append({"title": f"Open {conv_target - convs:,.0f} new sales conversations this week", "owner": "ceo",
                  "level": "company", "metric": "conversations", "target": conv_target, "days": 7,
                  "why": (f"Daily send capacity is {daily_cap} messages; 5 working days of it." if daily_cap else
                          "No sending channel is connected yet, so this stays at zero until email or WhatsApp is connected.")})
    add_reach = max(150, int(math.ceil(reach_24h * 7 * 1.1 / 50.0)) * 50)
    specs.append({"title": f"Grow reachable leads to {reach_now + add_reach:,.0f}", "owner": "ceo", "level": "company",
                  "metric": "leads_reachable", "target": reach_now + add_reach, "days": 7,
                  "why": f"{reach_24h:,} reachable leads were added in the last 24h; this asks for 10% better than that pace."})

    # ── team goals (C-suite), each serving a company goal ──
    rep_target = _replies(db) + 3
    specs.append({"title": f"Get {rep_target:,} prospects to reply", "owner": "cro", "level": "team", "metric": "replies",
                  "target": rep_target, "days": 14, "parent": "clients_won" if won < 1 else "mrr",
                  "why": "Replies are the leading indicator for the first deal.",
                  "plan": [{"owner": "sdr", "action": "sdr.draft", "title": "Pick the best uncontacted leads and prepare first messages"},
                           {"owner": "cs", "action": "cs.followups", "title": "Follow up every open conversation on time"},
                           {"owner": "cro", "action": "cro.push", "title": "Set today's outreach targets by channel"}]})
    lead_target = leads_now + max(500, int(math.ceil(leads_24h * 7 * 1.1 / 100.0)) * 100)
    specs.append({"title": f"Grow the lead vault to {lead_target:,.0f} businesses", "owner": "cmo", "level": "team",
                  "metric": "leads_total", "target": lead_target, "days": 7, "parent": "leads_reachable",
                  "why": f"{leads_24h:,} leads were added in the last 24h.",
                  "plan": [{"owner": "growth", "action": "growth.retarget", "title": "Point the lead engine at the highest-reach segments"},
                           {"owner": "ba", "action": "ba.analyze", "title": "Rank markets by WhatsApp reach and hot-lead rate"}]
                  + ([{"owner": "content", "action": "content.posts", "title": f"Content for {top_country}"}] if top_country else [])})
    floor = round(max(0.0, fin["cash"] * 0.9), 0)
    specs.append({"title": f"Keep cash above ${floor:,.0f} while we find customers", "owner": "cfo", "level": "team",
                  "metric": "cash", "kind": "hold", "target": floor, "days": 30, "parent": "clients_won" if won < 1 else "mrr",
                  "why": f"Cash is ${fin['cash']:,.0f} with no revenue yet; spend no more than 10% before the first deal.",
                  "plan": [{"owner": "fa", "action": "fa.pnl", "title": "Close the books and flag every cost"},
                           {"owner": "cfo", "action": "cfo.runway", "title": "Recompute runway and pricing"}]})
    ideas_t = value(db, "ideas_validated") + 10
    specs.append({"title": f"Validate {10} more product ideas with real-world tests", "owner": "cto", "level": "team",
                  "metric": "ideas_validated", "target": ideas_t, "days": 7, "parent": "mrr" if won >= 1 else "clients_won",
                  "why": "Find the second product before the first one plateaus.",
                  "plan": [{"owner": "rnd", "action": "rnd.ideas", "title": "Scout new ideas from gaps in the lead data"},
                           {"owner": "qa", "action": "qa.validate", "title": "Score every untested idea and design its test"},
                           {"owner": "pm", "action": "pm.spec", "title": "Spec the ideas QA says to build"}]})
    sites_now = value(db, "demo_sites")
    specs.append({"title": f"Have {sites_now + 50:,.0f} demo websites built and ready to send", "owner": "cto", "level": "team",
                  "metric": "demo_sites", "target": sites_now + 50, "days": 7, "parent": "clients_won" if won < 1 else "mrr",
                  "why": f"{sites_now:,.0f} built so far. A finished website in the first message is our strongest offer.",
                  "plan": []})
    specs.append({"title": "Keep lead-search success above 95%", "owner": "cto", "level": "team", "metric": "search_success",
                  "kind": "hold", "target": 95.0, "days": 7, "parent": "leads_reachable",
                  "why": f"Searches succeeded {_search_success(db):.0f}% of the time in the last 24h.",
                  "plan": [{"owner": "eng", "action": "eng.health", "title": "Find and fix failing lead searches"}]})
    done_7d = db.query(func.count(CTask.id)).filter(CTask.status == "done", CTask.updated_at >= now() - timedelta(days=7)).scalar() or 0
    specs.append({"title": f"Ship {max(30, int(done_7d * 1.2)):,} tasks this week", "owner": "coo", "level": "team",
                  "metric": "tasks_done", "target": value(db, "tasks_done") + max(30, int(done_7d * 1.2)), "days": 7,
                  "parent": "conversations",
                  "why": f"{done_7d:,} tasks were finished in the last 7 days; aim 20% higher.",
                  "plan": [{"owner": "coo", "action": "coo.unblock", "title": "Chase overdue and blocked work"},
                           {"owner": "legal", "action": "legal.review", "title": "Clear outreach compliance checks"}]})
    return specs


def create(db, spec: dict, meeting_id: int | None, parent_id: int | None) -> Goal:
    cur = value(db, spec["metric"])
    g = Goal(title=spec["title"][:300], owner=spec["owner"], level=spec["level"], parent_id=parent_id,
             metric=spec["metric"], kind=spec.get("kind", "reach"), baseline=cur, target=float(spec["target"]),
             current=cur, why=spec.get("why", ""), plan=[{**s, "task_id": None} for s in spec.get("plan", [])],
             history=[[now().isoformat(timespec="seconds"), cur]], set_in=meeting_id,
             due_at=now() + timedelta(days=spec["days"]))
    db.add(g)
    db.flush()
    evaluate(db, g)
    return g
