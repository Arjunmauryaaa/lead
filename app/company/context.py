"""Real numbers the agents reason over: lead DB, pipeline, ledger, tasks, ideas."""
from datetime import timedelta

from sqlalchemy import case, func

from app.company.models import Approval, CTask, Idea, LedgerEntry
from app.company.org import stage_for
from app.db import KV, Lead, SearchJob, kv_get, kv_set, now

DEFAULT_PROFILE = {
    "name": "My Company",
    "mission": "Help local businesses everywhere get more customers online.",
    "offer": "Websites, lead-generation automation, SEO, ads and apps for small and mid-size businesses.",
    "market": "Small and mid-size businesses worldwide",
    "currency": "USD",
    "starting_cash": 1000.0,
    "avg_deal": 800.0,          # average first deal value
    "monthly_retainer": 300.0,  # typical recurring value after first deal
    "goal": "Grow from zero to a billion-dollar company used worldwide",
    "founder_hours_per_day": 4,
    "setup_done": False,
}


def get_profile(db) -> dict:
    return {**DEFAULT_PROFILE, **kv_get(db, "company_profile")}


def save_profile(db, changes: dict) -> dict:
    p = {**get_profile(db), **changes}
    kv_set(db, "company_profile", p)
    return p


def _saas_mrr(db) -> float:
    try:
        from app.company.saas import mrr
        from app.market.biz import mrr_usd
        from app.market.earn import mrr_usd as earn_mrr
        return mrr(db) + mrr_usd(db) + earn_mrr(db)
    except ImportError:
        return 0.0


def finance(db) -> dict:
    p = get_profile(db)
    since = now() - timedelta(days=30)

    def total(kind, *filters):
        q = db.query(func.coalesce(func.sum(LedgerEntry.amount), 0.0)).filter(LedgerEntry.kind == kind, *filters)
        return float(q.scalar() or 0)

    income_all, expense_all = total("income"), total("expense")
    rev_30, exp_30 = total("income", LedgerEntry.date >= since), total("expense", LedgerEntry.date >= since)
    from app.company.models import Site
    from app.company.clients import mrr as _site_mrr
    site_mrr = _site_mrr(db) + _saas_mrr(db)
    mrr = total("income", LedgerEntry.recurring.is_(True)) + site_mrr  # manual retainers + live website subscriptions
    recurring_cost = total("expense", LedgerEntry.recurring.is_(True))
    cash = float(p["starting_cash"]) + income_all - expense_all
    burn = max(0.0, max(exp_30, recurring_cost) - max(rev_30, mrr))
    runway = None if burn <= 0 else round(cash / burn, 1)
    by_cat = [{"category": c or "Other", "kind": k, "amount": round(float(a), 2)} for c, k, a in
              db.query(LedgerEntry.category, LedgerEntry.kind, func.sum(LedgerEntry.amount))
              .filter(LedgerEntry.date >= since).group_by(LedgerEntry.category, LedgerEntry.kind)]
    return {"cash": round(cash, 2), "revenue_30d": round(rev_30, 2), "expenses_30d": round(exp_30, 2),
            "mrr": round(mrr, 2), "arr": round(mrr * 12, 2), "burn": round(burn, 2), "runway_months": runway,
            "profit_30d": round(rev_30 - exp_30, 2), "by_category": by_cat, "currency": p["currency"]}


def pipeline(db) -> dict:
    p = get_profile(db)
    counts = dict(db.query(Lead.status, func.count(Lead.id)).group_by(Lead.status).all())
    deal = float(p["avg_deal"])
    weights = {"contacted": .03, "replied": .15, "meeting": .35}
    value = sum(counts.get(s, 0) * w * deal for s, w in weights.items())
    total = sum(counts.values()) or 0
    contacted_plus = sum(counts.get(s, 0) for s in ("contacted", "replied", "meeting", "won", "lost"))
    rate = lambda a, b: round(a / b, 3) if b else None  # noqa: E731
    return {
        "by_status": {s: counts.get(s, 0) for s in ("new", "contacted", "replied", "meeting", "won", "lost")},
        "total": total, "weighted_value": round(value, 2),
        "reply_rate": rate(sum(counts.get(s, 0) for s in ("replied", "meeting", "won")), contacted_plus),
        "win_rate": rate(counts.get("won", 0), contacted_plus),
    }


def reach(db) -> dict:
    wa = dict(db.query(Lead.wa_status, func.count(Lead.id)).group_by(Lead.wa_status).all())
    email = db.query(func.count(Lead.id)).filter(func.json_array_length(Lead.emails) > 0).scalar() or 0
    hot_uncontacted = db.query(func.count(Lead.id)).filter(Lead.status == "new", Lead.score >= 70).scalar() or 0
    return {"whatsapp": {k: wa.get(k, 0) for k in ("confirmed", "likely", "unknown", "unlikely", "none")},
            "with_email": email, "hot_uncontacted": hot_uncontacted}


def segments(db, col, n=10) -> list[dict]:
    wa_yes = func.sum(case((Lead.wa_status.in_(["confirmed", "likely"]), 1), else_=0))
    hot = func.sum(case((Lead.score >= 70, 1), else_=0))
    won = func.sum(case((Lead.status == "won", 1), else_=0))
    worked = func.sum(case((Lead.status != "new", 1), else_=0))
    nosite = func.sum(case((Lead.has_website.is_(False), 1), else_=0))
    rows = (db.query(col, func.count(Lead.id), wa_yes, hot, won, worked, nosite).group_by(col)
            .order_by(func.count(Lead.id).desc()).limit(n).all())
    out = []
    for k, total, w, h, wn, wk, ns in rows:
        if not k:
            continue
        out.append({"key": k, "total": total, "whatsapp": int(w or 0), "hot": int(h or 0), "won": int(wn or 0),
                    "worked": int(wk or 0), "no_website": int(ns or 0),
                    "wa_rate": round((w or 0) / total, 3) if total else 0, "hot_rate": round((h or 0) / total, 3) if total else 0})
    return out


def pitch_mix(db) -> list[dict]:
    won = func.sum(case((Lead.status == "won", 1), else_=0))
    return [{"pitch": p or "None", "total": t, "won": int(w or 0)} for p, t, w in
            db.query(Lead.pitch_type, func.count(Lead.id), won).group_by(Lead.pitch_type)
            .order_by(func.count(Lead.id).desc()).all()]


def ops(db) -> dict:
    stale = now() - timedelta(days=2)
    tasks = dict(db.query(CTask.status, func.count(CTask.id)).group_by(CTask.status).all())
    overdue = db.query(func.count(CTask.id)).filter(CTask.status.in_(["todo", "doing"]), CTask.created_at < stale).scalar()
    approvals = db.query(func.count(Approval.id)).filter(Approval.status == "pending").scalar()
    ideas = dict(db.query(Idea.verdict, func.count(Idea.id)).group_by(Idea.verdict).all())
    jobs_failed = db.query(func.count(SearchJob.id)).filter(SearchJob.status == "failed",
                                                            SearchJob.created_at >= now() - timedelta(days=1)).scalar()
    jobs_done = db.query(func.count(SearchJob.id)).filter(SearchJob.status == "done",
                                                          SearchJob.created_at >= now() - timedelta(days=1)).scalar()
    backlog = db.query(func.count(Lead.id)).filter(Lead.has_website.is_(True), Lead.enriched.is_(False)).scalar()
    added_24h = db.query(func.count(Lead.id)).filter(Lead.created_at >= now() - timedelta(days=1)).scalar()
    return {"tasks": tasks, "overdue": overdue, "approvals_pending": approvals, "ideas": ideas,
            "jobs_24h": {"done": jobs_done, "failed": jobs_failed}, "crawl_backlog": backlog, "leads_added_24h": added_24h,
            "autopilot": (db.get(KV, "autopilot").value if db.get(KV, "autopilot") else {})}


def snapshot(db) -> dict:
    fin = finance(db)
    return {"profile": get_profile(db), "finance": fin, "stage": stage_for(fin["mrr"]), "pipeline": pipeline(db),
            "reach": reach(db), "ops": ops(db), "top_countries": segments(db, Lead.country),
            "top_categories": segments(db, Lead.category), "pitch_mix": pitch_mix(db)}
