import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app import autopilot
from app.api import router
from app.config import get_settings
from app.db import SearchJob, SessionLocal, init_db, now
from app.pipeline import backfill_forever

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("leadatlas")
settings = get_settings()
FRONTEND = Path(__file__).parent / "frontend"


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    # Jobs interrupted by a restart can never finish — mark them.
    with SessionLocal() as db:
        for j in db.query(SearchJob).filter(SearchJob.status.in_(["queued", "running"])):
            j.status, j.error, j.finished_at = "failed", "Interrupted by restart", now()
        db.commit()
    st = autopilot.get_state()
    if st["running"] and not settings.autopilot_autostart:
        autopilot.save_state(running=False)
    autopilot.save_state(current=None)
    tasks = [asyncio.create_task(autopilot.run_forever()), asyncio.create_task(backfill_forever())]
    log.info("LeadAtlas ready — autopilot %s", "RUNNING" if autopilot.get_state()["running"] else "idle")
    yield
    for t in tasks:
        t.cancel()


app = FastAPI(title="LeadAtlas", lifespan=lifespan)


@app.middleware("http")
async def headers(request: Request, call_next):
    try:
        resp = await call_next(request)
    except Exception:
        log.exception("Unhandled error %s %s", request.method, request.url.path)
        resp = JSONResponse({"detail": "Internal server error"}, status_code=500)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; "
        "frame-ancestors 'none'")
    if request.url.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


app.include_router(router)
app.mount("/static", StaticFiles(directory=FRONTEND), name="static")


@app.get("/health", include_in_schema=False)
def health():
    return {"ok": True}


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(FRONTEND / "index.html", headers={"Cache-Control": "no-cache"})
