"""24/7 autopilot: sweeps every selected category across every selected city, forever.

State lives in the database (kv 'autopilot'), so it survives restarts and resumes where it stopped.
"""
import asyncio
import logging
from datetime import datetime

from app.catalog import CATEGORIES, CITIES
from app.db import SessionLocal, kv_get, kv_set
from app.pipeline import create_job, run_search


def _emit(*a, **kw) -> None:
    try:
        from app.company.events import emit
        emit(*a, **kw)
    except Exception:  # noqa: BLE001 — the live feed must never break the lead engine
        pass

log = logging.getLogger("autopilot")
KEY = "autopilot"

DEFAULT = {
    "running": False,
    "categories": list(CATEGORIES.keys()),
    "regions": sorted({r for _, _, r in CITIES}),
    "countries": [],             # optional: restrict to these countries (empty = all in selected regions)
    "custom_locations": [],      # extra "City, Country" strings
    "sources": ["maps", "web"],
    "per_target": 120,
    "pause_seconds": 20,
    "cursor": 0,
    "cycles": 0,
    "runs": 0,
    "found": 0,
    "new": 0,
    "current": None,
    "last": None,
    "last_error": "",
    "started_at": None,
}


def get_state() -> dict:
    with SessionLocal() as db:
        return {**DEFAULT, **kv_get(db, KEY)}


def save_state(**changes) -> dict:
    with SessionLocal() as db:
        st = {**DEFAULT, **kv_get(db, KEY), **changes}
        kv_set(db, KEY, st)
        return st


def _interleave(cities: list[tuple[str, str, str]]) -> list[tuple[str, str, str]]:
    """Round-robin across regions so the sweep moves around the world, not one country at a time."""
    by_region: dict[str, list] = {}
    for c in cities:
        by_region.setdefault(c[2], []).append(c)
    out, lists = [], list(by_region.values())
    while any(lists):
        for lst in lists:
            if lst:
                out.append(lst.pop(0))
    return out


def targets(st: dict) -> list[tuple[str, str]]:
    """All (category_key, location) pairs in sweep order: each category goes round the world, then the next."""
    cities = [c for c in CITIES if c[2] in st["regions"] and (not st["countries"] or c[1] in st["countries"])]
    locs = [f"{c}, {country}" for c, country, _ in _interleave(cities)] + list(st["custom_locations"])
    cats = [c for c in st["categories"] if c in CATEGORIES] or list(CATEGORIES)
    return [(cat, loc) for cat in cats for loc in locs]


def plan_size(st: dict | None = None) -> int:
    return len(targets(st or get_state()))


async def run_forever() -> None:
    log.info("Autopilot loop ready")
    while True:
        st = get_state()
        if not st["running"]:
            await asyncio.sleep(3)
            continue
        plan = targets(st)
        if not plan:
            save_state(running=False, last_error="Nothing selected — pick at least one region and category.")
            continue
        idx = st["cursor"] % len(plan)
        cat, loc = plan[idx]
        label = CATEGORIES[cat][0]
        job_id = create_job(label, loc, st["sources"], kind="autopilot")
        save_state(current={"category": label, "location": loc, "job_id": job_id, "index": idx + 1,
                            "total": len(plan), "started": datetime.utcnow().isoformat(timespec="seconds")})
        _emit("growth", "step", f"Lead engine searching {label} in {loc} (target {idx + 1}/{len(plan)})", ref=f"job:{job_id}")
        try:
            res = await run_search(job_id, cat, loc, st["sources"], limit=st["per_target"])
            err = ""
            _emit("growth", "deliver", f"Search done: {label} in {loc} — {res['found']} found, {res['new']} new",
                  ref=f"job:{job_id}")
        except Exception as e:  # noqa: BLE001 — autopilot must keep going
            log.exception("autopilot target failed")
            res, err = {"found": 0, "new": 0}, str(e)[:300]

        st = get_state()
        cursor = st["cursor"] + 1
        save_state(
            cursor=cursor, cycles=st["cycles"] + (1 if cursor % len(plan) == 0 else 0), runs=st["runs"] + 1,
            found=st["found"] + res["found"], new=st["new"] + res["new"], current=None, last_error=err,
            last={"category": label, "location": loc, "job_id": job_id, "found": res["found"], "new": res["new"],
                  "at": datetime.utcnow().isoformat(timespec="seconds")},
        )
        # Pause between targets (checked in small steps so Stop is instant).
        for _ in range(max(1, int(st["pause_seconds"]))):
            if not get_state()["running"]:
                break
            await asyncio.sleep(1)
