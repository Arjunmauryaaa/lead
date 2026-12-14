"""Executes a decision (approved/rejected). Used by the founder UI and, in autonomous mode, by agents directly."""
from app import autopilot
from app.catalog import CATEGORIES
from app.company.models import Approval, Idea
from app.db import Lead, kv_get, kv_set, now


def apply(db, a: Approval, decision: str, message: str | None = None, auto: bool = False) -> Approval:
    a.status, a.decided_at = ("auto-" + decision if auto else decision), now()
    p = dict(a.payload or {})
    if message and a.kind in ("outreach", "followup"):
        from urllib.parse import quote
        from app.company.agents import _wa_text_link
        p["message"] = message
        if p.get("channel") == "whatsapp" and p.get("to"):
            p["link"] = _wa_text_link(p["to"], message)
        elif p.get("link", "").startswith("mailto:"):
            p["link"] = p["link"].split("?")[0] + "?body=" + quote(message)
        a.payload = p
    if decision == "approved":
        if a.kind == "outreach":
            lead = db.get(Lead, p.get("lead_id"))
            if lead and lead.status == "new":
                lead.status = "contacted"
        elif a.kind == "followup":
            lead = db.get(Lead, p.get("lead_id"))
            if lead:
                lead.updated_at = now()
        elif a.kind == "autopilot":
            changes = {}
            cats = [c for c in p.get("categories", []) if c in CATEGORIES]
            if cats:
                changes["categories"] = cats
            if p.get("countries"):
                changes["countries"] = p["countries"]
            if auto:
                changes["running"] = True  # autonomous company keeps the lead engine on
            # same session: a second session here would wait on our own open write and lock the DB
            kv_set(db, autopilot.KEY, {**autopilot.DEFAULT, **kv_get(db, autopilot.KEY), **changes})
        elif a.kind == "idea":
            i = db.get(Idea, p.get("idea_id"))
            if i:
                i.status = "approved"
    elif a.kind == "idea":
        i = db.get(Idea, p.get("idea_id"))
        if i:
            i.status = "rejected"
    elif a.kind == "outreach" and message == "__do_not_contact__":
        lead = db.get(Lead, p.get("lead_id"))
        if lead:
            lead.status = "lost"
    return a
