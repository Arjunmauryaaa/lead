import asyncio
from datetime import datetime

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app import autopilot
from app.catalog import CATEGORIES
from app.company import brain, decisions, engine, sales
from app.company import goals as goals_mod
from app.company import meetings as meetings_mod
from app.company import channels as chn
from app.company.context import get_profile, save_profile, snapshot
from app.company.models import AgentRun, Approval, CompanyAgent, CTask, Goal, Idea, LedgerEntry, Meeting
from app.company.org import DEPT_COLOR
from app.db import Lead, SessionLocal, now

router = APIRouter(prefix="/api/company")
_tasks: set = set()


def _alerts_open() -> dict:
    from app.company.alerts import open_count
    with SessionLocal() as db:
        return open_count(db)


def iso(d):
    return d.isoformat() + "Z" if d else None


def agent_out(a: CompanyAgent) -> dict:
    return {"key": a.key, "name": a.name, "title": a.title, "dept": a.dept, "level": a.level,
            "reports_to": a.reports_to, "mandate": a.mandate, "cadence_min": a.cadence_min, "enabled": a.enabled,
            "status": a.status, "runs": a.runs, "last_run_at": iso(a.last_run_at), "next_run_at": iso(a.next_run_at),
            "last_summary": a.last_summary, "last_error": a.last_error, "color": DEPT_COLOR.get(a.dept, "#69707A")}


def run_out(r: AgentRun, full=False) -> dict:
    d = {"id": r.id, "agent": r.agent_key, "mode": r.mode, "summary": r.summary, "error": r.error,
         "at": iso(r.started_at), "seconds": r.seconds,
         "counts": {k: len((r.output or {}).get(k) or []) for k in ("insights", "deliverables", "tasks", "approvals", "ideas")}}
    if full:
        d["output"] = r.output
    return d


def task_out(t: CTask) -> dict:
    return {"id": t.id, "title": t.title, "detail": t.detail, "assignee": t.assignee, "created_by": t.created_by,
            "priority": t.priority, "status": t.status, "action": t.action, "result": t.result,
            "created_at": iso(t.created_at), "updated_at": iso(t.updated_at)}


def approval_out(a: Approval) -> dict:
    return {"id": a.id, "kind": a.kind, "title": a.title, "detail": a.detail, "payload": a.payload,
            "requested_by": a.requested_by, "status": a.status, "created_at": iso(a.created_at),
            "decided_at": iso(a.decided_at)}


def idea_out(i: Idea) -> dict:
    return {"id": i.id, "title": i.title, "problem": i.problem, "solution": i.solution, "customer": i.customer,
            "revenue_model": i.revenue_model, "kind": i.kind, "source": i.source, "evidence": i.evidence,
            "scores": i.scores, "total": i.total, "verdict": i.verdict, "validation": i.validation, "status": i.status,
            "created_at": iso(i.created_at)}


@router.get("")
def overview():
    with SessionLocal() as db:
        snap = snapshot(db)
        agents = [agent_out(a) for a in db.query(CompanyAgent).order_by(CompanyAgent.level, CompanyAgent.key)]
        runs = [run_out(r) for r in db.query(AgentRun).order_by(AgentRun.id.desc()).limit(30)]
        brief = db.query(AgentRun).filter(AgentRun.agent_key == "ceo").order_by(AgentRun.id.desc()).first()
        from datetime import timedelta
        from sqlalchemy import func as _f
        runs_24h = dict(db.query(AgentRun.agent_key, _f.count(AgentRun.id)).filter(
            AgentRun.started_at >= now() - timedelta(hours=24)).group_by(AgentRun.agent_key).all())
        open_tasks = dict(db.query(CTask.assignee, _f.count(CTask.id)).filter(
            CTask.status.in_(["todo", "doing", "blocked"])).group_by(CTask.assignee).all())
        ideas_today = db.query(Idea).filter(Idea.created_at >= now().replace(hour=0, minute=0, second=0)).count()
    snap["ops"].pop("autopilot", None)
    with SessionLocal() as db:
        sales_stats = sales.stats(db)
    return {"state": engine.get_state(), "llm": {"provider": brain.provider(), "ok": bool(brain.provider()) and not brain._blocked(), "error": brain.last_error().get("message", ""), **brain.budget()},
            "sales": sales_stats, "policy": sales.policy(), "channels": {k: v.get("ready") for k, v in sales.channels_status().items() if k != "floor"},
            "snapshot": snap, "agents": agents, "runs_24h": runs_24h, "open_tasks": open_tasks, "runs": runs, "ideas_today": ideas_today,
            "brief": (brief.output.get("deliverables") or [{}])[0].get("body") if brief and brief.output else None,
            "brief_at": iso(brief.started_at) if brief else None, "meeting": _live_brief(), "alerts_open": _alerts_open()}


def _live_brief():
    m = meetings_mod.live()
    if not m:
        return None
    last = m["transcript"][-1] if m["transcript"] else None
    return {k: m[k] for k in ("id", "title", "kind", "chair", "attendees", "started_at")} | \
        {"speaker": last["speaker"] if last else m["chair"], "lines": m["lines"]}


@router.get("/events")
def events_feed(after: int = 0):
    from app.company import events
    return {"items": events.since(after), "last": events.last_id()}


@router.post("/start")
def start():
    st = autopilot.get_state()
    if autopilot.plan_size(st) > 0 and not st.get("running"):
        autopilot.save_state(running=True, started_at=datetime.utcnow().isoformat(timespec="seconds"), last_error="")
    return engine.save_state(running=True, started_at=datetime.utcnow().isoformat(timespec="seconds"))


@router.post("/stop")
def stop():
    return engine.save_state(running=False)


class SpeedIn(BaseModel):
    speed: float = Field(..., ge=0.1, le=60)


@router.put("/speed")
def speed(body: SpeedIn):
    """1 = normal cadences; 10 = ten times faster (more LLM calls)."""
    return engine.save_state(speed=body.speed)


@router.post("/run-all")
async def run_all():
    async def go():
        with SessionLocal() as db:
            keys = [a.key for a in db.query(CompanyAgent).filter(CompanyAgent.enabled.is_(True))
                    .order_by(CompanyAgent.level.desc())]  # staff first, CEO reads their reports last
        for k in keys:
            await engine.run_agent(k)
    t = asyncio.create_task(go())
    _tasks.add(t)
    t.add_done_callback(_tasks.discard)
    return {"queued": True}


@router.get("/profile")
def profile():
    with SessionLocal() as db:
        return get_profile(db)


class ProfileIn(BaseModel):
    name: str | None = Field(None, max_length=120)
    mission: str | None = Field(None, max_length=500)
    offer: str | None = Field(None, max_length=500)
    market: str | None = Field(None, max_length=300)
    currency: str | None = Field(None, max_length=8)
    starting_cash: float | None = Field(None, ge=0)
    avg_deal: float | None = Field(None, ge=0)
    monthly_retainer: float | None = Field(None, ge=0)
    goal: str | None = Field(None, max_length=300)
    founder_hours_per_day: int | None = Field(None, ge=1, le=16)


@router.put("/profile")
def put_profile(body: ProfileIn):
    with SessionLocal() as db:
        return save_profile(db, {**{k: v for k, v in body.model_dump().items() if v is not None}, "setup_done": True})


# ── agents ──

@router.get("/agents/{key}")
def agent(key: str):
    with SessionLocal() as db:
        a = db.get(CompanyAgent, key)
        if not a:
            raise HTTPException(404, "Agent not found")
        return {**agent_out(a),
                "runs": [run_out(r, True) for r in db.query(AgentRun).filter(AgentRun.agent_key == key)
                         .order_by(AgentRun.id.desc()).limit(12)],
                "tasks": [task_out(t) for t in db.query(CTask).filter(CTask.assignee == key)
                          .order_by(CTask.id.desc()).limit(30)],
                "reports": [agent_out(x) for x in db.query(CompanyAgent).filter(CompanyAgent.reports_to == key)]}


@router.post("/agents/{key}/run")
async def run_agent(key: str):
    with SessionLocal() as db:
        if not db.get(CompanyAgent, key):
            raise HTTPException(404, "Agent not found")
    return await engine.run_agent(key)


class AgentIn(BaseModel):
    enabled: bool | None = None
    cadence_min: int | None = Field(None, ge=1, le=1440)


@router.put("/agents/{key}")
def put_agent(key: str, body: AgentIn):
    with SessionLocal() as db:
        a = db.get(CompanyAgent, key)
        if not a:
            raise HTTPException(404, "Agent not found")
        if body.enabled is not None:
            a.enabled = body.enabled
        if body.cadence_min is not None:
            a.cadence_min = body.cadence_min
            a.next_run_at = now()
        db.commit()
        return agent_out(a)


@router.get("/runs/{run_id}")
def run(run_id: int):
    with SessionLocal() as db:
        r = db.get(AgentRun, run_id)
        if not r:
            raise HTTPException(404, "Run not found")
        return run_out(r, True)


# ── tasks ──

@router.get("/tasks")
def tasks(status: str | None = None, assignee: str | None = None, limit: int = 300):
    with SessionLocal() as db:
        q = db.query(CTask)
        if status:
            q = q.filter(CTask.status.in_(status.split(",")))
        if assignee:
            q = q.filter(CTask.assignee == assignee)
        return [task_out(t) for t in q.order_by(CTask.id.desc()).limit(min(limit, 1000))]


class TaskIn(BaseModel):
    title: str = Field(..., min_length=3, max_length=300)
    detail: str = Field("", max_length=4000)
    assignee: str
    priority: str = "medium"


@router.post("/tasks")
def new_task(body: TaskIn):
    with SessionLocal() as db:
        if not db.get(CompanyAgent, body.assignee):
            raise HTTPException(400, "Unknown agent")
        t = CTask(title=body.title, detail=body.detail, assignee=body.assignee, created_by="founder",
                  priority=body.priority if body.priority in ("high", "medium", "low") else "medium",
                  dedupe=f"founder:{datetime.utcnow().timestamp()}")
        db.add(t)
        a = db.get(CompanyAgent, body.assignee)
        a.next_run_at = now()  # pick it up on the next tick
        db.commit()
        return task_out(t)


class TaskPatch(BaseModel):
    status: str | None = None
    priority: str | None = None


@router.put("/tasks/{task_id}")
def put_task(task_id: int, body: TaskPatch):
    with SessionLocal() as db:
        t = db.get(CTask, task_id)
        if not t:
            raise HTTPException(404, "Task not found")
        if body.status in ("todo", "doing", "done", "blocked"):
            t.status = body.status
        if body.priority in ("high", "medium", "low"):
            t.priority = body.priority
        db.commit()
        return task_out(t)


# ── approvals ──

@router.get("/approvals")
def approvals(status: str = "pending", kind: str | None = None, limit: int = 200):
    with SessionLocal() as db:
        q = db.query(Approval).filter(Approval.status.in_(status.split(",")))
        if kind:
            q = q.filter(Approval.kind == kind)
        rows = q.order_by(Approval.id.desc()).limit(min(limit, 500)).all()
        kinds = {}
        for (k,) in db.query(Approval.kind).filter(Approval.status == "pending"):
            kinds[k] = kinds.get(k, 0) + 1
        return {"items": [approval_out(a) for a in rows], "pending_by_kind": kinds}


class DecideIn(BaseModel):
    decision: str  # approved | rejected
    message: str | None = Field(None, max_length=4000)


@router.post("/approvals/{aid}/decide")
def decide(aid: int, body: DecideIn):
    if body.decision not in ("approved", "rejected"):
        raise HTTPException(400, "decision must be approved or rejected")
    with SessionLocal() as db:
        a = db.get(Approval, aid)
        if not a:
            raise HTTPException(404, "Not found")
        decisions.apply(db, a, body.decision, body.message)
        db.commit()
        return approval_out(a)


# ── ideas ──

@router.get("/ideas")
def ideas(verdict: str | None = None, limit: int = 200):
    with SessionLocal() as db:
        q = db.query(Idea)
        if verdict:
            q = q.filter(Idea.verdict.in_(verdict.split(",")))
        return [idea_out(i) for i in q.order_by(Idea.total.desc(), Idea.id.desc()).limit(min(limit, 1000))]


class IdeaPatch(BaseModel):
    status: str


@router.put("/ideas/{iid}")
def put_idea(iid: int, body: IdeaPatch):
    if body.status not in ("new", "validating", "approved", "rejected", "shipped"):
        raise HTTPException(400, "bad status")
    with SessionLocal() as db:
        i = db.get(Idea, iid)
        if not i:
            raise HTTPException(404, "Not found")
        i.status = body.status
        db.commit()
        return idea_out(i)


# ── ledger ──

@router.get("/ledger")
def ledger():
    with SessionLocal() as db:
        return [{"id": e.id, "date": iso(e.date), "kind": e.kind, "category": e.category, "amount": e.amount,
                 "recurring": e.recurring, "note": e.note, "lead_id": e.lead_id}
                for e in db.query(LedgerEntry).order_by(LedgerEntry.date.desc()).limit(500)]


class LedgerIn(BaseModel):
    kind: str
    amount: float = Field(..., gt=0, le=1e12)
    category: str = Field("", max_length=60)
    note: str = Field("", max_length=300)
    recurring: bool = False
    date: datetime | None = None


@router.post("/ledger")
def add_ledger(body: LedgerIn):
    if body.kind not in ("income", "expense"):
        raise HTTPException(400, "kind must be income or expense")
    with SessionLocal() as db:
        e = LedgerEntry(kind=body.kind, amount=body.amount, category=body.category.strip(), note=body.note,
                        recurring=body.recurring, date=(body.date.replace(tzinfo=None) if body.date else now()))
        db.add(e)
        db.commit()
        return {"id": e.id}


@router.delete("/ledger/{eid}")
def del_ledger(eid: int):
    with SessionLocal() as db:
        e = db.get(LedgerEntry, eid)
        if e:
            db.delete(e)
            db.commit()
        return {"ok": True}


# ── sales floor ──

def conv_out(c, lead=None, last=None) -> dict:
    return {"id": c.id, "lead_id": c.lead_id, "lead": lead.name if lead else "", "category": lead.category if lead else "",
            "location": ", ".join(x for x in [lead.city, lead.country] if x) if lead else "",
            "channel": c.channel, "address": c.address, "stage": c.stage, "followups": c.followups,
            "payment_url": c.payment_url, "amount": c.amount, "last_out_at": iso(c.last_out_at),
            "last_in_at": iso(c.last_in_at), "next_followup_at": iso(c.next_followup_at), "created_at": iso(c.created_at),
            "updated_at": iso(c.updated_at),
            "last": {"direction": last.direction, "body": last.body[:240], "at": iso(last.created_at),
                     "status": last.status} if last else None}


@router.get("/sales")
def sales_overview():
    with SessionLocal() as db:
        return {"stats": sales.stats(db), "policy": sales.policy(), "channels": sales.channels_status(),
                "running": engine.get_state().get("running", False)}


@router.get("/sales/conversations")
def conversations(stage: str | None = None, limit: int = 200):
    from app.company.models import Conversation, Message
    with SessionLocal() as db:
        q = db.query(Conversation)
        if stage:
            q = q.filter(Conversation.stage.in_(stage.split(",")))
        rows = q.order_by(Conversation.updated_at.desc()).limit(min(limit, 500)).all()
        leads = {l.id: l for l in db.query(Lead).filter(Lead.id.in_([c.lead_id for c in rows] or [0]))}
        out = []
        for c in rows:
            last = db.query(Message).filter(Message.conv_id == c.id).order_by(Message.id.desc()).first()
            out.append(conv_out(c, leads.get(c.lead_id), last))
        return out


@router.get("/sales/conversations/{cid}")
def conversation(cid: int):
    from app.company.models import Conversation, Message
    with SessionLocal() as db:
        c = db.get(Conversation, cid)
        if not c:
            raise HTTPException(404, "Not found")
        msgs = db.query(Message).filter(Message.conv_id == cid).order_by(Message.id).all()
        return {**conv_out(c, db.get(Lead, c.lead_id)),
                "messages": [{"id": m.id, "direction": m.direction, "body": m.body, "kind": m.kind, "status": m.status,
                              "error": m.error, "at": iso(m.created_at)} for m in msgs]}


class PolicyIn(BaseModel):
    mode: str | None = None
    outreach: bool | None = None
    email_daily_cap: int | None = Field(None, ge=0, le=500)
    whatsapp_daily_cap: int | None = Field(None, ge=0, le=250)
    hours_start: int | None = Field(None, ge=0, le=23)
    hours_end: int | None = Field(None, ge=1, le=24)
    weekdays_only: bool | None = None
    followup_days: int | None = Field(None, ge=1, le=30)
    max_followups: int | None = Field(None, ge=0, le=5)
    auto_payment_links: bool | None = None
    min_score: int | None = Field(None, ge=0, le=100)


@router.put("/sales/policy")
def put_policy(body: PolicyIn):
    ch = {k: v for k, v in body.model_dump().items() if v is not None}
    if "mode" in ch and ch["mode"] not in ("autonomous", "approval"):
        raise HTTPException(400, "mode must be autonomous or approval")
    return sales.save_policy(**ch)


@router.post("/sales/test/{channel}")
async def test_channel(channel: str):
    return await asyncio.to_thread(chn.test_channel, channel)


@router.post("/sales/run")
async def sales_run():
    if not (chn.email_ready() or chn.whatsapp_ready() or chn.stripe_ready()):  # noqa: SIM102
        raise HTTPException(400, "Connect at least one channel (email, WhatsApp or Stripe) first.")
    return await asyncio.to_thread(sales.run_once)


# ── webhooks (WhatsApp / Stripe) ──

hooks = APIRouter(prefix="/api/hooks")


@hooks.get("/whatsapp")
def wa_verify(request: Request):
    q = request.query_params
    if q.get("hub.mode") == "subscribe" and q.get("hub.verify_token") == chn.s.wa_verify_token:
        return Response(q.get("hub.challenge", ""), media_type="text/plain")
    raise HTTPException(403, "bad verify token")


async def _inbound(items):
    def work():
        with SessionLocal() as db:
            for m in items:
                if m["body"]:
                    sales.handle_inbound(db, "whatsapp", m["from"], m["body"], m["id"])
    await asyncio.to_thread(work)


@hooks.post("/whatsapp")
async def wa_cloud(request: Request):
    await _inbound(chn.parse_cloud_webhook(await request.json()))
    return {"ok": True}


@hooks.post("/waha")
async def wa_waha(request: Request):
    await _inbound(chn.parse_waha_webhook(await request.json()))
    return {"ok": True}


@hooks.post("/stripe")
async def stripe_hook(request: Request):
    raw = await request.body()
    if not chn.verify_stripe_signature(raw, request.headers.get("stripe-signature", "")):
        raise HTTPException(400, "bad signature")
    import json as _json
    ev = _json.loads(raw)
    obj = (ev.get("data") or {}).get("object") or {}
    if ev.get("type", "").startswith(("checkout.session.", "invoice.", "customer.subscription.")):
        site_id = (obj.get("metadata") or {}).get("site_id") or \
                  ((obj.get("subscription_details") or {}).get("metadata") or {}).get("site_id")
        sub_id = obj.get("subscription") or (obj.get("id") if ev["type"].startswith("customer.subscription.") else None)

        def sync():
            from app.company import clients
            from app.company.models import Site
            with SessionLocal() as db:
                site = (db.get(Site, int(site_id)) if site_id and str(site_id).isdigit() else None) or \
                       (db.query(Site).filter(Site.pay_ref == sub_id).first() if sub_id else None)
                if site:
                    clients.sync_site(db, site)
        if site_id or sub_id:
            await asyncio.to_thread(sync)
    if ev.get("type") == "checkout.session.completed" and not (obj.get("metadata") or {}).get("site_id"):
        sess = ev["data"]["object"]
        conv_id = (sess.get("metadata") or {}).get("conv_id")

        def work():
            from app.company.models import Conversation
            with SessionLocal() as db:
                c = db.query(Conversation).filter(Conversation.payment_link_id == sess.get("payment_link")).first() \
                    or (db.get(Conversation, int(conv_id)) if conv_id else None)
                if c and sess.get("payment_status") == "paid":
                    sales.record_payment(db, c, (sess.get("amount_total") or 0) / 100,
                                         chn.stripe_fee(sess.get("payment_intent") or ""), sess["id"],
                                         (sess.get("currency") or "usd").upper())
        await asyncio.to_thread(work)
    return {"ok": True}


# ───────────────────────── meetings & goals ─────────────────────────

@router.get("/meetings")
def meetings(limit: int = 40):
    with SessionLocal() as db:
        rows = db.query(Meeting).order_by(Meeting.id.desc()).limit(min(200, limit)).all()
        items = [meetings_mod.out(m, full=False) for m in rows]
    return {"items": items, "live": meetings_mod.live(), "schedule": meetings_mod.schedule()}


@router.get("/meetings/{mid}")
def meeting(mid: int):
    with SessionLocal() as db:
        m = db.get(Meeting, mid)
        if not m:
            raise HTTPException(404, "Meeting not found")
        return meetings_mod.out(m)


class CallIn(BaseModel):
    kind: str = Field(..., pattern="^(strategy|standup|dept|oneonone)$")


@router.post("/meetings/call")
async def call_meeting(body: CallIn):
    if meetings_mod.live():
        raise HTTPException(409, "A meeting is already in progress")
    meetings_mod._set_next(body.kind)
    t = asyncio.create_task(meetings_mod.hold(body.kind))
    _tasks.add(t)
    t.add_done_callback(_tasks.discard)
    return {"queued": True}


@router.get("/goals")
def goals():
    with SessionLocal() as db:
        rows = db.query(Goal).order_by(Goal.id.desc()).limit(300).all()
        ids = {s.get("task_id") for g in rows for s in (g.plan or []) if s.get("task_id")}
        tasks = {t.id: {"status": t.status, "result": (t.result or "")[:300]} for t in
                 db.query(CTask).filter(CTask.id.in_(ids))} if ids else {}
        items = []
        for g in rows:
            d = goals_mod.out(g)
            d["plan"] = [{**s, **({"task": tasks.get(s.get("task_id"))} if s.get("task_id") else {})} for s in d["plan"]]
            items.append(d)
    return {"items": items}


# ───────────────────────── money machine ─────────────────────────

from app.company import clients as clients_mod  # noqa: E402
from app.company import deliverability as dlv  # noqa: E402
from app.company import revenue as revenue_mod  # noqa: E402
from app.company import sitebuilder  # noqa: E402
from app.company.models import Alert, Site  # noqa: E402


def site_out(x: Site, lead: Lead | None) -> dict:
    c = x.content or {}
    return {"id": x.id, "slug": x.slug, "kind": x.kind, "status": x.status, "ai": x.ai, "theme": x.theme,
            "lead_id": x.lead_id, "name": lead.name if lead else c.get("name"), "city": c.get("city"),
            "country": c.get("country"), "category": c.get("category"), "photos": len(c.get("images") or []),
            "weak_points": c.get("weak_points") or [], "setup_fee": x.setup_fee, "monthly": x.monthly,
            "currency": x.currency, "views": x.views, "claim_clicks": x.claim_clicks, "sub_status": x.sub_status,
            "first_view_at": iso(x.first_view_at), "last_view_at": iso(x.last_view_at), "paid_at": iso(x.paid_at),
            "live_at": iso(x.live_at), "created_at": iso(x.created_at), "changes": (x.changes or [])[-10:],
            "url": f"/s/{x.slug}", "public_url": sitebuilder.public_url(x)}


@router.get("/money")
def money_overview():
    with SessionLocal() as db:
        return revenue_mod.overview(db)


@router.get("/sites")
def sites_list(status: str = "", limit: int = 200):
    from app.company.models import Conversation
    with SessionLocal() as db:
        q = db.query(Site)
        if status:
            q = q.filter(Site.status.in_(status.split(",")))
        rows = q.order_by(Site.id.desc()).limit(min(limit, 500)).all()
        leads = {l.id: l for l in db.query(Lead).filter(Lead.id.in_([r.lead_id for r in rows]))} if rows else {}
        sent = {i for (i,) in db.query(Conversation.site_id).filter(Conversation.site_id.in_([r.id for r in rows]))} if rows else set()
        return {"items": [{**site_out(r, leads.get(r.lead_id)), "sent": r.id in sent} for r in rows]}


class BuildIn(BaseModel):
    lead_id: int | None = None
    count: int = Field(3, ge=1, le=10)


@router.post("/sites/build")
async def sites_build(body: BuildIn):
    if body.lead_id:
        return await asyncio.to_thread(sitebuilder.build_now, body.lead_id)

    def work():
        with SessionLocal() as db:
            return sitebuilder.step_build(db, sitebuilder.demo_buffer(db) + body.count, per_tick=body.count)
    return {"built": await asyncio.to_thread(work)}


@router.post("/sites/{sid}/sync")
async def site_sync(sid: int):
    def work():
        with SessionLocal() as db:
            x = db.get(Site, sid)
            if not x:
                raise HTTPException(404, "Site not found")
            return clients_mod.sync_site(db, x)
    try:
        return {"changed": await asyncio.to_thread(work)}
    except chn.ChannelError as e:
        raise HTTPException(400, str(e)) from e


@router.post("/alerts/{aid}/done")
def alert_done(aid: int):
    with SessionLocal() as db:
        a = db.get(Alert, aid)
        if not a:
            raise HTTPException(404, "Alert not found")
        a.status, a.resolved_at = "done", now()
        db.commit()
        return {"ok": True}


@router.post("/alerts/test")
async def alert_test():
    from app.company.alerts import push
    sent = await asyncio.to_thread(push, "Test alert", "Your money machine can reach you here. ✓", "info")
    if not sent:
        raise HTTPException(400, "No alert channel configured (TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID, or OWNER_EMAIL).")
    return {"sent": sent}


@router.post("/deliverability/check")
async def dlv_check():
    def work():
        with SessionLocal() as db:
            return dlv.refresh_domain(db)
    return await asyncio.to_thread(work)


@router.post("/deliverability/resume")
def dlv_resume():
    with SessionLocal() as db:
        return dlv.resume(db)


# ───────────────────────── public: the websites themselves ─────────────────────────

from fastapi.responses import HTMLResponse, RedirectResponse  # noqa: E402

public = APIRouter(prefix="/s", include_in_schema=False)
import re as _re  # noqa: E402

BOT_UA = _re.compile(r"bot|crawl|spider|preview|scanner|monitor|curl|python|wget|headless|proofpoint|"
                                  r"mimecast|barracuda|safelinks|urlscan|facebookexternalhit|slack|whatsapp|telegram", _re.I)


def _site(db, slug: str) -> Site:
    x = db.query(Site).filter(Site.slug == slug).first()
    if not x:
        raise HTTPException(404, "Not found")
    return x


@public.get("/{slug}", response_class=HTMLResponse)
def site_page(slug: str, request: Request, internal: int = 0):
    with SessionLocal() as db:
        x = _site(db, slug)
        lead = db.get(Lead, x.lead_id)
        if x.status == "cancelled":
            return HTMLResponse(sitebuilder.page("This website is no longer online", "<p>Thanks for visiting.</p>"), 410)
        if x.status == "paused":
            return HTMLResponse(sitebuilder.page("Temporarily unavailable", "<p>This website will be back shortly.</p>"), 503)
        ua = request.headers.get("user-agent", "")
        if not internal and ua and not BOT_UA.search(ua):
            x.views += 1
            x.last_view_at = now()
            if not x.first_view_at:
                x.first_view_at = now()
                if x.status in ("demo", "claimed"):
                    from app.company.events import emit
                    emit("sdr", "received", f"{lead.name if lead else slug} opened their website preview 👀", ref=f"site:{x.id}")
            db.commit()
        return HTMLResponse(sitebuilder.render(x, lead, internal=bool(internal)))


@public.get("/{slug}/claim")
async def site_claim(slug: str, internal: int = 0):
    def work():
        with SessionLocal() as db:
            x = _site(db, slug)
            lead = db.get(Lead, x.lead_id)
            name = lead.name if lead else slug
            if x.status == "live":
                return RedirectResponse(f"/s/{slug}", 303)
            from app.company import payments as pay_mod
            if not pay_mod.pick(x.currency):
                return HTMLResponse(sitebuilder.page("Almost there!", f"<p>Reply to our email and we'll make the website "
                                                     f"live for {sitebuilder.E(name)} today.</p><p><a href='/s/{slug}'>← Back to the preview</a></p>"))
            if not internal:
                x.claim_clicks += 1
                if x.status == "demo":
                    x.status = "claimed"
                db.commit()
                from app.company.events import emit
                emit("cro", "received", f"{name} clicked “Make it mine” — checkout opened 🔥", ref=f"site:{x.id}")
            try:
                return RedirectResponse(clients_mod.claim_link(db, x), 303)
            except chn.ChannelError:
                return HTMLResponse(sitebuilder.page("Almost there!", "<p>Our checkout is busy for a moment — please "
                                                     "try again in a minute, or simply reply to our email.</p>"), 503)
    return await asyncio.to_thread(work)


@public.get("/{slug}/thanks", response_class=HTMLResponse)
async def site_thanks(slug: str):
    def work():
        with SessionLocal() as db:
            x = _site(db, slug)
            try:
                clients_mod.sync_site(db, x)
            except chn.ChannelError:
                pass
            return x.status
    st = await asyncio.to_thread(work)
    return HTMLResponse(sitebuilder.page("Thank you — you're all set! 🎉",
                                         f"<p>{'Your website is live now' if st == 'live' else 'Your payment is being confirmed — your website goes live in a minute or two'}.</p>"
                                         f"<p><a href='/s/{slug}'>See your website →</a></p><p>Want changes? Just reply to our email.</p>"))


# ───────────────────────── sell online: studio orders, gig kit, subscribers ─────────────────────────

from fastapi.responses import Response as _Resp  # noqa: E402

from app.company import payments as pay_mod  # noqa: E402
from app.company import saas as saas_mod  # noqa: E402
from app.company import studio as studio_mod  # noqa: E402
from app.company.models import Account, Order  # noqa: E402
from app.tunnel import public_base as _public_base  # noqa: E402


class OrderIn(BaseModel):
    business: str = Field(min_length=3, max_length=500)
    channel: str = Field("direct", pattern="^(fiverr|upwork|instagram|whatsapp|direct|inbound)$")
    client_name: str = Field("", max_length=200)
    client_email: str = Field("", max_length=200)
    amount: float = Field(0, ge=0, le=100000)
    monthly: float = Field(0, ge=0, le=10000)
    currency: str = Field("USD", pattern="^(USD|INR|EUR|GBP|AUD)$")
    notes: str = Field("", max_length=2000)


@router.post("/studio/orders")
async def studio_create(body: OrderIn):
    try:
        return await studio_mod.create_order(body.business, channel=body.channel, client_name=body.client_name,
                                             client_email=body.client_email, amount=body.amount, monthly=body.monthly,
                                             currency=body.currency, notes=body.notes)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.get("/studio/orders")
def studio_orders():
    with SessionLocal() as db:
        return {"items": [studio_mod.order_out(db, o) for o in db.query(Order).order_by(Order.id.desc()).limit(200)]}


@router.post("/studio/orders/{oid}/link")
async def studio_link(oid: int):
    try:
        return await asyncio.to_thread(studio_mod.payment_link, oid)
    except chn.ChannelError as e:
        raise HTTPException(400, str(e)) from e


class PaidIn(BaseModel):
    amount: float | None = Field(None, ge=0, le=100000)


@router.post("/studio/orders/{oid}/paid")
def studio_paid(oid: int, body: PaidIn):
    return studio_mod.mark_paid(oid, body.amount)


@router.post("/studio/orders/{oid}/cancel")
def studio_cancel(oid: int):
    with SessionLocal() as db:
        o = db.get(Order, oid)
        if not o:
            raise HTTPException(404, "Order not found")
        o.status = "cancelled"
        db.commit()
        return studio_mod.order_out(db, o)


@router.get("/studio/sites/{sid}/zip")
def studio_zip(sid: int):
    name, data = studio_mod.zip_site(sid)
    return _Resp(data, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}"'})


class ChangeIn(BaseModel):
    text: str = Field(min_length=2, max_length=3000)


@router.post("/sites/{sid}/change")
async def site_change(sid: int, body: ChangeIn):
    def work():
        with SessionLocal() as db:
            site = db.get(Site, sid)
            if not site:
                raise HTTPException(404, "Site not found")
            ai = clients_mod.ai_patch(db, site, body.text)
            patch = (ai or {}).get("patch") or clients_mod.rules_patch(body.text)
            changed = clients_mod.apply_patch(site, patch if isinstance(patch, dict) else {})
            site.changes = [*(site.changes or []), {"at": now().isoformat(), "request": body.text[:500],
                                                    "result": ", ".join(changed) or "nothing recognised"}][-50:]
            db.commit()
            return {"changed": changed, "hint": "" if changed else "Try lines like “Headline: …”, “About: …”, “Phone: …”, "
                    "“Hours: …”, “Address: …”, “Button: …” or paste photo links (https://…jpg)."}
    return await asyncio.to_thread(work)


@router.get("/studio/kit")
def studio_kit():
    return studio_mod.gig_kit(chn.s.agency_name)


@router.get("/sell")
def sell_overview():
    from app.company.models import Conversation
    with SessionLocal() as db:
        inbound = db.query(Conversation).filter(Conversation.variant == "angle:inbound").count()
        return {"payments": {p: pay_mod.ready(p) for p in ("razorpay", "paypal", "stripe")},
                "saas": saas_mod.overview(db), "inbound_requests": inbound,
                "public_base_url": _public_base(),
                "plans": saas_mod.PLANS, "trial": saas_mod.TRIAL}


@router.post("/payments/test/{provider}")
async def payments_test(provider: str):
    return await asyncio.to_thread(pay_mod.test, provider)


@hooks.post("/razorpay")
async def razorpay_hook(request: Request):
    raw = await request.body()
    if not pay_mod.verify_razorpay(raw, request.headers.get("x-razorpay-signature", "")):
        raise HTTPException(400, "bad signature")
    import json as _json
    ev = _json.loads(raw)
    ent = ((ev.get("payload") or {}).get("subscription") or {}).get("entity") or {}
    ref = (ent.get("notes") or {}).get("ref", "")

    def sync():
        with SessionLocal() as db:
            if ref.startswith("site:"):
                site = db.get(Site, int(ref.split(":")[1]))
                if site:
                    clients_mod.sync_site(db, site)
            elif ref.startswith("acct:"):
                acc = db.get(Account, int(ref.split(":")[1]))
                if acc:
                    saas_mod.sync_account(db, acc)
            else:
                studio_mod.sync_orders(db)
    await asyncio.to_thread(sync)
    return {"ok": True}
