"""KaamHub data: categories (open-ended), workers, jobs, wallet."""
from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, Float, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, now


class MCategory(Base):
    __tablename__ = "mk_categories"

    slug: Mapped[str] = mapped_column(String(60), primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    group: Mapped[str] = mapped_column(String(40), default="Other")
    aliases: Mapped[list] = mapped_column(JSON, default=list)   # words people actually type, any language
    price_min: Mapped[float] = mapped_column(Float, default=0)    # typical price in market currency
    price_max: Mapped[float] = mapped_column(Float, default=0)
    unit: Mapped[str] = mapped_column(String(30), default="per visit")
    onsite: Mapped[bool] = mapped_column(Boolean, default=True)   # worker goes to the customer
    source: Mapped[str] = mapped_column(String(10), default="seed")  # seed | ai | worker
    jobs: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class MWorker(Base):
    __tablename__ = "mk_workers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    phone: Mapped[str] = mapped_column(String(20), unique=True, index=True)  # digits with country code
    name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(200), default="")
    pin_hash: Mapped[str] = mapped_column(String(200))
    skills_text: Mapped[str] = mapped_column(Text, default="")
    categories: Mapped[list] = mapped_column(JSON, default=list)
    city: Mapped[str] = mapped_column(String(80), default="")
    area: Mapped[str] = mapped_column(String(160), default="")
    lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    lon: Mapped[float | None] = mapped_column(Float, nullable=True)
    radius_km: Mapped[float] = mapped_column(Float, default=8)
    languages: Mapped[str] = mapped_column(String(120), default="")
    visit_charge: Mapped[float] = mapped_column(Float, default=0)
    remote: Mapped[bool] = mapped_column(Boolean, default=False)  # can do work online (design, tutoring online…)
    id_doc: Mapped[str] = mapped_column(String(200), default="")  # stored file name (private)
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(12), default="active", index=True)  # active | paused | suspended
    available: Mapped[bool] = mapped_column(Boolean, default=True)
    rating_sum: Mapped[float] = mapped_column(Float, default=0)
    rating_n: Mapped[int] = mapped_column(Integer, default=0)
    jobs_done: Mapped[int] = mapped_column(Integer, default=0)
    jobs_declined: Mapped[int] = mapped_column(Integer, default=0)
    payout_to: Mapped[str] = mapped_column(String(120), default="")  # UPI ID or PayPal email for payouts
    wallet: Mapped[float] = mapped_column(Float, default=0)  # + we owe them (online jobs) / − they owe commission (cash jobs)
    currency: Mapped[str] = mapped_column(String(8), default="INR")
    business_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)  # staff of a business on a plan
    bio: Mapped[str] = mapped_column(String(300), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class MJob(Base):
    __tablename__ = "mk_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token: Mapped[str] = mapped_column(String(40), unique=True, index=True)  # customer's private tracking link
    source: Mapped[str] = mapped_column(String(12), default="customer")  # customer | ai (created for a business)
    lead_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    customer_name: Mapped[str] = mapped_column(String(120), default="")
    customer_phone: Mapped[str] = mapped_column(String(24), default="")
    customer_email: Mapped[str] = mapped_column(String(200), default="")
    text: Mapped[str] = mapped_column(Text, default="")          # what they wrote, as written
    category: Mapped[str] = mapped_column(String(60), default="", index=True)
    title: Mapped[str] = mapped_column(String(200), default="")
    details: Mapped[str] = mapped_column(Text, default="")
    city: Mapped[str] = mapped_column(String(80), default="")
    area: Mapped[str] = mapped_column(String(200), default="")
    address: Mapped[str] = mapped_column(String(400), default="")  # shown to the assigned worker only
    lat: Mapped[float | None] = mapped_column(Float, nullable=True)
    lon: Mapped[float | None] = mapped_column(Float, nullable=True)
    when_text: Mapped[str] = mapped_column(String(120), default="")
    urgent: Mapped[bool] = mapped_column(Boolean, default=False)
    price_min: Mapped[float] = mapped_column(Float, default=0)
    price_max: Mapped[float] = mapped_column(Float, default=0)
    price_final: Mapped[float] = mapped_column(Float, default=0)
    currency: Mapped[str] = mapped_column(String(8), default="INR")
    status: Mapped[str] = mapped_column(String(14), default="open", index=True)
    # proposed (AI offer, not yet accepted by the business) | open | assigned | started | done | cancelled | disputed | expired
    worker_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    offered: Mapped[list] = mapped_column(JSON, default=list)   # [{w, at}] workers this job was pushed to
    pay_mode: Mapped[str] = mapped_column(String(8), default="cash")  # cash (pay the worker) | online (pay us)
    pay_provider: Mapped[str] = mapped_column(String(12), default="")
    pay_ref: Mapped[str] = mapped_column(String(120), default="")
    pay_url: Mapped[str] = mapped_column(String(400), default="")
    paid: Mapped[bool] = mapped_column(Boolean, default=False)
    commission: Mapped[float] = mapped_column(Float, default=0)
    rating: Mapped[int | None] = mapped_column(Integer, nullable=True)
    review: Mapped[str] = mapped_column(Text, default="")
    ai: Mapped[bool] = mapped_column(Boolean, default=False)
    discount: Mapped[float] = mapped_column(Float, default=0)  # launch offer, paid by the platform
    package: Mapped[str] = mapped_column(String(120), default="")   # the fixed-price package booked
    slot_date: Mapped[str] = mapped_column(String(10), default="")  # YYYY-MM-DD
    slot: Mapped[str] = mapped_column(String(20), default="")       # e.g. 10-12
    business_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)  # booked on a business's own page
    log: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    assigned_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    done_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class MWalletTx(Base):
    __tablename__ = "mk_wallet"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    worker_id: Mapped[int] = mapped_column(Integer, index=True)
    amount: Mapped[float] = mapped_column(Float)  # + credit to worker, − debit
    kind: Mapped[str] = mapped_column(String(14))  # commission | earning | topup | payout | adjust
    ref: Mapped[str] = mapped_column(String(120), default="", index=True)
    note: Mapped[str] = mapped_column(String(300), default="")
    status: Mapped[str] = mapped_column(String(10), default="done")  # done | pending (topup link / payout request)
    pay_provider: Mapped[str] = mapped_column(String(12), default="")
    pay_ref: Mapped[str] = mapped_column(String(120), default="")
    pay_url: Mapped[str] = mapped_column(String(400), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


class MBusiness(Base):
    """A service business (an agency with a team) that pays a monthly plan to run its bookings and staff here."""
    __tablename__ = "mk_business"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(60), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120))
    owner: Mapped[str] = mapped_column(String(120), default="")
    email: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    phone: Mapped[str] = mapped_column(String(20), default="")
    pw_hash: Mapped[str] = mapped_column(String(200))
    city: Mapped[str] = mapped_column(String(80), default="")
    about: Mapped[str] = mapped_column(String(400), default="")
    categories: Mapped[list] = mapped_column(JSON, default=list)
    plan: Mapped[str] = mapped_column(String(12), default="trial")  # trial | starter | growth | cancelled
    pending_plan: Mapped[str] = mapped_column(String(12), default="")
    sub_status: Mapped[str] = mapped_column(String(12), default="")
    provider: Mapped[str] = mapped_column(String(12), default="")
    pay_ref: Mapped[str] = mapped_column(String(120), default="")
    pay_url: Mapped[str] = mapped_column(String(400), default="")
    trial_ends_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    paid_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


class MEarner(Base):
    """Someone who wants to earn: their answers, their AI earning plan and their progress. The private link is the key."""
    __tablename__ = "mk_earners"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120), default="")
    phone: Mapped[str] = mapped_column(String(20), default="", index=True)
    email: Mapped[str] = mapped_column(String(200), default="")
    country: Mapped[str] = mapped_column(String(60), default="India")
    city: Mapped[str] = mapped_column(String(80), default="")
    education: Mapped[str] = mapped_column(String(200), default="")
    skills: Mapped[str] = mapped_column(Text, default="")
    experience: Mapped[str] = mapped_column(Text, default="")
    hours: Mapped[str] = mapped_column(String(20), default="")      # per day
    device: Mapped[str] = mapped_column(String(20), default="")     # phone | laptop | both
    can_travel: Mapped[bool] = mapped_column(Boolean, default=True)
    language: Mapped[str] = mapped_column(String(30), default="English")
    goal: Mapped[float] = mapped_column(Float, default=0)           # monthly income they need
    currency: Mapped[str] = mapped_column(String(8), default="INR")
    categories: Mapped[list] = mapped_column(JSON, default=list)    # KaamHub services they can do
    plan: Mapped[dict] = mapped_column(JSON, default=dict)          # the earning plan
    done: Mapped[list] = mapped_column(JSON, default=list)          # finished step ids
    cv: Mapped[dict] = mapped_column(JSON, default=dict)
    worker_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    premium_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    sub_status: Mapped[str] = mapped_column(String(12), default="")
    provider: Mapped[str] = mapped_column(String(12), default="")
    pay_ref: Mapped[str] = mapped_column(String(120), default="")
    last_nudge_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    nudges_off: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class MOpportunity(Base):
    """A real earning opportunity the founder has verified (partner programme, agency, employer). Shown to matching earners;
    clicks and sign-ups are tracked so partner referral fees can be claimed."""
    __tablename__ = "mk_opps"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(160))
    org: Mapped[str] = mapped_column(String(120), default="")
    kind: Mapped[str] = mapped_column(String(20), default="commission")  # commission | job | agency | course | gig
    countries: Mapped[str] = mapped_column(String(200), default="")      # comma list, empty = everywhere
    cities: Mapped[str] = mapped_column(String(300), default="")         # comma list, empty = anywhere / online
    tags: Mapped[str] = mapped_column(String(300), default="")           # words to match on education/skills
    pay: Mapped[str] = mapped_column(String(120), default="")            # what the earner gets
    details: Mapped[str] = mapped_column(Text, default="")
    url: Mapped[str] = mapped_column(String(400), default="")
    referral_fee: Mapped[float] = mapped_column(Float, default=0)        # what the partner pays you per sign-up
    clicks: Mapped[int] = mapped_column(Integer, default=0)
    joins: Mapped[int] = mapped_column(Integer, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
