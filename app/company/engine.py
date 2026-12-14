"""Runs the org: each agent wakes on its cadence, does its routine, clears its task queue, reports up."""
import asyncio
import logging
import time
from datetime import timedelta

from app.company import agents as A
from app.company import brain
from app.company.events import emit
from app.company.models import AgentRun, CompanyAgent, CTask
from app.company.org import ORG
from app.db import SessionLocal, kv_get, kv_set, now

log = logging.getLogger("leadatlas.company")
STATE_KEY = "company_state"
DEFAULT_SPEED = 15.0  # 24/7 always-on: a 60-min cadence runs every 4 min, nobody sits idle for an hour
_lock = asyncio.Lock()


def seed() -> None:
    with SessionLocal() as db:
        have = {a.key: a for a in db.query(CompanyAgent)}
        for i, (key, name, title, dept, level, boss, cadence, mandate) in enumerate(ORG):
            a = have.get(key)
            if a is None:
                db.add(CompanyAgent(key=key, name=name, title=title, dept=dept, level=level, reports_to=boss,
                                    mandate=mandate, cadence_min=cadence, next_run_at=now() + timedelta(seconds=5 + i * 3)))
            else:
                a.name, a.title, a.dept, a.level, a.reports_to, a.mandate = name, title, dept, level, boss, mandate
                if a.status == "working":
                    a.status = "idle"
        db.commit()


def get_state() -> dict:
    with SessionLocal() as db:
        return {"running": False, "speed": DEFAULT_SPEED, **kv_get(db, STATE_KEY)}


def save_state(**kw) -> dict:
    with SessionLocal() as db:
        st = {"running": False, "speed": DEFAULT_SPEED, **kv_get(db, STATE_KEY), **kw}
        kv_set(db, STATE_KEY, st)
        if "speed" in kw:  # apply the new pace now, not after everyone's old (long) wait
            sp = max(0.05, float(st["speed"] or 1))
            for a in db.query(CompanyAgent):
                soon = now() + timedelta(minutes=interval_min(a.cadence_min, sp))
                if a.next_run_at is None or a.next_run_at > soon:
                    a.next_run_at = soon
            db.commit()
        return st


def interval_min(cadence: float, speed: float) -> float:
    return max(1.0, cadence / max(0.05, speed))


def run_agent_sync(key: str) -> dict:
    t0 = time.time()
    with SessionLocal() as db:
        agent = db.get(CompanyAgent, key)
        if not agent:
            raise ValueError("Unknown agent")
        agent.status = "working"
        db.commit()
        emit(key, "start", f"Started work ({'AI' if A.brain.available() else 'rules'} mode)")
        c = A.Ctx(db, agent)
        sn = c.snap
        emit(key, "step", f"Read company data: {sn['pipeline']['total']:,} leads, "
             f"{sum(sn['ops']['tasks'].values()) if sn['ops']['tasks'] else 0} tasks, cash {sn['finance']['cash']:,.0f} "
             f"{sn['finance']['currency']}")
        mode, err = "rules", ""
        try:
            # 1) tasks with a built-in action for this agent (content gets one run per market)
            queue = db.query(CTask).filter(CTask.assignee == key, CTask.status.in_(["todo", "doing"])) \
                .order_by((CTask.priority == "high").desc(), CTask.id).limit(8).all()
            ran_main = False
            if queue:
                emit(key, "step", f"Picked up {len(queue)} task(s): " + "; ".join(t.title for t in queue[:3]))
            for t in queue:
                owner = A.ACTIONS.get(t.action)
                if owner == key and t.action == "content.posts":
                    A.r_content(c, t.title.removeprefix("Content for ").strip())
                    t.status, t.result = "done", c.summary
                    ran_main = True
            # 2) the agent's own routine
            if not ran_main or key != "content":
                A.ROUTINES[key](c)
            for t in queue:
                if t.status in ("done", "blocked"):
                    continue
                if A.ACTIONS.get(t.action) == key:
                    t.status, t.result = "done", c.summary
                elif not t.action:
                    if A.do_free_task(c, t):
                        mode = "ai"
            # 3) AI thinking pass (management + analysis roles)
            if key in ("ceo", "coo", "cfo", "cmo", "cro", "cto", "ba", "growth") and A.think(c):
                mode = "ai"
            if key in ("sdr", "rnd", "qa", "content") and brain.available():
                mode = "ai"
        except Exception as e:  # noqa: BLE001
            log.exception("Agent %s failed", key)
            db.rollback()
            agent = db.get(CompanyAgent, key)
            err = str(e)[:500]
        secs = round(time.time() - t0, 2)
        out = {"insights": c.insights, "deliverables": c.deliverables, "tasks": c.tasks, "approvals": c.approvals,
               "ideas": c.ideas, "metrics": c.metrics}
        run = AgentRun(agent_key=key, mode=mode, summary=c.summary if not err else f"Failed: {err}", output=out,
                       error=err, seconds=secs)
        db.add(run)
        if err:
            emit(key, "error", f"Run failed: {err}")
        else:
            emit(key, "report", run.summary, to=agent.reports_to or "founder")
        speed = max(0.05, float(get_state().get("speed") or 1))
        agent.status = "error" if err else "idle"
        agent.last_error, agent.runs = err, (agent.runs or 0) + 1
        agent.last_run_at = now()
        agent.next_run_at = now() + timedelta(minutes=interval_min(agent.cadence_min, speed))
        agent.last_summary = run.summary
        db.commit()
        return {"run_id": run.id, "summary": run.summary, "mode": mode, "seconds": secs, "error": err}


async def run_agent(key: str) -> dict:
    async with _lock:  # one agent at a time: SQLite + coherent reads
        return await asyncio.to_thread(run_agent_sync, key)


async def run_forever() -> None:
    seed()
    while True:
        await asyncio.sleep(15)
        try:
            if not get_state()["running"]:
                continue
            with SessionLocal() as db:
                due = [a.key for a in db.query(CompanyAgent).filter(CompanyAgent.enabled.is_(True))
                       .filter((CompanyAgent.next_run_at.is_(None)) | (CompanyAgent.next_run_at <= now()))
                       .order_by(CompanyAgent.level, CompanyAgent.next_run_at)]
            for key in due:
                if not get_state()["running"]:
                    break
                res = await run_agent(key)
                log.info("Agent %s: %s", key, res["summary"][:140])
        except Exception:  # noqa: BLE001
            log.exception("Company loop failed")
