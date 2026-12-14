from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, Float, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base, now


class CompanyAgent(Base):
    __tablename__ = "co_agents"

    key: Mapped[str] = mapped_column(String(40), primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    title: Mapped[str] = mapped_column(String(120))
    dept: Mapped[str] = mapped_column(String(40))
    level: Mapped[int] = mapped_column(Integer, default=2)  # 0 CEO, 1 C-suite, 2 staff
    reports_to: Mapped[str] = mapped_column(String(40), default="")
    mandate: Mapped[str] = mapped_column(Text, default="")
    cadence_min: Mapped[int] = mapped_column(Integer, default=30)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(20), default="idle")  # idle | working | error
    runs: Mapped[int] = mapped_column(Integer, default=0)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_summary: Mapped[str] = mapped_column(Text, default="")
    last_error: Mapped[str] = mapped_column(Text, default="")


class AgentRun(Base):
    __tablename__ = "co_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    agent_key: Mapped[str] = mapped_column(String(40), index=True)
    mode: Mapped[str] = mapped_column(String(10), default="rules")  # rules | ai
    summary: Mapped[str] = mapped_column(Text, default="")
    output: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str] = mapped_column(Text, default="")
    started_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    seconds: Mapped[float] = mapped_column(Float, default=0)


class CTask(Base):
    __tablename__ = "co_tasks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(300))
    detail: Mapped[str] = mapped_column(Text, default="")
    assignee: Mapped[str] = mapped_column(String(40), index=True)
    created_by: Mapped[str] = mapped_column(String(40), default="founder")
    priority: Mapped[str] = mapped_column(String(10), default="medium")  # high | medium | low
    status: Mapped[str] = mapped_column(String(20), default="todo", index=True)  # todo|doing|done|blocked
    action: Mapped[str] = mapped_column(String(60), default="")  # built-in routine this task triggers
    result: Mapped[str] = mapped_column(Text, default="")
    dedupe: Mapped[str] = mapped_column(String(200), default="", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class Idea(Base):
    __tablename__ = "co_ideas"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(300))
    slug: Mapped[str] = mapped_column(String(200), unique=True)
    problem: Mapped[str] = mapped_column(Text, default="")
    solution: Mapped[str] = mapped_column(Text, default="")
    customer: Mapped[str] = mapped_column(String(300), default="")
    revenue_model: Mapped[str] = mapped_column(String(300), default="")
    kind: Mapped[str] = mapped_column(String(40), default="product")  # product | feature | market | growth
    source: Mapped[str] = mapped_column(String(40), default="innovation")
    evidence: Mapped[dict] = mapped_column(JSON, default=dict)  # data from the lead DB backing the idea
    scores: Mapped[dict] = mapped_column(JSON, default=dict)  # demand, reach, feasibility, revenue, moat, speed
    total: Mapped[int] = mapped_column(Integer, default=0, index=True)
    verdict: Mapped[str] = mapped_column(String(20), default="untested", index=True)  # untested|test|build|park|kill
    validation: Mapped[dict] = mapped_column(JSON, default=dict)  # real-world test plan + pass criteria
    status: Mapped[str] = mapped_column(String(20), default="new", index=True)  # new|validating|approved|rejected|shipped
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


class Approval(Base):
    __tablename__ = "co_approvals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(30), index=True)  # outreach | spend | idea | content | policy
    title: Mapped[str] = mapped_column(String(300))
    detail: Mapped[str] = mapped_column(Text, default="")
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    requested_by: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)  # pending|approved|rejected|done
    dedupe: Mapped[str] = mapped_column(String(200), default="", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class LedgerEntry(Base):
    __tablename__ = "co_ledger"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    date: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    kind: Mapped[str] = mapped_column(String(10))  # income | expense
    category: Mapped[str] = mapped_column(String(60), default="")
    amount: Mapped[float] = mapped_column(Float)
    recurring: Mapped[bool] = mapped_column(Boolean, default=False)  # monthly
    note: Mapped[str] = mapped_column(String(300), default="")
    lead_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source: Mapped[str] = mapped_column(String(20), default="manual")  # manual | stripe | llm
    ref: Mapped[str] = mapped_column(String(160), default="", index=True)  # external id (idempotency)


class Conversation(Base):
    __tablename__ = "co_conversations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    lead_id: Mapped[int] = mapped_column(Integer, index=True)
    channel: Mapped[str] = mapped_column(String(12))  # email | whatsapp
    address: Mapped[str] = mapped_column(String(200), index=True)  # email or E.164 digits
    stage: Mapped[str] = mapped_column(String(16), default="contacted", index=True)
    # contacted | engaged | proposal | won | lost | opted_out
    followups: Mapped[int] = mapped_column(Integer, default=0)
    last_out_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_in_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    next_followup_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    payment_link_id: Mapped[str] = mapped_column(String(80), default="")
    payment_url: Mapped[str] = mapped_column(String(300), default="")
    amount: Mapped[float] = mapped_column(Float, default=0)
    subject: Mapped[str] = mapped_column(String(200), default="")
    variant: Mapped[str] = mapped_column(String(60), default="")  # experiment arms, e.g. "demo|s1|p249"
    site_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class Message(Base):
    __tablename__ = "co_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    conv_id: Mapped[int] = mapped_column(Integer, index=True)
    direction: Mapped[str] = mapped_column(String(4))  # out | in
    channel: Mapped[str] = mapped_column(String(12))
    body: Mapped[str] = mapped_column(Text, default="")
    kind: Mapped[str] = mapped_column(String(16), default="message")  # first | followup | reply | offer | onboarding
    provider_id: Mapped[str] = mapped_column(String(200), default="", index=True)
    status: Mapped[str] = mapped_column(String(12), default="sent")  # sent | failed | received
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)


class Suppression(Base):
    """Do-not-contact list. Checked before every send."""
    __tablename__ = "co_suppression"

    address: Mapped[str] = mapped_column(String(200), primary_key=True)
    reason: Mapped[str] = mapped_column(String(60), default="opt-out")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Goal(Base):
    """A measurable goal. `current` is always read from the live database (see goals.METRICS), never typed in."""
    __tablename__ = "co_goals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(300))
    owner: Mapped[str] = mapped_column(String(40), index=True)
    level: Mapped[str] = mapped_column(String(10), default="team")  # company | team
    parent_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    metric: Mapped[str] = mapped_column(String(40))
    kind: Mapped[str] = mapped_column(String(10), default="reach")  # reach (grow to target) | hold (stay above)
    baseline: Mapped[float] = mapped_column(Float, default=0)
    target: Mapped[float] = mapped_column(Float, default=0)
    current: Mapped[float] = mapped_column(Float, default=0)
    status: Mapped[str] = mapped_column(String(16), default="on_track", index=True)
    # on_track | at_risk | behind | achieved | missed
    why: Mapped[str] = mapped_column(Text, default="")
    plan: Mapped[list] = mapped_column(JSON, default=list)  # [{step, owner, action, task_id}]
    history: Mapped[list] = mapped_column(JSON, default=list)  # [[iso, value]]
    set_in: Mapped[int | None] = mapped_column(Integer, nullable=True)  # meeting id
    due_at: Mapped[datetime] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Meeting(Base):
    __tablename__ = "co_meetings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), index=True)  # strategy | standup | dept | oneonone
    title: Mapped[str] = mapped_column(String(200))
    chair: Mapped[str] = mapped_column(String(40))
    attendees: Mapped[list] = mapped_column(JSON, default=list)
    agenda: Mapped[list] = mapped_column(JSON, default=list)
    transcript: Mapped[list] = mapped_column(JSON, default=list)  # [{speaker, to, text, kind, item, at}]
    decisions: Mapped[list] = mapped_column(JSON, default=list)
    actions: Mapped[list] = mapped_column(JSON, default=list)  # [{owner, title, task_id}]
    goals: Mapped[list] = mapped_column(JSON, default=list)  # goal ids set or reviewed
    status: Mapped[str] = mapped_column(String(10), default="live", index=True)  # live | done | failed
    mode: Mapped[str] = mapped_column(String(10), default="rules")
    started_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Site(Base):
    """A website the company built for one business: a free preview first, a paid live site after checkout."""
    __tablename__ = "co_sites"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    lead_id: Mapped[int] = mapped_column(Integer, index=True)  # one of ours per lead; subscribers may build their own
    slug: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    kind: Mapped[str] = mapped_column(String(12), default="new")  # new | redesign
    status: Mapped[str] = mapped_column(String(12), default="demo", index=True)
    # demo | claimed (checkout opened) | live | paused (payment problem) | cancelled
    content: Mapped[dict] = mapped_column(JSON, default=dict)
    theme: Mapped[str] = mapped_column(String(20), default="teal")
    ai: Mapped[bool] = mapped_column(Boolean, default=False)
    setup_fee: Mapped[float] = mapped_column(Float, default=0)
    monthly: Mapped[float] = mapped_column(Float, default=0)
    currency: Mapped[str] = mapped_column(String(8), default="USD")
    views: Mapped[int] = mapped_column(Integer, default=0)
    first_view_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_view_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    claim_clicks: Mapped[int] = mapped_column(Integer, default=0)
    stripe_link_id: Mapped[str] = mapped_column(String(80), default="")
    stripe_link_url: Mapped[str] = mapped_column(String(300), default="")
    stripe_customer: Mapped[str] = mapped_column(String(80), default="")
    stripe_subscription: Mapped[str] = mapped_column(String(80), default="", index=True)
    sub_status: Mapped[str] = mapped_column(String(24), default="")
    pay_provider: Mapped[str] = mapped_column(String(12), default="")  # stripe | razorpay | paypal
    pay_ref: Mapped[str] = mapped_column(String(120), default="")     # subscription id at the provider
    pay_url: Mapped[str] = mapped_column(String(400), default="")     # checkout / approval link
    pay_customer: Mapped[str] = mapped_column(String(120), default="")
    account_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # built by a LeadAtlas subscriber (SaaS)
    changes: Mapped[list] = mapped_column(JSON, default=list)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    live_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_report_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)


class Alert(Base):
    """The founder inbox: the only things that need a human. Everything else the agents handle."""
    __tablename__ = "co_alerts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(30), index=True)  # payment | cancel | complaint | channel | outreach | client | setup
    severity: Mapped[str] = mapped_column(String(10), default="info")  # info | money | urgent
    title: Mapped[str] = mapped_column(String(300))
    body: Mapped[str] = mapped_column(Text, default="")
    ref: Mapped[str] = mapped_column(String(80), default="")
    dedupe: Mapped[str] = mapped_column(String(120), default="", index=True)
    status: Mapped[str] = mapped_column(String(10), default="open", index=True)  # open | done
    notified: Mapped[str] = mapped_column(String(60), default="")  # channels it was pushed to
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Order(Base):
    """One-off work sold anywhere: Fiverr/Upwork/Instagram/WhatsApp/direct. Payment on the platform or by our link."""
    __tablename__ = "co_orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), default="website")
    client_name: Mapped[str] = mapped_column(String(200), default="")
    client_email: Mapped[str] = mapped_column(String(200), default="")
    channel: Mapped[str] = mapped_column(String(20), default="direct")  # fiverr | upwork | instagram | whatsapp | direct | inbound
    site_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    amount: Mapped[float] = mapped_column(Float, default=0)
    monthly: Mapped[float] = mapped_column(Float, default=0)
    currency: Mapped[str] = mapped_column(String(8), default="USD")
    provider: Mapped[str] = mapped_column(String(12), default="")
    pay_ref: Mapped[str] = mapped_column(String(120), default="")
    pay_url: Mapped[str] = mapped_column(String(400), default="")
    status: Mapped[str] = mapped_column(String(12), default="draft", index=True)  # draft | sent | paid | delivered | cancelled
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Account(Base):
    """A paying user of LeadAtlas-as-a-product (freelancers and agencies)."""
    __tablename__ = "co_accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120), default="")
    brand: Mapped[str] = mapped_column(String(120), default="")
    pw_hash: Mapped[str] = mapped_column(String(200))
    plan: Mapped[str] = mapped_column(String(16), default="trial")  # trial | starter | pro | cancelled
    currency: Mapped[str] = mapped_column(String(8), default="USD")
    provider: Mapped[str] = mapped_column(String(12), default="")
    pay_ref: Mapped[str] = mapped_column(String(120), default="")
    pay_url: Mapped[str] = mapped_column(String(400), default="")
    sub_status: Mapped[str] = mapped_column(String(24), default="")
    pending_plan: Mapped[str] = mapped_column(String(16), default="")
    exports_month: Mapped[str] = mapped_column(String(7), default="")
    exported: Mapped[int] = mapped_column(Integer, default=0)
    sites_built: Mapped[int] = mapped_column(Integer, default=0)
    trial_ends_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    paid_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
