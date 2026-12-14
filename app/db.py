from datetime import datetime, timezone

from sqlalchemy import (JSON, Boolean, DateTime, Float, Integer, String, Text, create_engine,
                        event)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from app.config import get_settings

settings = get_settings()

engine = create_engine(
    settings.database_url,
    connect_args={"check_same_thread": False, "timeout": 30} if settings.database_url.startswith("sqlite") else {},
)

if settings.database_url.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(conn, _):
        cur = conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.close()

SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class Lead(Base):
    __tablename__ = "leads"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    dedupe_key: Mapped[str] = mapped_column(String(300), unique=True, index=True)

    name: Mapped[str] = mapped_column(String(300))
    category: Mapped[str] = mapped_column(String(120), default="", index=True)
    address: Mapped[str] = mapped_column(String(500), default="")
    city: Mapped[str] = mapped_column(String(120), default="", index=True)
    country: Mapped[str] = mapped_column(String(120), default="", index=True)
    lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    lon: Mapped[float | None] = mapped_column(Float, nullable=True)

    website: Mapped[str] = mapped_column(String(500), default="")
    has_website: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    emails: Mapped[list] = mapped_column(JSON, default=list)
    phones: Mapped[list] = mapped_column(JSON, default=list)
    socials: Mapped[dict] = mapped_column(JSON, default=dict)
    wa_status: Mapped[str] = mapped_column(String(12), default="", index=True)  # confirmed|likely|unlikely|none
    wa_number: Mapped[str] = mapped_column(String(24), default="")
    phone_info: Mapped[dict] = mapped_column(JSON, default=dict)
    rating: Mapped[float | None] = mapped_column(Float, nullable=True)
    reviews: Mapped[int | None] = mapped_column(Integer, nullable=True)

    source: Mapped[str] = mapped_column(String(40), default="")
    source_ref: Mapped[str] = mapped_column(String(200), default="")

    site_audit: Mapped[dict] = mapped_column(JSON, default=dict)
    enriched: Mapped[bool] = mapped_column(Boolean, default=False, index=True)

    pitch_type: Mapped[str] = mapped_column(String(60), default="", index=True)
    pitch_services: Mapped[list] = mapped_column(JSON, default=list)
    pitch_summary: Mapped[str] = mapped_column(Text, default="")
    pitch_points: Mapped[list] = mapped_column(JSON, default=list)
    pitch_opener: Mapped[str] = mapped_column(Text, default="")
    pitch_ai: Mapped[bool] = mapped_column(Boolean, default=False)
    score: Mapped[int] = mapped_column(Integer, default=0, index=True)

    status: Mapped[str] = mapped_column(String(30), default="new", index=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    starred: Mapped[bool] = mapped_column(Boolean, default=False)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class SearchJob(Base):
    __tablename__ = "search_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(20), default="manual")  # manual | autopilot
    query: Mapped[str] = mapped_column(String(200))
    location: Mapped[str] = mapped_column(String(200))
    sources: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(20), default="queued")  # queued|running|done|failed
    found: Mapped[int] = mapped_column(Integer, default=0)
    new: Mapped[int] = mapped_column(Integer, default=0)
    enriched: Mapped[int] = mapped_column(Integer, default=0)
    log: Mapped[list] = mapped_column(JSON, default=list)
    lead_ids: Mapped[list] = mapped_column(JSON, default=list)
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class GeoCache(Base):
    __tablename__ = "geocache"

    query: Mapped[str] = mapped_column(String(200), primary_key=True)
    data: Mapped[dict] = mapped_column(JSON, default=dict)


class KV(Base):
    """Small key/value store (autopilot state, settings)."""
    __tablename__ = "kv"

    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON, default=dict)


_MIGRATIONS = {
    "mk_workers": [("business_id", "INTEGER"), ("bio", "VARCHAR(300) DEFAULT ''")],
    "mk_jobs": [("discount", "FLOAT DEFAULT 0"), ("package", "VARCHAR(120) DEFAULT ''"), ("slot_date", "VARCHAR(10) DEFAULT ''"),
                ("slot", "VARCHAR(20) DEFAULT ''"), ("business_id", "INTEGER")],
    "leads": [("wa_status", "VARCHAR(12) DEFAULT ''"), ("wa_number", "VARCHAR(24) DEFAULT ''"),
              ("phone_info", "JSON DEFAULT '{}'")],
    "co_ledger": [("source", "VARCHAR(20) DEFAULT 'manual'"), ("ref", "VARCHAR(160) DEFAULT ''")],
    "co_conversations": [("variant", "VARCHAR(60) DEFAULT ''"), ("site_id", "INTEGER")],
    "co_sites": [("pay_provider", "VARCHAR(12) DEFAULT ''"), ("pay_ref", "VARCHAR(120) DEFAULT ''"),
                 ("pay_url", "VARCHAR(400) DEFAULT ''"), ("pay_customer", "VARCHAR(120) DEFAULT ''"),
                 ("account_id", "INTEGER")],
}


def init_db() -> None:
    import app.company.models  # noqa: F401  (register AI-company tables)
    import app.market.models  # noqa: F401  (KaamHub marketplace tables)
    Base.metadata.create_all(engine)
    from sqlalchemy import inspect, text
    insp = inspect(engine)
    with engine.begin() as conn:
        for table, cols in _MIGRATIONS.items():
            if not insp.has_table(table):
                continue
            have = {c["name"] for c in insp.get_columns(table)}
            for name, ddl in cols:
                if name not in have:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_leads_wa_status ON leads (wa_status)"))
        # co_sites.lead_id was unique in the first version; subscribers can now build for the same business
        idx = conn.execute(text("SELECT sql FROM sqlite_master WHERE name='ix_co_sites_lead_id'")).scalar() \
            if settings.database_url.startswith("sqlite") else None
        if idx and "UNIQUE" in idx.upper():
            conn.execute(text("DROP INDEX ix_co_sites_lead_id"))
            conn.execute(text("CREATE INDEX ix_co_sites_lead_id ON co_sites (lead_id)"))


def kv_get(db, key: str, default: dict | None = None) -> dict:
    row = db.get(KV, key)
    return dict(row.value) if row else dict(default or {})


def kv_set(db, key: str, value: dict) -> None:
    row = db.get(KV, key)
    if row:
        row.value = dict(value)
    else:
        db.add(KV(key=key, value=dict(value)))
    db.commit()
