/* AI Company — HQ, org chart, approvals, ideas lab, work board, finance, setup. Plugs into app.js routes. */
window.LA_EXT = (L) => {
  "use strict";
  const { $, $$, esc, fmt, ago, icon, hydrateIcons, api, toast, every, openLead } = L;

  const money = (v, cur = "USD") => `${cur === "USD" ? "$" : cur + " "}${Number(v || 0).toLocaleString(undefined, { maximumFractionDigits: 0 })}`;
  const pct = (v) => (v === null || v === undefined ? "—" : `${Math.round(v * 100)}%`);
  const until = (iso) => {
    if (!iso) return "—";
    const s = (new Date(iso).getTime() - Date.now()) / 1000;
    if (s <= 0) return "due now";
    if (s < 60) return `in ${Math.ceil(s)}s`;
    if (s < 3600) return `in ${Math.ceil(s / 60)}m`;
    return `in ${Math.round(s / 3600)}h`;
  };
  const initials = (n) => n.slice(0, 2).toUpperCase();
  const avatar = (a, size = "") => `<span class="av ${size} ${a.status === "working" ? "working" : ""}" style="--c:${a.color}">${esc(a.name[0])}<b class="st ${a.status}"></b></span>`;

  // Small, safe markdown: escape first, then format.
  function md(src) {
    const lines = esc(src || "").split("\n");
    let out = "", inList = false, inOl = false, table = [];
    const inline = (t) => t.replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/`(.+?)`/g, "<code>$1</code>");
    const flushTable = () => {
      if (!table.length) return;
      const rows = table.filter((r) => !/^\|[-\s|]+\|$/.test(r)).map((r) => r.replace(/^\||\|$/g, "").split("|").map((c) => inline(c.trim())));
      out += `<div class="md-table"><table class="t"><thead><tr>${rows[0].map((c) => `<th>${c}</th>`).join("")}</tr></thead><tbody>${rows.slice(1).map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
      table = [];
    };
    const close = () => { if (inList) { out += "</ul>"; inList = false; } if (inOl) { out += "</ol>"; inOl = false; } };
    for (const raw of lines) {
      const l = raw.trimEnd();
      if (l.startsWith("|")) { close(); table.push(l); continue; }
      flushTable();
      if (/^\s*[-*] /.test(l)) { if (!inList) { close(); out += "<ul>"; inList = true; } out += `<li>${inline(l.replace(/^\s*[-*] /, ""))}</li>`; continue; }
      if (/^\d+\. /.test(l)) { if (!inOl) { close(); out += "<ol>"; inOl = true; } out += `<li>${inline(l.replace(/^\d+\. /, ""))}</li>`; continue; }
      close();
      if (/^---+$/.test(l)) out += "<hr>";
      else if (/^#{1,3} /.test(l)) out += `<h4>${inline(l.replace(/^#+ /, ""))}</h4>`;
      else if (l.trim()) out += `<p>${inline(l)}</p>`;
    }
    close(); flushTable();
    return `<div class="md">${out}</div>`;
  }

  async function sideBadges() {
    try {
      const [co, ap] = await Promise.all([api("/api/company"), api("/api/company/approvals?limit=1")]);
      const st = co.state;
      const ml = $("#co-meet-live"); if (ml) { ml.textContent = co.meeting ? "LIVE" : ""; ml.classList.toggle("live", !!co.meeting); }
      const n = Object.values(ap.pending_by_kind || {}).reduce((a, b) => a + b, 0);
      const c = $("#co-inbox-count"); if (c) c.textContent = n ? fmt(n) : "";
      const p = $("#co-pulse"); if (p) p.hidden = !st.running;
      const mm = $("#co-money-alerts"); if (mm) { const n2 = (co.alerts_open?.money || 0) + (co.alerts_open?.urgent || 0); mm.textContent = n2 ? fmt(n2) : ""; mm.classList.toggle("live", !!co.alerts_open?.urgent); }
    } catch {}
  }
  sideBadges(); setInterval(sideBadges, 10000);

  const head = (eyebrow, title, sub, actions = "") => `<div class="page-head"><div><div class="eyebrow">${eyebrow}</div><h1>${title}</h1><p>${sub}</p></div><div class="row">${actions}</div></div>`;

  // ─────────────────────────── agent control room ───────────────────────────
  // Every "open agent" in the app lands here.
  function openAgent(key) { location.hash = `#/company-org?a=${encodeURIComponent(key)}`; }

  const statusText = (a) => !a.enabled ? "Paused" : a.status === "working" ? "Working…" : a.status === "error" ? "Error" : `Next ${until(a.next_run_at)}`;
  const isLive = (a) => a.status === "working" || (a.last_run_at && Date.now() - new Date(a.last_run_at).getTime() < 120000);

  function onode(a, d, sel) {
    const open = d.open_tasks[a.key] || 0, r24 = d.runs_24h[a.key] || 0;
    return `<button class="onode ${a.key === sel ? "sel" : ""} ${isLive(a) ? "live" : ""} ${!a.enabled ? "paused" : ""} lvl${a.level}" data-k="${a.key}" style="--c:${a.color}">
      ${avatar(a, a.level === 0 ? "" : "sm")}
      <span class="on-txt"><b>${esc(a.name)}</b><small>${esc(a.title)}</small>
        <span class="on-meta"><i class="led ${a.status} ${a.enabled ? "" : "off"}"></i>${statusText(a)}${open ? ` · <em>${open} open</em>` : ""}</span></span>
    </button>`;
  }

  function drawEdges(map) {
    const svg = $("svg.edges", map); if (!svg) return;
    const box = map.getBoundingClientRect();
    svg.setAttribute("viewBox", `0 0 ${box.width} ${box.height}`);
    svg.style.width = `${box.width}px`; svg.style.height = `${box.height}px`;
    const pt = (el, side) => { const r = el.getBoundingClientRect(); return side === "bottom" ? [r.left + r.width / 2 - box.left, r.bottom - box.top] : side === "top" ? [r.left + r.width / 2 - box.left, r.top - box.top] : [r.left - box.left + 14, r.top + r.height / 2 - box.top]; };
    let paths = "";
    $$(".onode", map).forEach((n) => {
      const boss = n.dataset.boss; if (!boss || boss === "founder") return;
      const b = $(`.onode[data-k="${boss}"]`, map); if (!b) return;
      const live = n.classList.contains("live") || b.classList.contains("live") && n.classList.contains("lvl1");
      let dpath;
      if (n.classList.contains("lvl1")) {
        const [x1, y1] = pt(b, "bottom"), [x2, y2] = pt(n, "top"), my = (y1 + y2) / 2;
        dpath = `M${x1},${y1} C${x1},${my} ${x2},${my} ${x2},${y2}`;
      } else {
        const [x1, y1] = pt(b, "bottom"), r = n.getBoundingClientRect(), x2 = r.left - box.left, y2 = r.top + r.height / 2 - box.top, bx = x1 - (b.getBoundingClientRect().width / 2) + 16;
        dpath = `M${bx},${y1} L${bx},${y2 - 10} Q${bx},${y2} ${bx + 10},${y2} L${x2},${y2}`;
      }
      paths += `<path class="e ${live ? "live" : ""}" data-e="${n.dataset.k}" data-b="${boss}" d="${dpath}" style="--c:${n.style.getPropertyValue("--c")}"/>`;
    });
    svg.innerHTML = paths;
  }

  async function Org(view, params) {
    let d = await api("/api/company");
    let sel = params.get("a") || "", tab = params.get("tab") || "work", detail = null, detailStamp = null;
    let cursor = 0, queue = [], wire = [];
    const activity = {};   // agent -> {text, kind, at}
    const byKey = () => Object.fromEntries(d.agents.map((a) => [a.key, a]));
    const KIND = { said: ["chat", "Said"], meeting: ["users", "Meeting"], goal: ["target", "Goal"], start: ["play", "Started"], step: ["refresh", "Working"], delegate: ["board", "Delegated"], report: ["org", "Reported"], decision: ["check", "Decided"],
      idea: ["bulb", "Idea"], deliver: ["pen", "Delivered"], insight: ["sparkle", "Insight"], found: ["target", "Found"], sent: ["mail", "Sent"],
      received: ["chat", "Reply"], payment: ["coin", "Payment"], error: ["x", "Error"] };
    const PKT = { said: "#FF7AC6", goal: "var(--amber)", delegate: "var(--lime)", report: "var(--iris)", decision: "var(--lime)", found: "var(--cyan)", sent: "var(--cyan)", received: "var(--green)", payment: "var(--amber)", idea: "var(--amber)" };

    view.innerHTML = head("AI Company", "Agent control room", "Live: every dot is a real action — a task handed down, a report going up, a lead found, a message sent, a payment received.",
      `<button class="btn" id="runall">${icon("refresh")} Run everyone now</button><button class="btn" id="toggleco"></button>`) +
      `<div class="ctrl-stats" id="cstats"></div>
       <div class="ctrl"><div class="card orgmap" id="orgmap"></div><aside class="card agent-panel" id="apanel"></aside></div>`;

    // ── stats strip ──
    const drawStats = () => {
      const working = d.agents.filter((a) => a.status === "working").length, active = d.agents.filter((a) => a.enabled).length;
      const runs = Object.values(d.runs_24h).reduce((x, y) => x + y, 0), open = Object.values(d.open_tasks).reduce((x, y) => x + y, 0);
      const ai = d.llm.provider ? (d.llm.ok ? `<b class="cs-ok">AI · ${esc(d.llm.provider)}</b><span>${d.llm.used}/${d.llm.limit} calls today</span>` : `<b class="cs-bad">AI key refused</b><span title="${esc(d.llm.error)}">${esc((d.llm.error || "").slice(0, 80))}</span>`) : `<b>Rules mode</b><span>add an LLM key for reasoning</span>`;
      $("#cstats").innerHTML = `
        <div class="cs"><span class="cs-ic ${d.state.running ? "on" : ""}">${icon("bolt")}</span><div><b>${d.state.running ? "Company running" : "Company stopped"}</b><span>${active}/${d.agents.length} on duty · ${Number(d.state.speed) >= 15 ? "24/7 pace" : Number(d.state.speed) >= 5 ? "busy pace" : "relaxed pace"}</span></div></div>
        <div class="cs"><span class="cs-ic ${working ? "on" : ""}">${icon("refresh")}</span><div><b>${working ? `${working} working right now` : "Between runs"}</b><span>${fmt(runs)} runs in 24h</span></div></div>
        <div class="cs"><span class="cs-ic">${icon("board")}</span><div><b>${fmt(open)} open tasks</b><span>${fmt(d.snapshot.ops.tasks.done || 0)} completed</span></div></div>
        <div class="cs"><span class="cs-ic ${d.llm.provider && !d.llm.ok ? "bad" : d.llm.ok ? "on" : ""}">${icon("sparkle")}</span><div>${ai}</div></div>`;
      const t = $("#toggleco"); t.innerHTML = d.state.running ? `${icon("stop")} Stop company` : `${icon("play")} Start company`; t.className = `btn ${d.state.running ? "btn-dark" : "btn-primary"}`;
      hydrateIcons($("#cstats")); hydrateIcons(t);
    };

    // ── map (built once, updated in place) ──
    const nodeHTML = (a, boss) => `<button class="onode lvl${a.level}" data-k="${a.key}" data-boss="${boss}" style="--c:${a.color}">
      ${avatar(a, a.level === 0 ? "" : "sm")}
      <span class="on-txt"><b>${esc(a.name)}</b><small>${esc(a.title)}</small>
        <span class="on-act" data-act></span>
        <span class="on-meta"><i class="led" data-led></i><span data-st></span></span></span><span class="on-ping" data-ping></span></button>`;
    const buildMap = () => {
      const ceo = d.agents.find((a) => a.level === 0), cs = d.agents.filter((a) => a.level === 1);
      const map = $("#orgmap");
      map.innerHTML = `<svg class="edges"></svg><svg class="packets"></svg><div class="bubbles"></div>
        <div class="om-now" id="omnow"><span class="dot on"></span><span data-now>Waiting for the next action…</span></div>
        <a class="om-meet" id="ommeet" href="#/company-meetings" hidden></a>
        <div class="om-row om-ceo">${nodeHTML(ceo, "founder")}</div>
        <div class="om-cols">${cs.map((c) => `<div class="om-col">${nodeHTML(c, c.reports_to)}<div class="om-staff">${d.agents.filter((a) => a.reports_to === c.key).map((a) => nodeHTML(a, c.key)).join("")}</div></div>`).join("")}</div>
        <div class="om-world"><button class="onode world" data-k="world"><span class="globe-ic">${icon("globe")}</span><span class="on-txt"><b>Customers &amp; market</b><small data-worldtxt>businesses found, messages, replies, payments</small></span><span class="on-ping" data-ping></span></button></div>
        <div class="om-legend"><span><i class="pk" style="--c:var(--lime)"></i>task handed down</span><span><i class="pk" style="--c:var(--iris)"></i>report sent up</span><span><i class="pk" style="--c:var(--cyan)"></i>lead / message</span><span><i class="pk" style="--c:var(--amber)"></i>payment / idea</span><span><i class="led working"></i>working</span><span><i class="led off"></i>paused</span></div>`;
      hydrateIcons(map);
      $$(".onode[data-k]:not(.world)", map).forEach((b) => (b.onclick = () => selectAgent(b.dataset.k)));
      $(".onode.world", map).onclick = () => selectAgent("");
      updateNodes();
      requestAnimationFrame(() => drawEdges(map));
    };
    const drawMeet = () => {
      const el = $("#ommeet"); if (!el) return;
      const m = d.meeting; el.hidden = !m;
      if (m) el.innerHTML = `<span class="livepill sm"><i></i>LIVE</span> ${icon("users")} <b>${esc(m.title)}</b> <span>${m.attendees.map((k) => esc(byKey()[k]?.name || k)).join(", ")}</span><em>Watch →</em>`, hydrateIcons(el);
    };
    const updateNodes = () => {
      const map = $("#orgmap"); if (!map) return;
      const now = Date.now();
      d.agents.forEach((a) => {
        const n = $(`.onode[data-k="${a.key}"]`, map); if (!n) return;
        const act = activity[a.key], fresh = act && now - act.at < 45000;
        n.classList.toggle("sel", a.key === sel);
        n.classList.toggle("paused", !a.enabled);
        n.classList.toggle("working", a.status === "working" || (fresh && now - act.at < 6000));
        n.classList.toggle("live", !!fresh);
        const inMeet = d.meeting && d.meeting.attendees.includes(a.key);
        n.classList.toggle("inmeet", !!inMeet);
        n.classList.toggle("talking", !!(inMeet && d.meeting.speaker === a.key));
        $("[data-led]", n).className = `led ${a.status === "working" || (fresh && now - act.at < 6000) ? "working" : a.status} ${a.enabled ? "" : "off"}`;
        const open = d.open_tasks[a.key] || 0;
        $("[data-st]", n).innerHTML = `${inMeet ? `<span class="inm">In meeting</span>` : !a.enabled ? "Paused" : a.status === "working" ? "Working…" : a.status === "error" ? "Error" : `Next ${until(a.next_run_at)}`}${open ? ` · <em>${open} open</em>` : ""}`;
        const txt = fresh ? act.text : (a.last_summary || "Waiting for first run");
        const el = $("[data-act]", n);
        if (el.dataset.t !== txt) { el.dataset.t = txt; el.textContent = txt; el.classList.toggle("fresh", !!fresh); }
        const busy = a.status === "working" || (act && now - act.at < 9000);
        const edge = $(`svg.edges path[data-e="${a.key}"]`, map); if (edge) edge.classList.toggle("live", !!busy);
      });
    };

    // ── packets: real events animated between nodes ──
    const center = (k) => {
      const map = $("#orgmap"), n = k === "founder" ? $(`.onode[data-k="ceo"]`, map) : $(`.onode[data-k="${k}"]`, map);
      if (!n) return null;
      const r = n.getBoundingClientRect(), b = map.getBoundingClientRect();
      return k === "founder" ? [r.left + r.width / 2 - b.left, r.top - b.top - 30] : [r.left + r.width / 2 - b.left, r.top + r.height / 2 - b.top];
    };
    const fly = (from, to, color) => {
      const svg = $("svg.packets"); const a = center(from), z = center(to); if (!svg || !a || !z) return;
      const map = $("#orgmap").getBoundingClientRect();
      svg.setAttribute("viewBox", `0 0 ${map.width} ${map.height}`); svg.style.width = `${map.width}px`; svg.style.height = `${map.height}px`;
      const mx = (a[0] + z[0]) / 2 + (z[1] - a[1]) * .18, my = (a[1] + z[1]) / 2 - Math.abs(z[0] - a[0]) * .12;
      const ns = "http://www.w3.org/2000/svg";
      const path = document.createElementNS(ns, "path");
      path.setAttribute("d", `M${a[0]},${a[1]} Q${mx},${my} ${z[0]},${z[1]}`); path.setAttribute("class", "trail"); path.style.setProperty("--c", color);
      const dot = document.createElementNS(ns, "circle"); dot.setAttribute("r", "5"); dot.setAttribute("class", "pkt"); dot.style.setProperty("--c", color);
      svg.append(path, dot);
      const len = path.getTotalLength(), t0 = performance.now(), dur = Math.min(1500, 600 + len * 1.4);
      path.style.strokeDasharray = `${len}`; path.style.strokeDashoffset = `${len}`;
      const step = (t) => {
        const p = Math.min(1, (t - t0) / dur), e = p < .5 ? 2 * p * p : 1 - Math.pow(-2 * p + 2, 2) / 2;
        const pt = path.getPointAtLength(e * len); dot.setAttribute("cx", pt.x); dot.setAttribute("cy", pt.y);
        path.style.strokeDashoffset = `${len * (1 - e)}`;
        if (p < 1) requestAnimationFrame(step); else { ping(to); dot.remove(); path.classList.add("fade"); setTimeout(() => path.remove(), 900); }
      };
      requestAnimationFrame(step);
    };
    const bubbleAt = {};
    const bubble = (e) => {
      const map = $("#orgmap"), layer = $(".bubbles", map), n = $(`.onode[data-k="${e.agent}"]`, map); if (!layer || !n) return;
      bubbleAt[e.agent] = Date.now();
      const r = n.getBoundingClientRect(), b = map.getBoundingClientRect();
      const old = $(`.bub[data-k="${e.agent}"]`, layer); if (old) old.remove();
      const [ic] = KIND[e.kind] || ["sparkle"];
      const el = document.createElement("div");
      el.className = `bub k-${e.kind}`; el.dataset.k = e.agent;
      el.style.left = `${Math.min(b.width - 130, Math.max(130, r.left - b.left + r.width / 2))}px`; el.style.top = `${r.top - b.top - 8}px`;
      el.innerHTML = `${icon(ic)}<span>${esc(e.text.length > 90 ? e.text.slice(0, 88) + "…" : e.text)}</span>`;
      hydrateIcons(el); layer.append(el);
      setTimeout(() => el.classList.add("out"), 3600); setTimeout(() => el.remove(), 4200);
    };
    const ping = (k) => { const n = $(`.onode[data-k="${k === "founder" ? "ceo" : k}"] [data-ping]`, $("#orgmap")); if (!n) return; n.classList.remove("go"); void n.offsetWidth; n.classList.add("go"); };

    const play = (e) => {
      const a = byKey()[e.agent];
      activity[e.agent] = { text: e.text, kind: e.kind, at: Date.now() };
      if (e.kind === "said" && d.meeting) d.meeting.speaker = e.agent;
      if (e.kind === "meeting") refresh(false);
      ping(e.agent);
      const color = PKT[e.kind];
      const boss = a && a.reports_to;
      if (e.kind === "found" || e.kind === "received" || e.kind === "payment") fly("world", e.agent, color);
      else if (e.kind === "sent") fly(e.agent, "world", color);
      else if (e.to && e.to !== e.agent && (byKey()[e.to] || e.to === "founder")) fly(e.agent, e.to, color || "var(--iris)");
      else if (e.kind === "step" && /^Read company data/.test(e.text)) fly("world", e.agent, "var(--cyan)");      // pulls live data
      else if (e.kind === "step" && /^Lead engine searching/.test(e.text)) fly(e.agent, "world", "var(--cyan)");  // goes out to the market
      else if (e.kind === "step" && /^Picked up/.test(e.text) && boss && byKey()[boss]) fly(boss, e.agent, "var(--lime)");
      else if ((e.kind === "deliver" || e.kind === "insight") && boss && byKey()[boss]) fly(e.agent, boss, "var(--iris)");
      if (e.kind !== "found" || !(bubbleAt[e.agent] > Date.now() - 2500)) bubble(e);
      if (e.kind === "found" || e.kind === "sent" || e.kind === "received" || e.kind === "payment") { const w = $("[data-worldtxt]"); if (w) w.textContent = e.text; }
      const now = $("[data-now]"); if (now) now.innerHTML = `<b>${esc(a ? a.name : e.agent)}</b> ${esc(e.text)}`;
      wire.unshift(e); wire = wire.slice(0, 120);
      if (!sel) prependWire(e);
      updateNodes();
    };

    // ── right panel: live wire or agent ──
    const wireRow = (e, isNew) => {
      const a = byKey()[e.agent] || { name: e.agent === "founder" ? "You" : e.agent, color: "#888", status: "" };
      const to = e.to && byKey()[e.to] ? byKey()[e.to].name : e.to === "founder" ? "you" : "";
      const [ic, lbl] = KIND[e.kind] || ["sparkle", e.kind];
      return `<div class="wrow ${isNew ? "new" : ""} k-${e.kind}" data-go="${e.agent}">${avatar(a, "xs")}<div class="grow"><div class="wmeta"><b>${esc(a.name)}</b><span class="wk">${icon(ic)}${lbl}${to ? ` → ${esc(to)}` : ""}</span><span class="sub">${ago(new Date(e.ts * 1000).toISOString())}</span></div><p>${esc(e.text)}</p></div></div>`;
    };
    const prependWire = (e) => {
      const list = $("#wirelist"); if (!list) return;
      list.insertAdjacentHTML("afterbegin", wireRow(e, true)); hydrateIcons(list.firstElementChild);
      list.firstElementChild.onclick = () => byKey()[e.agent] && selectAgent(e.agent);
      while (list.children.length > 120) list.lastElementChild.remove();
      const empty = $("#wireempty"); if (empty) empty.remove();
    };
    const drawWire = () => {
      $("#apanel").innerHTML = `<div class="ap-tabs top"><button class="on">${icon("bolt")} Live wire</button><span class="sub" style="margin-left:auto;padding:10px 6px">every real action, newest first</span></div>
        <div class="wire" id="wirelist">${wire.length ? wire.map((e) => wireRow(e)).join("") : `<div class="empty" id="wireempty"><span class="spinner"></span><p style="margin-top:10px">Listening… the lead engine and agents report here the moment they act.</p></div>`}</div>`;
      hydrateIcons($("#apanel"));
      $$("[data-go]", $("#apanel")).forEach((r) => (r.onclick = () => byKey()[r.dataset.go] && selectAgent(r.dataset.go)));
    };
    const selectAgent = (k) => {
      sel = k; tab = "work"; history.replaceState(null, "", k ? `#/company-org?a=${k}` : "#/company-org");
      updateNodes();
      if (!k) return drawWire();
      loadPanel(true);
    };
    const loadPanel = async (force) => {
      if (!sel) return;
      const a = byKey()[sel]; if (!a) return;
      const stamp = a.last_run_at + a.status + (d.open_tasks[sel] || 0);
      if (!force && stamp === detailStamp) return;
      detailStamp = stamp;
      if (force) $("#apanel").innerHTML = '<div class="empty"><span class="spinner"></span></div>';
      detail = await api(`/api/company/agents/${sel}`);
      if (sel === detail.key) drawPanel();
    };
    const drawPanel = () => {
      const a = detail, last = a.runs[0], out = last?.output || {};
      const boss = byKey()[a.reports_to];
      const mine = wire.filter((e) => e.agent === a.key || e.to === a.key).slice(0, 30);
      const tabs = [["work", "Latest work"], ["live", `Live${mine.length ? ` · ${mine.length}` : ""}`], ["tasks", `Tasks${a.tasks.filter((t) => t.status !== "done").length ? ` · ${a.tasks.filter((t) => t.status !== "done").length}` : ""}`], ["history", "History"], ["role", "Settings"]];
      let body = "";
      if (tab === "work") {
        body = last ? `<div class="ap-sum"><div class="row between"><span class="badge ${last.mode === "ai" ? "b-violet" : "b-gray"}">${last.mode === "ai" ? "AI reasoning" : "Rules"}</span><span class="sub">${ago(last.at)} · ${last.seconds}s</span></div><p>${esc(last.summary)}</p></div>
          ${(out.insights || []).length ? `<div class="ap-block"><div class="eyebrow">Insights</div><ul class="insights">${out.insights.map((i) => `<li>${esc(i)}</li>`).join("")}</ul></div>` : ""}
          ${(out.deliverables || []).map((x) => `<div class="ap-block deliverable"><div class="row between"><b>${esc(x.title)}</b>${L.copyBtn(x.body)}</div>${md(x.body)}</div>`).join("")}`
          : `<div class="empty" style="padding:40px 10px"><p>${esc(a.name)} hasn't run yet — press Run now.</p></div>`;
      } else if (tab === "live") {
        body = mine.length ? `<div class="wire flat">${mine.map((e) => wireRow(e)).join("")}</div>` : '<p class="muted">No live actions since you opened this page.</p>';
      } else if (tab === "tasks") {
        body = `<div class="ap-assign"><input class="input" data-tt placeholder="Give ${esc(a.name)} a task…" maxlength="300"><div class="row"><select class="select" data-tp style="width:auto"><option value="high">High</option><option value="medium" selected>Medium</option><option value="low">Low</option></select><button class="btn btn-primary btn-sm" data-tadd>${icon("plus")} Assign</button></div></div>
          ${a.tasks.length ? `<div class="tlist">${a.tasks.map(taskRow).join("")}</div>` : '<p class="muted">No tasks yet.</p>'}`;
      } else if (tab === "history") {
        body = `<div class="timeline">${a.runs.map((r) => `<div class="tl"><i class="${r.error ? "err" : r.mode}"></i><div><span class="sub">${ago(r.at)} · ${r.mode}${r.seconds ? ` · ${r.seconds}s` : ""}</span><p>${esc(r.summary)}</p></div></div>`).join("") || '<p class="muted">No runs yet.</p>'}</div>`;
      } else {
        body = `<div class="ap-block"><div class="eyebrow">Mandate</div><p style="margin:6px 0 0">${esc(a.mandate)}</p></div>
          <div class="ap-block"><div class="eyebrow">Works every</div><div class="cadence">${[5, 10, 15, 30, 60, 120, 240].map((m) => `<button data-cad="${m}" class="${a.cadence_min === m ? "on" : ""}">${m < 60 ? `${m}m` : `${m / 60}h`}</button>`).join("")}<input class="input" type="number" min="1" max="1440" value="${a.cadence_min}" data-cadin title="Custom minutes"></div></div>
          <div class="ap-block"><div class="eyebrow">Reporting line</div><div class="chips">${boss ? `<button class="chip-agent" data-go="${boss.key}">${avatar(boss, "xs")}Reports to ${esc(boss.name)}</button>` : '<span class="sub">Reports to you, the founder</span>'}${a.reports.map((r) => `<button class="chip-agent" data-go="${r.key}">${avatar(r, "xs")}${esc(r.name)}</button>`).join("")}</div></div>`;
      }
      $("#apanel").innerHTML = `
        <div class="ap-head" style="--c:${a.color}">
          <div class="row" style="gap:14px">${avatar(byKey()[a.key] || a, "lg")}<div style="min-width:0;flex:1"><h2>${esc(a.name)}</h2><span>${esc(a.title)} · ${esc(a.dept)}</span></div><button class="btn btn-ghost btn-sm" data-back title="Back to live wire">${icon("x")}</button></div>
          <div class="ap-kpis"><div><b>${fmt(byKey()[a.key]?.runs || 0)}</b><span>runs</span></div><div><b>${fmt(d.runs_24h[a.key] || 0)}</b><span>last 24h</span></div><div><b>${a.enabled ? until(a.next_run_at).replace("in ", "") : "—"}</b><span>next run</span></div><div><b>${a.cadence_min < 60 ? `${a.cadence_min}m` : `${(a.cadence_min / 60).toFixed(a.cadence_min % 60 ? 1 : 0)}h`}</b><span>cadence</span></div></div>
          <div class="row" style="gap:8px"><button class="btn btn-primary btn-sm" data-run>${icon("play")} Run now</button><button class="btn btn-sm" data-toggle>${a.enabled ? `${icon("stop")} Pause` : `${icon("play")} Resume`}</button>${a.last_error ? `<span class="badge b-red" title="${esc(a.last_error)}">last run failed</span>` : ""}</div>
        </div>
        <div class="ap-tabs">${tabs.map(([k, t]) => `<button data-tab="${k}" class="${tab === k ? "on" : ""}">${t}</button>`).join("")}</div>
        <div class="ap-body">${body}</div>`;
      const P = $("#apanel");
      hydrateIcons(P);
      $("[data-back]", P).onclick = () => selectAgent("");
      $$("[data-tab]", P).forEach((b) => (b.onclick = () => { tab = b.dataset.tab; drawPanel(); }));
      $$("[data-go]", P).forEach((b) => (b.onclick = () => byKey()[b.dataset.go] && selectAgent(b.dataset.go)));
      $("[data-run]", P).onclick = async (e) => {
        const btn = e.currentTarget; btn.disabled = true; btn.innerHTML = '<span class="spinner sm"></span> Working…';
        try { const r = await api(`/api/company/agents/${a.key}/run`, { method: "POST" }); if (r.error) toast(r.error, true); } catch (err) { toast(err.message, true); }
        await refresh(true);
      };
      $("[data-toggle]", P).onclick = async () => { await api(`/api/company/agents/${a.key}`, { method: "PUT", body: { enabled: !a.enabled } }); refresh(true); };
      $$("[data-cad]", P).forEach((b) => (b.onclick = async () => { await api(`/api/company/agents/${a.key}`, { method: "PUT", body: { cadence_min: Number(b.dataset.cad) } }); toast("Cadence updated"); refresh(true); }));
      const ci = $("[data-cadin]", P); if (ci) ci.onchange = async () => { await api(`/api/company/agents/${a.key}`, { method: "PUT", body: { cadence_min: Number(ci.value) } }); refresh(true); };
      const add = $("[data-tadd]", P);
      if (add) add.onclick = async () => {
        const title = $("[data-tt]", P).value.trim(); if (title.length < 3) return toast("Write a task", true);
        await api("/api/company/tasks", { method: "POST", body: { title, assignee: a.key, priority: $("[data-tp]", P).value } });
        toast(`Assigned to ${a.name}`); refresh(true);
      };
    };

    const refresh = async (forcePanel) => { d = await api("/api/company"); drawStats(); updateNodes(); drawMeet(); if (sel) await loadPanel(!!forcePanel); };
    const poll = async () => {
      try {
        const r = await api(`/api/company/events?after=${cursor}`);
        if (r.items.length) { cursor = r.items[r.items.length - 1].id; queue.push(...r.items); }
        if (r.last < cursor) cursor = r.last;  // server restarted
      } catch {}
    };

    $("#runall").onclick = async (e) => { e.currentTarget.disabled = true; await api("/api/company/run-all", { method: "POST" }); toast("Every agent is starting a cycle — watch the map"); setTimeout(() => ($("#runall") && ($("#runall").disabled = false)), 5000); };
    $("#toggleco").onclick = async () => { await api(`/api/company/${d.state.running ? "stop" : "start"}`, { method: "POST" }); refresh(); sideBadges(); };

    // boot: history without animation, then live
    const hist = await api("/api/company/events?after=0");
    wire = hist.items.slice().reverse().slice(0, 80);
    hist.items.slice(-60).forEach((e) => { activity[e.agent] = { text: e.text, kind: e.kind, at: e.ts * 1000 }; });
    cursor = hist.last;
    drawStats(); buildMap(); drawMeet();
    sel ? loadPanel(true) : drawWire();
    const onResize = () => drawEdges($("#orgmap"));
    window.addEventListener("resize", onResize);

    // playback loop: paces bursts so every action is visible
    let alive = true;
    const pump = () => {
      if (!document.body.contains($("#orgmap"))) { alive = false; window.removeEventListener("resize", onResize); return; }
      if (queue.length) play(queue.shift());
      setTimeout(pump, queue.length > 20 ? 180 : queue.length > 6 ? 420 : 750);
    };
    pump();
    every(() => alive && poll(), 1500);
    every(() => alive && refresh(false), 6000);
    every(() => alive && updateNodes(), 1000);
  }

  const PRI = { high: "b-red", medium: "b-amber", low: "b-gray" };
  const TST = { todo: "b-gray", doing: "b-blue", blocked: "b-red", done: "b-green" };
  function taskRow(t) {
    return `<div class="trow"><span class="badge ${TST[t.status]}">${t.status}</span><span class="grow"><b>${esc(t.title)}</b>${t.result ? `<small>${esc(t.result.slice(0, 220))}</small>` : t.detail ? `<small>${esc(t.detail.slice(0, 220))}</small>` : ""}</span><span class="badge ${PRI[t.priority]}">${t.priority}</span><span class="sub">${ago(t.created_at)}</span></div>`;
  }

  // ─────────────────────────── HQ ───────────────────────────
  async function HQ(view) {
    let d = await api("/api/company");
    if (!d.snapshot.profile.setup_done) location.hash = "#/company-setup?first=1";
    const draw = () => {
      const s = d.snapshot, f = s.finance, st = s.stage, cur = f.currency, wa = s.reach.whatsapp;
      const ladder = ["Day zero", "First revenue", "Traction", "Scale", "Expansion", "Category leader"];
      const byKey = Object.fromEntries(d.agents.map((a) => [a.key, a]));
      const pending = s.ops.approvals_pending;
      view.innerHTML = `
        <section class="hq-hero">
          <div class="hq-top">
            <div><div class="eyebrow" style="color:#3DDC97">AI Company · Headquarters</div><h1>${esc(s.profile.name)}</h1><p>${esc(s.profile.goal)}</p></div>
            <div class="hq-ctl">
              <span class="auto-pill ${d.policy.mode === "autonomous" ? "" : "off"}" title="Autonomous: agents act without approval, within your guardrails">${d.policy.mode === "autonomous" ? "● Fully autonomous" : "Approval mode"}</span>
              <span class="mode ${d.llm.ok ? "ai" : d.llm.provider ? "bad" : ""}" title="${d.llm.error ? esc(d.llm.error) : d.llm.provider ? `Daily AI calls used: ${d.llm.used}/${d.llm.limit}` : "Agents run on built-in business rules over your real data. Add OPENAI_API_KEY, GROQ_API_KEY or LLM_BASE_URL (Ollama) in .env for full AI reasoning."}">${d.llm.provider ? (d.llm.ok ? `${icon("sparkle")} AI: ${esc(d.llm.provider)} · ${d.llm.used}/${d.llm.limit} calls` : `${icon("x")} AI key refused — rules mode`) : `${icon("gear")} Rules mode — add an LLM key for AI`}</span>
              <select class="select dark" id="speed" title="How fast agents run">${[[1, "Relaxed (hourly)"], [5, "Busy"], [15, "24/7 always-on"], [30, "Max — every minute"]].map(([v, t]) => `<option value="${v}" ${Number(d.state.speed) === v ? "selected" : ""}>${t}</option>`).join("")}</select>
              <button class="btn" id="runall">${icon("refresh")} Run everyone now</button>
              <button class="btn ${d.state.running ? "btn-dark stopbtn" : "btn-coral"}" id="toggle">${d.state.running ? `${icon("stop")} Stop company` : `${icon("play")} Start company`}</button>
            </div>
          </div>
          <div class="ladder">${ladder.map((n, i) => `<div class="rung ${i < st.index ? "done" : i === st.index ? "now" : ""}"><span class="dot">${i < st.index ? "✓" : i + 1}</span><b>${n}</b>${i === st.index ? `<div class="prog"><i style="width:${Math.max(3, st.progress * 100)}%"></i></div><small>${esc(st.goal)}</small>` : ""}</div>`).join("")}</div>
        </section>

        <div class="grid g-6" style="margin-top:18px">
          ${kpi("coin", "Cash", money(f.cash, cur), f.runway_months ? `${f.runway_months} months runway` : "No burn")}
          ${kpi("fire", "MRR", money(f.mrr, cur), `ARR ${money(f.arr, cur)}`, "accent")}
          ${kpi("target", "Pipeline value", money(s.pipeline.weighted_value, cur), `win rate ${pct(s.pipeline.win_rate)}`)}
          ${kpi("whatsapp", "On WhatsApp", fmt(wa.confirmed + wa.likely), `${fmt(wa.confirmed)} confirmed · ${fmt(wa.unlikely)} landline-only`)}
          ${kpi("chat", "Conversations", fmt(d.sales.conversations), `${fmt(Object.values(d.sales.sent_24h).reduce((a, b) => a + b, 0))} sent · ${fmt(d.sales.received_24h)} replies (24h)`)}
          ${kpi("bulb", "Ideas today", fmt(d.ideas_today), `${fmt(s.ops.ideas.build || 0)} ready to build`)}
        </div>
        ${!(d.channels.email || d.channels.whatsapp) ? `<a class="card setup-banner" href="#/company-connections"><span class="ic">${icon("plug")}</span><span class="grow"><b>Connect a sending channel to go fully autonomous</b><small>Your agents are running, but nothing can reach a real customer until email (SMTP) or WhatsApp is connected. Add Stripe so payments land automatically.</small></span><span class="btn btn-primary">Open Connections →</span></a>` : ""}

        <div class="grid hq-grid" style="margin-top:16px">
          <div class="card">
            <div class="card-head"><div><h2 class="sec">Founder brief from ${esc(byKey.ceo?.name || "CEO")}</h2><span class="sub">${d.brief_at ? `written ${ago(d.brief_at)}` : "The CEO writes this every run"}</span></div><button class="btn btn-sm" data-agent="ceo">Open Ava</button></div>
            <div class="card-pad">${d.brief ? md(d.brief) : '<div class="empty" style="padding:30px"><p>Start the company or press <b>Run everyone now</b> — the CEO writes your brief after reading every report.</p></div>'}</div>
          </div>
          <div class="card">
            <div class="card-head"><div><h2 class="sec">Live activity</h2><span class="sub">${d.state.running ? '<span class="dot on"></span> company running' : "company stopped"}</span></div><a class="btn btn-sm" href="#/company-floor">${icon("chat")} Sales floor</a></div>
            <div class="feed">${d.runs.length ? d.runs.map((r) => { const a = byKey[r.agent] || { name: r.agent, color: "#999", status: "" }; return `<button class="feed-row" data-agent="${r.agent}">${avatar(a, "sm")}<span class="grow"><b>${esc(a.name)}</b> <span class="muted">${esc(a.title || "")}</span><span class="txt">${esc(r.summary)}</span><span class="tags">${r.counts.tasks ? `<span class="badge b-blue">${r.counts.tasks} task${r.counts.tasks > 1 ? "s" : ""}</span>` : ""}${r.counts.approvals ? `<span class="badge b-coral">${r.counts.approvals} for approval</span>` : ""}${r.counts.ideas ? `<span class="badge b-amber">${r.counts.ideas} idea${r.counts.ideas > 1 ? "s" : ""}</span>` : ""}${r.counts.deliverables ? `<span class="badge b-teal">${r.counts.deliverables} deliverable</span>` : ""}${r.mode === "ai" ? '<span class="badge b-violet">AI</span>' : ""}</span></span><span class="sub">${ago(r.at)}</span></button>`; }).join("") : '<div class="empty" style="padding:30px"><p>No activity yet.</p></div>'}</div>
          </div>
        </div>

        <div class="card" style="margin-top:16px"><div class="card-head"><h2 class="sec">Leadership team</h2><a class="btn btn-sm" href="#/company-org">${icon("org")} Control room</a></div>
          <div class="team">${d.agents.filter((a) => a.level <= 1).map((a) => agentCard(a)).join("")}</div></div>`;
      hydrateIcons(view);
      $("#toggle").onclick = async () => { await api(`/api/company/${d.state.running ? "stop" : "start"}`, { method: "POST" }); toast(d.state.running ? "Company stopped" : "Company started — agents wake on their schedules"); refresh(); sideBadges(); };
      $("#runall").onclick = async (e) => { e.currentTarget.disabled = true; await api("/api/company/run-all", { method: "POST" }); toast("Every agent is running a cycle — watch the activity feed"); };
      $("#speed").onchange = async (e) => { await api("/api/company/speed", { method: "PUT", body: { speed: Number(e.target.value) } }); toast("Pace updated — agents rescheduled now"); };
      $$("[data-agent]", view).forEach((b) => (b.onclick = () => openAgent(b.dataset.agent)));
    };
    const refresh = async () => { if (document.querySelector(".drawer")) return; d = await api("/api/company"); draw(); };
    draw();
    every(refresh, 5000);
  }

  function kpi(ic, label, value, foot, cls = "") {
    return `<div class="card kpi ${cls}"><div class="label">${icon(ic)}${label}</div><div class="value">${value}</div><div class="foot">${foot}</div></div>`;
  }
  function agentCard(a) {
    return `<button class="agent-card" data-agent="${a.key}" style="--c:${a.color}">
      <div class="row">${avatar(a)}<div style="min-width:0;text-align:left"><b>${esc(a.name)}</b><small>${esc(a.title)}</small></div></div>
      <p>${esc(a.last_summary || "Waiting for first run…")}</p>
      <div class="foot"><span>${a.enabled ? (a.status === "working" ? '<span class="dot on"></span> working' : `next ${until(a.next_run_at)}`) : "paused"}</span><span>${fmt(a.runs)} runs</span></div>
    </button>`;
  }

  // ─────────────────────────── Approvals inbox ───────────────────────────
  const KIND = { outreach: ["First messages", "whatsapp"], followup: ["Follow-ups", "refresh"], idea: ["Ideas", "bulb"], autopilot: ["Lead engine", "bolt"], content: ["Content", "pen"] };
  async function Inbox(view, params) {
    let kind = params.get("kind") || "";
    let status = "auto-approved,approved";
    const load = async () => {
      const data = await api(`/api/company/approvals?status=${status}${kind ? `&kind=${kind}` : ""}`);
      const total = Object.values(data.pending_by_kind).reduce((a, b) => a + b, 0);
      view.innerHTML = head("AI Company", "Decision log", "Every decision your agents made on their own — retargeting the lead engine, approving ideas, publishing content. Switch to approval mode in Connections if you ever want to review first.",
        `<div class="seg-ctl">${[["auto-approved,approved", "Executed"], ["auto-rejected,rejected", "Rejected"], ["pending", "Waiting"]].map(([v, t]) => `<button data-status="${v}" class="${status === v ? "on" : ""}">${t}</button>`).join("")}</div>`) +
        `<div class="tabs">${[["", `All (${total})`], ...Object.entries(KIND).map(([k, [t]]) => [k, `${t}${data.pending_by_kind[k] ? ` (${data.pending_by_kind[k]})` : ""}`])].map(([k, t]) => `<button data-kind="${k}" class="${kind === k ? "on" : ""}">${t}</button>`).join("")}</div>
        <div class="inbox">${data.items.length ? data.items.map(approvalCard).join("") : `<div class="card empty"><div class="ico">${icon("check")}</div><h3>All clear</h3><p>Nothing ${status} here. Agents add items as they work.</p></div>`}</div>`;
      hydrateIcons(view);
      $$("[data-kind]", view).forEach((b) => (b.onclick = () => { kind = b.dataset.kind; load(); }));
      $$("[data-status]", view).forEach((b) => (b.onclick = () => { status = b.dataset.status; load(); }));
      $$("[data-lead]", view).forEach((b) => (b.onclick = () => openLead(Number(b.dataset.lead))));
      $$("[data-decide]", view).forEach((b) => (b.onclick = async () => {
        const card = b.closest("[data-aid]"), id = card.dataset.aid, dec = b.dataset.decide;
        const msgEl = $("textarea", card);
        let message = msgEl ? msgEl.value : null;
        if (b.dataset.dnc) message = "__do_not_contact__";
        let win = null;
        if (dec === "approved" && b.dataset.open) win = window.open("about:blank", "_blank"); // open synchronously so popup blockers allow it
        try {
          const r = await api(`/api/company/approvals/${id}/decide`, { method: "POST", body: { decision: dec, message } });
          if (win && r.payload.link) { win.opener = null; win.location = r.payload.link; } else if (win) win.close();
          card.classList.add("gone"); setTimeout(() => card.remove(), 250);
          sideBadges();
        } catch (e) { if (win) win.close(); toast(e.message, true); }
      }));
    };
    await load();
  }

  function approvalCard(a) {
    const p = a.payload || {};
    const by = `<span class="sub">from ${esc(a.requested_by.toUpperCase())} · ${ago(a.created_at)}</span>`;
    const pending = a.status === "pending";
    const auto = a.status.startsWith("auto-");
    let body = "", actions = "";
    if (a.kind === "outreach" || a.kind === "followup") {
      const wa = p.channel === "whatsapp";
      body = `<div class="row" style="gap:8px;flex-wrap:wrap"><span class="badge ${wa ? "b-green" : "b-blue"}">${icon(wa ? "whatsapp" : "mail")} ${wa ? "WhatsApp" : "Email"} → ${esc(p.to || "")}</span>${p.wa_status ? L.waBadge(p.wa_status) : ""}<button class="btn btn-sm btn-ghost" data-lead="${p.lead_id}">View lead</button></div>
        <textarea class="input msg" rows="4" ${pending ? "" : "readonly"}>${esc(p.message)}</textarea>`;
      actions = pending ? `<button class="btn btn-primary" data-decide="approved" data-open="1">${icon(wa ? "whatsapp" : "mail")} Approve & open ${wa ? "WhatsApp" : "email"}</button><button class="btn" data-decide="rejected">Skip</button>${a.kind === "outreach" ? '<button class="btn btn-ghost btn-danger" data-decide="rejected" data-dnc="1">Do not contact</button>' : ""}` : (p.link ? `<a class="btn btn-sm" href="${esc(p.link)}" target="_blank" rel="noopener">Open again</a>` : "");
    } else if (a.kind === "content") {
      body = (p.posts || []).map((x) => `<div class="post">${esc(x)}${L.copyBtn(x)}</div>`).join("");
      actions = pending ? `<button class="btn btn-primary" data-decide="approved">${icon("check")} Mark published</button><button class="btn" data-decide="rejected">Discard</button>` : "";
    } else if (a.kind === "autopilot") {
      body = `<div class="chips">${(p.categories || []).map((c) => `<span class="badge b-teal">${esc(c)}</span>`).join("")}</div>${(p.countries || []).length ? `<div class="chips" style="margin-top:6px">${p.countries.map((c) => `<span class="badge b-blue">${esc(c)}</span>`).join("")}</div>` : ""}`;
      actions = pending ? `<button class="btn btn-primary" data-decide="approved">${icon("bolt")} Apply to Autopilot</button><button class="btn" data-decide="rejected">Keep current</button>` : "";
    } else if (a.kind === "idea") {
      actions = pending ? `<button class="btn btn-primary" data-decide="approved">${icon("check")} Approve — PM writes the spec</button><button class="btn" data-decide="rejected">Reject</button><a class="btn btn-ghost" href="#/company-ideas">See in Ideas lab</a>` : "";
    }
    return `<div class="card appr" data-aid="${a.id}"><div class="appr-head"><span class="kind">${icon((KIND[a.kind] || ["", "inbox"])[1])}</span><div class="grow"><b>${esc(a.title)}</b><div class="sub">${esc(a.detail)}</div></div>${by}</div>${body ? `<div class="appr-body">${body}</div>` : ""}${actions ? `<div class="appr-actions">${actions}</div>` : `<div class="appr-actions"><span class="badge ${a.status.endsWith("approved") ? "b-green" : "b-gray"}">${auto ? "⚡ executed automatically" : esc(a.status)}</span>${a.decided_at ? `<span class="sub">${ago(a.decided_at)}</span>` : ""}</div>`}</div>`;
  }

  // ─────────────────────────── Ideas lab ───────────────────────────
  const VERDICT = { build: ["b-green", "Build"], test: ["b-blue", "Test first"], park: ["b-amber", "Park"], kill: ["b-red", "Kill"], untested: ["b-gray", "Untested"] };
  async function Ideas(view) {
    let filter = "";
    const load = async () => {
      const items = await api(`/api/company/ideas${filter ? `?verdict=${filter}` : ""}`);
      view.innerHTML = head("AI Company", "Ideas lab", "R&D proposes new products, features and markets from what your lead data shows businesses are missing. QA scores each one and writes a cheap real-world experiment with pass/kill numbers before you spend money.",
        `<button class="btn btn-primary" id="gen">${icon("sparkle")} Find ideas now</button>`) +
        `<div class="tabs">${[["", "All"], ["build", "Build"], ["test", "Test first"], ["park", "Park"], ["kill", "Kill"], ["untested", "Untested"]].map(([k, t]) => `<button data-v="${k}" class="${filter === k ? "on" : ""}">${t}</button>`).join("")}</div>
        <div class="ideas">${items.length ? items.map(ideaCard).join("") : `<div class="card empty"><div class="ico">${icon("bulb")}</div><h3>No ideas yet</h3><p>Press “Find ideas now” or start the company.</p></div>`}</div>`;
      hydrateIcons(view);
      $$("[data-v]", view).forEach((b) => (b.onclick = () => { filter = b.dataset.v; load(); }));
      $("#gen").onclick = async (e) => {
        const b = e.currentTarget; b.disabled = true; b.innerHTML = '<span class="spinner sm"></span> R&D + QA working…';
        try { await api("/api/company/agents/rnd/run", { method: "POST" }); await api("/api/company/agents/qa/run", { method: "POST" }); } catch (err) { toast(err.message, true); }
        load();
      };
      $$("[data-istatus]", view).forEach((b) => (b.onclick = async () => { await api(`/api/company/ideas/${b.dataset.id}`, { method: "PUT", body: { status: b.dataset.istatus } }); toast("Updated"); load(); }));
      $$(".idea-card .more", view).forEach((b) => (b.onclick = () => b.closest(".idea-card").classList.toggle("open")));
    };
    await load();
  }

  function ideaCard(i) {
    const [vc, vt] = VERDICT[i.verdict] || VERDICT.untested;
    const v = i.validation || {};
    const sc = Object.entries(i.scores || {}).filter(([k]) => k !== "risk");
    return `<div class="card idea-card">
      <div class="idea-top"><div class="idea-score ${i.total >= 72 ? "hi" : i.total >= 58 ? "mid" : ""}">${i.total || "—"}</div>
        <div class="grow"><div class="row" style="gap:6px;flex-wrap:wrap"><span class="badge ${vc}">${vt}</span><span class="badge b-gray">${esc(i.kind)}</span>${i.status !== "new" ? `<span class="badge b-ink">${esc(i.status)}</span>` : ""}<span class="sub">${ago(i.created_at)}</span></div><h3>${esc(i.title)}</h3></div></div>
      <p><b>Problem.</b> ${esc(i.problem)}</p><p><b>Solution.</b> ${esc(i.solution)}</p>
      <div class="idea-meta"><span>${icon("users")} ${esc(i.customer || "—")}</span><span>${icon("coin")} ${esc(i.revenue_model || "—")}</span>${i.evidence?.matching_leads ? `<span>${icon("vault")} ${fmt(i.evidence.matching_leads)} matching leads in your DB</span>` : ""}</div>
      ${sc.length ? `<div class="scores">${sc.map(([k, n]) => `<div><span>${esc(k)}</span><div class="bar"><i style="width:${n * 10}%"></i></div><b>${n}</b></div>`).join("")}</div>` : ""}
      ${v.experiment ? `<button class="btn btn-sm btn-ghost more">Real-world test plan ▾</button><div class="plan"><p><b>Hypothesis:</b> ${esc(v.hypothesis)}</p><ol>${v.experiment.map((x) => `<li>${esc(x)}</li>`).join("")}</ol><p><b>Pass:</b> ${esc(v.pass)}<br><b>Kill:</b> ${esc(v.kill)}<br><b>Cost:</b> ${esc(v.cost)} · <b>Time:</b> ${v.days} days</p>${i.scores?.risk ? `<p><b>Risk:</b> ${esc(i.scores.risk)}</p>` : ""}${v.spec ? `<div class="spec"><div class="eyebrow">PM spec</div>${md(v.spec)}</div>` : ""}</div>` : ""}
      <div class="row" style="margin-top:10px;gap:6px">${i.status !== "approved" ? `<button class="btn btn-sm" data-istatus="approved" data-id="${i.id}">Approve</button>` : ""}${i.status !== "shipped" ? `<button class="btn btn-sm" data-istatus="shipped" data-id="${i.id}">Mark shipped</button>` : ""}${i.status !== "rejected" ? `<button class="btn btn-sm btn-ghost" data-istatus="rejected" data-id="${i.id}">Reject</button>` : ""}</div>
    </div>`;
  }

  // ─────────────────────────── Work board ───────────────────────────
  async function Tasks(view) {
    const [tasks, co] = await Promise.all([api("/api/company/tasks?limit=400"), api("/api/company")]);
    const names = Object.fromEntries(co.agents.map((a) => [a.key, a]));
    const cols = [["todo", "To do"], ["doing", "Doing"], ["blocked", "Blocked"], ["done", "Done"]];
    view.innerHTML = head("AI Company", "Work board", "Every task in the company — who asked, who's doing it, and the result. Blocked tasks usually need AI mode or your decision.",
      `<button class="btn btn-primary" id="newt">${icon("plus")} New task</button>`) +
      `<div class="kanban">${cols.map(([k, t]) => { const list = tasks.filter((x) => x.status === k).slice(0, k === "done" ? 40 : 200); return `<div class="kcol"><div class="khead"><b>${t}</b><span>${tasks.filter((x) => x.status === k).length}</span></div>${list.map((x) => { const a = names[x.assignee] || { name: x.assignee, color: "#999" }; return `<div class="kcard" data-agent="${x.assignee}"><div class="row between"><span class="badge ${PRI[x.priority]}">${x.priority}</span><span class="sub">${ago(x.created_at)}</span></div><b>${esc(x.title)}</b>${x.result ? `<small>${esc(x.result.slice(0, 160))}</small>` : x.detail ? `<small>${esc(x.detail.slice(0, 160))}</small>` : ""}<div class="row" style="gap:6px;margin-top:6px">${avatar(a, "xs")}<span class="sub">${esc(a.name)} ← ${esc((names[x.created_by] || { name: x.created_by }).name)}</span></div></div>`; }).join("") || '<p class="muted" style="font-size:12.5px;padding:6px">Empty</p>'}</div>`; }).join("")}</div>`;
    hydrateIcons(view);
    $$("[data-agent]", view).forEach((b) => (b.onclick = () => openAgent(b.dataset.agent)));
    $("#newt").onclick = () => { location.hash = "#/company-org?a=ceo&tab=tasks"; };
  }

  // ─────────────────────────── Finance ───────────────────────────
  async function Finance(view) {
    const [co, ledger] = await Promise.all([api("/api/company"), api("/api/company/ledger")]);
    const f = co.snapshot.finance, cur = f.currency;
    view.innerHTML = head("AI Company", "Finance", "Log money in and out — your CFO and Finance Analyst compute runway, burn and profit from it, and every agent plans around real cash.") +
      `<div class="grid g-6">${kpi("coin", "Cash", money(f.cash, cur), "start cash + income − expenses")}${kpi("fire", "MRR", money(f.mrr, cur), "recurring income", "accent")}${kpi("calendar", "Revenue 30d", money(f.revenue_30d, cur), "")}${kpi("download", "Expenses 30d", money(f.expenses_30d, cur), "")}${kpi("target", "Profit 30d", money(f.profit_30d, cur), "", f.profit_30d < 0 ? "coral" : "")}${kpi("refresh", "Runway", f.runway_months ? `${f.runway_months} mo` : "∞", f.burn ? `burn ${money(f.burn, cur)}/mo` : "not burning cash")}</div>
      <div class="grid g-2" style="margin-top:16px;align-items:start">
        <div class="card card-pad"><h2 class="sec" style="margin-bottom:12px">Add a transaction</h2>
          <div class="form-grid">
            <div class="seg-ctl" id="kind"><button class="on" data-v="income">Income</button><button data-v="expense">Expense</button></div>
            <input class="input" id="amt" type="number" min="0" step="0.01" placeholder="Amount (${esc(cur)})">
            <input class="input" id="cat" placeholder="Category (e.g. Client work, Hosting, Ads)" maxlength="60">
            <input class="input" id="note" placeholder="Note (e.g. Website for Cafe Rio)" maxlength="300">
            <label class="row" style="gap:8px"><input type="checkbox" id="rec"> Repeats monthly (retainer / subscription)</label>
            <button class="btn btn-primary" id="add">${icon("plus")} Add</button>
          </div></div>
        <div class="card"><div class="card-head"><h2 class="sec">Transactions</h2><span class="sub">${ledger.length}</span></div>
          ${ledger.length ? `<div class="table-wrap"><table class="t"><thead><tr><th>Date</th><th>Note</th><th>Category</th><th style="text-align:right">Amount</th><th></th></tr></thead><tbody>${ledger.map((e) => `<tr><td>${esc(e.date.slice(0, 10))}</td><td>${esc(e.note)}${e.recurring ? ' <span class="badge b-teal">monthly</span>' : ""}</td><td>${esc(e.category)}</td><td style="text-align:right;font-weight:600;color:${e.kind === "income" ? "var(--green)" : "var(--red)"}">${e.kind === "income" ? "+" : "−"}${money(e.amount, cur)}</td><td><button class="btn btn-ghost btn-sm" data-del="${e.id}">${icon("trash")}</button></td></tr>`).join("")}</tbody></table></div>` : '<p class="muted" style="padding:16px 20px;margin:0">No transactions yet. Add your first income or expense.</p>'}</div>
      </div>`;
    hydrateIcons(view);
    let kind = "income";
    $$("#kind button").forEach((b) => (b.onclick = () => { kind = b.dataset.v; $$("#kind button").forEach((x) => x.classList.toggle("on", x === b)); }));
    $("#add").onclick = async () => {
      const amount = Number($("#amt").value);
      if (!(amount > 0)) return toast("Enter an amount", true);
      await api("/api/company/ledger", { method: "POST", body: { kind, amount, category: $("#cat").value, note: $("#note").value, recurring: $("#rec").checked } });
      toast("Saved"); Finance(view);
    };
    $$("[data-del]", view).forEach((b) => (b.onclick = async () => { if (!confirm("Delete this transaction?")) return; await api(`/api/company/ledger/${b.dataset.del}`, { method: "DELETE" }); Finance(view); }));
  }

  // ─────────────────────────── Setup ───────────────────────────
  async function Setup(view, params) {
    const p = await api("/api/company/profile");
    const fld = (k, label, hint, type = "text") => `<label class="fld"><span>${label}</span>${type === "area" ? `<textarea class="input" rows="2" data-k="${k}">${esc(p[k])}</textarea>` : `<input class="input" type="${type}" data-k="${k}" value="${esc(p[k])}">`}<small>${hint}</small></label>`;
    view.innerHTML = head("AI Company", params.get("first") ? "Set up your company" : "Company setup", "Your agents use this to plan, price and write. Change it any time.") +
      `<div class="card card-pad setup">
        ${fld("name", "Company name", "Shown on HQ and used in messages.")}
        ${fld("goal", "Big goal", "The CEO measures everything against this.", "area")}
        ${fld("mission", "Mission", "One sentence: who you help and how.", "area")}
        ${fld("offer", "What you sell", "Agents pitch and write content about this.", "area")}
        ${fld("market", "Target market", "Who your customers are.")}
        <div class="grid g-3">${fld("currency", "Currency", "e.g. USD, INR, AED")}${fld("starting_cash", "Cash today", "Money in the bank now.", "number")}${fld("founder_hours_per_day", "Your hours/day for sales", "Sets daily outreach targets.", "number")}</div>
        <div class="grid g-2">${fld("avg_deal", "Average first deal", "Typical first project value.", "number")}${fld("monthly_retainer", "Monthly retainer", "Typical recurring value per client.", "number")}</div>
        <div class="row"><button class="btn btn-primary btn-lg" id="save">${icon("check")} Save${params.get("first") ? " & open HQ" : ""}</button></div>
      </div>`;
    hydrateIcons(view);
    $("#save").onclick = async () => {
      const body = {};
      $$("[data-k]", view).forEach((el) => { body[el.dataset.k] = el.type === "number" ? Number(el.value) : el.value; });
      try { await api("/api/company/profile", { method: "PUT", body }); toast("Saved"); location.hash = "#/company"; } catch (e) { toast(e.message, true); }
    };
  }

  // ─────────────────────────── Sales floor ───────────────────────────
  const STAGE = { contacted: ["b-gray", "Awaiting reply"], engaged: ["b-blue", "Engaged"], proposal: ["b-amber", "Payment link sent"], won: ["b-green", "Won"], lost: ["b-red", "Lost"], opted_out: ["b-gray", "Opted out"] };
  async function Floor(view, params) {
    let stage = params.get("stage") || "", sel = Number(params.get("c")) || null;
    const draw = async () => {
      const [o, convs] = await Promise.all([api("/api/company/sales"), api(`/api/company/sales/conversations${stage ? `?stage=${stage}` : ""}`)]);
      const st = o.stats, g = st.stages, total = Math.max(1, st.conversations);
      const anyCh = o.channels.email.ready || o.channels.whatsapp.ready;
      const cur = (await api("/api/company/profile")).currency;
      view.innerHTML = head("AI Company", "Sales floor", "The autonomous revenue loop: first messages, follow-ups, replies, payment links and payments — every message here was really sent or received.",
        `<button class="btn" id="tick">${icon("refresh")} Run a cycle now</button><a class="btn" href="#/company-connections">${icon("plug")} Connections</a>`) +
        `<div class="card floor-hero">
          <div class="floor-left"><span class="auto-pill ${o.running && anyCh && o.policy.mode === "autonomous" ? "" : "off"}">${o.running && anyCh && o.policy.mode === "autonomous" ? "● Live — selling on its own" : !anyCh ? "No channel connected" : !o.running ? "Company stopped" : "Approval mode"}</span>
            <h2>${fmt(st.conversations)} conversations · ${money(st.stripe_revenue, cur)} collected</h2>
            <p>Sends only ${o.policy.hours_start}:00–${o.policy.hours_end}:00 in each lead's local time${o.policy.weekdays_only ? " on workdays" : ""}, up to ${o.policy.email_daily_cap} new emails and ${o.policy.whatsapp_daily_cap} new WhatsApp chats a day. Anyone who says stop is never contacted again (${fmt(st.suppressed)} so far).</p>
            <div class="funnel">${Object.entries(STAGE).map(([k, [, t]]) => `<div style="--w:${((g[k] || 0) / total) * 100}%;--c:${{ won: "var(--lime)", proposal: "var(--amber)", engaged: "var(--blue)", lost: "var(--red)" }[k] || "var(--faint)"}"><b>${fmt(g[k] || 0)}</b><span>${t}</span></div>`).join("")}</div>
          </div>
          <div class="floor-right">
            <div><b>${fmt(st.sent_24h.email || 0)}</b><span>emails sent · 24h</span><div class="capbar"><i style="width:${Math.min(100, (st.caps.email[0] / Math.max(1, st.caps.email[1])) * 100)}%"></i></div><span>${st.caps.email[0]}/${st.caps.email[1]} new today</span></div>
            <div><b>${fmt(st.sent_24h.whatsapp || 0)}</b><span>WhatsApp sent · 24h</span><div class="capbar"><i style="width:${Math.min(100, (st.caps.whatsapp[0] / Math.max(1, st.caps.whatsapp[1])) * 100)}%"></i></div><span>${st.caps.whatsapp[0]}/${st.caps.whatsapp[1]} new today</span></div>
            <div><b>${fmt(st.received_24h)}</b><span>replies received · 24h</span></div>
            <div><b>${pct(st.reply_rate)}</b><span>reply rate${st.failed_24h ? ` · <span style="color:var(--red)">${st.failed_24h} failed</span>` : ""}</span></div>
          </div>
        </div>
        <div class="tabs" style="margin-top:16px">${[["", "All"], ...Object.entries(STAGE).map(([k, [, t]]) => [k, t])].map(([k, t]) => `<button data-stage="${k}" class="${stage === k ? "on" : ""}">${t}${k && g[k] ? ` (${g[k]})` : ""}</button>`).join("")}</div>
        ${convs.length ? `<div class="convs"><div class="card conv-list">${convs.map((c) => `<button class="conv-row ${c.id === sel ? "on" : ""}" data-c="${c.id}"><span class="ch ${c.channel}">${icon(c.channel === "whatsapp" ? "whatsapp" : "mail")}</span><span class="grow"><b>${esc(c.lead || c.address)}</b><small>${c.last ? `${c.last.direction === "in" ? "↩ " : ""}${esc(c.last.body)}` : esc(c.address)}</small><span class="row" style="gap:6px;margin-top:5px"><span class="badge ${STAGE[c.stage][0]}">${STAGE[c.stage][1]}</span><span class="sub">${ago(c.updated_at)}</span></span></span></button>`).join("")}</div><div class="card thread" id="thread"><div class="empty"><p>Select a conversation</p></div></div></div>`
          : `<div class="card empty"><div class="ico">${icon("chat")}</div><h3>${anyCh ? "No conversations yet" : "Connect a channel to start selling"}</h3><p>${anyCh ? "The sales floor starts new conversations during your leads' business hours." : "Add SMTP email or WhatsApp in Connections. Until then nothing is sent — no fake activity."}</p>${anyCh ? "" : `<a class="btn btn-primary" href="#/company-connections">Open Connections</a>`}</div>`}`;
      hydrateIcons(view);
      $$("[data-stage]", view).forEach((b) => (b.onclick = () => { stage = b.dataset.stage; draw(); }));
      $$("[data-c]", view).forEach((b) => (b.onclick = () => { sel = Number(b.dataset.c); $$(".conv-row", view).forEach((x) => x.classList.toggle("on", x === b)); thread(); }));
      $("#tick").onclick = async (e) => { const b = e.currentTarget; b.disabled = true; try { const r = await api("/api/company/sales/run", { method: "POST" }); toast(`Cycle done: ${Object.entries(r).map(([k, v]) => `${k} ${v}`).join(" · ")}`); } catch (err) { toast(err.message, true); } draw(); };
      if (sel) thread();
    };
    const thread = async () => {
      const box = $("#thread"); if (!box) return;
      const c = await api(`/api/company/sales/conversations/${sel}`);
      box.innerHTML = `<div class="card-head"><div><h2 class="sec">${esc(c.lead)}</h2><span class="sub">${esc(c.category)} · ${esc(c.location)} · ${c.channel === "whatsapp" ? "WhatsApp" : "Email"} ${esc(c.address)}</span></div><div class="row"><span class="badge ${STAGE[c.stage][0]}">${STAGE[c.stage][1]}</span>${c.payment_url ? `<a class="btn btn-sm" href="${esc(c.payment_url)}" target="_blank" rel="noopener">${icon("coin")} Payment link</a>` : ""}<button class="btn btn-sm" data-lead="${c.lead_id}">Lead</button></div></div>
        <div class="thread-body">${c.messages.map((m) => `<div class="bubble ${m.direction} ${m.status === "failed" ? "failed" : ""}">${esc(m.body)}<small>${m.direction === "in" ? "received" : esc(m.kind)} · ${ago(m.at)}${m.status === "failed" ? ` · failed: ${esc(m.error)}` : ""}</small></div>`).join("")}</div>`;
      hydrateIcons(box);
      $("[data-lead]", box).onclick = () => openLead(c.lead_id);
      const tb = $(".thread-body", box); tb.scrollTop = tb.scrollHeight;
    };
    await draw();
    every(() => { if (!document.querySelector(".drawer")) draw(); }, 15000);
  }

  // ─────────────────────────── Connections & autonomy ───────────────────────────
  async function Connections(view) {
    const o = await api("/api/company/sales");
    const c = o.channels, p = o.policy;
    const origin = location.origin;
    const card = (key, ic, title, desc, info, test) => `<div class="card conn ${info.ready ? "ready" : ""}">
      <div class="row between"><h3>${icon(ic)}${title}</h3><span class="badge ${info.ready ? "b-green" : "b-gray"}">${info.ready ? "Connected" : "Not connected"}</span></div>
      <p>${desc}</p>
      <div class="env">${info.env.map((e) => e.startsWith("—") ? `<span class="sub">or</span>` : `<code>${esc(e)}</code>`).join("")}</div>
      ${info.error ? `<div class="res bad">Last error: ${esc(info.error)}</div>` : ""}
      ${test ? `<div class="row"><button class="btn btn-sm" data-test="${test}" ${info.ready ? "" : "disabled"}>${icon("refresh")} Test connection</button></div><div class="res" data-res="${test}" hidden></div>` : ""}
    </div>`;
    view.innerHTML = head("AI Company", "Connections & autonomy", "Plug in real channels and set the guardrails. Keys go in <code class=\"k\">.env</code> next to <code class=\"k\">main.py</code> (restart after editing) — they never touch the browser.") +
      `<div class="card card-pad"><div class="row between" style="margin-bottom:14px"><div><h2 class="sec">Autonomy</h2><span class="sub">How much the company does without you</span></div>
        <label class="switch"><input type="checkbox" id="mode" ${p.mode === "autonomous" ? "checked" : ""}><span></span><b>${p.mode === "autonomous" ? "Fully autonomous" : "Approval mode"}</b></label></div>
        <div class="policy">
          <label class="fld"><span>New emails / day</span><input class="input" type="number" data-p="email_daily_cap" value="${p.email_daily_cap}"><small>Start ~30–50 on a new domain.</small></label>
          <label class="fld"><span>New WhatsApp chats / day</span><input class="input" type="number" data-p="whatsapp_daily_cap" value="${p.whatsapp_daily_cap}"><small>High volumes get numbers banned.</small></label>
          <label class="fld"><span>Send from (lead local time)</span><input class="input" type="number" data-p="hours_start" value="${p.hours_start}"><small>24h clock</small></label>
          <label class="fld"><span>Send until</span><input class="input" type="number" data-p="hours_end" value="${p.hours_end}"><small>24h clock</small></label>
          <label class="fld"><span>Days between follow-ups</span><input class="input" type="number" data-p="followup_days" value="${p.followup_days}"></label>
          <label class="fld"><span>Max follow-ups</span><input class="input" type="number" data-p="max_followups" value="${p.max_followups}"></label>
          <label class="fld"><span>Minimum lead score</span><input class="input" type="number" data-p="min_score" value="${p.min_score}"><small>Only message leads at or above this.</small></label>
          <div class="fld"><span>Switches</span>
            <label class="switch"><input type="checkbox" data-pb="outreach" ${p.outreach ? "checked" : ""}><span></span>Start new conversations</label>
            <label class="switch" style="margin-top:6px"><input type="checkbox" data-pb="auto_payment_links" ${p.auto_payment_links ? "checked" : ""}><span></span>Send payment links</label>
            <label class="switch" style="margin-top:6px"><input type="checkbox" data-pb="weekdays_only" ${p.weekdays_only ? "checked" : ""}><span></span>Workdays only</label></div>
        </div>
        <div class="row" style="margin-top:14px"><button class="btn btn-primary" id="savepol">${icon("check")} Save guardrails</button></div></div>
      <div class="conn-grid" style="margin-top:16px">
        ${card("email", "mail", "Email — sending", "Sends first messages, follow-ups, replies and payment links from your own mailbox (Gmail/Workspace app password, Zoho, Outlook, any SMTP). Use a separate domain for cold outreach to protect your main one.", c.email, "email")}
        ${card("inbox", "inbox", "Email — replies", "Reads unread replies every minute and answers them automatically. Usually the same login as sending.", c.inbox, "imap")}
        ${card("whatsapp", "whatsapp", "WhatsApp", `Official Cloud API (needs an approved template for first contact) or a self-hosted WAHA gateway. Point webhooks to <code class="k">${esc(origin)}${c.whatsapp.webhooks.cloud}</code> (Cloud, needs public HTTPS) or <code class="k">${esc(origin)}${c.whatsapp.webhooks.waha}</code> (WAHA).${c.whatsapp.ready && !c.whatsapp.cold ? " <b style='color:var(--amber)'>Replies only — set WA_CLOUD_TEMPLATE to start new chats.</b>" : ""}`, c.whatsapp, "whatsapp")}
        ${card("stripe", "coin", "Stripe — money in", `Creates a payment link when a lead says yes, detects the payment (polling, or webhook at <code class="k">${esc(origin)}${c.stripe.webhook}</code>), books income and Stripe fees, marks the deal won and sends onboarding.`, c.stripe, "stripe")}
        ${card("ai", "sparkle", "AI brain", `Writes personal messages, reads replies, negotiates and runs every agent's reasoning. Real token cost is booked as an expense daily.${c.ai.provider ? ` Using ${esc(c.ai.provider)}.` : ""}`, c.ai, null)}
        ${card("booking", "calendar", "Booking link", "Offered when a lead wants a call (Calendly, Cal.com, Google appointment page).", c.booking, null)}
      </div>`;
    hydrateIcons(view);
    $("#mode").onchange = async (e) => { await api("/api/company/sales/policy", { method: "PUT", body: { mode: e.target.checked ? "autonomous" : "approval" } }); toast(e.target.checked ? "Fully autonomous" : "Approval mode"); Connections(view); };
    $("#savepol").onclick = async () => {
      const body = {};
      $$("[data-p]", view).forEach((el) => (body[el.dataset.p] = Number(el.value)));
      $$("[data-pb]", view).forEach((el) => (body[el.dataset.pb] = el.checked));
      try { await api("/api/company/sales/policy", { method: "PUT", body }); toast("Guardrails saved"); } catch (e) { toast(e.message, true); }
    };
    $$("[data-test]", view).forEach((b) => (b.onclick = async () => {
      const k = b.dataset.test, out = $(`[data-res="${k}"]`, view);
      b.disabled = true; out.hidden = false; out.className = "res"; out.textContent = "Testing…";
      const r = await api(`/api/company/sales/test/${k}`, { method: "POST" });
      out.className = `res ${r.ok ? "ok" : "bad"}`; out.textContent = r.detail; b.disabled = false;
    }));
  }

  // ─────────────────────────── boardroom: management meetings, live ───────────────────────────
  const MEET_KIND = { strategy: ["Strategy & goals review", "target"], standup: ["Leadership stand-up", "users"], dept: ["Team sync", "board"], oneonone: ["1:1", "chat"] };
  const LINE_KIND = { ask: "asks", action: "commits", decide: "decides", say: "" };
  const timeShort = (iso) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

  async function Boardroom(view, params) {
    let co = await api("/api/company");
    const by = () => Object.fromEntries(co.agents.map((a) => [a.key, a]));
    const ag = (k) => by()[k] || { key: k, name: k, title: "", color: "#888", status: "" };
    let openId = params.get("m") ? Number(params.get("m")) : null, shown = null, lastLen = -1, data = null;

    view.innerHTML = head("AI Company", "Boardroom", "Your management team meets on its own — stand-ups, team syncs, 1:1s and strategy reviews. Every number they quote is read from your live data, and every commitment becomes a real task or goal.",
      `<select class="select dark" id="callk" style="width:auto">${Object.entries(MEET_KIND).map(([k, [t]]) => `<option value="${k}">${t}</option>`).join("")}</select><button class="btn btn-primary" id="call">${icon("users")} Call meeting now</button>`) +
      `<div class="board"><section class="card room" id="room"></section><aside class="card mlist"><div class="card-head"><h2 class="sec">Meetings</h2><span class="sub" id="mcount"></span></div><div id="mhist"></div></aside></div>`;
    hydrateIcons(view);

    const seatPos = (i, nAtt) => { const a = -Math.PI / 2 + (i / nAtt) * Math.PI * 2; return [50 + 41 * Math.cos(a), 52 + 33 * Math.sin(a)]; };
    const lineHTML = (l) => {
      const a = ag(l.speaker), to = l.to ? ag(l.to) : null;
      const chips = `${l.goal_id ? `<a class="badge b-amber" href="#/company-goals?g=${l.goal_id}">${icon("target")} Goal #${l.goal_id} set</a>` : ""}${(l.task_ids || []).length ? `<a class="badge b-blue" href="#/company-tasks">${icon("board")} ${l.task_ids.length} task${l.task_ids.length > 1 ? "s" : ""} assigned</a>` : ""}`;
      return `<div class="tline k-${l.kind}">${avatar(a, "sm")}<div class="grow"><div class="tmeta"><b>${esc(a.name)}</b><span class="role">${esc(a.title)}</span>${to ? `<span class="to">→ ${esc(to.name)}</span>` : ""}${LINE_KIND[l.kind] ? `<span class="lk">${LINE_KIND[l.kind]}</span>` : ""}<span class="sub">${timeShort(l.at)}</span></div><p>${esc(l.text)}</p>${chips ? `<div class="tchips">${chips}</div>` : ""}</div></div>`;
    };

    const drawRoom = (m, live) => {
      const R = $("#room"); if (!R) return;
      const tr = m.transcript || [], last = tr[tr.length - 1], cur = last ? last.item : -1;
      const [kname, kic] = MEET_KIND[m.kind] || [m.kind, "users"];
      if (shown !== m.id || !live && lastLen !== tr.length || !$("#tscroll")) {
        shown = m.id; lastLen = -1;
        R.innerHTML = `<div class="room-head"><div><div class="eyebrow">${icon(kic)} ${esc(kname)}${m.mode === "ai" ? ' · <span style="color:var(--iris)">AI voice</span>' : ""}</div><h2>${esc(m.title)}</h2>
            <span class="sub">${live ? '<span class="livepill"><i></i>LIVE</span>' : `${m.status === "failed" ? "Interrupted" : "Held"} ${ago(m.started_at)}`} · chaired by ${esc(ag(m.chair).name)} · ${m.attendees.length} people</span></div>
            ${live ? "" : `<button class="btn btn-sm" id="backlive">${icon("x")} Close</button>`}</div>
          <div class="agenda" id="agenda">${m.agenda.map((x, i) => `<span data-i="${i}">${i + 1}. ${esc(x)}</span>`).join("")}</div>
          <div class="table-wrap"><div class="rtable" id="rtable"><svg class="rlinks" viewBox="0 0 100 100" preserveAspectRatio="none"></svg><div class="tablebody"><div class="tb-in"><span class="tb-title">${esc(m.title)}</span><span class="tb-say" id="tbsay"></span></div></div>
            ${m.attendees.map((k, i) => { const [x, y] = seatPos(i, m.attendees.length); const a = ag(k); return `<div class="seat" data-k="${k}" style="left:${x}%;top:${y}%;--c:${a.color}">${avatar(a)}<b>${esc(a.name)}</b><small>${esc(a.title)}</small><span class="wave"><i></i><i></i><i></i><i></i></span></div>`; }).join("")}</div>
            <div class="outcomes"><div><div class="eyebrow">${icon("check")} Decisions</div><ul id="mdec"></ul></div><div><div class="eyebrow">${icon("board")} Action items</div><ul id="mact"></ul></div></div></div>
          <div class="transcript" id="tscroll"></div>`;
        hydrateIcons(R);
        const b = $("#backlive"); if (b) b.onclick = () => { openId = null; shown = null; history.replaceState(null, "", "#/company-meetings"); tick(); };
      }
      // agenda + seats + bubble
      $$("#agenda span").forEach((s) => s.classList.toggle("on", Number(s.dataset.i) === cur && live));
      $$("#agenda span").forEach((s) => s.classList.toggle("done", Number(s.dataset.i) < cur || !live));
      $$(".seat").forEach((s) => { s.classList.toggle("speaking", live && last && s.dataset.k === last.speaker); s.classList.toggle("addressed", live && last && s.dataset.k === last.to); });
      const say = $("#tbsay"); if (say) say.innerHTML = live && last ? `<b>${esc(ag(last.speaker).name)}:</b> ${esc(last.text.length > 160 ? last.text.slice(0, 158) + "…" : last.text)}` : live ? "Opening the meeting…" : `${tr.length} lines · ${m.decisions.length} decisions · ${m.actions.length} action items`;
      const svg = $(".rlinks");
      if (svg) svg.innerHTML = live && last && last.to && m.attendees.includes(last.to) ? (() => { const [x1, y1] = seatPos(m.attendees.indexOf(last.speaker), m.attendees.length), [x2, y2] = seatPos(m.attendees.indexOf(last.to), m.attendees.length); return `<path d="M${x1},${y1} Q50,50 ${x2},${y2}" class="rl" style="--c:${ag(last.speaker).color}"/>`; })() : "";
      // decisions + actions
      $("#mdec").innerHTML = m.decisions.length ? m.decisions.map((x) => `<li>${esc(x)}</li>`).join("") : `<li class="muted">${live ? "Recorded at the end of the meeting" : "None"}</li>`;
      const acts = [...new Map(m.actions.map((a) => [a.task_id, a])).values()];
      $("#mact").innerHTML = acts.length ? acts.map((a) => `<li>${avatar(ag(a.owner), "xs")}<span>${esc(a.title)}</span><a class="sub" href="#/company-tasks">#${a.task_id}</a></li>`).join("") : '<li class="muted">None yet</li>';
      hydrateIcons($("#mact"));
      // transcript (append only)
      const T = $("#tscroll");
      if (lastLen === -1) { T.innerHTML = tr.map(lineHTML).join("") || '<p class="muted" style="padding:14px">Waiting for the first speaker…</p>'; hydrateIcons(T); T.scrollTop = T.scrollHeight; }
      else if (tr.length > lastLen) {
        if (lastLen === 0) T.innerHTML = "";
        tr.slice(lastLen).forEach((l) => { T.insertAdjacentHTML("beforeend", lineHTML(l)); const el = T.lastElementChild; el.classList.add("new"); hydrateIcons(el); });
        T.scrollTo({ top: T.scrollHeight, behavior: "smooth" });
      }
      lastLen = tr.length;
    };

    const drawIdle = (sched, latest) => {
      shown = null;
      const R = $("#room");
      const rows = Object.entries(MEET_KIND).map(([k, [t, ic]]) => { const s = sched[k] || {}; return `<div class="nextm"><span class="ic">${icon(ic)}</span><div class="grow"><b>${esc(t)}${k === "dept" ? ` — ${esc(ag(sched.dept_next).name)}'s team` : ""}</b><span class="sub">every ${s.every_min < 60 ? `${Math.round(s.every_min)} min` : `${(s.every_min / 60).toFixed(1)} h`}${k === "oneonone" ? " · only when a goal is behind" : ""}</span></div><span class="when">${s.next_at ? until(s.next_at + "Z").replace("in ", "in ") : "—"}</span></div>`; }).join("");
      R.innerHTML = `<div class="room-idle"><div class="ri-ic">${icon("users")}</div><h2>No meeting in progress</h2><p class="muted">The team meets on its own at the company's pace. Next on the calendar:</p><div class="nextlist">${rows}</div>
        ${latest ? `<button class="btn" data-open="${latest.id}" style="margin-top:14px">${icon("chat")} Read the last meeting: ${esc(latest.title)}</button>` : ""}</div>`;
      hydrateIcons(R);
      $$("[data-open]", R).forEach((b) => (b.onclick = () => { openId = Number(b.dataset.open); tick(); }));
    };

    const drawHist = (items) => {
      $("#mcount").textContent = `${items.length} recent`;
      $("#mhist").innerHTML = items.length ? items.map((m) => { const [, ic] = MEET_KIND[m.kind] || ["", "users"]; return `<button class="mrow ${m.status} ${openId === m.id || (data.live && data.live.id === m.id && !openId) ? "sel" : ""}" data-id="${m.id}"><span class="ic">${icon(ic)}</span><span class="grow"><b>${esc(m.title)}</b><span class="sub">${m.status === "live" ? '<span class="livepill sm"><i></i>LIVE</span>' : ago(m.started_at)} · ${m.lines} lines${m.decisions.length ? ` · ${m.decisions.length} decisions` : ""}${m.goals.length ? ` · ${m.goals.length} goals` : ""}</span></span><span class="faces">${m.attendees.slice(0, 5).map((k) => avatar(ag(k), "xs")).join("")}</span></button>`; }).join("")
        : '<div class="empty" style="padding:30px 10px"><p>No meetings yet. The first strategy review starts within a minute of the company running.</p></div>';
      hydrateIcons($("#mhist"));
      $$("[data-id]", $("#mhist")).forEach((b) => (b.onclick = () => { const id = Number(b.dataset.id); openId = data.live && data.live.id === id ? null : id; history.replaceState(null, "", openId ? `#/company-meetings?m=${openId}` : "#/company-meetings"); shown = null; tick(); }));
    };

    let busy = false, lastLive = null;
    const tick = async () => {
      if (busy || !$("#room")) return; busy = true;
      try {
        data = await api("/api/company/meetings");
        drawHist(data.items);
        if (openId && (!data.live || data.live.id !== openId)) {
          if (shown !== openId) drawRoom(await api(`/api/company/meetings/${openId}`), false);
        } else if (data.live) { openId = null; lastLive = data.live.id; drawRoom(data.live, true); }
        else if (lastLive) { openId = lastLive; lastLive = null; shown = null; drawRoom(await api(`/api/company/meetings/${openId}`), false); }
        else drawIdle(data.schedule, data.items[0]);
      } catch (e) { console.warn(e); } finally { busy = false; }
    };
    $("#call").onclick = async () => {
      try { await api("/api/company/meetings/call", { method: "POST", body: { kind: $("#callk").value } }); toast("Meeting called — the team is joining"); openId = null; setTimeout(tick, 1500); }
      catch (e) { toast(e.message, true); }
    };
    await tick();
    every(tick, 1500);
    every(async () => { co = await api("/api/company"); }, 15000);
  }

  // ─────────────────────────── goals & plans ───────────────────────────
  const GSTATUS = { on_track: ["On track", "b-green"], at_risk: ["At risk", "b-amber"], behind: ["Behind", "b-red"], achieved: ["Achieved", "b-teal"], missed: ["Missed", "b-gray"] };
  const TSTAT = { todo: "b-gray", doing: "b-blue", done: "b-green", blocked: "b-red" };

  async function Goals(view, params) {
    const focus = params.get("g") ? Number(params.get("g")) : null;
    const draw = async () => {
      const [co, g] = await Promise.all([api("/api/company"), api("/api/company/goals")]);
      if (!$("#view") || !document.body.contains(view)) return;
      const by = Object.fromEntries(co.agents.map((a) => [a.key, a]));
      const ag = (k) => by[k] || { key: k, name: k, title: "", color: "#888", status: "" };
      const items = g.items, act = items.filter((x) => GSTATUS[x.status] && !["achieved", "missed"].includes(x.status));
      const closed = items.filter((x) => ["achieved", "missed"].includes(x.status));
      const fmtv = (x, v) => x.unit === "$" ? money(v) : x.unit === "%" ? `${Math.round(v)}%` : fmt(Math.round(v));
      const spark = (h) => {
        if (!h || h.length < 2) return "";
        const vs = h.map((p) => p[1]), lo = Math.min(...vs), hi = Math.max(...vs), span = hi - lo || 1;
        const pts = vs.map((v, i) => `${(i / (vs.length - 1)) * 100},${28 - ((v - lo) / span) * 24}`).join(" ");
        return `<svg class="spark" viewBox="0 0 100 30" preserveAspectRatio="none"><polyline points="${pts}"/></svg>`;
      };
      const bar = (x) => `<div class="gbar ${x.status}"><i style="width:${Math.round(x.progress * 100)}%"></i>${x.kind === "reach" ? `<em style="left:${Math.round(x.expected * 100)}%" title="Where we should be by now"></em>` : ""}</div>`;
      const due = (x) => { const h = (new Date(x.due_at) - Date.now()) / 3600000; return h <= 0 ? "now" : h < 48 ? `in ${Math.ceil(h)}h` : `in ${Math.round(h / 24)}d`; };
      const goalCard = (x, big) => {
        const [st, cls] = GSTATUS[x.status] || [x.status, "b-gray"], o = ag(x.owner);
        return `<div class="goal ${big ? "big" : ""} ${focus === x.id ? "focus" : ""}" id="g${x.id}" style="--c:${o.color}">
          <div class="g-top">${avatar(o, big ? "" : "sm")}<div class="grow"><b class="g-title">${esc(x.title)}</b><span class="sub">${esc(o.name)} · ${esc(o.title)} · ${x.kind === "hold" ? "keep above" : "target"} ${fmtv(x, x.target)} · due ${due(x)}</span></div><span class="badge ${cls}">${st}</span></div>
          <div class="g-num"><span class="cur">${fmtv(x, x.current)}</span><span class="of">${x.kind === "hold" ? `floor ${fmtv(x, x.target)}` : `of ${fmtv(x, x.target)} · ${esc(x.metric_label)}`}</span>${spark(x.history)}</div>
          ${bar(x)}
          <div class="g-meta"><span>${x.kind === "reach" ? `${Math.round(x.progress * 100)}% done · ${Math.round(x.expected * 100)}% of time used` : x.current >= x.target ? "Holding the line" : "Below the floor"}</span>${x.set_in ? `<a href="#/company-meetings?m=${x.set_in}">${icon("users")} set in meeting #${x.set_in}</a>` : ""}</div>
          ${x.why ? `<p class="g-why">${esc(x.why)}</p>` : ""}
          ${x.plan.length ? `<div class="g-plan"><div class="eyebrow">Plan</div>${x.plan.map((s) => `<div class="pstep">${avatar(ag(s.owner), "xs")}<span class="grow">${esc(s.title)}</span>${s.task ? `<span class="badge ${TSTAT[s.task.status] || "b-gray"}" title="${esc(s.task.result || "")}">${s.task.status}</span>` : '<span class="badge b-gray">not assigned</span>'}</div>`).join("")}</div>` : ""}
        </div>`;
      };
      const company = act.filter((x) => x.level === "company"), team = act.filter((x) => x.level === "team");
      const kids = (id) => team.filter((t) => t.parent_id === id), orphan = team.filter((t) => !company.some((c) => c.id === t.parent_id));
      const cnt = (s) => act.filter((x) => x.status === s).length;
      view.innerHTML = head("AI Company", "Goals & plans", "The CEO sets company goals in each strategy review from your real numbers; each executive owns a team goal with a plan, and every plan step is a task their team is working. Progress is measured from the database every minute — nobody can mark a goal done by hand.",
        `<a class="btn" href="#/company-meetings">${icon("users")} Boardroom</a>`) +
        `<div class="ctrl-stats"><div class="cs"><span class="cs-ic on">${icon("target")}</span><div><b>${act.length} live goals</b><span>${company.length} company · ${team.length} team</span></div></div>
          <div class="cs"><span class="cs-ic on">${icon("check")}</span><div><b>${cnt("on_track")} on track</b><span>${closed.filter((x) => x.status === "achieved").length} achieved so far</span></div></div>
          <div class="cs"><span class="cs-ic ${cnt("at_risk") + cnt("behind") ? "bad" : ""}">${icon("fire")}</span><div><b>${cnt("at_risk") + cnt("behind")} need attention</b><span>${cnt("at_risk")} at risk · ${cnt("behind")} behind</span></div></div>
          <div class="cs"><span class="cs-ic">${icon("calendar")}</span><div><b>${closed.filter((x) => x.status === "missed").length} missed</b><span>reset at the next strategy review</span></div></div></div>` +
        (act.length ? company.map((c) => `<section class="gtree"><div class="gco">${goalCard(c, true)}</div><div class="gkids">${kids(c.id).map((k) => goalCard(k)).join("") || '<p class="muted" style="padding:10px">No team goal under this one yet.</p>'}</div></section>`).join("")
          + (orphan.length ? `<section class="gtree"><div class="eyebrow" style="margin:0 0 10px">Other team goals</div><div class="gkids wide">${orphan.map((k) => goalCard(k)).join("")}</div></section>` : "")
          : `<div class="card empty"><div class="ico">${icon("target")}</div><h3>No goals yet</h3><p>The CEO sets them in the first strategy review, which starts shortly after the company runs. You can also call one now.</p><a class="btn btn-primary" href="#/company-meetings">Open the Boardroom</a></div>`) +
        (closed.length ? `<div class="card" style="margin-top:18px"><div class="card-head"><h2 class="sec">Closed goals</h2></div><table class="t"><thead><tr><th>Goal</th><th>Owner</th><th>Result</th><th>Status</th><th>Closed</th></tr></thead><tbody>${closed.map((x) => `<tr><td>${esc(x.title)}</td><td>${esc(ag(x.owner).name)}</td><td>${fmtv(x, x.current)} / ${fmtv(x, x.target)}</td><td><span class="badge ${GSTATUS[x.status][1]}">${GSTATUS[x.status][0]}</span></td><td>${ago(x.closed_at)}</td></tr>`).join("")}</tbody></table></div>` : "");
      hydrateIcons(view);
      if (focus) { const el = $(`#g${focus}`); if (el && !draw.scrolled) { el.scrollIntoView({ block: "center" }); draw.scrolled = true; } }
    };
    await draw();
    every(draw, 20000);
  }


  // ─────────────────────────── money machine ───────────────────────────
  async function Money(view, params) {
    let sel = null, tab = params.get("t") || "demo";
    const SSTAT = { demo: ["Preview", "b-gray"], claimed: ["Checkout opened", "b-amber"], live: ["Paying", "b-green"], paused: ["Paused — unpaid", "b-red"], cancelled: ["Cancelled", "b-ink"] };
    const SEV = { money: ["💰", "b-green"], urgent: ["🚨", "b-red"], info: ["ℹ️", "b-gray"] };
    const draw = async () => {
      let d, sites;
      try { [d, sites] = await Promise.all([api("/api/company/money"), api("/api/company/sites?limit=300")]); } catch (e) { view.innerHTML = `<div class="card empty"><p>${esc(e.message)}</p></div>`; return; }
      const items = sites.items, f = d.funnel, cur = d.finance.currency;
      const demos = items.filter((x) => ["demo", "claimed"].includes(x.status)), clients = items.filter((x) => ["live", "paused", "cancelled"].includes(x.status));
      if (sel && !items.some((x) => x.id === sel)) sel = null;
      const s0 = items.find((x) => x.id === sel) || (tab === "clients" ? clients[0] : demos[0]);
      const ready = d.checklist.filter((c) => c.ok).length;
      const step = (n, label, sub, on) => `<div class="mstep ${on ? "on" : ""}"><b>${fmt(n)}</b><span>${label}</span><small>${sub}</small></div>`;
      const pctOf = (a, b) => (b ? `${Math.round((a / b) * 100)}%` : "—");
      const dl = d.deliverability || {}, dc = dl.domain_check || {}, cap = dl.cap, h = dl.health || {};
      const open = d.alerts.filter((a) => a.status === "open");
      view.innerHTML = head("AI Company", "Money machine",
        "Your agents build a real website for each business, send it to the owner, take payment, put the site live and look after the client every month — hosting, changes, billing and cancellations. Only what an agent can't do safely lands in the founder inbox below.",
        `<button class="btn" id="mm-build">${icon("sparkle")} Build 3 sites now</button><button class="btn" id="mm-test">${icon("bolt")} Test phone alert</button>`) +
      `<div class="card mm-setup"><div class="card-head"><div><h2 class="sec">Go-live checklist</h2><span class="sub">${ready} of ${d.checklist.length} done — everything else is automatic</span></div><div class="mm-meter"><i style="width:${Math.round((ready / d.checklist.length) * 100)}%"></i></div></div>
        <div class="mm-checks">${d.checklist.map((c) => `<details class="mm-check ${c.ok ? "ok" : c.warn ? "warn" : "bad"}" ${!c.ok && !c.warn ? "" : ""}><summary><span class="mk">${c.ok ? "✓" : c.warn ? "!" : "✗"}</span><span class="grow"><b>${esc(c.label)}</b><small>${esc(c.detail)}</small></span></summary><p>${esc(c.how)}</p></details>`).join("")}</div></div>
      <div class="mfunnel">
        ${step(f.built, "Sites built", `${d.buffer} ready to send`, f.built)}
        ${step(f.sent, "Sent to owners", pctOf(f.sent, f.built) + " of built", f.sent)}
        ${step(f.viewed, "Opened by owner", pctOf(f.viewed, f.sent) + " of sent", f.viewed)}
        ${step(f.claimed, "Clicked “Make it mine”", pctOf(f.claimed, f.viewed) + " of opened", f.claimed)}
        ${step(f.live, "Paying clients", pctOf(f.live, f.claimed) + " of clicks", f.live)}
        <div class="mstep money"><b>${money(d.mrr, cur)}</b><span>Monthly recurring</span><small>${money(d.finance.revenue_30d, cur)} in the last 30 days</small></div>
      </div>
      <div class="mm-grid">
        <div class="card mm-sites"><div class="card-head"><div class="seg"><button data-tab="demo" class="${tab === "demo" ? "on" : ""}">Demo sites <em>${demos.length}</em></button><button data-tab="clients" class="${tab === "clients" ? "on" : ""}">Clients <em>${clients.length}</em></button></div><span class="sub">${d.public_base_url ? esc(d.public_base_url) : "no public address yet"}</span></div>
          <div class="mm-list">${(tab === "demo" ? demos : clients).map((x) => `<button class="mrow2 ${s0 && x.id === s0.id ? "on" : ""}" data-s="${x.id}">
              <span class="grow"><b>${esc(x.name)}</b><small>${esc([x.category, x.city, x.country].filter(Boolean).join(" · "))} · ${x.kind === "redesign" ? "redesign" : "first website"}${x.photos ? ` · ${x.photos} photos` : ""}</small></span>
              <span class="mr-num" title="Visits by the owner">${x.views ? `👀 ${x.views}` : x.sent ? "sent" : "ready"}</span>
              <span class="badge ${SSTAT[x.status][1]}">${SSTAT[x.status][0]}</span></button>`).join("") || `<div class="empty" style="padding:40px"><p>${tab === "demo" ? "The CTO's team builds the first sites a minute after start — or press “Build 3 sites now”." : "No paying clients yet. They appear here the moment a checkout is paid."}</p></div>`}</div></div>
        <div class="card mm-preview">${s0 ? `<div class="card-head"><div class="grow"><h2 class="sec">${esc(s0.name)}</h2><span class="sub">${s0.setup_fee ? money(s0.setup_fee, s0.currency) + " setup + " : ""}${money(s0.monthly, s0.currency)}/mo${s0.last_view_at ? ` · last opened ${ago(s0.last_view_at)}` : ""}${s0.claim_clicks ? ` · ${s0.claim_clicks} checkout click(s)` : ""}${s0.sub_status ? ` · Stripe: ${esc(s0.sub_status)}` : ""}</span></div><a class="btn btn-sm" href="${s0.url}?internal=1" target="_blank" rel="noopener">${icon("link")} Open</a>${s0.status !== "demo" ? `<button class="btn btn-sm" data-sync="${s0.id}">${icon("refresh")} Sync Stripe</button>` : ""}</div>
          ${s0.weak_points.length ? `<div class="mm-weak">Their current site ${s0.weak_points.map(esc).join(" · ")}</div>` : ""}
          <iframe class="mm-frame" src="${s0.url}?internal=1" title="Site preview" loading="lazy"></iframe>
          ${s0.changes.length ? `<div class="mm-changes"><div class="eyebrow">Client requests handled</div>${s0.changes.slice().reverse().map((c) => `<div><span class="badge ${c.result === "needs founder" ? "b-amber" : "b-green"}">${esc(c.result)}</span> “${esc(c.request.slice(0, 140))}” <small>${ago(c.at + "Z")}</small></div>`).join("")}</div>` : ""}` : `<div class="empty" style="padding:60px"><p>Select a site to preview it.</p></div>`}</div>
      </div>
      <div class="mm-grid three">
        <div class="card"><div class="card-head"><div><h2 class="sec">Founder inbox</h2><span class="sub">${open.length ? `${open.length} open` : "Nothing needs you"}</span></div></div>
          <div class="mm-alerts">${d.alerts.slice(0, 25).map((a) => `<div class="mm-alert ${a.status}"><span class="badge ${SEV[a.severity][1]}">${SEV[a.severity][0]}</span><div class="grow"><b>${esc(a.title)}</b>${a.body ? `<small>${esc(a.body)}</small>` : ""}<em>${ago(a.at)}${a.notified ? ` · sent to ${esc(a.notified)}` : ""}</em></div>${a.status === "open" ? `<button class="btn btn-sm" data-done="${a.id}">Done</button>` : ""}</div>`).join("") || '<div class="empty" style="padding:30px"><p>All quiet. Payments, complaints and anything an agent can\'t handle will appear here — and on your phone.</p></div>'}</div></div>
        <div class="card"><div class="card-head"><div><h2 class="sec">Deliverability</h2><span class="sub">${cap ? (cap.paused ? `<b style="color:var(--red)">Paused</b> — ${esc(cap.why)}` : `Today's limit: <b>${cap.cap}</b> new prospects (${esc(cap.why)})`) : "Connect email to see limits"}</span></div><div class="row">${cap && cap.paused ? `<button class="btn btn-sm" id="mm-resume">Resume now</button>` : ""}<button class="btn btn-sm" id="mm-dns">${icon("refresh")} Check DNS</button></div></div>
          <div class="card-pad">
            ${(dc.checks || []).map((c) => `<div class="mm-dns ${c.ok ? "ok" : "bad"}"><span class="mk">${c.ok ? "✓" : "✗"}</span><div class="grow"><b>${esc(c.name)}</b><small>${esc(c.ok ? (c.value || "OK") : c.fix)}</small></div></div>`).join("") || `<p class="muted">${dc.domain ? "" : "The sending domain is checked as soon as email is connected."}</p>`}
            <div class="mm-health"><div><b>${fmt(h.sent_7d || 0)}</b><span>sent 7d</span></div><div class="${(h.bounce_rate || 0) > 0.05 ? "bad" : ""}"><b>${h.bounce_rate == null ? "—" : pct(h.bounce_rate)}</b><span>bounce rate</span></div><div><b>${fmt(h.complaints_7d || 0)}</b><span>complaints</span></div><div><b>${fmt(h.optouts_7d || 0)}</b><span>opt-outs</span></div></div>
            <p class="muted" style="font-size:12px;margin-top:10px">Warm-up grows volume a little each day. Over 5% bounces or repeated complaints pause sending for 48h on their own and restart at half volume.</p>
          </div></div>
        <div class="card"><div class="card-head"><div><h2 class="sec">What's working</h2><span class="sub">Winners get used more, automatically</span></div></div>
          ${d.experiments.length ? `<table class="t"><thead><tr><th>Test</th><th>Version</th><th>Sent</th><th>Won</th></tr></thead><tbody>${d.experiments.map((x) => `<tr><td>${esc(x.test)}</td><td>${esc(x.arm)}</td><td>${fmt(x.tries)}</td><td>${fmt(x.wins)}${x.rate != null ? ` <small class="muted">${pct(x.rate)}</small>` : ""}${x.paid ? ` · ${x.paid} paid` : ""}</td></tr>`).join("")}</tbody></table>` : `<div class="card-pad"><p class="muted">Three things are tested on every prospect: the first-message angle (finished website / site check-up / short question), the subject line and the price (${Object.values(d.prices).map((p) => `${p.setup ? "$" + p.setup + " + " : ""}$${p.monthly}/mo`).join(", ")}). Results appear after the first sends.</p></div>`}
          <div class="card-pad" style="border-top:1px solid var(--line-2)"><div class="eyebrow">Backups</div>${d.backups.length ? d.backups.map((b) => `<div class="mm-bk">${esc(b.file)} <small>${b.mb} MB</small></div>`).join("") : '<p class="muted">First backup runs within 10 minutes of start, then daily.</p>'}</div></div>
      </div>`;
      hydrateIcons(view);
      $$("[data-s]", view).forEach((b) => (b.onclick = () => { sel = +b.dataset.s; draw(); }));
      $$("[data-tab]", view).forEach((b) => (b.onclick = () => { tab = b.dataset.tab; sel = null; draw(); }));
      $$("[data-done]", view).forEach((b) => (b.onclick = async () => { await api(`/api/company/alerts/${b.dataset.done}/done`, { method: "POST" }); draw(); }));
      $$("[data-sync]", view).forEach((b) => (b.onclick = async () => { try { const r = await api(`/api/company/sites/${b.dataset.sync}/sync`, { method: "POST" }); toast(r.changed ? `Updated: ${r.changed}` : "Already in sync"); draw(); } catch (e) { toast(e.message, true); } }));
      $("#mm-build").onclick = async (e) => { e.currentTarget.disabled = true; toast("Building — reading their current sites…"); try { const r = await api("/api/company/sites/build", { method: "POST", body: { count: 3 } }); toast(`${r.built} new site(s) built`); } catch (err) { toast(err.message, true); } draw(); };
      $("#mm-test").onclick = async () => { try { const r = await api("/api/company/alerts/test", { method: "POST" }); toast(`Sent to ${r.sent.join(" + ")}`); } catch (e) { toast(e.message, true); } };
      $("#mm-dns").onclick = async () => { try { await api("/api/company/deliverability/check", { method: "POST" }); draw(); } catch (e) { toast(e.message, true); } };
      const rs = $("#mm-resume"); if (rs) rs.onclick = async () => { await api("/api/company/deliverability/resume", { method: "POST" }); draw(); };
    };
    await draw();
    every(() => { if (!view.querySelector("details[open]") && document.activeElement?.tagName !== "IFRAME") draw(); }, 20000);
  }


  // ─────────────────────────── sell online ───────────────────────────
  async function Sell(view, params) {
    let kitTab = "fiverr", sel = null;
    const OST = { draft: ["Draft", "b-gray"], sent: ["Payment link sent", "b-amber"], paid: ["Paid", "b-green"], delivered: ["Delivered", "b-teal"], cancelled: ["Cancelled", "b-ink"] };
    const CH = { fiverr: "Fiverr", upwork: "Upwork", instagram: "Instagram", whatsapp: "WhatsApp", direct: "Direct", inbound: "Website check" };
    const sym = (c) => ({ USD: "$", INR: "₹", EUR: "€", GBP: "£", AUD: "A$" })[c] || c + " ";
    const copy = async (t) => { try { await navigator.clipboard.writeText(t); toast("Copied"); } catch { toast("Copy failed — select and copy manually", true); } };
    const draw = async () => {
      let d, orders, kit;
      try { [d, orders, kit] = await Promise.all([api("/api/company/sell"), api("/api/company/studio/orders"), api("/api/company/studio/kit")]); } catch (e) { view.innerHTML = `<div class="card empty"><p>${esc(e.message)}</p></div>`; return; }
      const os = orders.items, o0 = os.find((x) => x.id === sel) || os[0];
      const pub = d.public_base_url, sq = d.saas;
      const payPill = (k, n) => `<span class="badge ${d.payments[k] ? "b-green" : "b-gray"}">${n} ${d.payments[k] ? "✓" : "—"}</span>${d.payments[k] ? ` <button class="btn btn-sm" data-ptest="${k}">Test</button>` : ""}`;
      const k = kit[kitTab];
      const kitBody = kitTab === "fiverr" ? `<div class="kit-row"><b>Gig title</b><p>${esc(k.title)}</p><button class="btn btn-sm" data-copy="${esc(k.title)}">Copy</button></div>
          <div class="kit-row"><b>Description</b><p style="white-space:pre-line">${esc(k.description)}</p><button class="btn btn-sm" data-copy="${esc(k.description)}">Copy</button></div>
          <div class="kit-row"><b>Packages</b>${k.packages.map((p) => `<p><b>${esc(p.name)} · ${esc(p.price)}</b> — ${esc(p.detail)}</p>`).join("")}</div>
          <div class="kit-row"><b>FAQ</b>${k.faq.map((f) => `<p><b>${esc(f[0])}</b> ${esc(f[1])}</p>`).join("")}</div>`
        : kitTab === "upwork" ? `<div class="kit-row"><b>Profile title</b><p>${esc(k.title)}</p><button class="btn btn-sm" data-copy="${esc(k.title)}">Copy</button></div><div class="kit-row"><b>Proposal (fill in {client}, {link}, {price})</b><p style="white-space:pre-line">${esc(k.proposal)}</p><button class="btn btn-sm" data-copy="${esc(k.proposal)}">Copy</button></div>`
        : kitTab === "instagram" ? `<div class="kit-row"><b>Bio</b><p>${esc(k.bio)}</p><button class="btn btn-sm" data-copy="${esc(k.bio)}">Copy</button></div><div class="kit-row"><b>DM to a business</b><p style="white-space:pre-line">${esc(k.dm)}</p><button class="btn btn-sm" data-copy="${esc(k.dm)}">Copy</button></div><div class="kit-row"><b>Post ideas</b>${k.post_ideas.map((x) => `<p>• ${esc(x)}</p>`).join("")}</div>`
        : `<div class="kit-row"><b>Message</b><p style="white-space:pre-line">${esc(k.message)}</p><button class="btn btn-sm" data-copy="${esc(k.message)}">Copy</button></div>`;
      view.innerHTML = head("AI Company", "Sell online",
        "Three more ways to earn with what the software already does: sell websites on Fiverr, Upwork and Instagram (the studio builds them in a minute), a free website-check page that brings business owners to you, and LeadAtlas itself as a monthly subscription for other freelancers.",
        `<a class="btn" href="/check" target="_blank" rel="noopener">${icon("globe")} Website check</a><a class="btn" href="/app" target="_blank" rel="noopener">${icon("building")} Subscriber app</a>`) +
      `<div class="card sell-pay"><div class="card-pad row" style="flex-wrap:wrap;gap:10px;align-items:center"><b>Get paid:</b>${payPill("razorpay", "Razorpay (India)")}${payPill("paypal", "PayPal (abroad)")}${payPill("stripe", "Stripe")}
        <span class="grow"></span><span class="sub">${pub ? `Public address: <b>${esc(pub)}</b>` : `No public address — set TUNNEL=cloudflare (free) or PUBLIC_BASE_URL`}</span>${!d.payments.razorpay && !d.payments.paypal ? `<a class="btn btn-sm" href="#/company-money">How to connect →</a>` : ""}</div></div>
      <div class="sell-grid">
        <div class="card"><div class="card-head"><div><h2 class="sec">Website studio</h2><span class="sub">A client on Fiverr/Instagram/WhatsApp? Paste their business — get the finished site.</span></div></div>
          <form class="card-pad studio-form" id="studio">
            <input name="business" placeholder="Business name, City  ·  or a Google Maps link  ·  or their website" required>
            <div class="sf-row"><select name="channel">${Object.entries(CH).filter(([k]) => k !== "inbound").map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}</select>
              <input name="client_name" placeholder="Client name (optional)"><input name="client_email" type="email" placeholder="Client email (optional)"></div>
            <div class="sf-row"><select name="currency"><option>USD</option><option>INR</option><option>EUR</option><option>GBP</option></select>
              <input name="amount" type="number" min="0" step="1" value="40" title="One-time price"><input name="monthly" type="number" min="0" step="1" value="0" title="Monthly hosting (0 = none)">
              <button class="btn btn-primary" id="st-go">${icon("sparkle")} Build website</button></div>
            <small class="muted">One-time price · monthly hosting (0 = deliver files only). Building takes 10–60 seconds.</small></form>
          ${o0 ? `<div class="order-card"><div class="row" style="justify-content:space-between;gap:8px;flex-wrap:wrap"><div><b>${esc(o0.business)}</b> <span class="sub">${esc(o0.city || "")} · ${CH[o0.channel] || o0.channel} · ${sym(o0.currency)}${fmt(o0.amount)}${o0.monthly ? ` + ${sym(o0.currency)}${fmt(o0.monthly)}/mo` : ""}</span></div><span class="badge ${OST[o0.status][1]}">${OST[o0.status][0]}</span></div>
              <iframe class="mm-frame" style="min-height:420px;border-radius:10px;margin:10px 0" src="${o0.preview}" title="preview"></iframe>
              <div class="row" style="gap:8px;flex-wrap:wrap"><a class="btn btn-sm" href="${o0.preview}" target="_blank" rel="noopener">${icon("link")} Open</a>
                ${o0.public_url ? `<button class="btn btn-sm" data-copy="${esc(o0.public_url)}">Copy client link</button>` : ""}
                <a class="btn btn-sm" href="/api/company/studio/sites/${o0.site_id}/zip">${icon("download")} Download ZIP</a>
                ${["draft"].includes(o0.status) ? `<button class="btn btn-sm" data-olink="${o0.id}">${icon("coin")} Create payment link</button>` : ""}
                ${o0.pay_url ? `<button class="btn btn-sm" data-copy="${esc(o0.pay_url)}">Copy payment link</button>` : ""}
                ${["draft", "sent"].includes(o0.status) ? `<button class="btn btn-sm" data-opaid="${o0.id}">Mark paid…</button>` : ""}</div>
              <form class="row change-form" data-site="${o0.site_id}" style="gap:8px;margin-top:10px"><input name="text" placeholder="Client asked for a change? e.g. “Headline: …”, “Phone: …”, “Hours: …”, photo links" style="flex:1"><button class="btn btn-sm">Apply</button></form>
              ${o0.changes.length ? `<div class="sub" style="margin-top:6px">${o0.changes.slice().reverse().map((c) => `✓ ${esc(c.result)} — “${esc(c.request.slice(0, 80))}”`).join("<br>")}</div>` : ""}</div>` : ""}
          ${os.length ? `<table class="t"><thead><tr><th>Business</th><th>From</th><th>Price</th><th>Status</th><th></th></tr></thead><tbody>${os.map((x) => `<tr class="${o0 && x.id === o0.id ? "sel" : ""}"><td><b>${esc(x.business)}</b><br><span class="sub">${esc(x.client_email || x.client_name || "")}</span></td><td>${CH[x.channel] || x.channel}</td><td>${sym(x.currency)}${fmt(x.amount)}${x.monthly ? ` + ${fmt(x.monthly)}/mo` : ""}</td><td><span class="badge ${OST[x.status][1]}">${OST[x.status][0]}</span></td><td><button class="btn btn-sm" data-osel="${x.id}">Open</button></td></tr>`).join("")}</tbody></table>` : ""}
        </div>
        <div class="card"><div class="card-head"><div><h2 class="sec">Ready-to-paste sales copy</h2><span class="sub">List the gig once; the studio does the work for every order.</span></div></div>
          <div class="card-pad"><div class="seg">${["fiverr", "upwork", "instagram", "whatsapp"].map((t) => `<button data-kit="${t}" class="${kitTab === t ? "on" : ""}">${CH[t]}</button>`).join("")}</div><div class="kit">${kitBody}</div></div></div>
      </div>
      <div class="sell-grid">
        <div class="card"><div class="card-head"><div><h2 class="sec">LeadAtlas subscriptions</h2><span class="sub">Freelancers pay you monthly to use your lead finder and preview builder at <b>/app</b></span></div><a class="btn btn-sm" href="/app" target="_blank" rel="noopener">Open</a></div>
          <div class="mm-health" style="padding:14px 18px 4px"><div><b>${fmt(sq.total)}</b><span>accounts</span></div><div><b>${fmt(sq.trials)}</b><span>on trial</span></div><div><b>${fmt(sq.paying)}</b><span>paying</span></div><div><b>$${fmt(sq.mrr)}</b><span>MRR</span></div></div>
          <div class="card-pad"><p class="sub">Plans: ${Object.values(d.plans).map((p) => `${p.name} $${p.USD} / ₹${p.INR} a month`).join(" · ")} · 7-day free trial. Share ${pub ? `<b>${esc(pub)}/app</b>` : "/app"} in freelancer groups, on LinkedIn and in your Fiverr profile.</p>
          ${sq.items.length ? `<table class="t"><thead><tr><th>Account</th><th>Plan</th><th>Exports</th><th>Joined</th></tr></thead><tbody>${sq.items.map((a) => `<tr><td><b>${esc(a.brand || a.email)}</b><br><span class="sub">${esc(a.email)}</span></td><td><span class="badge ${a.plan === "trial" ? "b-gray" : a.plan === "cancelled" ? "b-ink" : "b-green"}">${esc(a.plan)}</span></td><td>${fmt(a.exported)}</td><td>${ago(a.created_at)}</td></tr>`).join("")}</tbody></table>` : `<p class="muted">No sign-ups yet.</p>`}</div></div>
        <div class="card"><div class="card-head"><div><h2 class="sec">Free website check</h2><span class="sub">Business owners test their site, then ask for a free improved version</span></div><a class="btn btn-sm" href="/check" target="_blank" rel="noopener">Open</a></div>
          <div class="card-pad"><div class="mm-health" style="grid-template-columns:1fr 1fr"><div><b>${fmt(d.inbound_requests)}</b><span>free-preview requests</span></div><div><b>${os.filter((x) => x.channel === "inbound" && x.status === "paid").length}</b><span>became clients</span></div></div>
          <p class="sub" style="margin-top:12px">Every request is built and emailed automatically (it's an inbound request, so it doesn't count against cold-email limits). Put ${pub ? `<b>${esc(pub)}/check</b>` : "/check"} in your Instagram bio, Google Business profile and Fiverr profile.</p></div></div>
      </div>`;
      hydrateIcons(view);
      $$("[data-copy]", view).forEach((b) => (b.onclick = (e) => { e.preventDefault(); copy(b.dataset.copy); }));
      $$("[data-kit]", view).forEach((b) => (b.onclick = () => { kitTab = b.dataset.kit; draw(); }));
      $$("[data-osel]", view).forEach((b) => (b.onclick = () => { sel = +b.dataset.osel; draw(); }));
      $$("[data-ptest]", view).forEach((b) => (b.onclick = async () => { const r = await api(`/api/company/payments/test/${b.dataset.ptest}`, { method: "POST" }); toast(r.detail, !r.ok); }));
      $$("[data-olink]", view).forEach((b) => (b.onclick = async () => { try { const r = await api(`/api/company/studio/orders/${b.dataset.olink}/link`, { method: "POST" }); copy(r.pay_url); draw(); } catch (e) { toast(e.message, true); } }));
      $$("[data-opaid]", view).forEach((b) => (b.onclick = async () => { const o = os.find((x) => x.id === +b.dataset.opaid); const v = prompt(`How much did you actually receive (${o.currency}, after the platform's fee)?`, o.amount); if (v === null) return; await api(`/api/company/studio/orders/${o.id}/paid`, { method: "POST", body: { amount: Number(v) || 0 } }); toast("Booked in Finance"); draw(); }));
      $$(".change-form", view).forEach((f) => (f.onsubmit = async (e) => { e.preventDefault(); const t = f.text.value.trim(); if (!t) return; const r = await api(`/api/company/sites/${f.dataset.site}/change`, { method: "POST", body: { text: t } }); toast(r.changed.length ? `Updated: ${r.changed.join(", ")}` : r.hint, !r.changed.length); draw(); }));
      $("#studio").onsubmit = async (e) => {
        e.preventDefault(); const f = e.currentTarget, btn = $("#st-go"); btn.disabled = true; btn.textContent = "Building…";
        const body = Object.fromEntries(new FormData(f)); body.amount = Number(body.amount) || 0; body.monthly = Number(body.monthly) || 0;
        try { const o = await api("/api/company/studio/orders", { method: "POST", body }); sel = o.id; toast(`Built ${o.business}'s website`); } catch (err) { toast(err.message, true); }
        draw();
      };
    };
    await draw();
  }


  async function Market(view, params) {
    let tab = "jobs", kitKey = "worker_whatsapp";
    const JB = { proposed: "b-gray", open: "b-amber", assigned: "b-teal", started: "b-teal", done: "b-green", cancelled: "b-ink", disputed: "b-red", expired: "b-ink" };
    const inr = (v) => `₹${Number(v || 0).toLocaleString("en-IN", { maximumFractionDigits: 0 })}`;
    const copy = async (t) => { try { await navigator.clipboard.writeText(t); toast("Copied"); } catch { toast("Copy failed — select and copy manually", true); } };
    const KITN = { worker_whatsapp: "Recruit workers (WhatsApp)", worker_flyer: "Flyer for nakas & shops", customer_whatsapp: "Customers (WhatsApp)", society_notice: "Housing-society notice", business_pitch: "Sell the Business plan" };
    const draw = async () => {
      const of = view.querySelector("#opp-form");
      if (of && of.contains(document.activeElement)) return;  // don't wipe a half-typed opportunity
      let d;
      try { d = await api("/api/market/overview"); } catch (e) { view.innerHTML = `<div class="card empty"><p>${esc(e.message)}</p></div>`; return; }
      const st = d.stats, J = st.jobs || {}, pub = d.public;
      const live = (J.open || 0) + (J.assigned || 0) + (J.started || 0);
      const jobsT = d.jobs.length ? `<table class="t"><thead><tr><th>Job</th><th>Customer</th><th>Worker</th><th>Price</th><th>Status</th><th></th></tr></thead><tbody>${d.jobs.map((j) => `<tr>
          <td><b>${esc(j.title)}</b>${j.urgent ? ` <span class="badge b-red">urgent</span>` : ""}${j.source === "ai" ? ` <span class="badge b-gray">AI offer</span>` : ""}<br><span class="sub">${esc(j.category)} · ${esc(j.area)}${j.when ? " · " + esc(j.when) : ""} · ${ago(j.created_at)}</span><br><span class="sub" title="${esc(j.text)}">“${esc(j.text.slice(0, 90))}”</span></td>
          <td>${esc(j.customer)}<br><span class="sub">+${esc(j.phone)}</span></td>
          <td>${j.worker ? esc(j.worker) : `<span class="sub">${j.offered ? `offered to ${j.offered}` : "—"}</span>`}</td>
          <td>${j.price_final ? `<b>${inr(j.price_final)}</b><br><span class="sub">fee ${inr(j.commission)} · ${j.pay_mode}${j.paid ? " ✓" : ""}</span>` : `<span class="sub">${inr(j.price_min)}–${inr(j.price_max)}</span>`}${j.rating ? `<br>${"★".repeat(j.rating)}` : ""}</td>
          <td><span class="badge ${JB[j.status] || "b-gray"}">${esc(j.status_label)}</span></td>
          <td class="row" style="gap:4px;flex-wrap:wrap"><a class="btn btn-sm" href="/hub/j/${j.token}" target="_blank" rel="noopener">Page</a>
            ${j.status === "disputed" ? `<button class="btn btn-sm" data-job="${j.id}" data-act="resolve">Resolve</button>` : ""}
            ${["expired", "cancelled", "disputed"].includes(j.status) && !j.price_final ? `<button class="btn btn-sm" data-job="${j.id}" data-act="reopen">Reopen</button>` : ""}
            ${["open", "assigned", "proposed"].includes(j.status) ? `<button class="btn btn-sm" data-job="${j.id}" data-act="cancel">Cancel</button>` : ""}</td></tr>`).join("")}</tbody></table>` : `<p class="muted card-pad">No jobs yet. Share the customer link from the launch kit.</p>`;
      const workersT = d.workers.length ? `<table class="t"><thead><tr><th>Worker</th><th>Skills</th><th>Rating</th><th>Wallet</th><th>Status</th><th></th></tr></thead><tbody>${d.workers.map((w) => `<tr>
          <td><b>${esc(w.name)}</b> ${w.verified ? `<span class="badge b-green">ID ✓</span>` : w.has_id ? `<span class="badge b-amber">ID to check</span>` : `<span class="badge b-gray">no ID</span>`}<br><span class="sub">+${esc(w.phone)} · ${esc(w.area)} · ${w.radius} km${w.remote ? " · online too" : ""}${w.geo ? "" : " · ⚠ area not found on map"}</span></td>
          <td>${w.categories.map((c) => `<span class="badge b-gray">${esc(c)}</span>`).join(" ")}<br><span class="sub" title="${esc(w.skills)}">“${esc(w.skills.slice(0, 70))}”</span></td>
          <td>${w.rating ? `★ ${w.rating} (${w.ratings})` : "new"}<br><span class="sub">${w.jobs_done} jobs</span></td>
          <td>${w.wallet < 0 ? `<b style="color:var(--red,#e55)">owes ${inr(-w.wallet)}</b>` : inr(w.wallet)}<br><span class="sub">${esc(w.payout_to || "")}</span></td>
          <td><span class="badge ${w.status === "active" ? "b-green" : w.status === "paused" ? "b-amber" : "b-ink"}">${w.status}</span>${w.available ? "" : `<br><span class="sub">offline</span>`}<br><span class="sub">${w.last_seen_at ? "seen " + ago(w.last_seen_at) : ""}</span></td>
          <td class="row" style="gap:4px;flex-wrap:wrap">${w.has_id ? `<a class="btn btn-sm" href="/api/market/workers/${w.id}/id" target="_blank" rel="noopener">View ID</a>` : ""}
            <button class="btn btn-sm" data-w="${w.id}" data-act="verify">${w.verified ? "Unverify" : "Verify"}</button>
            ${w.status === "active" ? `<button class="btn btn-sm" data-w="${w.id}" data-act="suspend">Suspend</button>` : `<button class="btn btn-sm" data-w="${w.id}" data-act="activate">Activate</button>`}
            ${w.wallet < 0 ? `<button class="btn btn-sm" data-w="${w.id}" data-act="received" data-amt="${-w.wallet}">Got UPI…</button>` : ""}
            <button class="btn btn-sm" data-w="${w.id}" data-act="pin">Reset PIN</button></td></tr>`).join("")}</tbody></table>` : `<p class="muted card-pad">No workers yet — this is the first thing to fix. Use the launch kit →</p>`;
      const B = d.business;
      const bizT = B.items.length ? `<table class="t"><thead><tr><th>Business</th><th>Owner</th><th>Plan</th><th>Staff</th><th>Bookings</th><th></th></tr></thead><tbody>${B.items.map((b) => `<tr>
          <td><b>${esc(b.name)}</b><br><span class="sub">${esc(b.city)} · ${ago(b.created_at)}</span></td><td>${esc(b.owner)}<br><span class="sub">+${esc(b.phone)} · ${esc(b.email)}</span></td>
          <td><span class="badge ${b.plan === "trial" ? (b.active ? "b-amber" : "b-ink") : b.active ? "b-green" : "b-ink"}">${esc(b.plan)}${b.active ? "" : " · ended"}</span></td><td>${b.staff}</td><td>${b.bookings}</td>
          <td><a class="btn btn-sm" href="/hub/b/${esc(b.slug)}" target="_blank" rel="noopener">Page</a></td></tr>`).join("")}</tbody></table>` : `<p class="muted card-pad">No business sign-ups yet. Pitch service businesses from your lead vault with the “Sell the Business plan” message →</p>`;
      const EA = d.earn;
      const earnT = `<div class="card-pad sub">${fmt(EA.total)} people have an earning plan · ${fmt(EA.pros)} joined as pros · ${fmt(EA.premium)} on Premium ($${fmt(EA.mrr_usd)}/mo)${Object.keys(EA.countries).length ? " · " + Object.entries(EA.countries).map(([c, n]) => `${esc(c)} ${n}`).join(", ") : ""} · <a href="/hub/earn" target="_blank" rel="noopener">Open Earn ↗</a></div>
        ${EA.items.length ? `<table class="t"><thead><tr><th>Person</th><th>Background</th><th>Progress</th><th></th></tr></thead><tbody>${EA.items.map((e) => `<tr>
          <td><b>${esc(e.name)}</b> ${e.premium ? `<span class="badge b-green">Premium</span>` : ""}${e.pro ? ` <span class="badge b-teal">pro</span>` : ""}<br><span class="sub">${esc(e.city)}, ${esc(e.country)}${e.phone ? " · +" + esc(e.phone) : ""} · ${ago(e.created_at)}</span></td>
          <td><span class="sub">${esc(e.education)}</span></td><td>${e.done}/${e.steps} steps${e.ai ? "" : ` <span class="badge b-gray">basic plan</span>`}</td>
          <td><a class="btn btn-sm" href="/hub/earn/${esc(e.token)}" target="_blank" rel="noopener">Plan</a></td></tr>`).join("")}</tbody></table>` : `<p class="muted card-pad">No earning plans yet. Share /hub/earn in job-seeker groups, colleges and community pages.</p>`}
        <div class="card-head"><div><h2 class="sec">Verified opportunities</h2><span class="sub">Only add programmes you have checked yourself. Earners see them when they match; you claim the partner's referral fee per sign-up.</span></div></div>
        ${EA.opps.length ? `<table class="t"><thead><tr><th>Opportunity</th><th>Where</th><th>Clicks</th><th>Sign-ups</th><th>Your fee</th><th></th></tr></thead><tbody>${EA.opps.map((o) => `<tr>
          <td><b>${esc(o.title)}</b>${o.active ? "" : ` <span class="badge b-ink">off</span>`}<br><span class="sub">${esc(o.org)} · ${esc(o.kind)} · ${esc(o.pay)}</span></td>
          <td><span class="sub">${esc(o.countries || "any country")}${o.cities ? " · " + esc(o.cities) : ""}</span></td><td>${o.clicks}</td><td>${o.joins}</td><td>${o.referral_fee ? fmt(o.referral_fee) : "—"}</td>
          <td><button class="btn btn-sm" data-opp="${o.id}">${o.active ? "Turn off" : "Turn on"}</button></td></tr>`).join("")}</tbody></table>` : ""}
        <form id="opp-form" class="card-pad" style="display:grid;grid-template-columns:1fr 1fr;gap:8px">
          <input class="input" name="title" placeholder="Title, e.g. Become a POSP insurance agent" required><input class="input" name="org" placeholder="Organisation">
          <input class="input" name="url" placeholder="https:// link to apply" required><input class="input" name="pay" placeholder="What they earn, e.g. 15–30% commission">
          <input class="input" name="countries" placeholder="Countries (comma list, blank = all)"><input class="input" name="cities" placeholder="Cities (blank = anywhere/online)">
          <input class="input" name="tags" placeholder="Match words: commerce, finance, sales…"><select class="input" name="kind"><option>commission</option><option>job</option><option>agency</option><option>course</option><option>gig</option></select>
          <input class="input" name="referral_fee" type="number" min="0" step="any" placeholder="Fee the partner pays you per sign-up"><input class="input" name="details" placeholder="One-line details">
          <button class="btn btn-primary" style="grid-column:1/-1">Add opportunity</button></form>`;
      const catsT = `<table class="t"><thead><tr><th>Service</th><th>Group</th><th>Workers</th><th>Requests</th><th>Usual price</th></tr></thead><tbody>${d.categories.map((c) => `<tr><td><b>${esc(c.name)}</b>${c.source !== "seed" ? ` <span class="badge b-teal">new · ${c.source}</span>` : ""}</td><td>${esc(c.group)}</td><td>${c.workers || `<span class="sub">0</span>`}</td><td>${c.jobs}</td><td>${esc(c.price)} <span class="sub">${esc(c.unit)}</span></td></tr>`).join("")}</tbody></table>`;
      view.innerHTML = head("AI Company", `${esc(d.name)} marketplace`,
        `Any service, any skill, in ${esc(d.city)}. Customers write what they need in their own words, the nearest matching worker accepts (like booking a cab), and you keep ${Math.round(d.commission * 100)}% of every job. The AI also creates jobs: it offers the businesses in your database work that your workers can do.`,
        `<a class="btn" href="/hub" target="_blank" rel="noopener">${icon("globe")} Customer site</a><a class="btn" href="/hub/join" target="_blank" rel="noopener">${icon("users")} Worker sign-up</a><a class="btn" href="/hub/business" target="_blank" rel="noopener">${icon("building")} Business plan</a><button class="btn" id="mk-propose">${icon("sparkle")} Find AI jobs now</button>`) +
      `<div class="card"><div class="mm-health" style="padding:14px 18px">
        <div><b>${fmt(st.active)}</b><span>active workers (${fmt(st.verified)} verified)</span></div><div><b>${fmt(live)}</b><span>jobs in progress</span></div>
        <div><b>${fmt(J.done || 0)}</b><span>jobs done</span></div><div><b>${inr(st.gmv)}</b><span>work done (GMV)</span></div>
        <div><b>${inr(st.commission)}</b><span>your commission</span></div><div><b>${inr(-st.owed)}</b><span>commission to collect</span></div><div><b>${fmt(B.paying)} · ${fmt(B.trials)}</b><span>business plans paying · on trial</span></div><div><b>$${fmt(B.mrr_usd)}</b><span>business plan MRR</span></div></div>
        ${pub ? "" : `<div class="card-pad sub" style="padding-top:0">⚠ No public address yet — customers and workers can't open /hub from their phones. Set TUNNEL=cloudflare (free) in .env (see Money machine → checklist).</div>`}</div>
      ${d.payouts.length ? `<div class="card"><div class="card-head"><h2 class="sec">Payouts to send</h2></div><table class="t"><tbody>${d.payouts.map((p) => `<tr><td><b>${esc(p.worker)}</b> +${esc(p.phone)}</td><td>${esc(p.to)}</td><td><b>${inr(p.amount)}</b></td><td>${ago(p.at)}</td><td><button class="btn btn-sm" data-pay="${p.id}">Mark sent</button></td></tr>`).join("")}</tbody></table></div>` : ""}
      <div class="sell-grid">
        <div class="card"><div class="card-head"><div class="seg">${[["jobs", `Jobs (${d.jobs.length})`], ["workers", `Workers (${d.workers.length})`], ["biz", `Businesses (${d.business.total})`], ["earn", `Earn (${d.earn.total})`], ["cats", `Services (${d.categories.length})`]].map(([k, n]) => `<button data-tab="${k}" class="${tab === k ? "on" : ""}">${n}</button>`).join("")}</div></div>
          <div style="overflow:auto">${tab === "jobs" ? jobsT : tab === "workers" ? workersT : tab === "biz" ? bizT : tab === "earn" ? earnT : catsT}</div></div>
        <div class="card"><div class="card-head"><div><h2 class="sec">Mumbai launch kit</h2><span class="sub">Workers first, then customers. Copy, paste, post.</span></div></div>
          <div class="card-pad"><div class="seg" style="flex-wrap:wrap">${Object.entries(KITN).map(([k, n]) => `<button data-kit="${k}" class="${kitKey === k ? "on" : ""}">${n}</button>`).join("")}</div>
          <div class="kit"><div class="kit-row"><p style="white-space:pre-line">${esc(d.kit[kitKey])}</p><button class="btn btn-sm" data-copy="${esc(d.kit[kitKey])}">Copy</button></div>
          <div class="kit-row"><b>Where to post</b>${d.kit.where_to_post.map((x) => `<p>• ${esc(x)}</p>`).join("")}</div></div>
          ${d.gaps.length ? `<h3 class="sec" style="margin-top:14px">Supply gaps — recruit these</h3>${d.gaps.map((g) => `<p class="sub">• ${esc(g.title.replace(/^.*?: /, ""))} · ${ago(g.at)}</p>`).join("")}` : ""}</div></div>
      </div>`;
      hydrateIcons(view);
      $$("[data-tab]", view).forEach((b) => (b.onclick = () => { tab = b.dataset.tab; draw(); }));
      $$("[data-kit]", view).forEach((b) => (b.onclick = () => { kitKey = b.dataset.kit; draw(); }));
      $$("[data-copy]", view).forEach((b) => (b.onclick = () => copy(b.dataset.copy)));
      $$("[data-pay]", view).forEach((b) => (b.onclick = async () => { await api(`/api/market/payouts/${b.dataset.pay}/paid`, { method: "POST" }); toast("Payout marked sent"); draw(); }));
      $$("[data-job]", view).forEach((b) => (b.onclick = async () => { try { await api(`/api/market/jobs/${b.dataset.job}/${b.dataset.act}`, { method: "POST" }); draw(); } catch (e) { toast(e.message, true); } }));
      $$("[data-w]", view).forEach((b) => (b.onclick = async () => {
        const id = b.dataset.w, act = b.dataset.act;
        try {
          if (act === "pin") { const pin = prompt("New 4–6 digit PIN for this worker (tell them on WhatsApp):"); if (!pin) return; await api(`/api/market/workers/${id}/pin`, { method: "POST", body: { pin } }); toast("PIN changed"); }
          else if (act === "received") { const v = prompt("How much commission did they pay you by UPI (₹)?", b.dataset.amt); if (!v) return; await api(`/api/market/workers/${id}/adjust`, { method: "POST", body: { amount: Number(v) || 0, note: "Commission paid by UPI" } }); toast("Wallet updated"); }
          else await api(`/api/market/workers/${id}/${act}`, { method: "POST" });
          draw();
        } catch (e) { toast(e.message, true); }
      }));
      $$("[data-opp]", view).forEach((b) => (b.onclick = async () => { try { await api(`/api/market/opps/${b.dataset.opp}/toggle`, { method: "POST" }); draw(); } catch (e) { toast(e.message, true); } }));
      const offm = view.querySelector("#opp-form");
      if (offm) offm.onsubmit = async (ev) => {
        ev.preventDefault();
        try { await api("/api/market/opps", { method: "POST", body: Object.fromEntries(new FormData(offm)) }); toast("Opportunity added"); offm.reset(); if (document.activeElement) document.activeElement.blur(); draw(); }
        catch (e) { toast(e.message, true); }
      };
      $("#mk-propose").onclick = async () => { const r = await api("/api/market/propose", { method: "POST" }); toast(`${r.proposed} new AI offers · ${r.sent} emailed`); draw(); };
    };
    await draw();
    every(draw, 30000);
  }

  return { "company-market": Market, "company-sell": Sell, "company-money": Money, "company-meetings": Boardroom, "company-goals": Goals, "company-floor": Floor, "company-connections": Connections, company: HQ, "company-org": Org, "company-inbox": Inbox, "company-ideas": Ideas, "company-tasks": Tasks, "company-finance": Finance, "company-setup": Setup };
};
