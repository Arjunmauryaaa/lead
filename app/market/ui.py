"""KaamHub design system: one stylesheet, the page shell (header, city picker, search, mobile tab bar) and small components.

Pages work without JavaScript; /hub/app.js only adds niceties (live price summary, installing as an app).
"""
from __future__ import annotations

import html
from urllib.parse import quote

from fastapi import Request
from fastapi.responses import HTMLResponse

from app.config import get_settings
from app.market.catalog import CITIES, GROUP_TINT, ICON

s = get_settings()
E = html.escape
CITY_COOKIE = "kh_city"

CSS = """
:root{--ink:#16141D;--ink2:#3A3845;--muted:#6E6C78;--line:#ECEAF1;--soft:#F7F6FA;--bg:#fff;--brand:#F05A1A;--brand2:#D9480F;
--brandsoft:#FFF1E8;--ok:#0F7B55;--oksoft:#E4F6EE;--warn:#9A5B00;--warnsoft:#FFF4DC;--bad:#B42318;--badsoft:#FDECEA;--r:16px;
--sh:0 1px 2px rgba(20,18,30,.05),0 6px 24px rgba(20,18,30,.06)}
*{box-sizing:border-box}html{-webkit-text-size-adjust:100%}
body{margin:0;font:15.5px/1.5 Inter,system-ui,-apple-system,"Segoe UI",Roboto,"Noto Sans","Noto Sans Devanagari",sans-serif;color:var(--ink);background:var(--bg)}
a{color:inherit}img{max-width:100%}
.wrap{max-width:1180px;margin:0 auto;padding:0 20px}
header.top{position:sticky;top:0;z-index:30;background:rgba(255,255,255,.94);backdrop-filter:saturate(1.4) blur(10px);border-bottom:1px solid var(--line)}
.top .wrap{display:flex;align-items:center;gap:14px;height:66px}
.logo{display:flex;align-items:center;gap:9px;font:800 21px/1 system-ui;letter-spacing:-.6px;text-decoration:none;white-space:nowrap}
.logo .mk{width:32px;height:32px;border-radius:10px;background:linear-gradient(135deg,#FF7A3D,#E2440A);display:grid;place-items:center;color:#fff;font-size:17px}
.logo b{color:var(--brand)}
details.city{position:relative}details.city summary{list-style:none;cursor:pointer;display:flex;gap:6px;align-items:center;padding:9px 12px;
border:1px solid var(--line);border-radius:12px;font-weight:600;font-size:14px;white-space:nowrap}details.city summary::-webkit-details-marker{display:none}
details.city[open] summary{border-color:var(--ink)}.citymenu{position:absolute;top:48px;left:0;width:min(520px,92vw);background:#fff;border:1px solid var(--line);
border-radius:16px;box-shadow:var(--sh);padding:14px;display:grid;grid-template-columns:repeat(3,1fr);gap:4px;z-index:40}
.citymenu a{padding:8px 10px;border-radius:9px;text-decoration:none;font-size:14px}.citymenu a:hover,.citymenu a.on{background:var(--soft)}
.citymenu .h{grid-column:1/-1;font-size:12px;color:var(--muted);text-transform:uppercase;letter-spacing:.08em;padding:2px 8px 6px}
form.search{flex:1;display:flex;align-items:center;background:var(--soft);border:1px solid var(--line);border-radius:12px;padding:0 6px 0 14px;max-width:520px}
form.search input{border:0;background:transparent;font:inherit;padding:11px 8px;flex:1;outline:0;min-width:0}
form.search button{border:0;background:var(--ink);color:#fff;border-radius:9px;padding:8px 13px;font-weight:600;cursor:pointer}
.navr{display:flex;gap:4px;margin-left:auto;align-items:center}.navr a{padding:9px 12px;border-radius:10px;text-decoration:none;font-weight:600;font-size:14px;white-space:nowrap}
.navr a:hover{background:var(--soft)}.navr a.cta{background:var(--ink);color:#fff}
.tabbar{display:none}
h1{font:800 clamp(30px,4.6vw,50px)/1.06 system-ui;letter-spacing:-1.6px;margin:0 0 14px}
h2{font:750 clamp(21px,2.6vw,27px)/1.2 system-ui;letter-spacing:-.6px;margin:0 0 16px}h3{margin:0 0 6px;font-size:17px}
.muted{color:var(--muted)}.small{font-size:13px}.sec{padding:34px 0}.sec.tight{padding:18px 0}
.btn{display:inline-flex;align-items:center;justify-content:center;gap:8px;font:inherit;font-weight:700;padding:13px 20px;border-radius:12px;border:0;
background:var(--brand);color:#fff;cursor:pointer;text-decoration:none;transition:.15s}.btn:hover{background:var(--brand2)}
.btn.ink{background:var(--ink)}.btn.ghost{background:#fff;color:var(--ink);border:1px solid var(--line)}.btn.ghost:hover{border-color:var(--ink)}
.btn.sm{padding:8px 13px;font-size:14px;border-radius:10px}.btn.block{width:100%}.btn.ok{background:var(--ok)}
.hero{display:grid;grid-template-columns:1.05fr .95fr;gap:40px;align-items:center;padding:42px 0 26px}
.hero p.lead{font-size:18px;color:var(--ink2);margin:0 0 22px;max-width:560px}
.bigsearch{display:flex;background:#fff;border:1.5px solid var(--ink);border-radius:16px;padding:6px;box-shadow:var(--sh)}
.bigsearch input{flex:1;border:0;font:inherit;font-size:16.5px;padding:12px 12px;outline:0;min-width:0}
.quick{display:flex;flex-wrap:wrap;gap:8px;margin-top:14px}.quick a{font-size:13.5px;padding:7px 12px;border-radius:99px;background:var(--soft);text-decoration:none;border:1px solid var(--line)}
.mosaic{display:grid;grid-template-columns:1fr 1fr;gap:14px}.mosaic a{border-radius:22px;padding:22px;min-height:150px;text-decoration:none;display:flex;flex-direction:column;
justify-content:space-between;transition:transform .15s}.mosaic a:hover{transform:translateY(-2px)}.mosaic .e{font-size:46px;line-height:1}.mosaic b{font-size:17px}
.mosaic small{display:block;color:var(--ink2);font-size:13px;margin-top:2px}
.tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(118px,1fr));gap:12px}
.tile{display:flex;flex-direction:column;align-items:center;gap:9px;text-align:center;text-decoration:none;padding:6px 4px 10px;border-radius:14px}
.tile .ic{width:72px;height:72px;border-radius:18px;display:grid;place-items:center;font-size:34px;transition:transform .15s}.tile:hover .ic{transform:scale(1.05)}
.tile span{font-size:13.5px;font-weight:550;line-height:1.25}
.rail{display:grid;grid-auto-flow:column;grid-auto-columns:minmax(250px,1fr);gap:14px;overflow-x:auto;padding-bottom:6px;scroll-snap-type:x mandatory}
.rail>*{scroll-snap-align:start}
.card{background:#fff;border:1px solid var(--line);border-radius:var(--r);padding:18px}.card.sh{box-shadow:var(--sh);border-color:transparent}
.svc{display:flex;flex-direction:column;gap:8px;text-decoration:none}.svc .top{display:flex;gap:12px;align-items:center}
.svc .ic{width:48px;height:48px;border-radius:14px;display:grid;place-items:center;font-size:24px;flex:none}
.price{font:800 20px system-ui;letter-spacing:-.4px}.price small{font:500 13px system-ui;color:var(--muted)}
.stars{color:#0F0F0F;font-weight:700;font-size:13.5px}.stars i{font-style:normal;color:#F5A400}
.trust{display:grid;grid-template-columns:repeat(4,1fr);gap:14px}.trust div{display:flex;gap:12px;align-items:flex-start}
.trust .e{font-size:24px;width:44px;height:44px;border-radius:12px;background:var(--soft);display:grid;place-items:center;flex:none}
.steps{display:grid;grid-template-columns:repeat(3,1fr);gap:14px}.steps .n{width:30px;height:30px;border-radius:99px;background:var(--ink);color:#fff;display:grid;place-items:center;font-weight:700;margin-bottom:10px}
.band{border-radius:24px;padding:34px;display:grid;grid-template-columns:1.3fr 1fr;gap:28px;align-items:center}
.band.dark{background:#16141D;color:#fff}.band.dark .muted{color:#B9B6C6}.band.warm{background:var(--brandsoft)}
.band ul{margin:12px 0 0;padding:0;list-style:none}.band li{padding:5px 0 5px 26px;position:relative}.band li:before{content:"✓";position:absolute;left:0;color:var(--brand);font-weight:800}
.plan{background:#fff;color:var(--ink);border-radius:18px;padding:20px}.plan .price{font-size:30px}
footer.foot{border-top:1px solid var(--line);margin-top:40px;padding:34px 0 90px;font-size:13.5px;color:var(--muted)}
footer.foot .cols{display:grid;grid-template-columns:1.2fr 2fr 2fr;gap:30px}footer.foot a{text-decoration:none;color:var(--ink2)}
footer.foot .links{display:flex;flex-wrap:wrap;gap:6px 14px}
.crumb{font-size:13px;color:var(--muted);margin:18px 0 8px}.crumb a{text-decoration:none}
.svchead{display:flex;gap:16px;align-items:center;margin-bottom:6px}.svchead .ic{width:70px;height:70px;border-radius:20px;display:grid;place-items:center;font-size:36px;flex:none}
.layout{display:grid;grid-template-columns:1fr 360px;gap:28px;align-items:start}
.sticky{position:sticky;top:84px}
.pk{display:block;cursor:pointer}.pk input{position:absolute;opacity:0}.pk .card{display:flex;justify-content:space-between;gap:12px;align-items:center;transition:.12s}
.pk input:checked+.card{border-color:var(--ink);box-shadow:0 0 0 1px var(--ink)}.pk .add{border:1px solid var(--line);border-radius:10px;padding:6px 12px;font-weight:700;font-size:13px;color:var(--brand)}
.pk input:checked+.card .add{background:var(--ink);color:#fff;border-color:var(--ink)}.pk input:focus-visible+.card{outline:2px solid var(--brand)}
.chips{display:flex;gap:8px;flex-wrap:wrap}.chip{cursor:pointer}.chip input{position:absolute;opacity:0}
.chip span{display:inline-flex;flex-direction:column;align-items:center;padding:9px 14px;border:1px solid var(--line);border-radius:12px;font-size:14px;font-weight:600;min-width:64px}
.chip span small{font-weight:500;color:var(--muted);font-size:11.5px}.chip input:checked+span{border-color:var(--ink);background:var(--ink);color:#fff}
.chip input:checked+span small{color:#ddd}.chip input:focus-visible+span{outline:2px solid var(--brand)}
label.f{display:block;font-weight:650;font-size:14px;margin:16px 0 6px}label.f small{font-weight:450;color:var(--muted)}
input.i,textarea.i,select.i{font:inherit;width:100%;padding:12px 13px;border-radius:12px;border:1px solid #DDDAE5;background:#fff;color:var(--ink);outline:0}
input.i:focus,textarea.i:focus,select.i:focus{border-color:var(--ink)}textarea.i{min-height:88px;resize:vertical}
.row2{display:grid;grid-template-columns:1fr 1fr;gap:12px}.stepno{display:inline-grid;place-items:center;width:24px;height:24px;border-radius:99px;background:var(--soft);font-size:12.5px;font-weight:700;margin-right:8px}
.block{margin-bottom:16px}
.sum .line{display:flex;justify-content:space-between;padding:7px 0;border-bottom:1px dashed var(--line);font-size:14px}.sum .tot{display:flex;justify-content:space-between;font-weight:800;font-size:18px;padding-top:10px}
.pill{display:inline-flex;align-items:center;gap:5px;padding:3px 10px;border-radius:99px;font-size:12.5px;font-weight:650;background:var(--soft);color:var(--ink2)}
.pill.ok{background:var(--oksoft);color:var(--ok)}.pill.warn{background:var(--warnsoft);color:var(--warn)}.pill.bad{background:var(--badsoft);color:var(--bad)}.pill.brand{background:var(--brandsoft);color:var(--brand2)}
.note{padding:12px 14px;border-radius:12px;margin:12px 0;font-size:14.5px}.note.ok{background:var(--oksoft);color:#0B5E41}.note.bad{background:var(--badsoft);color:var(--bad)}.note.info{background:var(--soft)}
.tl{list-style:none;margin:0;padding:0}.tl li{position:relative;padding:0 0 22px 34px}.tl li:before{content:"";position:absolute;left:10px;top:22px;bottom:0;width:2px;background:var(--line)}
.tl li:last-child:before{display:none}.tl .d{position:absolute;left:0;top:1px;width:22px;height:22px;border-radius:99px;border:2px solid var(--line);background:#fff;display:grid;place-items:center;font-size:12px}
.tl li.done .d{background:var(--ok);border-color:var(--ok);color:#fff}.tl li.now .d{border-color:var(--brand);box-shadow:0 0 0 4px var(--brandsoft)}
.tl li.now b{color:var(--brand2)}
.pro{display:flex;gap:14px;align-items:center}.av{width:54px;height:54px;border-radius:99px;display:grid;place-items:center;font-weight:800;font-size:20px;color:#fff;flex:none;background:linear-gradient(135deg,#6C5CE7,#A29BFE)}
table.t{width:100%;border-collapse:collapse;font-size:14px}table.t th{text-align:left;font-size:12px;color:var(--muted);text-transform:uppercase;letter-spacing:.06em;padding:8px;border-bottom:1px solid var(--line)}
table.t td{padding:10px 8px;border-bottom:1px solid var(--line);vertical-align:top}
.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:12px}.kpis .card b{display:block;font:800 24px system-ui;letter-spacing:-.5px}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:16px}.grid3{display:grid;grid-template-columns:repeat(3,1fr);gap:16px}
.auth{max-width:440px;margin:34px auto}.center{text-align:center}
.flex{display:flex;gap:8px;align-items:center;flex-wrap:wrap}.between{justify-content:space-between}.grow{flex:1}
@media(max-width:980px){.hero,.layout,.band{grid-template-columns:1fr}.trust{grid-template-columns:1fr 1fr}.sticky{position:static}
 footer.foot .cols{grid-template-columns:1fr}.kpis{grid-template-columns:1fr 1fr}.grid3{grid-template-columns:1fr}}
@media(max-width:760px){form.search,.navr{display:none}.top .wrap{height:58px}.hero{padding:22px 0 10px}.mosaic a{min-height:118px;padding:16px}.mosaic .e{font-size:36px}
 .steps,.grid2{grid-template-columns:1fr}.row2{grid-template-columns:1fr}.band{padding:24px}.tiles{grid-template-columns:repeat(4,1fr);gap:6px}
 .tile .ic{width:60px;height:60px;font-size:28px;border-radius:16px}.tile span{font-size:12px}
 .tabbar{display:grid;grid-template-columns:repeat(4,1fr);position:fixed;bottom:0;left:0;right:0;background:#fff;border-top:1px solid var(--line);z-index:30;padding:6px 0 max(6px,env(safe-area-inset-bottom))}
 .tabbar a{display:flex;flex-direction:column;align-items:center;font-size:11px;text-decoration:none;color:var(--muted);gap:1px}.tabbar a span{font-size:20px}.tabbar a.on{color:var(--ink);font-weight:700}
 details.city summary{padding:7px 10px;font-size:13px}}
"""


def tint(group: str) -> str:
    return GROUP_TINT.get(group, "#F5F0E8")


def icon(slug: str) -> str:
    return ICON.get(slug, "✨")


def city_of(request: Request) -> str:
    c = request.cookies.get(CITY_COOKIE, "")
    return c if c in CITIES else s.market_city


def brand_html() -> str:
    n = s.market_name
    a, b = (n[:-3], n[-3:]) if n.endswith("Hub") and len(n) > 3 else (n, "")
    return f"<span class='mk'>⚡</span><span>{E(a)}<b>{E(b)}</b></span>"


def shell(request: Request, body: str, *, title: str = "", desc: str = "", tab: str = "home", refresh: int = 0,
          app: str = "customer", search: bool = True) -> HTMLResponse:
    city = city_of(request)
    path = request.url.path
    cities = "".join(f"<a class='{'on' if c == city else ''}' href='/hub/city/{quote(c)}?next={quote(path)}'>{E(c)}</a>" for c in CITIES)
    srch = (f"<form class='search' action='/hub/find'><span>🔎</span><input name='q' placeholder='Search for any service — plumber, AC, tutor, website…' "
            f"aria-label='Search services'><button>Search</button></form>") if search else "<span class='grow'></span>"
    meta = f'<meta http-equiv="refresh" content="{refresh}">' if refresh else ""
    t = E(title or f"{s.market_name} — book any service near you in {city}")
    d = E(desc or f"Book trusted local professionals in {city}: home repairs, cleaning, beauty, tutors, events, digital work and more. "
                 "Fixed prices upfront, pay after the service.")
    tabs = [("home", "/hub", "🏠", "Home"), ("bookings", "/hub/bookings", "🧾", "Bookings"),
            ("pro", "/hub/w", "🧰", "For pros"), ("biz", "/hub/business", "🏢", "Business")]
    tabbar = "".join(f"<a class='{'on' if k == tab else ''}' href='{u}'><span>{i}</span>{n}</a>" for k, u, i, n in tabs)
    manifest = "/hub/manifest.webmanifest" + ("?app=pro" if app == "pro" else "")
    return HTMLResponse(f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">{meta}
<title>{t}</title><meta name="description" content="{d}"><meta name="theme-color" content="#F05A1A">
<link rel="manifest" href="{manifest}"><link rel="icon" href="/hub/icon.svg" type="image/svg+xml"><link rel="apple-touch-icon" href="/hub/icon.svg">
<style>{CSS}</style><script src="/hub/app.js" defer></script></head><body>
<header class="top"><div class="wrap"><a class="logo" href="/hub">{brand_html()}</a>
<details class="city"><summary>📍 {E(city)} ▾</summary><div class="citymenu"><div class="h">Choose your city</div>{cities}</div></details>
{srch}<nav class="navr"><a href="/hub/earn">Start earning</a><a href="/hub/bookings">My bookings</a><a href="/hub/business">For business</a><a class="cta" href="/hub/join">Become a pro</a></nav></div></header>
<main class="wrap">{body}</main>
<footer class="foot"><div class="wrap cols"><div><a class="logo" href="/hub">{brand_html()}</a><p>Any service, any skill — booked in a minute,
done by trusted local pros. Fixed prices upfront and you pay after the work is done.</p><p>© {s.market_name}</p></div>
<div><b style="color:var(--ink)">Cities</b><div class="links" style="margin-top:8px">{''.join(f"<a href='/hub/city/{quote(c)}?next=/hub'>{E(c)}</a>" for c in CITIES[:20])}</div></div>
<div><b style="color:var(--ink)">Company</b><div class="links" style="margin-top:8px"><a href="/hub/services">All services</a><a href="/hub/join">Become a pro</a><a href="/hub/earn">No job? Free earning plan</a>
<a href="/hub/login">Pro login</a><a href="/hub/business">{E(s.market_name)} for Business</a><a href="/hub/biz/login">Business login</a><a href="/hub/bookings">My bookings</a>
<a href="/hub/terms">Terms</a><a href="/hub/privacy">Privacy</a><a href="/hub/refunds">Refunds</a></div></div></div></footer>
<nav class="tabbar">{tabbar}</nav></body></html>""")


def stars(avg: float | None, n: int) -> str:
    if not avg or n < 3:  # never show a rating that isn't backed by real reviews
        return ""
    return f"<span class='stars'><i>★</i> {avg:.2f} <span class='muted' style='font-weight:500'>({n} reviews)</span></span>"


def initials(name: str) -> str:
    parts = [p for p in (name or "?").split() if p]
    return E("".join(p[0] for p in parts[:2]).upper() or "?")


APP_JS = """(()=>{"use strict";
if("serviceWorker" in navigator){navigator.serviceWorker.register("/hub/sw.js",{scope:"/hub"}).catch(()=>{});}
document.querySelectorAll("[data-print]").forEach(b=>b.addEventListener("click",()=>window.print()));
const f=document.querySelector("form[data-book]");if(!f)return;
const money=(v)=>"₹"+Number(v||0).toLocaleString("en-IN");
const upd=()=>{const p=f.querySelector("input[name=package]:checked");const d=f.querySelector("input[name=slot_date]:checked");
const t=f.querySelector("input[name=slot]:checked");const set=(id,v)=>{const e=document.getElementById(id);if(e)e.textContent=v;};
if(p){set("sum-pk",p.dataset.name);set("sum-price",p.dataset.price>0?money(p.dataset.price):"Free");set("sum-tot",p.dataset.price>0?money(p.dataset.price):"Free");}
set("sum-when",[d?d.dataset.label:"",t?t.dataset.label:""].filter(Boolean).join(", ")||"Choose a slot");};
f.addEventListener("change",upd);upd();
f.addEventListener("submit",()=>{const b=f.querySelector("button[type=submit]");if(b){b.disabled=true;b.textContent="Booking…";}});})();"""

SW_JS = """self.addEventListener("install",e=>self.skipWaiting());self.addEventListener("activate",e=>e.waitUntil(self.clients.claim()));
self.addEventListener("fetch",e=>{if(e.request.method!=="GET"||e.request.mode!=="navigate")return;
e.respondWith(fetch(e.request).catch(()=>new Response("<meta name=viewport content='width=device-width'><body style='font:16px system-ui;padding:40px;text-align:center'><h2>You're offline</h2><p>Reconnect to see your bookings and jobs.</p>",{headers:{"Content-Type":"text/html"}})));});"""

ICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512"><defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">
<stop offset="0" stop-color="#FF7A3D"/><stop offset="1" stop-color="#E2440A"/></linearGradient></defs><rect width="512" height="512" rx="112" fill="url(#g)"/>
<path d="M286 72 150 290h92l-26 150 146-232h-96z" fill="#fff"/></svg>"""
