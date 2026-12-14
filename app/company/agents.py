"""What each agent actually does on a run.

Every agent has a rules routine that works on the real data with no AI key. When an LLM is configured, a
"thinking" pass on top rewrites the summary, adds insights and delegates extra tasks to direct reports, and
some agents (SDR, R&D, QA, Content) use the LLM for their core output. If the LLM fails, rules output stands.
"""
from __future__ import annotations

import json
import math
import re
from datetime import date, timedelta
from urllib.parse import quote

from sqlalchemy import func

from app.catalog import CATEGORIES, CITIES
from app.company import brain
from app.company.events import emit
from app.company.context import segments, snapshot
from app.company.models import AgentRun, Approval, CompanyAgent, CTask, Idea, LedgerEntry
from app.company.org import ORG
from app.db import Lead, kv_get, now

EU = {"Austria", "Belgium", "Czechia", "Denmark", "Finland", "France", "Germany", "Greece", "Ireland", "Italy",
      "Netherlands", "Poland", "Portugal", "Spain", "Sweden", "Norway", "Switzerland", "United Kingdom"}
REPORTS = {k: [o[0] for o in ORG if o[5] == k] for k, *_ in ORG}
NAMES = {o[0]: o[1] for o in ORG}


def money(v, cur="USD"):
    return f"{'$' if cur == 'USD' else cur + ' '}{v:,.0f}"


def pct(v):
    return "—" if v is None else f"{v * 100:.0f}%"


class Ctx:
    def __init__(self, db, agent: CompanyAgent):
        self.db, self.agent, self.snap = db, agent, snapshot(db)
        self.summary, self.insights, self.deliverables = "", [], []
        self.tasks, self.approvals, self.ideas, self.metrics = [], [], [], {}
        self.cur = self.snap["profile"]["currency"]

    # ── outputs ──
    def insight(self, text):
        self.insights.append(text)
        emit(self.agent.key, "insight", text)

    def deliver(self, title, body):
        self.deliverables.append({"title": title, "body": body})
        emit(self.agent.key, "deliver", f"Wrote “{title}”")

    def task(self, assignee, title, detail="", priority="medium", action="", dedupe="", window_h=20):
        """Create a task unless the same one is open or was created in the last `window_h` hours."""
        dedupe = dedupe or f"{assignee}:{action or title}"[:200]
        recent = now() - timedelta(hours=window_h)
        exists = self.db.query(CTask.id).filter(CTask.dedupe == dedupe).filter(
            (CTask.status.in_(["todo", "doing", "blocked"])) | (CTask.created_at >= recent)).first()
        if exists:
            return None
        t = CTask(title=title[:300], detail=detail, assignee=assignee, created_by=self.agent.key,
                  priority=priority, action=action, dedupe=dedupe)
        self.db.add(t)
        self.db.flush()
        self.tasks.append(t.id)
        emit(self.agent.key, "delegate", f"{title}" + (f" — {detail[:140]}" if detail else ""), to=assignee, ref=f"task:{t.id}")
        return t

    def approval(self, kind, title, detail, payload, dedupe):
        if self.db.query(Approval.id).filter(Approval.dedupe == dedupe).first():
            return None
        a = Approval(kind=kind, title=title[:300], detail=detail, payload=payload, requested_by=self.agent.key,
                     dedupe=dedupe)
        self.db.add(a)
        self.db.flush()
        from app.company import decisions, sales
        if sales.autonomous():
            decisions.apply(self.db, a, "approved", auto=True)  # the company decides; it's logged in Decisions
            emit(self.agent.key, "decision", f"Decided: {title}", ref=f"decision:{a.id}")
        self.approvals.append(a.id)
        return a


# ═════════════════════════ C-suite ═════════════════════════

def r_ceo(c: Ctx):
    s = c.snap
    fin, pipe, reach, ops, stage = s["finance"], s["pipeline"], s["reach"], s["ops"], s["stage"]
    wa_yes = reach["whatsapp"]["confirmed"] + reach["whatsapp"]["likely"]
    priorities = []
    if pipe["by_status"]["won"] == 0:
        priorities.append(("Win the first paying customer", "cro",
                           f"{reach['hot_uncontacted']} hot leads are untouched and {wa_yes} leads are reachable on "
                           "WhatsApp. Work the best ones daily until the first deal closes.", "cro.push"))
    elif fin["mrr"] < (stage["next_threshold"] or 0):
        need = (stage["next_threshold"] - fin["mrr"]) / max(1, s["profile"]["monthly_retainer"])
        priorities.append((f"Reach {money(stage['next_threshold'], c.cur)}/month", "cro",
                           f"That is about {math.ceil(need)} more retainer clients at "
                           f"{money(s['profile']['monthly_retainer'], c.cur)}/month.", "cro.push"))
    if fin["runway_months"] is not None and fin["runway_months"] < 4:
        priorities.append(("Protect runway", "cfo", f"Runway is {fin['runway_months']} months. Cut or delay spend.",
                           "cfo.runway"))
    top = s["top_categories"][0] if s["top_categories"] else None
    if top and s["reach"] and top["total"] > 0.6 * max(1, sum(x["total"] for x in s["top_categories"])):
        priorities.append(("Diversify the lead mix", "cmo",
                           f"{pct(top['total'] / max(1, sum(x['total'] for x in s['top_categories'])))} of leads are "
                           f"{top['key']}. Add higher-value segments (clinics, law, real estate, B2B).", "cmo.segments"))
    elif wa_yes + reach["with_email"] < 300:
        priorities.append(("Grow reachable leads", "cmo", "Too few leads can be reached by WhatsApp or email.",
                           "cmo.segments"))
    if ops["ideas"].get("build"):
        priorities.append(("Ship validated ideas", "cto", f"{ops['ideas']['build']} ideas passed validation.", "cto.plan"))
    if ops["overdue"] > 5:
        priorities.append(("Clear overdue work", "coo", f"{ops['overdue']} tasks are older than 2 days.", "coo.unblock"))
    priorities = priorities[:3] or [("Keep compounding", "coo", "No fires. Keep the daily routines running.", "coo.unblock")]

    for title, who, why, action in priorities:
        c.task(who, title, why, "high", action)
    if ops["approvals_pending"] >= 10:
        c.insight(f"Founder: {ops['approvals_pending']} items wait in your approval inbox — 10 minutes there "
                  "is the highest-leverage thing you can do today.")

    since = now() - timedelta(hours=26)
    lines = []
    for k in REPORTS["ceo"]:
        r = c.db.query(AgentRun).filter(AgentRun.agent_key == k, AgentRun.started_at >= since) \
            .order_by(AgentRun.id.desc()).first()
        if r:
            lines.append(f"- **{NAMES[k]} ({k.upper()})**: {r.summary}")
    brief = "\n".join([
        f"**Stage {stage['index'] + 1}/{stage['total']} — {stage['name']}.** Goal: {stage['goal']}.",
        "",
        f"Cash {money(fin['cash'], c.cur)} · MRR {money(fin['mrr'], c.cur)} · "
        f"runway {fin['runway_months'] or '∞'} months · pipeline {money(pipe['weighted_value'], c.cur)}",
        f"Leads: {pipe['total']:,} · reachable on WhatsApp {wa_yes:,} · with email {reach['with_email']:,} · "
        f"won {pipe['by_status']['won']}",
        "",
        "**Today's priorities**",
        *[f"{i + 1}. {t} → {NAMES[w]} — {why}" for i, (t, w, why, _) in enumerate(priorities)],
        "",
        "**C-suite since yesterday**",
        *(lines or ["- (first day — reports will appear here)"]),
    ])
    c.deliver("Founder daily brief", brief)
    c.metrics = {"stage": stage["name"], "priorities": [p[0] for p in priorities]}
    c.summary = f"Stage: {stage['name']}. Priorities: " + "; ".join(p[0] for p in priorities) + "."


def r_coo(c: Ctx):
    db = c.db
    stale = now() - timedelta(days=2)
    overdue = db.query(CTask).filter(CTask.status.in_(["todo", "doing"]), CTask.created_at < stale).all()
    for t in overdue:
        if t.priority != "high":
            t.priority = "high"
    blocked = db.query(CTask).filter(CTask.status == "blocked").count()
    done_24 = db.query(CTask).filter(CTask.status == "done", CTask.updated_at >= now() - timedelta(days=1)).count()
    c.task("ba", "Weekly segment analysis", "Which countries/categories convert and are reachable.", "medium",
           "ba.analyze", window_h=24 * 7)
    if c.snap["ops"]["approvals_pending"]:
        c.task("legal", "Review outreach compliance", "Check pending outreach against local rules.", "medium",
               "legal.review", window_h=24)
    if c.snap["ops"]["ideas"].get("untested"):
        c.task("qa", "Validate new ideas", "Score and write experiments for untested ideas.", "medium", "qa.validate",
               window_h=2)
    c.metrics = {"overdue": len(overdue), "blocked": blocked, "done_24h": done_24}
    if blocked:
        c.insight(f"{blocked} tasks are blocked — most need AI mode (add an LLM key) or a founder decision.")
    c.summary = f"{done_24} tasks done in 24h, {len(overdue)} overdue (escalated to high), {blocked} blocked."


def r_cfo(c: Ctx):
    s = c.snap
    fin, pipe, prof = s["finance"], s["pipeline"], s["profile"]
    nxt = s["stage"]["next_threshold"] or fin["mrr"]
    clients_needed = math.ceil(max(0, nxt - fin["mrr"]) / max(1, prof["monthly_retainer"]))
    c.metrics = {**{k: fin[k] for k in ("cash", "mrr", "burn", "runway_months", "profit_30d")},
                 "clients_needed_next_stage": clients_needed}
    if not c.db.query(LedgerEntry.id).first():
        c.insight("No transactions logged yet. Add income and expenses in Finance so runway and profit are real.")
    if fin["runway_months"] is not None and fin["runway_months"] < 3:
        c.insight(f"Runway only {fin['runway_months']} months — prioritise cash-in (deposits upfront, 50% on start).")
    if pipe["win_rate"] is not None and pipe["win_rate"] < 0.02 and pipe["by_status"]["contacted"] > 50:
        c.insight(f"Win rate {pct(pipe['win_rate'])} is low — test a cheaper entry offer (e.g. "
                  f"{money(prof['avg_deal'] * 0.4, c.cur)} starter site) to get a foot in the door.")
    c.task("cro", f"Close {clients_needed} retainer clients for the next stage",
           f"Each at {money(prof['monthly_retainer'], c.cur)}/month gets MRR to {money(nxt, c.cur)}.", "high",
           "cro.push", dedupe=f"cro:clients:{clients_needed}", window_h=24 * 7)
    c.task("fa", "Monthly P&L", "", "low", "fa.pnl", window_h=24)
    c.summary = (f"Cash {money(fin['cash'], c.cur)}, MRR {money(fin['mrr'], c.cur)}, burn {money(fin['burn'], c.cur)}/mo, "
                 f"runway {fin['runway_months'] or '∞'} mo. Need {clients_needed} more client(s) for the next stage.")


def _best_segments(c: Ctx, n=3):
    segs = [x for x in c.snap["top_countries"] if x["total"] >= 20]
    return sorted(segs, key=lambda x: (x["wa_rate"] * .5 + x["hot_rate"] * .5) * math.log(x["total"] + 1),
                  reverse=True)[:n]


def r_cmo(c: Ctx):
    best = _best_segments(c)
    cats = c.snap["top_categories"]
    for seg in best[:2]:
        c.task("content", f"Content for {seg['key']}", f"{seg['total']} leads, {pct(seg['wa_rate'])} on WhatsApp, "
               f"{seg['no_website']} without a website.", "medium", "content.posts",
               dedupe=f"content:{seg['key']}", window_h=24)
    c.task("growth", "Retarget the lead engine to high-value segments", "", "high", "growth.retarget", window_h=12)
    c.metrics = {"best_markets": [b["key"] for b in best], "categories": [x["key"] for x in cats[:5]]}
    c.summary = ("Best markets right now: " + ", ".join(f"{b['key']} ({pct(b['wa_rate'])} WhatsApp)" for b in best)
                 + "." if best else "Not enough lead data yet to choose markets.")


def r_cro(c: Ctx):
    pipe, reach, prof = c.snap["pipeline"], c.snap["reach"], c.snap["profile"]
    target = max(5, int(prof.get("founder_hours_per_day", 4)) * 5)
    c.task("sdr", f"Draft {target} first messages today", "Best uncontacted leads on WhatsApp/email.", "high",
           "sdr.draft", dedupe=f"sdr:draft:{date.today()}", window_h=6)
    if pipe["by_status"]["contacted"] + pipe["by_status"]["replied"] + pipe["by_status"]["meeting"]:
        c.task("cs", "Follow up open conversations", "", "high", "cs.followups", window_h=8)
    c.metrics = {"funnel": pipe["by_status"], "reply_rate": pipe["reply_rate"], "win_rate": pipe["win_rate"],
                 "daily_target": target}
    if pipe["reply_rate"] is not None and pipe["reply_rate"] < .05 and pipe["by_status"]["contacted"] >= 30:
        c.insight("Reply rate under 5% — switch first touch to WhatsApp for 'confirmed' numbers and shorten the opener.")
    c.summary = (f"Funnel {' → '.join(f'{k} {v}' for k, v in pipe['by_status'].items())}. Reply {pct(pipe['reply_rate'])}, "
                 f"win {pct(pipe['win_rate'])}. Daily outreach target {target}.")


def r_cto(c: Ctx):
    build = c.db.query(Idea).filter(Idea.verdict == "build", Idea.status.in_(["new", "approved"])).count()
    if build:
        c.task("pm", "Spec the ideas that passed validation", "", "high", "pm.spec", window_h=6)
    c.task("eng", "System health check", "", "medium", "eng.health", window_h=2)
    c.task("rnd", "Find new product ideas", "", "medium", "rnd.ideas", window_h=1)
    ops = c.snap["ops"]
    c.metrics = {"ideas": ops["ideas"], "crawl_backlog": ops["crawl_backlog"]}
    pipe = ", ".join(f"{v} {k}" for k, v in (ops["ideas"] or {}).items()) or "empty"
    c.summary = f"{build} approved ideas ready to spec. Ideas pipeline: {pipe}. Crawl backlog {ops['crawl_backlog']}."


# ═════════════════════════ staff ═════════════════════════

def _wa_text_link(number, text):
    return f"https://wa.me/{re.sub(r'[^0-9]', '', number)}?text={quote(text)}"


def r_sdr(c: Ctx):
    from app.company import sales
    if sales.autonomous():
        st = sales.stats(c.db)
        caps = st["caps"]
        ready = [k for k, v in sales.channels_status().items() if k in ("email", "whatsapp") and v["ready"]]
        c.metrics = st
        if not ready:
            c.insight("No sending channel connected — connect email (SMTP) or WhatsApp in Connections so I can start outreach.")
            c.summary = "Blocked: no email or WhatsApp channel connected. Nothing can be sent until one is."
            return
        c.summary = (f"Sales floor live on {', '.join(ready)}. New conversations today: email {caps['email'][0]}/"
                     f"{caps['email'][1]}, WhatsApp {caps['whatsapp'][0]}/{caps['whatsapp'][1]}. "
                     f"{st['received_24h']} replies in 24h.")
        return
    prof = c.snap["profile"]
    target = max(5, int(prof.get("founder_hours_per_day", 4)) * 5)
    drafted_today = c.db.query(Approval).filter(Approval.kind == "outreach",
                                               Approval.created_at >= now() - timedelta(hours=20)).count()
    n = max(0, min(10, target - drafted_today))
    taken = {a.payload.get("lead_id") for a in c.db.query(Approval).filter(Approval.kind == "outreach")}
    q = (c.db.query(Lead).filter(Lead.status == "new")
         .filter((Lead.wa_status.in_(["confirmed", "likely"])) | (func.json_array_length(Lead.emails) > 0))
         .order_by((Lead.wa_status == "confirmed").desc(), Lead.score.desc()).limit(n + len(taken) + 5))
    leads = [l for l in q if l.id not in taken][:n]
    msgs = {}
    if leads and brain.available():
        try:
            c.db.commit()  # never hold a write lock while brain books its own rows
            data = brain.ask_json(
                f"You are {NAMES['sdr']}, an SDR for {prof['name']} ({prof['offer']}). Write short, warm, personal "
                "first messages (max 60 words). No placeholders, no fake claims, one clear question at the end.",
                json.dumps({"leads": [{"id": l.id, "name": l.name, "category": l.category, "city": l.city,
                                       "country": l.country, "pitch": l.pitch_type, "why": l.pitch_summary}
                                      for l in leads]}) + '\nReturn {"messages": {"<id>": "<message>"}}')
            msgs = {int(k): str(v) for k, v in (data.get("messages") or {}).items()}
        except Exception as e:  # noqa: BLE001
            c.insight(f"AI messages failed, used rule-based openers: {e}")
    for l in leads:
        text = msgs.get(l.id) or l.pitch_opener or f"Hi {l.name} team — quick question about your online presence."
        if l.country in EU:
            text += "\n\n(If this isn't relevant, just reply STOP and we won't contact you again.)"
        if l.wa_status in ("confirmed", "likely") and l.wa_number:
            ch, to, link = "whatsapp", l.wa_number, _wa_text_link(l.wa_number, text)
        else:
            ch, to = "email", l.emails[0]
            link = f"mailto:{to}?subject={quote('Quick idea for ' + l.name)}&body={quote(text)}"
        c.approval("outreach", f"{'WhatsApp' if ch == 'whatsapp' else 'Email'} {l.name}",
                   f"{l.category} · {l.city}, {l.country} · score {l.score} · {l.pitch_type}",
                   {"lead_id": l.id, "channel": ch, "to": to, "message": text, "link": link,
                    "wa_status": l.wa_status}, dedupe=f"outreach:{l.id}")
    c.metrics = {"drafted": len(leads), "drafted_today": drafted_today + len(leads), "target": target}
    c.summary = (f"Drafted {len(leads)} messages for approval ({drafted_today + len(leads)}/{target} today)."
                 if leads else f"Daily target met or no reachable new leads ({drafted_today}/{target} today).")


def r_cs(c: Ctx):
    from app.company import sales
    if sales.autonomous():
        st = sales.stats(c.db)
        g = st["stages"]
        c.metrics = st
        c.summary = (f"Conversations: {g.get('contacted', 0)} awaiting reply, {g.get('engaged', 0)} engaged, "
                     f"{g.get('proposal', 0)} with payment link, {g.get('won', 0)} won, {g.get('opted_out', 0)} opted out. "
                     f"Follow-ups and replies run automatically.")
        return
    stale = now() - timedelta(days=3)
    rows = (c.db.query(Lead).filter(Lead.status.in_(["contacted", "replied", "meeting"]), Lead.updated_at < stale)
            .order_by(Lead.score.desc()).limit(10).all())
    for l in rows:
        step = {"contacted": "a gentle nudge", "replied": "next step: propose a 15-min call",
                "meeting": "send the proposal and a clear price"}[l.status]
        text = {"contacted": f"Hi {l.name} team, just bumping this in case it got buried — happy to share 2-3 quick ideas "
                             "for getting more customers online. Worth a short chat this week?",
                "replied": f"Thanks again for getting back to us. Would a 15-minute call on Tuesday or Wednesday work to "
                           "walk through what we'd do for you?",
                "meeting": "Great speaking with you. As promised, here's a clear proposal with scope, timeline and price. "
                           "Happy to start as soon as next week."}[l.status]
        link = _wa_text_link(l.wa_number, text) if l.wa_number else (
            f"mailto:{l.emails[0]}?body={quote(text)}" if l.emails else "")
        c.approval("followup", f"Follow up {l.name} ({l.status})", step,
                   {"lead_id": l.id, "message": text, "link": link, "channel": "whatsapp" if l.wa_number else "email",
                    "to": l.wa_number or (l.emails[0] if l.emails else "")},
                   dedupe=f"followup:{l.id}:{l.status}:{l.updated_at:%Y%m%d}")
    won = c.db.query(Lead).filter(Lead.status == "won").count()
    if won:
        c.task("cs", "Ask won clients for referrals and reviews", f"{won} won clients.", "medium",
               dedupe="cs:referrals", window_h=24 * 7)
    c.summary = f"Queued {len(rows)} follow-ups for approval; {won} won clients to nurture."


def r_content(c: Ctx, seg_name: str | None = None):
    segs = c.snap["top_countries"]
    seg = next((x for x in segs if x["key"] == seg_name), None) or (_best_segments(c, 1) or [None])[0]
    cat = c.snap["top_categories"][0] if c.snap["top_categories"] else None
    if not seg or not cat:
        c.summary = "Not enough lead data to write grounded content yet."
        return
    nosite = pct(seg["no_website"] / max(1, seg["total"]))
    posts = None
    if brain.available():
        try:
            c.db.commit()  # never hold a write lock while brain books its own rows
            data = brain.ask_json(
                f"You are {NAMES['content']}, content marketer for {c.snap['profile']['name']} "
                f"({c.snap['profile']['offer']}). Write 3 short LinkedIn/Instagram posts using ONLY the real stats given.",
                json.dumps({"market": seg, "top_category": cat}) + '\nReturn {"posts": ["...", "...", "..."]}')
            posts = [str(p) for p in data.get("posts", [])][:3]
        except Exception:  # noqa: BLE001
            posts = None
    posts = posts or [
        f"We looked at {seg['total']:,} local businesses in {seg['key']}. {nosite} of them still have no website. "
        "If customers can't find you on Google, they find your competitor. A simple, fast site fixes that in a week.",
        f"Most of your customers already use WhatsApp. {pct(seg['wa_rate'])} of businesses we found in {seg['key']} have "
        "a mobile number — but almost none have a WhatsApp booking or auto-reply. That's free money left on the table.",
        f"{cat['key']} owners: you don't need a big agency budget. One clear page, a click-to-WhatsApp button and your "
        "Google reviews on show is what turns searches into bookings. Want us to show you yours?",
    ]
    c.deliver(f"Posts for {seg['key']}", "\n\n---\n\n".join(posts))
    c.approval("content", f"Publish {len(posts)} posts for {seg['key']}", "Review, edit and post.",
               {"posts": posts, "market": seg["key"]}, dedupe=f"content:{seg['key']}:{date.today()}")
    c.summary = f"Wrote {len(posts)} posts for {seg['key']} from real lead stats."


HIGH_VALUE = ["dentist", "clinic", "lawyer", "real_estate", "accountant", "gym", "salon", "hotel", "school",
              "car_dealer", "contractor", "medical", "physio", "spa", "interior", "plumber", "insurance"]


def r_growth(c: Ctx):
    ap = kv_get(c.db, "autopilot")
    cats_now = set(ap.get("categories") or [])
    suggested = [k for k in CATEGORIES if any(h in k for h in HIGH_VALUE)][:10] or list(CATEGORIES)[:10]
    best = [b["key"] for b in _best_segments(c, 5)]
    known = {k for _, k, _ in CITIES}
    countries = [x for x in best if x in known]
    top = c.snap["top_categories"]
    share = top[0]["total"] / max(1, sum(x["total"] for x in top)) if top else 0
    if share > .5 or not cats_now.issuperset(suggested):
        c.approval("autopilot", "Point Autopilot at high-value segments",
                   f"{pct(share)} of leads are {top[0]['key'] if top else '—'}. Higher-ticket businesses (clinics, law, "
                   f"real estate, B2B) pay more per deal. Countries ranked by WhatsApp reach & hot rate: "
                   f"{', '.join(countries) or 'all'}.",
                   {"categories": suggested, "countries": countries},
                   dedupe=f"autopilot:{','.join(sorted(suggested))}:{','.join(countries)}")
    c.metrics = {"suggested_categories": suggested, "suggested_countries": countries, "top_share": round(share, 3)}
    c.summary = f"Recommended Autopilot focus: {', '.join(suggested[:5])}… in {', '.join(countries) or 'current markets'}."


def r_ba(c: Ctx):
    rows = ["| Market | Leads | WhatsApp | Hot | No site | Worked | Won |", "|---|---|---|---|---|---|---|"]
    for x in c.snap["top_countries"]:
        rows.append(f"| {x['key']} | {x['total']:,} | {pct(x['wa_rate'])} | {pct(x['hot_rate'])} | {x['no_website']:,} | "
                    f"{x['worked']} | {x['won']} |")
    cats = ["| Category | Leads | WhatsApp | Hot | Won |", "|---|---|---|---|---|"] + [
        f"| {x['key']} | {x['total']:,} | {pct(x['wa_rate'])} | {pct(x['hot_rate'])} | {x['won']} |"
        for x in c.snap["top_categories"]]
    mix = ["| Pitch | Leads | Won |", "|---|---|---|"] + [f"| {m['pitch']} | {m['total']:,} | {m['won']} |"
                                                       for m in c.snap["pitch_mix"]]
    best = _best_segments(c, 1)
    wa = c.snap["reach"]["whatsapp"]
    phones = wa["confirmed"] + wa["likely"] + wa["unlikely"]
    findings = [
        f"Only {pct((wa['confirmed'] + wa['likely']) / max(1, phones))} of leads with a phone are reachable on WhatsApp; "
        f"{wa['unlikely']:,} are landline-only — call them or email, don't WhatsApp them.",
    ]
    if best:
        findings.append(f"Best market to work first: **{best[0]['key']}** ({pct(best[0]['wa_rate'])} WhatsApp, "
                        f"{pct(best[0]['hot_rate'])} hot).")
    c.deliver("Segment analysis", "\n".join(["**Findings**", *[f"- {f}" for f in findings], "", "**Markets**", *rows,
                                             "", "**Categories**", *cats, "", "**Pitch mix**", *mix]))
    for f in findings:
        c.insight(f.replace("**", ""))
    c.summary = findings[-1].replace("**", "")


def r_pm(c: Ctx):
    ideas = c.db.query(Idea).filter(Idea.verdict == "build", Idea.status.in_(["new", "approved"])).limit(3).all()
    for i in ideas:
        v = dict(i.validation or {})
        spec = (f"**User story**: As {i.customer or 'a customer'}, I want {i.solution[:160]} so that {i.problem[:120]}.\n\n"
                f"**MVP scope (1–2 weeks)**: landing page + waitlist, manual/concierge delivery for the first 10 customers, "
                f"then automate the most repeated step.\n\n**Success metric**: {v.get('pass', '10 paying customers in 30 days')}.\n\n"
                f"**Launch**: SDR offers it to matching leads ({(i.evidence or {}).get('matching_leads', 'n/a')} in the DB); "
                "content writes one case study after the first win.")
        v["spec"] = spec
        i.validation = v
        i.status = "approved" if i.status == "new" else i.status
        c.deliver(f"Spec: {i.title}", spec)
        c.task("cro", f"Sell the MVP: {i.title}", f"Offer to the first 10 matching leads. Pass: {v.get('pass', '')}",
               "medium", dedupe=f"sell:{i.id}", window_h=24 * 30)
    c.summary = f"Wrote specs for {len(ideas)} validated ideas." if ideas else "No validated ideas waiting for a spec."


def r_legal(c: Ctx):
    pending = c.db.query(Approval).filter(Approval.kind.in_(["outreach", "followup"]), Approval.status == "pending").all()
    eu = sum(1 for a in pending if (c.db.get(Lead, a.payload.get("lead_id")) or Lead(country="")).country in EU)
    wa = sum(1 for a in pending if a.payload.get("channel") == "whatsapp")
    rules = [
        "Send one-to-one messages only — no bulk blasts. Keep volume human (under ~50 new chats/day per WhatsApp number).",
        "WhatsApp: use a WhatsApp Business account; at scale use the official WhatsApp Business Platform with approved "
        "templates. Stop immediately if someone asks.",
        "EU/UK (GDPR/PECR): B2B email to a business address is allowed under legitimate interest if relevant, "
        "identifies you, and has an easy opt-out. Messages to EU leads already include one.",
        "US: CAN-SPAM needs a real address + opt-out in email. Don't text/call mobiles with autodialers (TCPA).",
        "India: respect DND registry for calls/SMS. UAE/Saudi: avoid unsolicited marketing calls outside business hours.",
        "Keep a do-not-contact list: when a lead says no/STOP, mark it 'lost'.",
    ]
    c.deliver("Outreach rules", "\n".join(f"{i + 1}. {r}" for i, r in enumerate(rules)))
    if eu:
        c.insight(f"{eu} pending messages go to EU/UK businesses — opt-out line is included; keep it.")
    c.metrics = {"pending": len(pending), "eu": eu, "whatsapp": wa}
    c.summary = f"Reviewed {len(pending)} pending messages ({wa} WhatsApp, {eu} EU/UK). Rules published."


KEYWORDS = {"hosting": ["hosting", "domain", "server", "aws", "vercel"], "software": ["saas", "subscription", "openai", "groq",
            "license", "tool"], "ads": ["ads", "facebook", "google ads", "meta"], "salary": ["salary", "freelanc", "contractor"],
            "client work": ["website", "client", "project", "retainer", "seo"]}


def r_fa(c: Ctx):
    for e in c.db.query(LedgerEntry).filter((LedgerEntry.category == "") | (LedgerEntry.category.is_(None))).limit(200):
        note = (e.note or "").lower()
        e.category = next((k for k, ws in KEYWORDS.items() if any(w in note for w in ws)), "Other")
    fin = c.snap["finance"]
    rows = ["| Category | Type | Amount (30d) |", "|---|---|---|"] + [
        f"| {x['category']} | {x['kind']} | {money(x['amount'], c.cur)} |" for x in fin["by_category"]]
    c.deliver("P&L — last 30 days", "\n".join([f"Revenue {money(fin['revenue_30d'], c.cur)} · Expenses "
                                              f"{money(fin['expenses_30d'], c.cur)} · Profit {money(fin['profit_30d'], c.cur)}",
                                              "", *rows]))
    c.summary = f"30-day profit {money(fin['profit_30d'], c.cur)} on revenue {money(fin['revenue_30d'], c.cur)}."


def r_eng(c: Ctx):
    ops = c.snap["ops"]
    ap = ops.get("autopilot") or {}
    issues = []
    if ops["jobs_24h"]["failed"]:
        issues.append(f"{ops['jobs_24h']['failed']} lead searches failed in 24h.")
    if ops["crawl_backlog"] > 200:
        issues.append(f"Crawl backlog is {ops['crawl_backlog']} websites — raise ENRICH_CONCURRENCY.")
    if ap.get("last_error"):
        issues.append(f"Autopilot error: {str(ap['last_error'])[:160]}")
    if not ap.get("running"):
        issues.append("Autopilot is off — no new leads are coming in.")
    unclassified = c.db.query(func.count(Lead.id)).filter(Lead.wa_status == "").scalar()
    if unclassified:
        issues.append(f"{unclassified} leads still need WhatsApp classification.")
    for i in issues:
        c.insight(i)
    c.metrics = {"issues": len(issues), "leads_added_24h": ops["leads_added_24h"], **ops["jobs_24h"]}
    c.summary = (f"{len(issues)} issue(s): " + " ".join(issues)) if issues else \
        f"All systems healthy. {ops['leads_added_24h']} leads added in 24h."


# ───────── R&D + QA: the idea engine ─────────

IDEA_TEMPLATES = [
    ("product", "WhatsApp booking & auto-reply bot for {cat} in {mkt}",
     "{cat} in {mkt} miss bookings because nobody answers WhatsApp after hours.",
     "A done-for-you WhatsApp assistant that answers FAQs, takes bookings and sends reminders.",
     "Monthly subscription ($49–149/location)", "wa_rate"),
    ("product", "60-second website for {cat} with no site",
     "{nosite} {cat} in {mkt} have no website and lose Google traffic to competitors.",
     "Auto-generate a one-page site from their map listing (photos, hours, reviews, WhatsApp button); pay to publish.",
     "Setup fee + hosting subscription", "nosite"),
    ("product", "Google review booster for {cat}",
     "Ratings drive local search ranking; most {cat} never ask happy customers for reviews.",
     "After each visit, send a WhatsApp/SMS asking for a review; route unhappy replies privately to the owner.",
     "Per-location monthly fee", "rating"),
    ("growth", "Free website audit report as a lead magnet for {mkt}",
     "Cold messages get ignored; a personalised audit gets replies.",
     "Auto-generate a 1-page PDF audit (speed, mobile, SEO, missing WhatsApp) and send it as the first touch.",
     "Converts to website/SEO deals", "sites"),
    ("market", "Enter {mkt} with a {cat} specialist offer",
     "{mkt} has {total} leads with {wa} on WhatsApp — reachable and under-served.",
     "Package one vertical offer (site + WhatsApp + reviews) priced for {mkt}, sold only via WhatsApp.",
     "Fixed package price", "market"),
    ("feature", "Reply inbox: detect WhatsApp/email replies automatically",
     "Leads replying are the hottest moment; manual tracking loses them.",
     "Connect the WhatsApp gateway + IMAP and move leads to 'replied' automatically with an alert.",
     "Retention for the platform", "always"),
    ("feature", "Win-pattern scoring: learn from won deals",
     "Today's score is rule-based; it doesn't learn what actually closes.",
     "Re-weight lead score by the categories, countries and pitch types of won deals.",
     "Higher conversion per hour", "always"),
    ("product", "LeadAtlas as SaaS for other agencies",
     "Every small agency needs global leads with verified WhatsApp numbers and a pitch per lead.",
     "Sell this platform: seats + lead credits; white-label for agencies.",
     "SaaS $49–499/month", "always"),
    ("product", "Menu & ordering page with WhatsApp checkout for {cat}",
     "Marketplace apps take 20–30% commission from {cat}.",
     "Commission-free ordering page that sends orders to the owner's WhatsApp.",
     "Flat monthly fee", "food"),
    ("growth", "Partner with POS / accounting resellers in {mkt}",
     "Resellers already visit hundreds of local businesses.",
     "Give resellers a referral cut for every website/WhatsApp-bot deal.",
     "20% revenue share", "market"),
]


def _slug(t):
    return re.sub(r"[^a-z0-9]+", "-", t.lower()).strip("-")[:190]


def r_rnd(c: Ctx):
    have = {s for (s,) in c.db.query(Idea.slug)}
    new = []
    if brain.available():
        try:
            c.db.commit()  # never hold a write lock while brain books its own rows
            data = brain.ask_json(
                f"You are {NAMES['rnd']}, innovation scout for {c.snap['profile']['name']} "
                f"({c.snap['profile']['offer']}). Goal: {c.snap['profile']['goal']}. Propose 3 NEW, specific, "
                "unique product/feature/market ideas grounded in this real data. No ideas already in the list.",
                json.dumps({"markets": c.snap["top_countries"][:6], "categories": c.snap["top_categories"][:6],
                            "reach": c.snap["reach"], "existing": [t for (t,) in c.db.query(Idea.title).limit(80)]})
                + '\nReturn {"ideas":[{"title","problem","solution","customer","revenue_model","kind":"product|feature|market|growth"}]}',
                temperature=.9)
            for d in (data.get("ideas") or [])[:3]:
                if d.get("title") and _slug(d["title"]) not in have:
                    new.append({**d, "evidence": {"source": "ai"}})
        except Exception as e:  # noqa: BLE001
            c.insight(f"AI idea generation failed, used data templates: {e}")
    if len(new) < 3:
        markets, cats = c.snap["top_countries"][:8], c.snap["top_categories"][:8]
        start = c.db.query(func.count(Idea.id)).scalar() or 0
        order = IDEA_TEMPLATES[start % len(IDEA_TEMPLATES):] + IDEA_TEMPLATES[:start % len(IDEA_TEMPLATES)]
        for kind, title, prob, sol, rev, need in order:  # one idea per template per run → variety
            if len(new) >= 3:
                break
            found = None
            for m in markets or [{"key": "your market", "total": 0, "whatsapp": 0, "no_website": 0}]:
                for cat in cats or [{"key": "local businesses", "total": 0}]:
                    if need == "food" and not re.search(r"restaurant|cafe|food|bakery", cat["key"], re.I):
                        continue
                    f = {"cat": cat["key"], "mkt": m["key"], "nosite": f"{m['no_website']:,}", "total": f"{m['total']:,}",
                         "wa": f"{m['whatsapp']:,}"}
                    t = title.format(**f)
                    if _slug(t) in have or any(_slug(x["title"]) == _slug(t) for x in new):
                        continue
                    segmented = "{cat}" in title or "{mkt}" in title or "{cat}" in prob or "{mkt}" in prob
                    if segmented:
                        q = c.db.query(func.count(Lead.id)).filter(Lead.country == m["key"])
                        if "{cat}" in title + prob + sol:
                            q = q.filter(Lead.category == cat["key"])
                        customer = f"{cat['key']} in {m['key']}" if "{cat}" in title + prob + sol else f"Local businesses in {m['key']}"
                        evidence = {"source": "lead-data", "market": m["key"], "category": cat["key"],
                                    "matching_leads": q.scalar(), "wa_rate": m.get("wa_rate"),
                                    "no_website": m.get("no_website")}
                    else:
                        customer = "Our own platform" if kind == "feature" else "Digital agencies and freelancers worldwide"
                        evidence = {"source": "platform"}
                    found = {"title": t, "problem": prob.format(**f), "solution": sol.format(**f),
                             "customer": customer, "revenue_model": rev, "kind": kind, "evidence": evidence}
                    break
                if found:
                    break
            if found:
                new.append(found)
    for d in new[:3]:
        i = Idea(title=str(d["title"])[:300], slug=_slug(d["title"]), problem=str(d.get("problem", "")),
                 solution=str(d.get("solution", "")), customer=str(d.get("customer", ""))[:300],
                 revenue_model=str(d.get("revenue_model", ""))[:300], kind=str(d.get("kind", "product"))[:40],
                 source="rnd", evidence=d.get("evidence") or {})
        c.db.add(i)
        c.db.flush()
        c.ideas.append(i.id)
        emit("rnd", "idea", f"New idea: {i.title}", ref=f"idea:{i.id}")
    c.summary = f"Found {len(c.ideas)} new ideas: " + "; ".join(d["title"] for d in new[:3]) if c.ideas else \
        "Idea space for current data is exhausted — add markets/categories to the lead engine to unlock more."


def _rule_scores(c: Ctx, i: Idea) -> dict:
    ev = i.evidence or {}
    m = ev.get("matching_leads") or 0
    demand = 8 if "whatsapp" in i.title.lower() or "website" in i.title.lower() else 6
    reach = min(10, 3 + int(math.log10(m + 1) * 2.5)) if m else (6 if i.kind == "feature" else 5)
    feas = {"feature": 8, "growth": 8, "market": 7, "product": 6}.get(i.kind, 6)
    revenue = 8 if re.search(r"subscription|monthly|saas", i.revenue_model, re.I) else 6
    moat = 7 if "saas" in i.title.lower() or "learn" in i.title.lower() else 4
    speed = 8 if i.kind in ("growth", "feature") else 6
    return {"demand": demand, "reach": reach, "feasibility": feas, "revenue": revenue, "moat": moat, "speed": speed}


def _plan(i: Idea) -> dict:
    m = (i.evidence or {}).get("matching_leads")
    sample = min(50, m) if m else 30
    return {
        "hypothesis": f"{i.customer or 'Target customers'} will pay for: {i.solution[:140]}",
        "experiment": [
            f"Message {sample} matching leads from the DB with a one-line offer + link to a simple landing page.",
            "Run 5 short discovery calls: what do they use today, what does it cost them, would they pay this price?",
            "Offer a paid pilot (small deposit) — words are cheap, deposits are evidence.",
        ],
        "pass": f"≥10% positive replies and ≥2 paid pilots out of {sample} within 14 days",
        "kill": "<3% replies or 0 pilots after 2 rounds of messaging",
        "cost": "≈ $0–50 (landing page + founder time)",
        "days": 14,
    }


def r_qa(c: Ctx):
    ideas = c.db.query(Idea).filter(Idea.verdict == "untested").order_by(Idea.id).limit(5).all()
    ai = {}
    if ideas and brain.available():
        try:
            c.db.commit()  # never hold a write lock while brain books its own rows
            data = brain.ask_json(
                "You are a sceptical validation lead. Score each idea 1-10 on demand, reach, feasibility, revenue, moat, "
                "speed for a solo founder with this lead database. Be harsh: most ideas should NOT score above 7 overall.",
                json.dumps([{"id": i.id, "title": i.title, "problem": i.problem, "solution": i.solution,
                             "revenue_model": i.revenue_model, "evidence": i.evidence} for i in ideas])
                + '\nReturn {"scores": {"<id>": {"demand":n,"reach":n,"feasibility":n,"revenue":n,"moat":n,"speed":n,"risk":"..."}}}',
                temperature=.2)
            ai = {int(k): v for k, v in (data.get("scores") or {}).items()}
        except Exception as e:  # noqa: BLE001
            c.insight(f"AI scoring failed, used rubric: {e}")
    verdicts = {}
    for i in ideas:
        s = {k: max(1, min(10, int(v))) for k, v in (ai.get(i.id) or {}).items() if k != "risk" and str(v).isdigit()} \
            or _rule_scores(c, i)
        total = round(sum(s.values()) / (len(s) * 10) * 100)
        verdict = "build" if total >= 72 else "test" if total >= 58 else "park" if total >= 45 else "kill"
        i.scores = {**s, **({"risk": ai[i.id]["risk"]} if ai.get(i.id, {}).get("risk") else {})}
        i.total, i.verdict, i.validation = total, verdict, {**_plan(i), **(i.validation or {})}
        i.status = "validating" if verdict in ("build", "test") else i.status
        verdicts[verdict] = verdicts.get(verdict, 0) + 1
        emit("qa", "step", f"Scored “{i.title}”: {total}/100 → {verdict}", ref=f"idea:{i.id}")
        if verdict in ("build", "test"):
            c.approval("idea", f"{'Build' if verdict == 'build' else 'Test'}: {i.title}",
                       f"Score {total}/100. Experiment: {i.validation['pass']}.", {"idea_id": i.id},
                       dedupe=f"idea:{i.id}")
    c.metrics = {"validated": len(ideas), **verdicts}
    c.summary = (f"Validated {len(ideas)} ideas: " + ", ".join(f"{v} {k}" for k, v in verdicts.items())) if ideas \
        else "No untested ideas."


ROUTINES = {"ceo": r_ceo, "coo": r_coo, "cfo": r_cfo, "cmo": r_cmo, "cro": r_cro, "cto": r_cto, "sdr": r_sdr,
            "cs": r_cs, "content": r_content, "growth": r_growth, "ba": r_ba, "pm": r_pm, "legal": r_legal, "fa": r_fa,
            "eng": r_eng, "rnd": r_rnd, "qa": r_qa}

# Task action codes → the routine that fulfils them (run on the assignee's next run).
ACTIONS = {"cro.push": "cro", "cfo.runway": "cfo", "cmo.segments": "cmo", "cto.plan": "cto", "coo.unblock": "coo",
           "ba.analyze": "ba", "legal.review": "legal", "qa.validate": "qa", "fa.pnl": "fa", "content.posts": "content",
           "growth.retarget": "growth", "sdr.draft": "sdr", "cs.followups": "cs", "pm.spec": "pm",
           "eng.health": "eng", "rnd.ideas": "rnd"}


def think(c: Ctx) -> bool:
    """AI pass: refine summary, add insights, delegate up to 3 tasks to direct reports. Returns True if used."""
    if not brain.available():
        return False
    reports = REPORTS.get(c.agent.key, [])
    snap = {k: c.snap[k] for k in ("profile", "finance", "stage", "pipeline", "reach")}
    snap["ops"] = {k: v for k, v in c.snap["ops"].items() if k != "autopilot"}
    snap["top_countries"], snap["top_categories"] = c.snap["top_countries"][:6], c.snap["top_categories"][:6]
    try:
        c.db.commit()  # never hold a write lock while brain books its own rows
        data = brain.ask_json(
            f"You are {c.agent.name}, {c.agent.title} of {c.snap['profile']['name']}. Mandate: {c.agent.mandate}\n"
            f"Company goal: {c.snap['profile']['goal']}. The founder is one person with limited hours; be concrete, "
            "numeric and practical. Only claim what the data shows.",
            json.dumps({"company": snap, "your_rules_based_output": {"summary": c.summary, "insights": c.insights,
                                                                    "metrics": c.metrics},
                        "direct_reports": {k: NAMES[k] for k in reports}}, default=str)
            + '\nReturn {"summary": "2-3 sentences", "insights": ["..."], '
              '"tasks": [{"assignee": "<one of direct_reports keys>", "title": "...", "detail": "...", '
              '"priority": "high|medium|low"}]}', temperature=.4)
    except Exception as e:  # noqa: BLE001
        c.insight(f"(AI pass skipped: {str(e)[:120]})")
        return False
    c.summary = str(data.get("summary") or c.summary)
    c.insights = [str(x) for x in (data.get("insights") or [])][:5] + c.insights
    for t in (data.get("tasks") or [])[:3]:
        if t.get("assignee") in reports and t.get("title"):
            c.task(t["assignee"], str(t["title"]), str(t.get("detail", "")),
                   t.get("priority") if t.get("priority") in ("high", "medium", "low") else "medium",
                   dedupe=f"ai:{t['assignee']}:{_slug(t['title'])[:120]}", window_h=24)
    return True


def do_free_task(c: Ctx, t: CTask) -> bool:
    """A task without a built-in routine (from the founder or an AI pass): AI writes the deliverable."""
    if not brain.available():
        t.status, t.result = "blocked", "Needs AI mode (add OPENAI_API_KEY, GROQ_API_KEY or LLM_BASE_URL) or the founder."
        return False
    snap = {k: c.snap[k] for k in ("profile", "finance", "stage", "pipeline", "reach")}
    try:
        c.db.commit()  # never hold a write lock while brain books its own rows
        data = brain.ask_json(
            f"You are {c.agent.name}, {c.agent.title}. Mandate: {c.agent.mandate}. Do this task now and return the "
            "finished deliverable (concrete, ready to use, markdown allowed).",
            json.dumps({"task": t.title, "detail": t.detail, "company": snap}, default=str)
            + '\nReturn {"result": "the deliverable", "done": true}')
        t.result, t.status = str(data.get("result", ""))[:20000], "done" if data.get("done", True) else "doing"
        return True
    except Exception as e:  # noqa: BLE001
        t.status, t.result = "blocked", f"AI failed: {e}"
        return False
