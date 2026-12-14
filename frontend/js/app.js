/* LeadAtlas — single-page app (no build step). */
(() => {
  "use strict";

  // ───────────────────────── helpers ─────────────────────────
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmt = (n) => Number(n || 0).toLocaleString();
  const safeUrl = (u) => (/^https?:\/\//i.test(u || "") ? u : "#");
  const host = (u) => { try { return new URL(u).hostname.replace(/^www\./, ""); } catch { return u || ""; } };
  const ago = (iso) => {
    if (!iso) return "—";
    const s = (Date.now() - new Date(iso).getTime()) / 1000;
    if (s < 60) return "just now";
    if (s < 3600) return `${Math.floor(s / 60)}m ago`;
    if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
    return `${Math.floor(s / 86400)}d ago`;
  };

  const ICONS = {
    grid: '<path d="M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z"/>',
    search: '<circle cx="11" cy="11" r="6.5"/><path d="M20 20l-4.2-4.2"/>',
    vault: '<rect x="3.5" y="4.5" width="17" height="15" rx="2.5"/><path d="M3.5 9.5h17M8 14h3"/>',
    bolt: '<path d="M13 3L5 13.5h6L10 21l8-10.5h-6z"/>',
    gear: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 00.3 1.8l.1.1a2 2 0 11-2.8 2.8l-.1-.1a1.7 1.7 0 00-1.8-.3 1.7 1.7 0 00-1 1.5V21a2 2 0 11-4 0v-.1a1.7 1.7 0 00-1.1-1.5 1.7 1.7 0 00-1.8.3l-.1.1a2 2 0 11-2.8-2.8l.1-.1a1.7 1.7 0 00.3-1.8 1.7 1.7 0 00-1.5-1H3a2 2 0 110-4h.1a1.7 1.7 0 001.5-1.1 1.7 1.7 0 00-.3-1.8l-.1-.1a2 2 0 112.8-2.8l.1.1a1.7 1.7 0 001.8.3H9a1.7 1.7 0 001-1.5V3a2 2 0 114 0v.1a1.7 1.7 0 001 1.5 1.7 1.7 0 001.8-.3l.1-.1a2 2 0 112.8 2.8l-.1.1a1.7 1.7 0 00-.3 1.8V9a1.7 1.7 0 001.5 1H21a2 2 0 110 4h-.1a1.7 1.7 0 00-1.5 1z"/>',
    mail: '<rect x="3" y="5" width="18" height="14" rx="2.5"/><path d="M3.5 6.5l8.5 6.5 8.5-6.5"/>',
    phone: '<path d="M5 4h3.5l1.8 4.4-2.3 1.4a11 11 0 005.2 5.2l1.4-2.3L19 14.5V18a2 2 0 01-2 2A15 15 0 013 6a2 2 0 012-2z"/>',
    globe: '<circle cx="12" cy="12" r="8.5"/><path d="M3.5 12h17M12 3.5c2.4 2.3 3.5 5.2 3.5 8.5s-1.1 6.2-3.5 8.5c-2.4-2.3-3.5-5.2-3.5-8.5s1.1-6.2 3.5-8.5z"/>',
    pin: '<path d="M12 21s-6.5-5.6-6.5-11a6.5 6.5 0 0113 0c0 5.4-6.5 11-6.5 11z"/><circle cx="12" cy="10" r="2.4"/>',
    star: '<path d="M12 3.5l2.6 5.4 5.9.8-4.3 4.1 1 5.8L12 16.9l-5.2 2.7 1-5.8-4.3-4.1 5.9-.8z"/>',
    copy: '<rect x="8" y="8" width="12" height="12" rx="2.5"/><path d="M16 8V6a2 2 0 00-2-2H6a2 2 0 00-2 2v8a2 2 0 002 2h2"/>',
    download: '<path d="M12 4v11M7.5 10.5L12 15l4.5-4.5M5 19.5h14"/>',
    play: '<path d="M7 4.5v15l12-7.5z"/>',
    stop: '<rect x="6" y="6" width="12" height="12" rx="2"/>',
    refresh: '<path d="M19.5 12a7.5 7.5 0 11-2.2-5.3M19.5 4.5v4.8h-4.8"/>',
    sparkle: '<path d="M12 3.5l1.9 5.1 5.1 1.9-5.1 1.9L12 17.5l-1.9-5.1L5 10.5l5.1-1.9zM18.5 15.5l.8 2.2 2.2.8-2.2.8-.8 2.2-.8-2.2-2.2-.8 2.2-.8z"/>',
    x: '<path d="M6 6l12 12M18 6L6 18"/>',
    link: '<path d="M10 14a4 4 0 005.7 0l3-3a4 4 0 00-5.7-5.7l-1 1M14 10a4 4 0 00-5.7 0l-3 3a4 4 0 005.7 5.7l1-1"/>',
    map: '<path d="M9 4.5L3.5 6.5v13L9 17.5l6 2 5.5-2v-13L15 6.5z"/><path d="M9 4.5v13M15 6.5v13"/>',
    fire: '<path d="M12 21c3.9 0 6.5-2.7 6.5-6.3 0-3.8-3-6-4-9.2-.6 2-1.8 3-3 3.6.3-2.4-.8-4.7-3-6.1.3 3.2-3.5 6.2-3.5 11.1C5 18.3 8.1 21 12 21z"/>',
    users: '<circle cx="9" cy="8.5" r="3.5"/><path d="M2.5 19.5c.8-3.3 3.4-5 6.5-5s5.7 1.7 6.5 5M16 5.2a3.5 3.5 0 010 6.6M18 14.7c1.9.6 3.1 2.2 3.5 4.8"/>',
    calendar: '<rect x="3.5" y="5" width="17" height="15.5" rx="2.5"/><path d="M3.5 10h17M8 3v4M16 3v4"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    target: '<circle cx="12" cy="12" r="8.5"/><circle cx="12" cy="12" r="4.5"/><circle cx="12" cy="12" r="1"/>',
    trash: '<path d="M4.5 7h15M9.5 7V4.5h5V7M6.5 7l1 12.5h9l1-12.5"/>',
    building: '<path d="M4 20.5h16M6 20.5V5.5l7-2v17M13 8.5h5v12M9 8h1M9 11.5h1M9 15h1M15.5 12h.5M15.5 15.5h.5"/>',
    org: '<rect x="9" y="3" width="6" height="5" rx="1.5"/><rect x="3" y="16" width="6" height="5" rx="1.5"/><rect x="15" y="16" width="6" height="5" rx="1.5"/><path d="M12 8v4M6 16v-2h12v2"/>',
    inbox: '<path d="M3.5 13.5l2.6-8h11.8l2.6 8v5a1.5 1.5 0 01-1.5 1.5h-14a1.5 1.5 0 01-1.5-1.5z"/><path d="M3.5 13.5h5l1.5 2.5h4l1.5-2.5h5"/>',
    bulb: '<path d="M9 18h6M10 21h4M12 3a6 6 0 00-3.5 10.9c.6.5 1 1.2 1 2V16h5v-.1c0-.8.4-1.5 1-2A6 6 0 0012 3z"/>',
    board: '<rect x="3.5" y="4" width="5" height="16" rx="1.5"/><rect x="9.5" y="4" width="5" height="10" rx="1.5"/><rect x="15.5" y="4" width="5" height="13" rx="1.5"/>',
    coin: '<circle cx="12" cy="12" r="8.5"/><path d="M14.8 9.2c-.5-.9-1.6-1.4-2.8-1.4-1.6 0-2.8.8-2.8 2s1.2 1.7 2.8 2.1 2.8.9 2.8 2.1-1.2 2-2.8 2c-1.3 0-2.4-.6-2.9-1.5M12 6v1.8M12 16.2V18"/>',
    pen: '<path d="M4 20l4.2-1 10.6-10.6a2.1 2.1 0 00-3-3L5.2 16 4 20z"/><path d="M14 7l3 3"/>',
    check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
    plug: '<path d="M9 3v5M15 3v5M6.5 8h11v3.5a5.5 5.5 0 01-11 0zM12 17v4"/>',
    chat: '<path d="M4 5.5h16v10H9l-5 4z"/><path d="M8 10h8M8 13h5"/>',
    whatsapp: '<path d="M4 20l1.3-4A8.2 8.2 0 1112 20.2a8.2 8.2 0 01-4.1-1.1z"/><path d="M9 8.5c0 3.4 3 6.5 6.5 6.5l1-1.6-2-1-1 .8a4.6 4.6 0 01-2.7-2.7l.8-1-1-2z"/>',
  };
  const icon = (n) => `<i data-icon="${n}"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${ICONS[n] || ""}</svg></i>`;
  const hydrateIcons = (root = document) => $$("i[data-icon]:empty", root).forEach((el) => { el.outerHTML = icon(el.dataset.icon); });

  const PITCH_STYLE = {
    "Website Build": "b-coral", "Website Rebuild": "b-red", "Website Redesign": "b-amber", "Lead Automation": "b-violet",
    "Digital Marketing": "b-blue", "SEO & Google Presence": "b-green", "App Development": "b-teal", "E-commerce Store": "b-ink",
  };
  const PITCH_COLOR = {
    "Website Build": "#FF6B3D", "Website Rebuild": "#D6453D", "Website Redesign": "#E8A317", "Lead Automation": "#6650D8",
    "Digital Marketing": "#2F6FDE", "SEO & Google Presence": "#1F9254", "App Development": "#0B6E63", "E-commerce Store": "#0D1117",
  };
  const STATUS_STYLE = { new: "b-gray", contacted: "b-blue", replied: "b-violet", meeting: "b-amber", won: "b-green", lost: "b-red" };
  const pitchBadge = (t) => (t ? `<span class="badge ${PITCH_STYLE[t] || "b-gray"}">${esc(t)}</span>` : '<span class="none">—</span>');
  const WA = {
    confirmed: ["b-green", "WhatsApp ✓", "Business links WhatsApp itself, or a live check confirmed it"],
    likely: ["b-teal", "WhatsApp likely", "Has a mobile number — WhatsApp works on most mobiles"],
    unknown: ["b-amber", "WhatsApp ?", "Number type can't be told apart (US/Canada style) — verify before messaging"],
    unlikely: ["b-gray", "No WhatsApp", "Only landline / toll-free numbers — call or email instead"],
    none: ["b-gray", "No phone", "No phone number found"],
  };
  const waBadge = (st) => { const w = WA[st] || WA.none; return `<span class="badge ${w[0]}" title="${esc(w[2])}">${w[1]}</span>`; };
  const PHONE_TYPE = { mobile: "Mobile", landline: "Landline", mobile_or_landline: "Mobile or landline", toll_free: "Toll-free", voip: "VoIP", personal: "Personal", premium: "Premium", shared_cost: "Shared cost", uan: "UAN", invalid: "Invalid", unknown: "Unknown" };
  const statusBadge = (s) => `<span class="badge dotc ${STATUS_STYLE[s] || "b-gray"}">${esc(s)}</span>`;
  const scoreRing = (v, lg) => `<div class="score ${lg ? "lg" : ""} ${v >= 70 ? "hot" : v >= 45 ? "warm" : ""}" style="--p:${Number(v) || 0}">${Number(v) || 0}</div>`;

  async function api(path, opts = {}) {
    const res = await fetch(path, {
      method: opts.method || "GET",
      headers: opts.body ? { "Content-Type": "application/json" } : {},
      body: opts.body ? JSON.stringify(opts.body) : undefined,
    });
    if (!res.ok) {
      let msg = `${res.status} ${res.statusText}`;
      try { const j = await res.json(); msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail); } catch {}
      throw new Error(msg);
    }
    return res.json();
  }

  function toast(msg, err) {
    const el = document.createElement("div");
    el.className = "toast" + (err ? " err" : "");
    el.textContent = msg;
    $("#toasts").appendChild(el);
    setTimeout(() => el.remove(), 3800);
  }

  async function copy(text) {
    try { await navigator.clipboard.writeText(text); toast("Copied"); } catch { toast("Copy failed", true); }
  }
  document.addEventListener("click", (e) => {
    const c = e.target.closest("[data-copy]");
    if (c) { e.stopPropagation(); copy(c.dataset.copy); }
  });
  const copyBtn = (t) => `<button class="copy" title="Copy" data-copy="${esc(t)}">${icon("copy")}</button>`;

  // ───────────────────────── state & routing ─────────────────────────
  let META = null;
  let timers = [];
  const every = (fn, ms) => { timers.push(setInterval(fn, ms)); };
  const clearTimers = () => { timers.forEach(clearInterval); timers = []; };

  function parseHash() {
    const h = location.hash.replace(/^#\/?/, "") || "overview";
    const [route, qs] = h.split("?");
    return { route, params: new URLSearchParams(qs || "") };
  }

  const ROUTES = { overview: Overview, search: Search, leads: Leads, autopilot: Autopilot, settings: Settings };
  // AI Company views live in company.js and plug in here.
  if (window.LA_EXT) Object.assign(ROUTES, window.LA_EXT({ $, $$, esc, fmt, ago, icon, hydrateIcons, api, toast, copyBtn, every, openLead, waBadge, pitchBadge, scoreRing }));

  async function render() {
    clearTimers();
    const { route, params } = parseHash();
    $$("#nav a").forEach((a) => a.classList.toggle("active", a.dataset.route === route));
    const view = $("#view");
    view.innerHTML = '<div class="empty"><span class="spinner"></span></div>';
    try {
      await (ROUTES[route] || Overview)(view, params);
    } catch (e) {
      view.innerHTML = `<div class="card empty"><h3>Something went wrong</h3><p>${esc(e.message)}</p></div>`;
    }
    hydrateIcons(view);
  }
  window.addEventListener("hashchange", render);

  async function refreshSide() {
    try {
      const [ap, st] = await Promise.all([api("/api/autopilot"), api("/api/stats")]);
      $("#nav-pulse").hidden = !ap.running;
      $("#nav-count").textContent = st.total ? fmt(st.total) : "";
      const cur = ap.current ? `${esc(ap.current.category)} · ${esc(ap.current.location)}` : ap.running ? "Between targets" : "Idle";
      $("#side-foot").innerHTML = `<div class="ap"><span class="dot ${ap.running ? "on" : ""}"></span>Autopilot ${ap.running ? "running" : "off"}</div><div>${cur}</div>`;
    } catch {}
  }

  // ───────────────────────── shared: leads table ─────────────────────────
  function leadRows(items, { selectable = false, selected = new Set() } = {}) {
    if (!items.length) return "";
    return items.map((l) => `
      <tr data-id="${l.id}" class="${selected.has(l.id) ? "sel" : ""}">
        ${selectable ? `<td class="cb"><input type="checkbox" data-sel="${l.id}" ${selected.has(l.id) ? "checked" : ""}></td>` : ""}
        <td class="biz"><b title="${esc(l.name)}">${l.starred ? "★ " : ""}${esc(l.name)}</b><span>${esc(l.category)} · ${esc([l.city, l.country].filter(Boolean).join(", "))}</span></td>
        <td>${l.has_website ? `<a href="${esc(safeUrl(l.website))}" target="_blank" rel="noopener" onclick="event.stopPropagation()">${esc(host(l.website))}</a>` : '<span class="badge b-coral">No website</span>'}</td>
        <td><div class="contact">
          ${l.emails.length ? `<span>${icon("mail")}${esc(l.emails[0])}</span>` : ""}
          ${l.wa_number ? `<span>${icon("phone")}${esc(l.wa_number)} ${waBadge(l.wa_status)}</span>` : l.phones.length ? `<span>${icon("phone")}${esc(l.phones[0])} ${waBadge(l.wa_status)}</span>` : ""}
          ${!l.emails.length && !l.phones.length ? '<span class="none">No direct contact</span>' : ""}
        </div></td>
        <td>${pitchBadge(l.pitch_type)}</td>
        <td>${scoreRing(l.score)}</td>
        <td>${statusBadge(l.status)}</td>
      </tr>`).join("");
  }
  const leadHead = (selectable) => `<thead><tr>${selectable ? '<th class="cb"><input type="checkbox" data-sel-all></th>' : ""}<th>Business</th><th>Website</th><th>Contact</th><th>Pitch</th><th>Score</th><th>Status</th></tr></thead>`;

  function bindRowOpen(root, onChange) {
    root.addEventListener("click", (e) => {
      if (e.target.closest("input,a,button")) return;
      const tr = e.target.closest("tr[data-id]");
      if (tr) openLead(Number(tr.dataset.id), onChange);
    });
  }

  // ───────────────────────── lead drawer ─────────────────────────
  async function openLead(id, onChange) {
    const root = $("#drawer-root");
    root.innerHTML = '<div class="overlay"></div><aside class="drawer"><div class="empty"><span class="spinner"></span></div></aside>';
    const close = () => { root.innerHTML = ""; document.removeEventListener("keydown", onKey); };
    const onKey = (e) => { if (e.key === "Escape") close(); };
    document.addEventListener("keydown", onKey);
    $(".overlay", root).onclick = close;

    let l;
    try { l = await api(`/api/leads/${id}`); } catch (e) { toast(e.message, true); return close(); }

    const draw = () => {
      const a = l.site_audit || {};
      const loc = [l.address || l.city, l.country].filter(Boolean).join(", ");
      const mapsUrl = l.lat && l.lon ? `https://www.google.com/maps/search/?api=1&query=${l.lat},${l.lon}`
        : `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(l.name + " " + loc)}`;
      const check = (v, label, invert) => {
        const cls = v === undefined || v === null ? "na" : (invert ? !v : v) ? "ok" : "no";
        return `<div><span class="${cls}">${cls === "ok" ? "✓" : cls === "no" ? "✕" : "?"}</span>${label}</div>`;
      };
      const socials = Object.entries(l.socials || {});
      $(".drawer", root).innerHTML = `
        <div class="drawer-head">
          ${scoreRing(l.score, true)}
          <div style="flex:1;min-width:0">
            <h2>${esc(l.name)}</h2>
            <div class="meta"><span>${esc(l.category)}</span>·<span>${esc(loc || "—")}</span></div>
            <div class="meta" style="margin-top:8px">${pitchBadge(l.pitch_type)} ${l.has_website ? '<span class="badge b-green">Has website</span>' : '<span class="badge b-coral">No website</span>'} <span class="badge b-gray">via ${esc(l.source)}</span></div>
          </div>
          <button class="btn btn-ghost icon-btn" data-close title="Close">${icon("x")}</button>
        </div>
        <div class="drawer-body">
          <div class="pitch-card">
            <div class="eyebrow">What to pitch</div>
            <h3>${esc(l.pitch_type || "—")} ${l.pitch_ai ? '<span class="ai">AI</span>' : ""}</h3>
            <p>${esc(l.pitch_summary)}</p>
            <div class="svc">${(l.pitch_services || []).map((s) => `<span>${esc(s)}</span>`).join("")}</div>
          </div>

          <div class="card card-pad">
            <div class="row between" style="margin-bottom:12px"><h2 class="sec">Talking points</h2></div>
            <ul class="points">${(l.pitch_points || []).map((p) => `<li>${esc(p)}</li>`).join("")}</ul>
          </div>

          <div>
            <div class="row between" style="margin-bottom:8px"><h2 class="sec">Opening message</h2><span class="sub">Copy & send by email / WhatsApp / LinkedIn</span></div>
            <div class="opener">${esc(l.pitch_opener)}${copyBtn(l.pitch_opener)}</div>
          </div>

          <div class="card card-pad">
            <h2 class="sec" style="margin-bottom:14px">Contact details</h2>
            <dl class="kv">
              <dt>Website</dt><dd>${l.website ? `<span class="copyline"><a href="${esc(safeUrl(l.website))}" target="_blank" rel="noopener"><span>${esc(l.website)}</span></a>${copyBtn(l.website)}</span>` : '<span class="badge b-coral" style="align-self:flex-start">No website — pitch a website build</span>'}</dd>
              <dt>Email</dt><dd>${l.emails.length ? l.emails.map((e) => `<span class="copyline"><a href="mailto:${esc(e)}"><span>${esc(e)}</span></a>${copyBtn(e)}</span>`).join("") : '<span class="muted">Not found</span>'}</dd>
              <dt>WhatsApp</dt><dd><span class="row" style="gap:8px">${waBadge(l.wa_status)}<span class="muted" style="font-size:12.5px">${esc((WA[l.wa_status] || WA.none)[2])}</span></span>${l.wa_number ? `<span class="copyline"><a class="badge b-green" target="_blank" rel="noopener" href="https://wa.me/${esc(l.wa_number.replace(/[^\d]/g, ""))}?text=${encodeURIComponent(l.pitch_opener || "")}">Open chat with ${esc(l.wa_number)}</a></span>` : ""}${META.wa_gateway && l.phones.length ? `<button class="btn btn-sm" id="wacheck" style="align-self:flex-start">${icon("refresh")} Live-check WhatsApp</button>` : ""}</dd>
              <dt>Phone</dt><dd>${l.phones.length ? (l.phone_info && l.phone_info.length ? l.phone_info : l.phones.map((p) => ({ raw: p, e164: "", type: "unknown" }))).map((p) => `<span class="copyline"><a href="tel:${esc(p.e164 || p.raw)}"><span>${esc(p.e164 || p.raw)}</span></a>${copyBtn(p.e164 || p.raw)}<span class="badge ${p.type === "mobile" ? "b-teal" : p.type === "invalid" ? "b-red" : "b-gray"}">${esc(PHONE_TYPE[p.type] || p.type)}</span>${p.wa_registered === true ? '<span class="badge b-green">On WhatsApp ✓</span>' : p.wa_registered === false ? '<span class="badge b-red">Not on WhatsApp</span>' : ""}</span>`).join("") : '<span class="muted">Not found</span>'}</dd>
              <dt>Social</dt><dd>${socials.length ? `<div class="chips">${socials.map(([k, v]) => `<a class="badge b-blue" href="${esc(safeUrl(v))}" target="_blank" rel="noopener">${esc(k)}</a>`).join("")}</div>` : '<span class="muted">None found</span>'}</dd>
              <dt>Location</dt><dd><span>${esc(loc || "—")}</span><a href="${esc(mapsUrl)}" target="_blank" rel="noopener">${icon("map")} Open in Maps</a></dd>
              ${l.rating ? `<dt>Rating</dt><dd>${esc(l.rating)}★ (${fmt(l.reviews)} reviews)</dd>` : ""}
            </dl>
          </div>

          ${l.has_website ? `
          <div class="card card-pad">
            <div class="row between" style="margin-bottom:14px"><h2 class="sec">Website audit</h2><span class="sub">${a.checked_at ? "Checked " + ago(a.checked_at + "Z") : "Not checked yet"}</span></div>
            ${a.protected ? '<p class="muted" style="margin:0 0 10px">This site blocks automated checks, so quality signals are unknown.</p>' : ""}
            ${a.reachable === false ? '<p style="margin:0 0 10px;color:var(--red);font-weight:600">Website is down / not reachable.</p>' : ""}
            <div class="audit">
              ${check(a.reachable, "Website loads")}
              ${check(a.ssl_error ? false : a.https, "Secure (HTTPS)")}
              ${check(a.mobile_friendly, "Mobile friendly")}
              ${check(a.meta_description, "SEO description")}
              ${check(a.has_form, "Enquiry form")}
              ${check(a.has_booking, "Online booking")}
              ${check(a.has_chat, "Live chat / WhatsApp")}
              ${check(a.has_analytics, "Analytics installed")}
              ${check(a.has_pixel, "Ad pixel installed")}
              ${check(a.load_ms === undefined ? undefined : a.load_ms < 4000, `Fast load${a.load_ms ? ` (${(a.load_ms / 1000).toFixed(1)}s)` : ""}`)}
            </div>
            <div class="row wrap" style="margin-top:12px;gap:6px">
              ${a.cms ? `<span class="badge b-gray">Built with ${esc(a.cms)}</span>` : ""}
              ${a.copyright_year ? `<span class="badge b-gray">© ${esc(a.copyright_year)}</span>` : ""}
            </div>
          </div>` : ""}

          <div class="card card-pad">
            <h2 class="sec" style="margin-bottom:12px">Pipeline</h2>
            <div class="row wrap" style="margin-bottom:12px">
              <select class="select" data-status style="width:auto">${META.statuses.map((s) => `<option ${s === l.status ? "selected" : ""}>${s}</option>`).join("")}</select>
              <button class="btn btn-sm" data-star>${icon("star")} ${l.starred ? "Starred" : "Star"}</button>
            </div>
            <textarea class="input" data-notes rows="3" placeholder="Notes — call outcome, who you spoke to, follow-up date…">${esc(l.notes)}</textarea>
            <div class="row" style="margin-top:8px"><button class="btn btn-sm" data-save-notes>Save notes</button></div>
          </div>

          <div class="drawer-actions">
            ${META.ai ? `<button class="btn btn-dark" data-ai>${icon("sparkle")} ${l.pitch_ai ? "Regenerate AI pitch" : "Write AI pitch"}</button>` : `<span class="sub">Add OPENAI_API_KEY or GROQ_API_KEY to .env for AI-written pitches.</span>`}
            ${l.pitch_ai ? `<button class="btn" data-reset>Use rule-based pitch</button>` : ""}
            ${l.has_website ? `<button class="btn" data-recheck>${icon("refresh")} Re-check website</button>` : ""}
          </div>
        </div>`;
      hydrateIcons(root);
      const d = $(".drawer", root);
      $("[data-close]", d).onclick = close;
      const busy = async (btn, fn) => {
        const html = btn.innerHTML; btn.disabled = true; btn.innerHTML = '<span class="spinner"></span> Working…';
        try { l = await fn(); draw(); onChange && onChange(); } catch (e) { toast(e.message, true); btn.disabled = false; btn.innerHTML = html; }
      };
      $("[data-status]", d).onchange = async (e) => { l = await api(`/api/leads/${id}`, { method: "PATCH", body: { status: e.target.value } }); toast(`Marked as ${l.status}`); onChange && onChange(); };
      $("[data-star]", d).onclick = async () => { l = await api(`/api/leads/${id}`, { method: "PATCH", body: { starred: !l.starred } }); draw(); onChange && onChange(); };
      $("[data-save-notes]", d).onclick = async () => { l = await api(`/api/leads/${id}`, { method: "PATCH", body: { notes: $("[data-notes]", d).value } }); toast("Notes saved"); };
      const ai = $("[data-ai]", d); if (ai) ai.onclick = () => busy(ai, () => api(`/api/leads/${id}/ai-pitch`, { method: "POST" }));
      const rs = $("[data-reset]", d); if (rs) rs.onclick = () => busy(rs, () => api(`/api/leads/${id}/reset-pitch`, { method: "POST" }));
      const rc = $("[data-recheck]", d); if (rc) rc.onclick = () => busy(rc, () => api(`/api/leads/${id}/recheck`, { method: "POST" }));
      const wc = $("#wacheck", d); if (wc) wc.onclick = () => busy(wc, () => api(`/api/leads/${id}/whatsapp-check`, { method: "POST" }));
    };
    draw();
  }

  // ───────────────────────── Overview ─────────────────────────
  async function Overview(view) {
    const [s, ap] = await Promise.all([api("/api/stats"), api("/api/autopilot")]);
    const max = Math.max(1, ...s.daily.map((d) => d.count));
    const pitchMax = Math.max(1, ...s.by_pitch.map((d) => d.count));
    const hbars = (rows, colorFn) => {
      const m = Math.max(1, ...rows.map((r) => r.count));
      return rows.length ? `<div class="hbars">${rows.map((r) => `<div class="hbar-row"><span class="lbl" title="${esc(r.label)}">${esc(r.label)}</span><div class="hbar-track"><div class="hbar-fill" style="width:${(r.count / m) * 100}%;background:${colorFn ? colorFn(r.label) : "var(--teal)"}"></div></div><span class="n">${fmt(r.count)}</span></div>`).join("")}</div>` : '<p class="muted">No data yet.</p>';
    };
    const pct = (n) => (s.total ? Math.round((n / s.total) * 100) : 0);

    view.innerHTML = `
      <div class="page-head">
        <div><div class="eyebrow">Overview</div><h1>Your global lead pipeline</h1><p>Every business found, what they're missing, and what to pitch them.</p></div>
        <div class="row">
          <a class="btn" href="#/autopilot">${icon("bolt")} Autopilot: <b style="color:${ap.running ? "var(--green)" : "var(--muted)"}">${ap.running ? "Running" : "Off"}</b></a>
          <a class="btn btn-primary" href="#/search">${icon("search")} Find leads</a>
        </div>
      </div>

      <div class="grid g-6">
        <div class="card kpi accent"><div class="label">${icon("users")}Total leads</div><div class="value">${fmt(s.total)}</div><div class="foot">+${fmt(s.added_today)} today</div></div>
        <div class="card kpi"><div class="label">${icon("mail")}With email</div><div class="value">${fmt(s.with_email)}</div><div class="foot">${pct(s.with_email)}% of leads</div></div>
        <div class="card kpi"><div class="label">${icon("phone")}With phone</div><div class="value">${fmt(s.with_phone)}</div><div class="foot">${pct(s.with_phone)}% of leads</div></div>
        <div class="card kpi coral"><div class="label">${icon("globe")}No website</div><div class="value">${fmt(s.no_website)}</div><div class="foot">Website-build prospects</div></div>
        <div class="card kpi"><div class="label">${icon("link")}Have website</div><div class="value">${fmt(s.with_website)}</div><div class="foot">Redesign / automation</div></div>
        <div class="card kpi"><div class="label">${icon("fire")}Hot leads</div><div class="value">${fmt(s.hot)}</div><div class="foot">Score 70+</div></div>
      </div>

      <div class="grid g-main mt">
        <div class="card">
          <div class="card-head"><div><h2 class="sec">Leads added — last 14 days</h2><span class="sub">Manual searches + autopilot</span></div></div>
          <div class="card-pad"><div class="daily">${s.daily.map((d) => `<div class="col"><div class="bar ${d.count ? "" : "zero"}" data-v="${fmt(d.count)} leads" style="height:${Math.max(2, (d.count / max) * 100)}%"></div><span class="d">${d.date.slice(8)}</span></div>`).join("")}</div></div>
        </div>
        <div class="card">
          <div class="card-head"><div><h2 class="sec">What to pitch</h2><span class="sub">Recommended service mix</span></div></div>
          <div class="card-pad">${s.by_pitch.length ? `<div class="hbars">${s.by_pitch.map((r) => `<a class="hbar-row" style="color:inherit;text-decoration:none" href="#/leads?pitch_type=${encodeURIComponent(r.label)}"><span class="lbl">${esc(r.label)}</span><div class="hbar-track"><div class="hbar-fill" style="width:${(r.count / pitchMax) * 100}%;background:${PITCH_COLOR[r.label] || "var(--teal)"}"></div></div><span class="n">${fmt(r.count)}</span></a>`).join("")}</div>` : '<p class="muted">No leads yet.</p>'}</div>
        </div>
      </div>

      <div class="grid g-2 mt">
        <div class="card"><div class="card-head"><h2 class="sec">Top countries</h2></div><div class="card-pad">${hbars(s.by_country)}</div></div>
        <div class="card"><div class="card-head"><h2 class="sec">Top categories</h2></div><div class="card-pad">${hbars(s.by_category, () => "var(--coral)")}</div></div>
      </div>

      <div class="card mt">
        <div class="card-head"><div><h2 class="sec">Hottest leads right now</h2><span class="sub">Highest score — reachable and clearly need what you sell</span></div><a class="btn btn-sm" href="#/leads?sort=score">View all</a></div>
        ${s.hot_leads.length ? `<div class="table-wrap"><table class="t" id="hot">${leadHead(false)}<tbody>${leadRows(s.hot_leads)}</tbody></table></div>`
          : `<div class="empty"><div class="ico">${icon("search")}</div><h3>No leads yet</h3><p>Run your first search or switch on Autopilot.</p><div class="row" style="justify-content:center;margin-top:12px"><a class="btn btn-primary" href="#/search">Find leads</a><a class="btn" href="#/autopilot">Start autopilot</a></div></div>`}
      </div>`;
    const hot = $("#hot"); if (hot) bindRowOpen(hot, () => render());
    every(() => { if (!$("#drawer-root").innerHTML) render(); }, 30000);
  }

  // ───────────────────────── Find leads ─────────────────────────
  const QUICK = [["Dentists", "Dubai, UAE"], ["Real Estate Agents", "London, UK"], ["Restaurants", "Mumbai, India"], ["Law Firms", "Toronto, Canada"], ["Gyms & Fitness", "Sydney, Australia"], ["Salons & Beauty", "Austin, USA"], ["Interior Designers", "Bengaluru, India"], ["IT & Software Companies", "Singapore"]];

  async function Search(view, params) {
    const src = META.sources;
    const srcInfo = { maps: "Maps (OpenStreetMap)", web: "Web search", serpapi: "Google Maps (SerpAPI)", places: "Google Places" };
    view.innerHTML = `
      <section class="hero">
        <h1>Find businesses anywhere in the world</h1>
        <p>Pick a business type and a place. We pull every match from maps and the web, visit their websites for emails & phones, and tell you what to pitch.</p>
        <form class="searchbar" id="sform" autocomplete="off">
          <label class="seg">${icon("target")}<div><small>Business type</small><input id="q" list="cats" placeholder="e.g. Dentists, real estate, cafes" required minlength="2"></div></label>
          <label class="seg">${icon("pin")}<div><small>Location</small><input id="loc" list="cities" placeholder="City, country — e.g. Dubai, UAE" required minlength="2"></div></label>
          <button class="btn btn-coral btn-lg" id="go" type="submit">${icon("search")} Search</button>
          <datalist id="cats">${META.categories.map((c) => `<option value="${esc(c.label)}">`).join("")}</datalist>
          <datalist id="cities">${META.cities.map((c) => `<option value="${esc(c.city)}, ${esc(c.country)}">`).join("")}</datalist>
        </form>
        <div class="hero-opts">
          <span class="lbl">Sources</span>
          ${Object.entries(srcInfo).map(([k, v]) => `<label class="toggle-chip ${src[k] ? (k === "maps" || k === "web" || src[k] ? "on" : "") : "disabled"}" title="${src[k] ? "" : "Add the API key in .env to enable"}"><input type="checkbox" value="${k}" ${src[k] ? "checked" : "disabled"}><span class="box"></span>${v}</label>`).join("")}
          <span class="lbl" style="margin-left:auto">Max results</span>
          <select class="select" id="lim"><option>50</option><option selected>100</option><option>200</option><option>400</option></select>
        </div>
        <div class="quick">${QUICK.map(([q, l]) => `<button type="button" data-q="${esc(q)}" data-l="${esc(l)}">${esc(q)} · ${esc(l)}</button>`).join("")}</div>
      </section>
      <div id="jobarea"></div>
      <div class="card mt-l">
        <div class="card-head"><div><h2 class="sec">Recent searches</h2><span class="sub">Manual searches — click to reopen results</span></div></div>
        <div id="recent"></div>
      </div>`;

    $$(".toggle-chip", view).forEach((t) => t.addEventListener("click", (e) => {
      const cb = $("input", t); if (cb.disabled) return;
      e.preventDefault(); cb.checked = !cb.checked; t.classList.toggle("on", cb.checked);
    }));
    $$(".quick button", view).forEach((b) => b.onclick = () => { $("#q").value = b.dataset.q; $("#loc").value = b.dataset.l; $("#q").focus(); });
    $("#sform").onsubmit = async (e) => {
      e.preventDefault();
      const sources = $$(".toggle-chip input:checked", view).map((c) => c.value);
      if (!sources.length) return toast("Pick at least one source", true);
      $("#go").disabled = true;
      try {
        const r = await api("/api/search", { method: "POST", body: { query: $("#q").value, location: $("#loc").value, sources, limit: Number($("#lim").value) } });
        location.hash = `#/search?job=${r.job_id}`;
      } catch (err) { toast(err.message, true); $("#go").disabled = false; }
    };

    const loadRecent = async () => {
      const jobs = await api("/api/jobs?kind=manual&limit=12");
      $("#recent").innerHTML = jobs.length ? `<div class="table-wrap"><table class="t"><thead><tr><th>Search</th><th>Location</th><th>Status</th><th>Found</th><th>New</th><th>When</th></tr></thead><tbody>${jobs.map((j) => `<tr data-job="${j.id}"><td><b>${esc(j.query)}</b></td><td>${esc(j.location)}</td><td>${jobBadge(j.status)}</td><td class="num">${fmt(j.found)}</td><td class="num">${fmt(j.new)}</td><td class="muted">${ago(j.created_at)}</td></tr>`).join("")}</tbody></table></div>`
        : '<div class="empty"><p>No searches yet — try one of the quick picks above.</p></div>';
      $$("tr[data-job]", $("#recent")).forEach((tr) => tr.onclick = () => { location.hash = `#/search?job=${tr.dataset.job}`; });
    };
    await loadRecent();

    const jobId = params.get("job");
    if (jobId) await showJob(Number(jobId), loadRecent);
  }

  const jobBadge = (s) => `<span class="badge dotc ${{ done: "b-green", running: "b-teal", queued: "b-gray", failed: "b-red" }[s] || "b-gray"}">${esc(s)}</span>`;

  async function showJob(jobId, onDone) {
    const area = $("#jobarea");
    let lastCount = -1;
    const draw = async () => {
      let j;
      try { j = await api(`/api/jobs/${jobId}`); } catch (e) { area.innerHTML = ""; return true; }
      if (!$("#q").value) { $("#q").value = j.query; $("#loc").value = j.location; }
      const logTxt = j.log.map((x, i) => `<div class="${i === j.log.length - 1 ? "last" : ""}"><span class="t">${esc(x.t)}</span>${esc(x.m)}</div>`).join("");
      const m = j.log.map((x) => x.m).join(" ");
      const stage = j.status === "done" ? 4 : /Visiting|Crawled/.test(m) ? 3 : /Saved/.test(m) ? 2 : /Scanning|Searching/.test(m) ? 1 : 0;
      const step = (i) => `<div class="step ${stage > i || j.status === "done" ? "done" : stage === i && j.status === "running" ? "active" : ""}"></div>`;
      const running = j.status === "running" || j.status === "queued";
      if (!area.innerHTML || lastCount !== j.leads.length || running) {
        area.innerHTML = `
          <div class="card mt-l job">
            <div class="job-main">
              <div class="row between">
                <div><div class="eyebrow">${running ? "Searching…" : j.status === "failed" ? "Search failed" : "Search complete"}</div><h2 class="sec" style="font-size:18px">${esc(j.query)} <span class="muted" style="font-weight:500">in</span> ${esc(j.location)}</h2></div>
                ${jobBadge(j.status)}
              </div>
              <div class="steps">${[0, 1, 2, 3].map(step).join("")}</div>
              <div class="step-labels"><span>Locate</span><span>Discover</span><span>Save & dedupe</span><span>Crawl websites</span></div>
              <div class="counters">
                <div><b>${fmt(j.found)}</b><span>Leads found</span></div>
                <div><b>${fmt(j.new)}</b><span>New to vault</span></div>
                <div><b>${fmt(j.leads.filter((l) => l.emails.length).length)}</b><span>With email</span></div>
                <div><b>${fmt(j.leads.filter((l) => !l.has_website).length)}</b><span>No website</span></div>
              </div>
              ${j.error ? `<p style="color:var(--red);margin:12px 0 0">${esc(j.error)}</p>` : ""}
            </div>
            <div class="job-log" id="joblog">${logTxt || '<span class="t">—</span>waiting…'}</div>
          </div>
          ${j.leads.length ? `
          <div class="card mt">
            <div class="card-head"><div><h2 class="sec">Results</h2><span class="sub">${fmt(j.leads.length)} businesses · sorted by score · click a row for the pitch guide</span></div>
              <div class="row"><a class="btn btn-sm" href="#/leads?job_id=${j.id}">Open in vault</a><a class="btn btn-sm btn-primary" href="/api/leads/export.csv?job_id=${j.id}">${icon("download")} Export CSV</a></div></div>
            <div class="table-wrap"><table class="t" id="jobtable">${leadHead(false)}<tbody>${leadRows(j.leads)}</tbody></table></div>
          </div>` : ""}`;
        hydrateIcons(area);
        const lg = $("#joblog"); if (lg) lg.scrollTop = lg.scrollHeight;
        const jt = $("#jobtable"); if (jt) bindRowOpen(jt);
        lastCount = j.leads.length;
      }
      if (!running) { $("#go").disabled = false; onDone && onDone(); return true; }
      $("#go").disabled = true;
      return false;
    };
    if (!(await draw())) {
      const t = setInterval(async () => { if (await draw()) clearInterval(t); }, 1500);
      timers.push(t);
    }
  }

  // ───────────────────────── Lead vault ─────────────────────────
  async function Leads(view, params) {
    const f = {
      q: params.get("q") || "", pitch_type: params.get("pitch_type") || "", country: params.get("country") || "",
      status: params.get("status") || "", has_website: params.get("has_website") || "", has_email: params.get("has_email") || "",
      has_phone: params.get("has_phone") || "", whatsapp: params.get("whatsapp") || "", sort: params.get("sort") || "newest", job_id: params.get("job_id") || "",
      starred: params.get("starred") || "", page: 1,
    };
    const selected = new Set();
    const seg = (key, label) => `<div class="seg-ctl" data-seg="${key}"><span class="lbl">${label}</span>${[["", "Any"], ["true", "Yes"], ["false", "No"]].map(([v, t]) => `<button type="button" data-v="${v}" class="${f[key] === v ? "on" : ""}">${t}</button>`).join("")}</div>`;

    view.innerHTML = `
      <div class="page-head">
        <div><div class="eyebrow">Lead vault</div><h1>All leads</h1><p>Filter, review the pitch guide, update status and export.</p></div>
        <div class="row"><a class="btn btn-primary" id="export" href="#">${icon("download")} Export CSV</a></div>
      </div>
      <div class="card">
        <div class="filters">
          <input class="input grow" id="fq" placeholder="Search name, website, city, category…" value="${esc(f.q)}">
          <select class="select" id="fpitch"><option value="">All pitches</option>${META.pitch_types.map((p) => `<option ${p === f.pitch_type ? "selected" : ""}>${esc(p)}</option>`).join("")}</select>
          <select class="select" id="fcountry"><option value="">All countries</option></select>
          <select class="select" id="fstatus"><option value="">Any status</option>${META.statuses.map((s) => `<option ${s === f.status ? "selected" : ""}>${s}</option>`).join("")}</select>
          <select class="select" id="fsort">${[["newest", "Newest first"], ["score", "Best score"], ["name", "Name A–Z"], ["oldest", "Oldest first"]].map(([v, t]) => `<option value="${v}" ${v === f.sort ? "selected" : ""}>${t}</option>`).join("")}</select>
        </div>
        <div class="filters" style="padding-top:10px">
          ${seg("has_website", "Website")} ${seg("has_email", "Email")} ${seg("has_phone", "Phone")}
          <div class="seg-ctl" data-seg="whatsapp"><span class="lbl">WhatsApp</span>${[["", "Any"], ["yes", "On WhatsApp"], ["confirmed", "Confirmed"], ["unknown", "Unverified"], ["no", "Without WhatsApp"]].map(([v, t]) => `<button type="button" data-v="${v}" class="${f.whatsapp === v ? "on" : ""}" title="${esc({ yes: "Confirmed + mobile numbers", confirmed: WA.confirmed[2], unknown: WA.unknown[2], no: "Landline-only or no phone" }[v] || "")}">${t}</button>`).join("")}</div>
          <div class="seg-ctl" data-seg="starred"><span class="lbl">Starred</span><button type="button" data-v="" class="${!f.starred ? "on" : ""}">All</button><button type="button" data-v="true" class="${f.starred ? "on" : ""}">★ Only</button></div>
          ${f.job_id ? `<span class="badge b-teal">From search #${esc(f.job_id)} <a href="#/leads" style="margin-left:4px">✕</a></span>` : ""}
          <span class="sub" id="total" style="margin-left:auto"></span>
        </div>
        <div id="bulk"></div>
        <div class="table-wrap"><table class="t" id="ltable"></table></div>
        <div class="pager" id="pager"></div>
      </div>`;

    // Countries from stats
    api("/api/stats").then((s) => {
      const sel = $("#fcountry"); if (!sel) return;
      const all = new Set([...s.by_country.map((c) => c.label), ...META.countries]);
      sel.innerHTML = '<option value="">All countries</option>' + [...all].filter((c) => c && c !== "Unknown").sort().map((c) => `<option ${c === f.country ? "selected" : ""}>${esc(c)}</option>`).join("");
    });

    const qs = (extra = {}) => {
      const p = new URLSearchParams();
      Object.entries({ ...f, ...extra }).forEach(([k, v]) => { if (v !== "" && v !== null && v !== undefined) p.set(k, v); });
      return p.toString();
    };

    const load = async () => {
      const data = await api(`/api/leads?${qs({ page_size: 50 })}`);
      $("#total").textContent = `${fmt(data.total)} lead${data.total === 1 ? "" : "s"}`;
      $("#export").href = `/api/leads/export.csv?${qs({ page: "" , sort: ""})}`;
      $("#ltable").innerHTML = data.items.length ? `${leadHead(true)}<tbody>${leadRows(data.items, { selectable: true, selected })}</tbody>`
        : `<tbody><tr><td><div class="empty"><div class="ico">${icon("vault")}</div><h3>No leads match</h3><p>Change the filters or run a new search.</p></div></td></tr></tbody>`;
      const pages = Math.max(1, Math.ceil(data.total / data.page_size));
      $("#pager").innerHTML = `<span>Page ${f.page} of ${pages}</span><div class="row"><button class="btn btn-sm" id="prev" ${f.page <= 1 ? "disabled" : ""}>← Prev</button><button class="btn btn-sm" id="next" ${f.page >= pages ? "disabled" : ""}>Next →</button></div>`;
      $("#prev").onclick = () => { f.page--; load(); };
      $("#next").onclick = () => { f.page++; load(); };
      hydrateIcons(view);
      drawBulk();
    };

    const drawBulk = () => {
      $("#bulk").innerHTML = selected.size ? `<div class="bulkbar"><b>${selected.size} selected</b>
        <select class="select" id="bstatus"><option value="">Set status…</option>${META.statuses.map((s) => `<option>${s}</option>`).join("")}</select>
        <button class="btn btn-sm btn-dark" id="bstar">★ Star</button>
        <button class="btn btn-sm btn-dark" id="bdel" style="color:#D6453D">Delete</button>
        <button class="btn btn-sm btn-ghost" id="bclear" style="color:#fff;margin-left:auto">Clear</button></div>` : "";
      if (!selected.size) return;
      const bulk = async (action, value) => { await api("/api/leads/bulk", { method: "POST", body: { ids: [...selected], action, value } }); selected.clear(); toast("Updated"); load(); };
      $("#bstatus").onchange = (e) => e.target.value && bulk("status", e.target.value);
      $("#bstar").onclick = () => bulk("star");
      $("#bdel").onclick = () => confirm(`Delete ${selected.size} leads?`) && bulk("delete");
      $("#bclear").onclick = () => { selected.clear(); load(); };
    };

    const table = $("#ltable");
    table.addEventListener("change", (e) => {
      if (e.target.matches("[data-sel-all]")) {
        $$("[data-sel]", table).forEach((cb) => { cb.checked = e.target.checked; const id = Number(cb.dataset.sel); e.target.checked ? selected.add(id) : selected.delete(id); cb.closest("tr").classList.toggle("sel", e.target.checked); });
      } else if (e.target.matches("[data-sel]")) {
        const id = Number(e.target.dataset.sel); e.target.checked ? selected.add(id) : selected.delete(id); e.target.closest("tr").classList.toggle("sel", e.target.checked);
      }
      drawBulk();
    });
    bindRowOpen(table, load);
    if (params.get("open")) openLead(Number(params.get("open")), load);

    let deb;
    $("#fq").oninput = (e) => { clearTimeout(deb); deb = setTimeout(() => { f.q = e.target.value; f.page = 1; load(); }, 300); };
    [["#fpitch", "pitch_type"], ["#fcountry", "country"], ["#fstatus", "status"], ["#fsort", "sort"]].forEach(([s, k]) => $(s).onchange = (e) => { f[k] = e.target.value; f.page = 1; load(); });
    $$("[data-seg]", view).forEach((g) => g.addEventListener("click", (e) => {
      const b = e.target.closest("button"); if (!b) return;
      $$("button", g).forEach((x) => x.classList.toggle("on", x === b)); f[g.dataset.seg] = b.dataset.v; f.page = 1; load();
    }));
    await load();
  }

  // ───────────────────────── Autopilot ─────────────────────────
  async function Autopilot(view) {
    let ap = await api("/api/autopilot");
    const cfg = { categories: new Set(ap.categories), regions: new Set(ap.regions), sources: new Set(ap.sources) };
    let worldData = null, worldPromise = null, globeFrame = 0, globeGeneration = 0;
    const globeEvents = [], seenLeadIds = new Set();
    const byGroup = {};
    META.categories.forEach((c) => (byGroup[c.group] = byGroup[c.group] || []).push(c));
    const cityCount = (r) => META.cities.filter((c) => c.region === r).length;

    view.innerHTML = `
      <div class="page-head">
        <div><div class="eyebrow">Autopilot</div><h1>24/7 lead extraction</h1><p>Sweeps every selected category across every selected city, day and night, and keeps going after restarts.</p></div>
      </div>
      <div class="card ap-hero" id="aphero"></div>
      <div class="card mt ap-live" id="aplive"></div>
      <div class="grid g-main mt">
        <div class="card">
          <div class="card-head"><div><h2 class="sec">What to extract</h2><span class="sub">Business categories</span></div><div class="row"><button class="btn btn-sm" id="catall">All</button><button class="btn btn-sm" id="catnone">None</button></div></div>
          <div class="card-pad" style="padding-top:4px">
            ${Object.entries(byGroup).map(([g, cats]) => `<div class="group-block"><div class="group-title"><span>${esc(g)}</span><button type="button" data-grp="${esc(g)}">Toggle group</button></div>
              <div class="chips">${cats.map((c) => `<span class="chip ${cfg.categories.has(c.key) ? "on" : ""}" data-cat="${c.key}">${esc(c.label)}</span>`).join("")}</div></div>`).join("")}
          </div>
        </div>
        <div class="grid" style="align-content:start">
          <div class="card">
            <div class="card-head"><div><h2 class="sec">Where</h2><span class="sub">${META.cities.length} major cities worldwide</span></div></div>
            <div class="card-pad">
              <div class="chips">${META.regions.map((r) => `<span class="chip ${cfg.regions.has(r) ? "on" : ""}" data-reg="${esc(r)}">${esc(r)} <span class="c">${cityCount(r)}</span></span>`).join("")}</div>
              <div class="field mt"><label>Extra locations (one per line)</label><textarea class="input" id="custom" rows="3" placeholder="Nashik, India&#10;Porto, Portugal">${esc((ap.custom_locations || []).join("\n"))}</textarea></div>
            </div>
          </div>
          <div class="card">
            <div class="card-head"><h2 class="sec">Engine</h2></div>
            <div class="card-pad">
              <div class="field"><label>Sources</label><div class="chips">${Object.entries({ maps: "Maps", web: "Web search", serpapi: "Google Maps (SerpAPI)", places: "Google Places" }).map(([k, v]) => `<span class="chip ${cfg.sources.has(k) ? "on" : ""} ${META.sources[k] ? "" : "disabled"}" data-src="${k}" ${META.sources[k] ? "" : 'style="opacity:.45;cursor:not-allowed" title="Add the API key in .env"'}>${v}</span>`).join("")}</div></div>
              <div class="grid g-2 mt">
                <div class="field"><label>Leads per target</label><input class="input" id="per" type="number" min="20" max="500" value="${ap.per_target}"></div>
                <div class="field"><label>Pause between targets (sec)</label><input class="input" id="pause" type="number" min="5" max="3600" value="${ap.pause_seconds}"></div>
              </div>
              <div class="row mt between"><span class="sub" id="plan"></span><button class="btn btn-primary" id="save">Save settings</button></div>
            </div>
          </div>
        </div>
      </div>
      <div class="card mt">
        <div class="card-head"><div><h2 class="sec">Activity</h2><span class="sub">Latest autopilot runs — click to see results</span></div></div>
        <div id="apjobs"></div>
      </div>`;

    const planSize = () => {
      const cities = META.cities.filter((c) => cfg.regions.has(c.region)).length + $("#custom").value.split("\n").filter((x) => x.trim()).length;
      return cities * cfg.categories.size;
    };
    const updPlan = () => { $("#plan").textContent = `${fmt(cfg.categories.size)} categories × cities = ${fmt(planSize())} targets per cycle`; };
    updPlan();
    const toggle = (set, key, el) => { set.has(key) ? set.delete(key) : set.add(key); el.classList.toggle("on", set.has(key)); updPlan(); };
    $$("[data-cat]", view).forEach((el) => el.onclick = () => toggle(cfg.categories, el.dataset.cat, el));
    $$("[data-reg]", view).forEach((el) => el.onclick = () => toggle(cfg.regions, el.dataset.reg, el));
    $$("[data-src]", view).forEach((el) => el.onclick = () => META.sources[el.dataset.src] && toggle(cfg.sources, el.dataset.src, el));
    $$("[data-grp]", view).forEach((b) => b.onclick = () => {
      const keys = byGroup[b.dataset.grp].map((c) => c.key); const allOn = keys.every((k) => cfg.categories.has(k));
      keys.forEach((k) => (allOn ? cfg.categories.delete(k) : cfg.categories.add(k)));
      $$("[data-cat]", view).forEach((el) => el.classList.toggle("on", cfg.categories.has(el.dataset.cat))); updPlan();
    });
    $("#catall").onclick = () => { META.categories.forEach((c) => cfg.categories.add(c.key)); $$("[data-cat]", view).forEach((el) => el.classList.add("on")); updPlan(); };
    $("#catnone").onclick = () => { cfg.categories.clear(); $$("[data-cat]", view).forEach((el) => el.classList.remove("on")); updPlan(); };
    $("#custom").oninput = updPlan;

    const saveCfg = async () => api("/api/autopilot/config", { method: "PUT", body: {
      categories: [...cfg.categories], regions: [...cfg.regions], sources: [...cfg.sources],
      custom_locations: $("#custom").value.split("\n"), per_target: Number($("#per").value), pause_seconds: Number($("#pause").value),
    } });
    $("#save").onclick = async () => { try { ap = await saveCfg(); drawHero(); toast("Autopilot settings saved"); } catch (e) { toast(e.message, true); } };

    const normCountry = (s) => String(s || "").toLowerCase().replace(/&/g, "and").replace(/[^a-z]/g, "").replace(/^the/, "");
    const pointInRing = (x, y, ring) => {
      let inside = false;
      for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
        const [xi, yi] = ring[i], [xj, yj] = ring[j];
        if ((yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi || 1e-10) + xi) inside = !inside;
      }
      return inside;
    };
    const loadWorld = async () => {
      if (worldData) return worldData;
      if (worldPromise) return worldPromise;
      // Natural Earth country polygons are served from this app; the globe has no map-service dependency.
      worldPromise = api("/static/world-countries.geojson").then((geo) => {
        const points = [], centers = {}, occupied = new Set();
        for (const feature of geo.features) {
        const geom = feature.geometry;
        const polygons = geom.type === "Polygon" ? [geom.coordinates] : geom.type === "MultiPolygon" ? geom.coordinates : [];
        let sx = 0, sy = 0, sn = 0;
        const name = feature.properties.admin || feature.properties.name;
        for (const polygon of polygons) {
          const outer = polygon[0];
          if (!outer?.length) continue;
          let minX = 180, maxX = -180, minY = 90, maxY = -90;
          for (const p of outer) { minX = Math.min(minX, p[0]); maxX = Math.max(maxX, p[0]); minY = Math.min(minY, p[1]); maxY = Math.max(maxY, p[1]); sx += p[0]; sy += p[1]; sn++; }
          for (let lat = Math.ceil(Math.max(-78, minY) / 2.7) * 2.7; lat <= Math.min(82, maxY); lat += 2.7) {
            for (let lon = Math.ceil(minX / 2.7) * 2.7; lon <= maxX; lon += 2.7) {
              if (!pointInRing(lon, lat, outer) || polygon.slice(1).some((hole) => pointInRing(lon, lat, hole))) continue;
              const key = `${lon.toFixed(1)},${lat.toFixed(1)}`;
              if (!occupied.has(key)) { occupied.add(key); points.push([lon, lat]); }
            }
          }
        }
          if (sn) centers[normCountry(name)] = [sx / sn, sy / sn];
        }
        const aliases = { usa: "unitedstatesofamerica", us: "unitedstatesofamerica", unitedstates: "unitedstatesofamerica", uk: "unitedkingdom", uae: "unitedarabemirates", russia: "russianfederation", southkorea: "republicofkorea", northkorea: "democraticpeoplesrepublicofkorea" };
        Object.entries(aliases).forEach(([alias, canonical]) => { if (centers[canonical]) centers[alias] = centers[canonical]; });
        worldData = { points, centers };
        return worldData;
      });
      return worldPromise;
    };
    const drawLeadGlobe = () => {
      cancelAnimationFrame(globeFrame);
      const generation = ++globeGeneration;
      const canvas = $("#lead-globe");
      if (!canvas) return;
      const ctx = canvas.getContext("2d");
      const bounds = canvas.getBoundingClientRect();
      const size = Math.max(240, Math.floor(Math.min(bounds.width || 320, 340)));
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = size * dpr; canvas.height = size * dpr;
      canvas.style.height = `${size}px`;
      const radius = size * .435, cx = size / 2, cy = size / 2;
      loadWorld().then(({ points, centers }) => {
        if (!canvas.isConnected || generation !== globeGeneration) return;
        if ($("#globe-empty")) $("#globe-empty").hidden = globeEvents.length > 0;
        const project = (lon, lat, spin) => {
          const phi = lat * Math.PI / 180, lam = (lon * Math.PI / 180) - spin;
          const depth = Math.cos(phi) * Math.cos(lam);
          return { x: cx + radius * Math.cos(phi) * Math.sin(lam), y: cy - radius * Math.sin(phi), depth };
        };
        const frame = (now) => {
          if (!canvas.isConnected) return;
          ctx.setTransform(dpr, 0, 0, dpr, 0, 0); ctx.clearRect(0, 0, size, size);
          const spin = -.22 + now * .000018;
          ctx.save(); ctx.beginPath(); ctx.arc(cx, cy, radius, 0, Math.PI * 2);
          ctx.shadowColor = "rgba(200,245,96,.22)"; ctx.shadowBlur = 30;
          const sphere = ctx.createLinearGradient(cx - radius, cy - radius, cx + radius, cy + radius);
          sphere.addColorStop(0, "#1a2030"); sphere.addColorStop(.6, "#10141e"); sphere.addColorStop(1, "#090b11");
          ctx.fillStyle = sphere; ctx.fill(); ctx.shadowBlur = 0; ctx.clip();
          const line = (coords, color, width) => {
            ctx.beginPath(); let pen = false;
            coords.forEach(([lon, lat]) => { const p = project(lon, lat, spin); if (p.depth > 0) { if (!pen) ctx.moveTo(p.x, p.y); else ctx.lineTo(p.x, p.y); pen = true; } else pen = false; });
            ctx.strokeStyle = color; ctx.lineWidth = width; ctx.stroke();
          };
          for (let lat = -60; lat <= 60; lat += 30) { const coords = []; for (let lon = -180; lon <= 180; lon += 3) coords.push([lon, lat]); line(coords, "rgba(140,123,255,.14)", .6); }
          for (let lon = -180; lon < 180; lon += 30) { const coords = []; for (let lat = -88; lat <= 88; lat += 3) coords.push([lon, lat]); line(coords, "rgba(140,123,255,.12)", .6); }
          ctx.fillStyle = "rgba(59,224,200,.55)";
          for (const [lon, lat] of points) { const p = project(lon, lat, spin); if (p.depth > 0) { ctx.globalAlpha = .48 + p.depth * .42; ctx.beginPath(); ctx.arc(p.x, p.y, Math.max(.65, size / 440), 0, Math.PI * 2); ctx.fill(); } }
          ctx.globalAlpha = 1;
          const markers = globeEvents.slice(0, 18).map((event) => {
            let lon = event.lon == null ? NaN : Number(event.lon), lat = event.lat == null ? NaN : Number(event.lat);
            if (!Number.isFinite(lon) || !Number.isFinite(lat)) [lon, lat] = centers[normCountry(event.country)] || [NaN, NaN];
            return { ...event, lon, lat, p: project(lon, lat, spin) };
          }).filter((e) => Number.isFinite(e.lon) && e.p.depth > 0);
          markers.slice(1).forEach((m, i) => {
            const a = markers[i].p; if (!a || a.depth <= 0) return;
            ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.quadraticCurveTo((a.x + m.p.x) / 2, Math.min(a.y, m.p.y) - size * .16, m.p.x, m.p.y);
            ctx.strokeStyle = "rgba(200,245,96,.4)"; ctx.lineWidth = 1; ctx.setLineDash([2, 4]); ctx.stroke(); ctx.setLineDash([]);
          });
          markers.forEach((m) => {
            const age = Date.now() - m.seenAt;
            const hop = Math.abs(Math.sin(age / 220 * Math.PI)) * 23 * Math.exp(-age / 700);
            const pulse = age < 8000 ? (age % 1500) / 1500 : .5;
            const y = m.p.y - hop;
            ctx.globalAlpha = Math.max(.22, 1 - age / 90000);
            ctx.beginPath(); ctx.arc(m.p.x, m.p.y, 4 + pulse * 10, 0, Math.PI * 2); ctx.fillStyle = "rgba(200,245,96,.16)"; ctx.fill();
            if (hop > .5) { ctx.beginPath(); ctx.moveTo(m.p.x, m.p.y - 3); ctx.lineTo(m.p.x, y + 3); ctx.strokeStyle = "rgba(200,245,96,.6)"; ctx.lineWidth = 1; ctx.setLineDash([2, 2]); ctx.stroke(); ctx.setLineDash([]); }
            ctx.beginPath(); ctx.arc(m.p.x, y, 4.2, 0, Math.PI * 2); ctx.fillStyle = "#C8F560"; ctx.shadowColor = "rgba(200,245,96,.7)"; ctx.shadowBlur = 10; ctx.fill(); ctx.shadowBlur = 0;
            ctx.beginPath(); ctx.arc(m.p.x, y, 1.5, 0, Math.PI * 2); ctx.fillStyle = "#ffffff"; ctx.fill();
            if (age < 2100 && m === markers[0]) {
              const tag = `+1 · ${m.country || "Lead found"}`;
              ctx.font = "600 10px system-ui, sans-serif";
              const w = ctx.measureText(tag).width + 14, x = Math.max(5, Math.min(size - w - 5, m.p.x - w / 2));
              ctx.fillStyle = "rgba(14,16,22,.95)"; ctx.strokeStyle = "rgba(200,245,96,.4)"; ctx.lineWidth = 1;
              ctx.beginPath(); ctx.roundRect(x, y - 27, w, 18, 9); ctx.fill(); ctx.stroke();
              ctx.fillStyle = "#C8F560"; ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.fillText(tag, x + w / 2, y - 18);
              ctx.textAlign = "start"; ctx.textBaseline = "alphabetic";
            }
          });
          ctx.globalAlpha = 1; ctx.restore();
          ctx.beginPath(); ctx.arc(cx, cy, radius + 1, 0, Math.PI * 2); ctx.strokeStyle = "rgba(140,123,255,.4)"; ctx.lineWidth = 1; ctx.stroke();
          globeFrame = requestAnimationFrame(frame);
        };
        globeFrame = requestAnimationFrame(frame);
      }).catch((e) => { console.warn("globe:", e); const empty = $("#globe-empty"); if (empty) empty.textContent = "World map could not load."; });
    };

    const drawHero = () => {
      const c = ap.current, last = ap.last;
      const pos = ap.plan_size ? (ap.cursor % ap.plan_size) : 0;
      const liveLocation = c?.location || "";
      const liveCity = META.cities.find((x) => `${x.city}, ${x.country}` === liveLocation);
      const liveRegion = liveCity?.region || liveLocation.split(",").slice(-1)[0]?.trim();
      $("#aphero").innerHTML = `
        <div class="ap-left ${ap.running ? "" : "off"}">
          <div class="ap-state">${ap.running ? '<span class="pulse" style="margin:0"></span> Running 24/7' : "● Stopped"}</div>
          <h2>${ap.running ? "Finding shops around the world" : "Autopilot is off"}</h2>
          <p>${ap.running ? `Running since ${esc(ap.started_at ? new Date(ap.started_at + "Z").toLocaleString() : "—")}` : "Pick categories and regions, then press Start. It keeps running day and night."}</p>
          <div class="ap-target">
            <small>${c ? "Now scanning" : last ? "Last target" : "Next target"}</small>
            <b>${c ? `${esc(c.category)} — ${esc(c.location)}` : last ? `${esc(last.category)} — ${esc(last.location)} · ${fmt(last.found)} found, ${fmt(last.new)} new` : "—"}</b>
            <div class="ap-progress"><div style="width:${ap.plan_size ? (pos / ap.plan_size) * 100 : 0}%"></div></div>
            <div style="font-size:12px;color:rgba(255,255,255,.55);margin-top:6px">Target ${fmt(pos + (c ? 1 : 0))} of ${fmt(ap.plan_size)} in cycle ${fmt(ap.cycles + 1)}</div>
          </div>
          <div class="row" style="margin-top:18px">
            ${ap.running ? `<button class="btn btn-lg btn-dark" id="apstop">${icon("stop")} Stop</button>`
              : `<button class="btn btn-lg btn-coral" id="apstart">${icon("play")} Start autopilot</button>`}
            <button class="btn btn-ghost" id="apreset" style="color:rgba(255,255,255,.7)">Reset counters</button>
          </div>
          ${ap.last_error ? `<p style="color:#FF9B8A;margin-top:12px;font-size:12.5px">${esc(ap.last_error)}</p>` : ""}
        </div>
        <div class="ap-globe-panel">
          <div class="globe-head"><div><b>Live lead activity</b><span>${ap.running ? `Scanning ${esc(liveRegion || "worldwide")}` : "Latest lead locations"}</span></div><span class="globe-live-pill"><i></i>${ap.running ? "LIVE" : "RECENT"}</span></div>
          <div class="globe-stage"><canvas id="lead-globe" aria-label="Dotted globe showing lead locations"></canvas><div class="globe-empty" id="globe-empty">Waiting for the first lead…</div></div>
          <div class="globe-feed" id="globe-feed"></div>
        </div>
        <div class="ap-right">
          <div class="ap-stat"><b>${fmt(ap.new)}</b><span>New leads extracted</span></div>
          <div class="ap-stat"><b>${fmt(ap.found)}</b><span>Businesses scanned</span></div>
          <div class="ap-stat"><b>${fmt(ap.runs)}</b><span>Targets completed</span></div>
          <div class="ap-stat"><b>${fmt(ap.cycles)}</b><span>Full world cycles</span></div>
          <div class="ap-stat"><b>${fmt(ap.plan_size)}</b><span>Targets per cycle</span></div>
          <div class="ap-stat"><b>${esc(ap.sources.join(" + "))}</b><span>Sources</span></div>
        </div>`;
      hydrateIcons($("#aphero"));
      drawLeadGlobe();
      const st = $("#apstart"), sp = $("#apstop");
      if (st) st.onclick = async () => { try { await saveCfg(); ap = await api("/api/autopilot/start", { method: "POST" }); drawHero(); refreshSide(); toast("Autopilot started"); } catch (e) { toast(e.message, true); } };
      if (sp) sp.onclick = async () => { ap = await api("/api/autopilot/stop", { method: "POST" }); drawHero(); refreshSide(); toast("Autopilot stopped"); };
      $("#apreset").onclick = async () => { if (confirm("Reset counters and start the sweep from the beginning?")) { ap = await api("/api/autopilot/reset", { method: "POST" }); drawHero(); } };
    };
    drawHero();

    const loadJobs = async () => {
      const jobs = await api("/api/jobs?kind=autopilot&limit=25");
      const live = $("#aplive");
      const latest = ap.current?.job_id || jobs[0]?.id;
      if (live) {
        let job = null;
        if (latest) { try { job = await api(`/api/jobs/${latest}`); } catch {} }
        const items = job?.leads || [];
        items.slice().sort((a, b) => Number(b.id) - Number(a.id)).forEach((lead) => {
          if (seenLeadIds.has(lead.id)) return;
          seenLeadIds.add(lead.id);
          globeEvents.unshift({ id: lead.id, name: lead.name, city: lead.city, country: lead.country, lat: lead.lat, lon: lead.lon, seenAt: Date.now() });
        });
        globeEvents.splice(18);
        const feed = $("#globe-feed");
        if (feed) feed.innerHTML = globeEvents.slice(0, 3).map((e) => `<div class="globe-event"><i></i><span><b>${esc(e.name)}</b><small>${esc([e.city, e.country].filter(Boolean).join(", ") || "Location unavailable")}</small></span><em>FOUND</em></div>`).join("") || `<div class="globe-feed-empty">${ap.running ? "Waiting for a business match…" : "Start Autopilot to see lead locations here."}</div>`;
        drawLeadGlobe();
        live.innerHTML = `<div class="card-head"><div><h2 class="sec">${ap.current ? "Live discoveries" : "Latest discoveries"}</h2><span class="sub">${job ? `${esc(job.query)} in ${esc(job.location)} · ${fmt(job.new)} added to your lead list` : "Businesses found by Autopilot appear here and are saved to your lead list."}</span></div>${job ? `<a class="btn btn-sm btn-primary" href="#/leads?job_id=${job.id}&sort=score">Open all ${fmt(job.leads.length)} leads</a>` : ""}</div>${items.length ? `<div class="table-wrap"><table class="t" id="aplivetable"><thead><tr><th>Business</th><th>Location</th><th>Contact</th><th>Pitch</th><th>Score</th><th>Added</th></tr></thead><tbody>${items.slice(0, 6).map((l) => `<tr data-lead="${l.id}"><td class="biz"><b>${esc(l.name)}</b><span>${esc(l.category || "Business")}</span></td><td>${esc([l.city,l.country].filter(Boolean).join(", ") || job.location)}</td><td>${l.emails?.length ? esc(l.emails[0]) : l.phones?.length ? esc(l.phones[0]) : '<span class="muted">No contact found</span>'}</td><td>${pitchBadge(l.pitch_type)}</td><td>${scoreRing(l.score)}</td><td><span class="badge b-green">In lead list</span></td></tr>`).join("")}</tbody></table></div>` : `<div class="ap-empty">${ap.running ? '<span class="spinner"></span><span>Scanning for businesses. New matches will appear here as they are saved.</span>' : '<span>No discovered shops yet. Start Autopilot to fill this list.</span>'}</div>`}`;
        $$('tr[data-lead]', live).forEach((tr) => tr.onclick = () => openLead(tr.dataset.lead));
      }
      $("#apjobs").innerHTML = jobs.length ? `<div class="table-wrap"><table class="t"><thead><tr><th>Category</th><th>Location</th><th>Status</th><th>Found</th><th>New</th><th>Websites crawled</th><th>When</th></tr></thead><tbody>${jobs.map((j) => `<tr data-job="${j.id}"><td><b>${esc(j.query)}</b></td><td>${esc(j.location)}</td><td>${jobBadge(j.status)}</td><td class="num">${fmt(j.found)}</td><td class="num">${fmt(j.new)}</td><td class="num">${fmt(j.enriched)}</td><td class="muted">${ago(j.created_at)}</td></tr>`).join("")}</tbody></table></div>`
        : '<div class="empty"><p>No autopilot runs yet.</p></div>';
      $$("tr[data-job]", $("#apjobs")).forEach((tr) => tr.onclick = () => { location.hash = `#/leads?job_id=${tr.dataset.job}&sort=score`; });
    };
    await loadJobs();
    every(async () => { ap = await api("/api/autopilot"); drawHero(); loadJobs(); }, 4000);
  }

  // ───────────────────────── Settings ─────────────────────────
  async function Settings(view) {
    const s = META.sources;
    const card = (ok, ic, title, desc, how) => `<div class="card src-card"><div class="ic" style="background:${ok ? "var(--teal-soft)" : "var(--line-2)"};color:${ok ? "var(--teal)" : "var(--faint)"}">${icon(ic)}</div><div style="flex:1"><div class="row between"><h4>${title}</h4>${ok ? '<span class="badge b-green">Active</span>' : '<span class="badge b-gray">Not configured</span>'}</div><p>${desc}</p>${!ok && how ? `<p style="margin-top:6px">${how}</p>` : ""}</div></div>`;
    view.innerHTML = `
      <div class="page-head"><div><div class="eyebrow">Sources & settings</div><h1>Where leads come from</h1><p>Free sources work out of the box. Add keys in <code class="k">leadatlas/.env</code> and restart to unlock more.</p></div></div>
      <div class="grid g-2">
        ${card(s.maps, "map", "Maps — OpenStreetMap", "Worldwide business listings with names, addresses, phones, emails and websites. Free, no key.")}
        ${card(s.web, "globe", "Web search", "Finds businesses that rank on search engines and have their own websites. Free, no key.")}
        ${card(s.serpapi, "pin", "Google Maps via SerpAPI", "Adds Google Maps listings with ratings, reviews, phones and websites — the richest local data.", 'Set <code class="k">SERPAPI_KEY</code>.')}
        ${card(s.places, "target", "Google Places API", "Official Google Places search with phone numbers and websites.", 'Set <code class="k">GOOGLE_PLACES_API_KEY</code>.')}
        ${card(META.ai, "sparkle", "AI pitch writer", "Rewrites any lead's pitch guide with an LLM based on their full profile and website audit.", 'Set <code class="k">OPENAI_API_KEY</code> or <code class="k">GROQ_API_KEY</code>.')}
        ${card(true, "mail", "Website crawler", "Visits each lead's website + contact page to pull emails, phones, socials and audit the site (HTTPS, mobile, speed, forms, booking, chat, tracking).")}
      </div>
      <div class="card mt-l card-pad">
        <h2 class="sec" style="margin-bottom:10px">How pitches are chosen</h2>
        <ul class="list-plain">
          <li><span>${pitchBadge("Website Build")}</span><span class="muted">No website at all</span></li>
          <li><span>${pitchBadge("Website Rebuild")}</span><span class="muted">Website is down, parked or "coming soon"</span></li>
          <li><span>${pitchBadge("Website Redesign")}</span><span class="muted">2+ problems: no HTTPS, not mobile-friendly, outdated, slow, broken certificate</span></li>
          <li><span>${pitchBadge("Lead Automation")}</span><span class="muted">Enquiry-driven business (law, real estate, B2B, clinics…) without forms/booking/chat or tracking</span></li>
          <li><span>${pitchBadge("E-commerce Store")}</span><span class="muted">Retail business with no online store</span></li>
          <li><span>${pitchBadge("Digital Marketing")}</span><span class="muted">Good site, but no analytics or ad pixel</span></li>
          <li><span>${pitchBadge("SEO & Google Presence")}</span><span class="muted">Missing title / meta description</span></li>
          <li><span>${pitchBadge("App Development")}</span><span class="muted">Healthy site in a booking/ordering vertical (restaurants, gyms, salons, clinics…)</span></li>
        </ul>
        <p class="sub" style="margin-top:10px">Score (0–100) = how reachable they are (email, phone) + how strong the opportunity is. 70+ is a hot lead.</p>
      </div>`;
  }

  // ───────────────────────── boot ─────────────────────────
  (async function boot() {
    hydrateIcons(document);
    try { META = await api("/api/meta"); } catch (e) { $("#view").innerHTML = `<div class="card empty"><h3>Can't reach the server</h3><p>${esc(e.message)}</p></div>`; return; }
    await render();
    refreshSide();
    setInterval(refreshSide, 8000);
  })();
})();
