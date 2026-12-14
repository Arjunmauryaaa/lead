"""Live event stream: every real action in the company, as it happens.

Agents, the lead engine and the sales floor call emit(). The UI polls /api/company/events?after=<id> and
animates them (work moving between agents, the live feed). Nothing here is generated for show: an event exists
only because something actually happened (a lead saved, a task created, an email sent, a run finished).
"""
from __future__ import annotations

import asyncio
import itertools
import threading
import time
from collections import deque

_lock = threading.Lock()
_buf: deque = deque(maxlen=800)
_ids = itertools.count(1)


def emit(agent: str, kind: str, text: str, to: str = "", ref: str = "") -> None:
    """kind: start | step | delegate | report | decision | idea | deliver | insight | found | sent | received |
    payment | done | error"""
    with _lock:
        _buf.append({"id": next(_ids), "ts": time.time(), "agent": agent, "kind": kind, "text": str(text)[:400],
                     "to": to, "ref": ref})


def since(after: int = 0, limit: int = 200) -> list[dict]:
    with _lock:
        items = [e for e in _buf if e["id"] > after]
    return items[-limit:]


def last_id() -> int:
    with _lock:
        return _buf[-1]["id"] if _buf else 0


async def watch_lead_engine() -> None:
    """The lead engine (Autopilot) saves businesses all day; report each one as Ravi's (Growth) work.

    A search saves its results in a batch. Instead of one burst followed by a quiet minute, every saved business is
    reported one by one at an even pace, so the floor shows the real, continuous flow of work. Each event is a row
    that really was saved (name, category, place, WhatsApp status straight from the database).
    """
    from app.db import Lead, SessionLocal
    with SessionLocal() as db:
        top = db.query(Lead.id).order_by(Lead.id.desc()).first()
    seen = top[0] if top else 0
    pending: deque = deque()
    last_poll = 0.0
    while True:
        await asyncio.sleep(0.4 if pending else 1.0)
        try:
            if time.time() - last_poll > 4:
                last_poll = time.time()
                with SessionLocal() as db:
                    rows = db.query(Lead).filter(Lead.id > seen).order_by(Lead.id).limit(400).all()
                if rows:
                    seen = rows[-1].id
                    for l in rows:
                        where = ", ".join(x for x in (l.city, l.country) if x)
                        extra = " · WhatsApp ✓" if l.wa_status in ("confirmed", "likely") else (" · email" if l.emails else "")
                        pending.append((f"Lead engine saved {l.name} — {l.category}, {where}{extra}", f"lead:{l.id}"))
            if not pending:
                continue
            # pace: drain a batch over ~60s (the time a search takes), never slower than 1 every 2s
            gap = max(0.35, min(2.0, 60 / max(1, len(pending))))
            if len(pending) > 240:  # far behind: say so honestly rather than replaying minutes late
                n = len(pending) - 120
                for _ in range(n):
                    pending.popleft()
                emit("growth", "found", f"{n} more businesses saved to the vault", ref="leads")
            text, ref = pending.popleft()
            emit("growth", "found", text, ref=ref)
            await asyncio.sleep(gap)
        except Exception:  # noqa: BLE001
            pass
