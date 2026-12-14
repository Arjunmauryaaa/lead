import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app import autopilot
from app import whatsapp
from app.api import router
from app.company import engine as company_engine
from app.company import events as company_events
from app.company import meetings as company_meetings
from app.company import sales as sales_floor
from app.company.api import hooks as hooks_router
from app.company.api import public as sites_router
from app.company import revenue as money_machine
from app.company.check import router as check_router
from app.company.saas import router as saas_router
from app import tunnel
from app.market import engine as market_engine
from app.market.admin import router as market_admin_router
from app.market.web import router as market_router
from app.market.biz import router as market_biz_router
from app.market.earn import router as market_earn_router
from app.company.api import router as company_router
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
    n = await asyncio.to_thread(whatsapp.backfill_all)
    if n:
        log.info("WhatsApp: classified %d leads", n)
    company_engine.seed()
    tasks = [asyncio.create_task(autopilot.run_forever()), asyncio.create_task(backfill_forever()),
             asyncio.create_task(whatsapp.verify_forever()), asyncio.create_task(company_engine.run_forever()),
             asyncio.create_task(sales_floor.run_forever()),
             asyncio.create_task(company_events.watch_lead_engine()),
             asyncio.create_task(company_meetings.run_forever()),
             asyncio.create_task(money_machine.run_forever()),
             asyncio.create_task(tunnel.run_forever()),
             asyncio.create_task(market_engine.run_forever())]
    log.info("LeadAtlas ready — autopilot %s", "RUNNING" if autopilot.get_state()["running"] else "idle")
    yield
    for t in tasks:
        t.cancel()


app = FastAPI(title="LeadAtlas", lifespan=lifespan)


PUBLIC_PREFIXES = ("/s/", "/check", "/app", "/hub", "/api/hooks/", "/health", "/static/", "/admin/login", "/favicon")
ADMIN_COOKIE = "la_admin"


def _is_local(request: Request) -> bool:
    h = request.headers
    return (request.client and request.client.host in ("127.0.0.1", "::1")) and not (
        h.get("x-forwarded-for") or h.get("cf-connecting-ip") or h.get("x-real-ip"))


def _admin_ok(request: Request) -> bool:
    import hmac as _h
    from app.company.saas import _sign
    tok = request.cookies.get(ADMIN_COOKIE, "")
    return bool(settings.admin_password) and _h.compare_digest(tok, _sign("admin:" + settings.admin_password))


@app.middleware("http")
async def guard(request: Request, call_next):
    """The owner dashboard and its API are private: open from this PC, or with ADMIN_PASSWORD from anywhere else."""
    p = request.url.path
    if p.startswith(PUBLIC_PREFIXES) or _is_local(request) or _admin_ok(request):
        return await call_next(request)
    if p.startswith("/api/"):
        return JSONResponse({"detail": "Owner login required"}, status_code=401)
    return RedirectResponse("/admin/login", 303)


@app.get("/admin/login", include_in_schema=False)
def admin_login_page(err: str = ""):
    note = "" if settings.admin_password else "<p style='color:#c33'>Set ADMIN_PASSWORD in .env to open the dashboard from outside this PC.</p>"
    return HTMLResponse(f"""<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex"><title>Owner login</title><style>body{{font:16px system-ui;background:#0B0D12;color:#eee;display:grid;place-items:center;
min-height:100vh;margin:0}}form{{background:#12151D;padding:30px;border-radius:16px;width:320px}}input,button{{font:inherit;width:100%;padding:11px;
border-radius:10px;border:1px solid #2a2f3b;background:#0B0D12;color:#eee;margin-top:10px;box-sizing:border-box}}button{{background:#C8F560;color:#111;
font-weight:700;border:0;cursor:pointer}}</style></head><body><form method="post" action="/admin/login"><b>Owner dashboard</b>{note}
{"<p style='color:#f88'>Wrong password</p>" if err else ""}<input type="password" name="password" placeholder="Admin password" required autofocus>
<button>Open dashboard</button></form></body></html>""")


_admin_fails: list[float] = []


@app.post("/admin/login", include_in_schema=False)
async def admin_login(request: Request):
    import hmac as _h
    import time as _t
    from urllib.parse import parse_qs
    from app.company.saas import _sign
    now_t = _t.time()
    _admin_fails[:] = [x for x in _admin_fails if x > now_t - 900]
    pw = parse_qs((await request.body()).decode()).get("password", [""])[0]
    if len(_admin_fails) >= 10 or not settings.admin_password or not _h.compare_digest(pw, settings.admin_password):
        _admin_fails.append(now_t)
        return RedirectResponse("/admin/login?err=1", 303)
    r = RedirectResponse("/", 303)
    r.set_cookie(ADMIN_COOKIE, _sign("admin:" + settings.admin_password), max_age=30 * 86400, httponly=True, samesite="lax",
                 secure=request.headers.get("x-forwarded-proto") == "https" or request.url.scheme == "https")
    return r


@app.middleware("http")
async def headers(request: Request, call_next):
    try:
        resp = await call_next(request)
    except Exception:
        log.exception("Unhandled error %s %s", request.method, request.url.path)
        resp = JSONResponse({"detail": "Internal server error"}, status_code=500)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    if request.url.path.startswith("/s/"):
        # client websites: their own photos (https), the OpenStreetMap embed, no scripts at all
        resp.headers["Content-Security-Policy"] = (
            "default-src 'none'; img-src https: data:; style-src 'unsafe-inline'; frame-src https://www.openstreetmap.org; "
            "form-action 'none'; base-uri 'none'; frame-ancestors 'self'")
        resp.headers["Referrer-Policy"] = "no-referrer"
    else:
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; "
            "frame-src 'self'; frame-ancestors 'none'")
    if request.url.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


app.include_router(router)
app.include_router(company_router)
app.include_router(hooks_router)
app.include_router(sites_router)
app.include_router(check_router)
if settings.saas_enabled:
    app.include_router(saas_router)
app.include_router(market_earn_router)
app.include_router(market_router)
app.include_router(market_biz_router)
app.include_router(market_admin_router)
app.mount("/static", StaticFiles(directory=FRONTEND), name="static")


@app.get("/health", include_in_schema=False)
def health():
    return {"ok": True}


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(FRONTEND / "index.html", headers={"Cache-Control": "no-cache"})
