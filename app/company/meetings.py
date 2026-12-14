"""Management meetings: the leadership team talks, sets goals, reviews them and assigns the work.

Meeting types (all chaired by an agent, scheduled automatically at the company's pace):
  strategy   CEO + C-suite: where we stand, goal review, new goals with owners and plans, decisions
  standup    COO + C-suite: done / next / blockers for each department, blockers get an owner
  dept       one C-level + their team: the team's goal, each person's update, next steps assigned
  oneonone   CEO + the owner of the goal that is furthest behind: diagnosis and a recovery plan

Every line is built from live data (lead DB, conversations, ledger, ideas, tasks, search jobs). Every action
item is a real task with an action code, so the assignee's routine actually does it on its next run, and every
goal is bound to a metric measured from the database. With an LLM configured, the lines are rephrased to sound
natural; facts, numbers, decisions and assignments never come from the model.
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timedelta

from sqlalchemy import func

from app.company import brain
from app.company import goals as G
from app.company.context import snapshot
from app.company.events import emit
from app.company.models import AgentRun, CompanyAgent, CTask, Goal, Meeting
from app.company.org import ORG
from app.db import SessionLocal, kv_get, kv_set, now

log = logging.getLogger("leadatlas.meetings")
SCHED_KEY = "meetings_sched"
NAMES = {o[0]: o[1] for o in ORG}
ROLE = {"ceo": "CEO", "coo": "COO", "cfo": "CFO", "cmo": "CMO", "cro": "CRO", "cto": "CTO", "pm": "Product",
        "ba": "Analyst", "qa": "QA", "legal": "Legal", "fa": "Finance", "content": "Content", "growth": "Growth",
        "sdr": "SDR", "cs": "Customer Success", "rnd": "R&D", "eng": "Engineering"}
REPORTS = {k: [o[0] for o in ORG if o[5] == k] for k, *_ in ORG}
CSUITE = ["cfo", "cmo", "cro", "cto", "coo"]
# base cadence in minutes at speed 1 (divided by the company pace: at 24/7 pace a stand-up is ~every 12 min)
KINDS = {"strategy": 720, "oneonone": 240, "standup": 180, "dept": 240}
DEPT_ORDER = ["cro", "cmo", "cto", "coo", "cfo"]
_running = asyncio.Lock()


def money(v):
    return f"${v:,.0f}"


def n(key):
    return NAMES.get(key, key)


class Script:
    def __init__(self, kind, title, chair, attendees, agenda):
        self.kind, self.title, self.chair, self.attendees, self.agenda = kind, title, chair, attendees, agenda
        self.lines: list[dict] = []
        self.decisions: list[str] = []

    def say(self, speaker, text, to="", item=0, kind="say", effect=None):
        self.lines.append({"speaker": speaker, "to": to or "", "text": text, "item": item, "kind": kind, "effect": effect})


# ───────────────────────── shared facts ─────────────────────────

def _facts(db) -> dict:
    from app.company import sales
    snap = snapshot(db)
    st = sales.stats(db)
    chans = {k: v.get("ready") for k, v in sales.channels_status().items() if k != "floor"}
    return {"snap": snap, "sales": st, "ch": chans, "can_send": bool(chans.get("email") or chans.get("whatsapp"))}


def _last_summary(db, key) -> str:
    r = db.query(AgentRun).filter(AgentRun.agent_key == key, AgentRun.error == "").order_by(AgentRun.id.desc()).first()
    return r.summary if r else ""


def _team(key) -> list[str]:
    return [key] + REPORTS.get(key, [])


def _task_counts(db, keys, since) -> dict:
    done = db.query(func.count(CTask.id)).filter(CTask.assignee.in_(keys), CTask.status == "done",
                                                 CTask.updated_at >= since).scalar() or 0
    open_ = db.query(CTask).filter(CTask.assignee.in_(keys), CTask.status.in_(["todo", "doing"])).order_by(
        (CTask.priority == "high").desc(), CTask.id).all()
    blocked = db.query(CTask).filter(CTask.assignee.in_(keys), CTask.status == "blocked").all()
    return {"done": done, "open": open_, "blocked": blocked}


def _last_meeting(db, kind) -> Meeting | None:
    return db.query(Meeting).filter(Meeting.kind == kind, Meeting.status == "done").order_by(Meeting.id.desc()).first()


def _pace_per_day(g: Goal) -> float:
    h = g.history or []
    if len(h) < 2:
        return 0.0
    t0, v0 = datetime.fromisoformat(h[0][0]), h[0][1]
    t1, v1 = datetime.fromisoformat(h[-1][0]), h[-1][1]
    days = max((t1 - t0).total_seconds() / 86400, 1 / 24)
    return (v1 - v0) / days


def _needed_per_day(g: Goal) -> float:
    days = max((g.due_at - now()).total_seconds() / 86400, 1 / 24)
    return max(0.0, (g.target - g.current) / days)


def _status_word(s):
    return {"on_track": "on track", "at_risk": "at risk", "behind": "behind", "achieved": "achieved", "missed": "missed"}.get(s, s)


def _plan_effect(g_or_spec_plan, goal_id, owner_key, priority="medium"):
    return {"plan_tasks": {"goal_id": goal_id, "by": owner_key, "priority": priority, "steps": g_or_spec_plan}}


# ───────────────────────── scripts ─────────────────────────

def build_strategy(db) -> Script:
    f = _facts(db)
    s, fin, pipe, reach, ops = f["snap"], f["snap"]["finance"], f["snap"]["pipeline"], f["snap"]["reach"], f["snap"]["ops"]
    G.evaluate_all(db)
    db.commit()
    agenda = ["Where we stand", "Goal review", "New goals and owners", "Decisions"]
    sc = Script("strategy", "Strategy & goals review", "ceo", ["ceo"] + CSUITE, agenda)
    wa = reach["whatsapp"]["confirmed"] + reach["whatsapp"]["likely"]
    won = G.value(db, "clients_won")
    sc.say("ceo", f"Let's start. We're at stage “{s['stage']['name']}” — the goal of this stage: {s['stage']['goal']}. "
                  f"We have {pipe['total']:,} leads, {wa:,} reachable on WhatsApp, {reach['with_email']:,} with email, "
                  f"{won:.0f} paying clients and {money(fin['cash'])} cash. Numbers first, round the table.")
    run = f"{fin['runway_months']} months of runway" if fin["runway_months"] else "no burn, so runway is unlimited for now"
    sc.say("cfo", f"Cash {money(fin['cash'])}. Revenue last 30 days {money(fin['revenue_30d'])}, costs {money(fin['expenses_30d'])}, "
                  f"MRR {money(fin['mrr'])} — {run}.", to="ceo")
    sent = sum((f["sales"].get("sent_24h") or {}).values())
    if f["can_send"]:
        sc.say("cro", f"Sales: {f['sales']['conversations']:,} conversations so far, {sent} messages sent in the last 24h, "
                      f"{f['sales']['received_24h']} replies in. Reply rate {('%.0f%%' % (100 * f['sales']['reply_rate'])) if f['sales']['reply_rate'] is not None else 'not measurable yet'}.", to="ceo")
    else:
        sc.say("cro", f"Sales: zero messages sent. No email or WhatsApp channel is connected, so the team can't reach "
                      f"any of the {G.value(db, 'leads_reachable'):,.0f} reachable leads. That's my blocker.", to="ceo")
    tc = s["top_countries"][0] if s["top_countries"] else None
    if tc:
        sc.say("cmo", f"Market: best country right now is {tc['key']} — {tc['wa_rate'] * 100:.0f}% on WhatsApp, "
                      f"{tc['hot_rate'] * 100:.0f}% hot. The lead engine added {ops['leads_added_24h']:,} businesses in 24h.", to="ceo")
    iv = ops["ideas"]
    sc.say("cto", f"Product: idea pipeline is {iv.get('build', 0)} build, {iv.get('test', 0)} test, {iv.get('park', 0)} park, "
                  f"{iv.get('untested', 0)} untested. Lead searches: {ops['jobs_24h']['done']} done, {ops['jobs_24h']['failed']} failed in 24h.", to="ceo")

    # goal review
    act = G.active(db)
    last = _last_meeting(db, "strategy")
    closed = db.query(Goal).filter(Goal.status.in_(["achieved", "missed"]),
                                   Goal.closed_at >= (last.started_at if last else now() - timedelta(days=30))).all()
    if not act and not closed:
        sc.say("ceo", "We have no goals on the board yet. Let's set them now, from these numbers.", item=1)
    for g in closed:
        if g.status == "achieved":
            sc.say("ceo", f"“{g.title}” — achieved. Well done, {n(g.owner)}.", item=1, kind="decide")
            sc.decisions.append(f"Closed as achieved: {g.title}")
        else:
            sc.say(g.owner if g.owner != "ceo" else "coo", f"“{g.title}” — missed: we ended at {G.fmt(g.metric, g.current)} "
                   f"against {G.fmt(g.metric, g.target)}.", to="ceo", item=1)
            sc.decisions.append(f"Closed as missed: {g.title} — a new target is set below")
    for g in act:
        line = f"“{g.title}”: {G.describe(g)} — {_status_word(g.status)}."
        if g.status in ("at_risk", "behind"):
            sc.say(g.owner if g.owner != "ceo" else "coo", line, to="ceo", item=1)
            if g.plan:
                sc.say("ceo", f"{n(g.owner)}, that's not good enough. Re-run the plan with high priority today.", to=g.owner, item=1, kind="ask")
                sc.say(g.owner if g.owner != "ceo" else "coo", "On it — re-issuing the plan to the team now.", to="ceo", item=1,
                       kind="action", effect=_plan_effect(g.plan, g.id, g.owner, "high"))
        else:
            sc.say(g.owner if g.owner != "ceo" else "coo", line, to="ceo", item=1)

    # new goals
    have = {(g.metric, g.level) for g in act}
    new = [p for p in G.proposals(db, s, f["sales"], f["ch"]) if (p["metric"], p["level"]) not in have]
    if not new:
        sc.say("ceo", "Every goal is still live and measured. No changes to the goals this time.", item=2)
    for p in new:
        if p["level"] == "company":
            sc.say("ceo", f"Company goal: {p['title']} — due in {p['days']} days. Why: {p['why']}", item=2, kind="decide",
                   effect={"goal": p})
            sc.decisions.append(f"Company goal set: {p['title']}")
        else:
            sc.say("ceo", f"{n(p['owner'])}, I want you to own: {p['title']} in {p['days']} days.", to=p["owner"], item=2, kind="ask")
            steps = "; ".join(f"{n(x['owner'])} — {x['title'][0].lower() + x['title'][1:] if not x['title'].startswith('Content for') else x['title']}" for x in p.get("plan", []))
            sc.say(p["owner"], f"Agreed, I own it. Why it matters: {p['why']} Plan: {steps}.", to="ceo", item=2,
                   kind="action", effect={"goal": p})
            sc.decisions.append(f"{n(p['owner'])} owns: {p['title']}")
    if not f["can_send"]:
        sc.decisions.append("Founder action: connect email (Gmail App Password) or WhatsApp so the sales team can reach customers")
    top = (G.active(db, "company") or [None])[0]
    first = top.title if top else (new[0]["title"] if new else "")
    if first:
        sc.decisions.insert(0, f"Priority #1: {first}")
    sc.say("ceo", "Decisions: " + " · ".join(sc.decisions[:6]) + ". Thanks all — back to work.", item=3, kind="decide")
    return sc


def build_standup(db) -> Script:
    f = _facts(db)
    last = _last_meeting(db, "standup")
    since = last.started_at if last else now() - timedelta(hours=24)
    sc = Script("standup", "Leadership stand-up", "coo", ["coo"] + [k for k in CSUITE if k != "coo"],
                ["Done since last stand-up", "Next", "Blockers"])
    mins = max(1, int((now() - since).total_seconds() / 60))
    sc.say("coo", (f"Stand-up. It's been {mins} minutes since the last one." if last else
                   "First stand-up — covering the last 24 hours.") + " Each of you: done, next, blockers.")
    total_done, blockers = 0, []
    for k in ["cfo", "cmo", "cro", "cto", "coo"]:
        c = _task_counts(db, _team(k), since)
        total_done += c["done"]
        nxt = c["open"][0].title if c["open"] else (_last_summary(db, k)[:120] or "routine checks")
        bl = ""
        if c["blocked"]:
            bl = f" Blocked: {len(c['blocked'])} — “{c['blocked'][0].title[:80]}”."
            blockers.append((k, c["blocked"]))
        if k == "cro" and not f["can_send"]:
            bl += " Still no sending channel — the founder has to connect email or WhatsApp."
        sc.say(k, f"My team finished {c['done']} task(s). Next: {nxt}. {len(c['open'])} open.{bl}",
               to="" if k == "coo" else "coo", item=0)
    if blockers:
        names = ", ".join(n(k) for k, _ in blockers)
        sc.say("coo", f"I'll take the blockers from {names} — chasing them right after this.", item=2, kind="action",
               effect={"task": {"assignee": "coo", "title": "Clear blocked work raised in stand-up", "action": "coo.unblock",
                                "priority": "high", "dedupe": "standup:unblock"}})
        sc.decisions.append(f"COO owns blockers from {names}")
    behind = [g for g in G.active(db) if g.status in ("behind", "at_risk")]
    if behind:
        g = behind[0]
        sc.say("coo", f"Watch-out: “{g.title}” is {_status_word(g.status)} ({G.describe(g)}). {n(g.owner)}, it's on your list.",
               to=g.owner, item=2, kind="ask")
    sc.say("coo", f"Good. {total_done} task(s) closed across the company since the last stand-up. Back to it.", item=2, kind="decide")
    return sc


def build_dept(db) -> Script | None:
    sched = kv_get(db, SCHED_KEY)
    i = int(sched.get("dept_i", 0))
    chief = DEPT_ORDER[i % len(DEPT_ORDER)]
    sched["dept_i"] = i + 1
    kv_set(db, SCHED_KEY, sched)
    team = REPORTS.get(chief, [])
    dept = {"cro": "Sales", "cmo": "Marketing", "cto": "Technology", "coo": "Operations", "cfo": "Finance"}[chief]
    sc = Script("dept", f"{dept} team sync", chief, [chief] + team, ["Our goal", "Updates", "Next steps"])
    G.evaluate_all(db)
    db.commit()
    mine = [g for g in G.active(db) if g.owner == chief]
    if mine:
        g = mine[0]
        sc.say(chief, f"Team, our goal: “{g.title}”. Right now: {G.describe(g)} — {_status_word(g.status)}. Updates please.")
    else:
        sc.say(chief, f"Team, no {dept.lower()} goal is on the board yet — the CEO sets them at the next strategy review. Updates please.")
    since = now() - timedelta(hours=24)
    for k in team:
        c = _task_counts(db, [k], since)
        last = _last_summary(db, k) or "no runs yet"
        sc.say(k, f"Last run: {last[:220]} — {c['done']} task(s) done in 24h, {len(c['open'])} open"
                  + (f", {len(c['blocked'])} blocked" if c["blocked"] else "") + ".", to=chief, item=1)
    if mine and mine[0].plan:
        g = mine[0]
        steps = "; ".join(f"{n(x['owner'])}: {x['title'][0].lower() + x['title'][1:] if not x['title'].startswith('Content for') else x['title']}" for x in g.plan)
        pr = "high" if g.status in ("behind", "at_risk") else "medium"
        sc.say(chief, f"Next steps — {steps}. Go.", item=2, kind="action", effect=_plan_effect(g.plan, g.id, chief, pr))
        sc.decisions.append(f"Plan re-issued for “{g.title}”")
    else:
        sc.say(chief, "Keep running your routines; we'll pick it up next sync.", item=2, kind="decide")
    return sc


def _diag_search(f, g):
    ops = f["snap"]["ops"]["jobs_24h"]
    return (f"{ops['failed']} of {ops['done'] + ops['failed']} lead searches failed in the last 24h, which puts us at "
            f"{G.fmt(g.metric, g.current)} against a floor of {G.fmt(g.metric, g.target)}. Felix needs to find the failing sources.")


DIAGNOSE = {
    "search_success": _diag_search,
    "cash": lambda f, g: (f"Cash is {G.fmt('cash', g.current)} against a floor of {G.fmt('cash', g.target)}; "
                          f"costs in the last 30 days were {money(f['snap']['finance']['expenses_30d'])}. We cut or pause spend."),
    "conversations": lambda f, g: ("We can't send — no email or WhatsApp channel is connected, so zero conversations "
                                   "started. The plan can't move until the founder connects one." if not f["can_send"] else
                                   f"We're opening {_pace_per_day(g):.1f}/day and need {_needed_per_day(g):.1f}/day. Daily caps are the limit."),
    "replies": lambda f, g: ("No replies possible: nothing has been sent yet because no channel is connected." if not f["can_send"]
                             else f"Replies are coming at {_pace_per_day(g):.1f}/day; we need {_needed_per_day(g):.1f}/day. Better targeting and faster follow-ups."),
    "clients_won": lambda f, g: ("No conversations, so no deals — the sending channel is the bottleneck." if not f["can_send"]
                                 else "Conversations are open; we need to push the engaged ones to a proposal and a payment link."),
}


def build_oneonone(db) -> Script | None:
    G.evaluate_all(db)
    db.commit()
    order = {"behind": 0, "at_risk": 1}
    cands = sorted([g for g in G.active(db) if g.status in order],
                   key=lambda g: (order[g.status], G.progress(g) - G.expected(g)))
    if not cands:
        return None
    g = cands[0]
    who = g.owner if g.owner != "ceo" else "coo"
    sc = Script("oneonone", f"1:1 — {n('ceo')} × {n(who)}", "ceo", ["ceo", who], ["Where the goal stands", "Diagnosis", "Recovery plan"])
    f = _facts(db)
    sc.say("ceo", f"{n(who)}, “{g.title}” is {_status_word(g.status)}: {G.describe(g)}. What's going on?", to=who)
    diag = DIAGNOSE.get(g.metric)
    text = diag(f, g) if diag else (f"We're at {G.fmt(g.metric, g.current)} against a floor of {G.fmt(g.metric, g.target)}."
                                    if g.kind == "hold" else f"We're moving {_pace_per_day(g):,.1f}/day and need {_needed_per_day(g):,.1f}/day "
                                    f"to hit {G.fmt(g.metric, g.target)} on time.")
    sc.say(who, text, to="ceo", item=1)
    if g.plan:
        steps = "; ".join(f"{n(x['owner'])}: {x['title'][0].lower() + x['title'][1:] if not x['title'].startswith('Content for') else x['title']}" for x in g.plan)
        sc.say("ceo", f"Then do this, high priority: {steps}. I'll check the number again at the next review.", to=who, item=2, kind="ask")
        sc.say(who, "Understood. Assigning it now.", to="ceo", item=2, kind="action", effect=_plan_effect(g.plan, g.id, who, "high"))
    else:
        sc.say("ceo", "Keep the number moving; I'll check again at the next review.", to=who, item=2, kind="decide")
    sc.decisions.append(f"Recovery plan for “{g.title}”")
    return sc


BUILDERS = {"strategy": build_strategy, "standup": build_standup, "dept": build_dept, "oneonone": build_oneonone}


# ───────────────────────── effects ─────────────────────────

def _task(db, by, assignee, title, action="", detail="", priority="medium", dedupe="", window_h=6) -> CTask | None:
    dedupe = (dedupe or f"meet:{assignee}:{action or title}")[:200]
    hit = db.query(CTask).filter(CTask.dedupe == dedupe).filter(
        (CTask.status.in_(["todo", "doing", "blocked"])) | (CTask.created_at >= now() - timedelta(hours=window_h))).first()
    if hit:
        if hit.status in ("todo", "doing") and priority == "high" and hit.priority != "high":
            hit.priority = "high"
        return hit
    t = CTask(title=title[:300], detail=detail, assignee=assignee, created_by=by, priority=priority, action=action, dedupe=dedupe)
    db.add(t)
    db.flush()
    emit(by, "delegate", title, to=assignee, ref=f"task:{t.id}")
    return t


def _apply(db, m: Meeting, ln: dict) -> dict:
    eff, refs = ln.get("effect") or {}, {}
    if "task" in eff:
        t = _task(db, ln["speaker"], detail=f"From meeting: {m.title}", **eff["task"])
        if t:
            refs["task_ids"] = [t.id]
            m.actions = (m.actions or []) + [{"owner": t.assignee, "title": t.title, "task_id": t.id}]
    if "goal" in eff:
        spec = eff["goal"]
        parent = None
        if spec.get("parent"):
            p = db.query(Goal).filter(Goal.metric == spec["parent"], Goal.level == "company", Goal.status.in_(G.ACTIVE)).first()
            parent = p.id if p else None
        g = G.create(db, spec, m.id, parent)
        refs["goal_id"] = g.id
        m.goals = (m.goals or []) + [g.id]
        emit(ln["speaker"], "goal", f"Goal set: {g.title} (owner {n(g.owner)})", to=g.owner if g.owner != ln["speaker"] else "",
             ref=f"goal:{g.id}")
        if g.plan:
            eff = {**eff, "plan_tasks": {"goal_id": g.id, "by": g.owner, "priority": "medium", "steps": g.plan}}
    if "plan_tasks" in eff:
        pt = eff["plan_tasks"]
        g = db.get(Goal, pt["goal_id"])
        plan, ids = list(g.plan or []) if g else list(pt["steps"]), []
        for i, step in enumerate(plan):
            t = _task(db, pt["by"], step["owner"], step["title"], action=step.get("action", ""),
                      detail=f"Plan step for goal: {g.title if g else ''}", priority=pt["priority"],
                      dedupe=f"goal:{pt['goal_id']}:{i}", window_h=4)
            if t:
                ids.append(t.id)
                plan[i] = {**step, "task_id": t.id}
                m.actions = (m.actions or []) + [{"owner": t.assignee, "title": t.title, "task_id": t.id}]
        if g:
            g.plan = plan
        refs["task_ids"] = refs.get("task_ids", []) + ids
    return refs


# ───────────────────────── running a meeting live ─────────────────────────

def _rephrase(sc: Script) -> bool:
    """Optional: let the LLM make the lines sound natural. Numbers, names and meaning must stay identical."""
    if not brain.available() or not sc.lines:
        return False
    try:
        data = brain.ask_json(
            "You edit meeting transcripts of a company's leadership team. Rewrite each line so it sounds like a real, "
            "brief, human remark by that person in that role. KEEP every number, name, quote and commitment exactly; "
            "add no facts. Return the same number of lines in the same order.",
            json.dumps([{"speaker": f"{n(l['speaker'])} ({ROLE.get(l['speaker'], '')})", "text": l["text"]} for l in sc.lines])
            + '\nReturn {"lines": ["...", ...]}', temperature=.5)
        new = data.get("lines") or []
        if len(new) != len(sc.lines):
            return False
        for l, t in zip(sc.lines, new):
            if isinstance(t, str) and t.strip():
                l["text"] = t.strip()[:600]
        return True
    except Exception:  # noqa: BLE001
        return False


def _open(kind: str) -> tuple[int, Script] | None:
    with SessionLocal() as db:
        sc = BUILDERS[kind](db)
        if not sc:
            return None
        db.commit()
    ai = _rephrase(sc)
    with SessionLocal() as db:
        m = Meeting(kind=sc.kind, title=sc.title, chair=sc.chair, attendees=sc.attendees, agenda=sc.agenda,
                    transcript=[], decisions=[], actions=[], goals=[], status="live", mode="ai" if ai else "rules")
        db.add(m)
        db.commit()
        mid = m.id
    emit(sc.chair, "meeting", f"Opened “{sc.title}” with {', '.join(n(a) for a in sc.attendees if a != sc.chair)}",
         ref=f"meeting:{mid}")
    return mid, sc


def _speak(mid: int, ln: dict) -> None:
    with SessionLocal() as db:
        m = db.get(Meeting, mid)
        refs = _apply(db, m, ln)
        entry = {"speaker": ln["speaker"], "to": ln["to"], "text": ln["text"], "kind": ln["kind"], "item": ln["item"],
                 "at": now().isoformat(timespec="seconds") + "Z", **refs}
        m.transcript = (m.transcript or []) + [entry]
        db.commit()
    emit(ln["speaker"], "said", ln["text"], to=ln["to"] or "", ref=f"meeting:{mid}")


def _close(mid: int, sc: Script, ok=True) -> None:
    with SessionLocal() as db:
        m = db.get(Meeting, mid)
        m.status, m.ended_at, m.decisions = ("done" if ok else "failed"), now(), sc.decisions
        db.commit()
        n_act, n_goal = len(m.actions or []), len(m.goals or [])
    emit(sc.chair, "meeting", f"Closed “{sc.title}”: {len(sc.decisions)} decision(s), {n_act} action item(s)"
         + (f", {n_goal} goal(s) set" if n_goal else ""), ref=f"meeting:{mid}")


def _pause(text: str) -> float:
    return min(6.5, 2.4 + len(text) / 70)


async def hold(kind: str) -> int | None:
    if _running.locked():
        return None
    async with _running:
        opened = await asyncio.to_thread(_open, kind)
        if not opened:
            return None
        mid, sc = opened
        try:
            await asyncio.sleep(1.5)
            for ln in sc.lines:
                await asyncio.to_thread(_speak, mid, ln)
                await asyncio.sleep(_pause(ln["text"]))
            await asyncio.to_thread(_close, mid, sc)
        except Exception:  # noqa: BLE001
            log.exception("Meeting %s failed", mid)
            await asyncio.to_thread(_close, mid, sc, False)
        return mid


def live() -> dict | None:
    with SessionLocal() as db:
        m = db.query(Meeting).filter(Meeting.status == "live").order_by(Meeting.id.desc()).first()
        return out(m) if m else None


def out(m: Meeting, full=True) -> dict:
    d = {"id": m.id, "kind": m.kind, "title": m.title, "chair": m.chair, "attendees": m.attendees, "agenda": m.agenda,
         "status": m.status, "mode": m.mode, "started_at": m.started_at.isoformat() + "Z",
         "ended_at": m.ended_at.isoformat() + "Z" if m.ended_at else None,
         "lines": len(m.transcript or []), "decisions": m.decisions or [], "actions": m.actions or [], "goals": m.goals or []}
    if full:
        d["transcript"] = m.transcript or []
    return d


# ───────────────────────── schedule ─────────────────────────

def schedule() -> dict:
    from app.company import engine
    speed = max(0.05, float(engine.get_state().get("speed") or 1))
    with SessionLocal() as db:
        sc = kv_get(db, SCHED_KEY)
    return {k: {"next_at": sc.get(k), "every_min": round(max(3.0, base / speed), 1)} for k, base in KINDS.items()} | \
        {"dept_next": DEPT_ORDER[int(sc.get("dept_i", 0)) % len(DEPT_ORDER)]}


def _set_next(kind: str, minutes: float | None = None) -> None:
    from app.company import engine
    speed = max(0.05, float(engine.get_state().get("speed") or 1))
    mins = minutes if minutes is not None else max(3.0, KINDS[kind] / speed)
    with SessionLocal() as db:
        sc = kv_get(db, SCHED_KEY)
        sc[kind] = (now() + timedelta(minutes=mins)).isoformat(timespec="seconds")
        kv_set(db, SCHED_KEY, sc)


def _due() -> str | None:
    with SessionLocal() as db:
        sc = kv_get(db, SCHED_KEY)
        has_goals = db.query(Goal.id).filter(Goal.status.in_(G.ACTIVE)).first() is not None
    if "strategy" not in sc:  # first boot: strategy now if no goals, then stagger the rest
        offs = {"strategy": 0 if not has_goals else 2, "standup": 4, "dept": 7, "oneonone": 10}
        for k, m in offs.items():
            if k not in sc:
                _set_next(k, m)
        with SessionLocal() as db:
            sc = kv_get(db, SCHED_KEY)
    for k in ["strategy", "oneonone", "standup", "dept"]:
        at = sc.get(k)
        if at and datetime.fromisoformat(at) <= now():
            return k
    return None


def recover() -> None:
    """A meeting cut off by a restart is closed as failed, not left 'live' forever."""
    with SessionLocal() as db:
        for m in db.query(Meeting).filter(Meeting.status == "live"):
            m.status, m.ended_at = "failed", now()
        db.commit()


async def run_forever() -> None:
    from app.company import engine
    recover()
    await asyncio.sleep(20)
    tick = 0
    while True:
        tick += 1
        try:
            if engine.get_state().get("running"):
                kind = _due()
                if kind:
                    _set_next(kind)
                    mid = await hold(kind)
                    if mid is None and kind == "oneonone":
                        log.info("No goal behind — 1:1 skipped")
            # keep goal numbers fresh between meetings (once a minute)
            if tick % 6 == 0:
                with SessionLocal() as db:
                    for g, prev in G.evaluate_all(db):
                        if g.status != prev:
                            emit(g.owner, "goal", f"Goal “{g.title}” is now {_status_word(g.status)} ({G.describe(g)})",
                                 ref=f"goal:{g.id}")
                    db.commit()
        except Exception:  # noqa: BLE001
            log.exception("Meeting loop failed")
        await asyncio.sleep(10)
