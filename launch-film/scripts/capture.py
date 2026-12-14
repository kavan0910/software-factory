"""Capture the redesigned console for the launch film (stage 4).

Run against the scratch demo console:  <venv>/bin/python scripts/capture.py http://127.0.0.1:8790/
Writes public/textures/*.png and public/textures/layout.json (CSS px, page coordinates).
Every page shows the seeded demo instance only (fictional tickets FACT-1..7, creator "alice").
"""
import json, sys, urllib.request, pathlib
from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8790/"
OUT = pathlib.Path(__file__).resolve().parent.parent / "public" / "textures"
OUT.mkdir(parents=True, exist_ok=True)
STATE = json.loads(urllib.request.urlopen(BASE + "api/state").read())

# Freeze the demo data at the moment the storyboard was written: FACT-7 waiting on its creator, FACT-6 waiting
# for mission approval. (A live runner on the original instance later timed both out to "blocked".)
PIN = {"FACT-7": "awaiting-creator", "FACT-6": "awaiting-mission-approval"}

def frozen(path: str, body: str) -> str:
    d = json.loads(body)
    if path.endswith("/api/blueprint"):
        for st, lst in list(d["tickets"].items()):
            d["tickets"][st] = [t for t in lst if t["key"] not in PIN]
        for k, st in PIN.items():
            d["tickets"].setdefault(st, []).append({"key": k, "title": "", "paused": False})
        d["recent"] = [r for r in d["recent"] if not (r["ticket"] in PIN and r["to_state"] == "blocked")]
        d["tickets"] = {k: v for k, v in d["tickets"].items() if v}
    elif path.endswith("/api/tickets"):
        for t in d:
            if t["key"] in PIN:
                t["state"] = PIN[t["key"]]
    elif any(path.endswith("/api/tickets/" + k) for k in PIN):
        k = path.rsplit("/", 1)[1]
        d["state"] = PIN[k]
        d["transitions"] = [t for t in d["transitions"] if t["to_state"] != "blocked"]
    return json.dumps(d)

TITLES = {t["key"]: t["title"] for t in json.loads(urllib.request.urlopen(BASE + "api/tickets").read())}
LIVE = {**STATE, "runner": {"alive": True, "last_beat_s_ago": 0.6}}
layout: dict = {}

HIDE_RUNNER = ".line-map .runner-light{display:none!important}"
# The film draws the track itself from the page's own path data, so these layers leave it out.
TRANSPARENT_CARD = (".map-card{background:transparent!important;border-color:transparent!important;box-shadow:none!important}"
                    ".map-card::before,.map-card::after{display:none!important} html,body{background:transparent!important}")


def ctx(b, theme="light", dsf=2, extra_css="", live=True, tab=None):
    c = b.new_context(viewport={"width": 1920, "height": 1080}, device_scale_factor=dsf)
    init = f"try{{localStorage.setItem('theme','{theme}');sessionStorage.setItem('entered','1');" + (f"sessionStorage.setItem('dash-tab','{tab}');" if tab else "") + "}catch(e){}"
    c.add_init_script(init)
    page = c.new_page()
    if live:
        page.route("**/api/state", lambda r: r.fulfill(content_type="application/json", body=json.dumps(LIVE)))
    def freeze_route(r):
        url = r.request.url.split("?")[0]
        resp = r.fetch()
        body = frozen(url, resp.text())
        if url.endswith("/api/blueprint"):
            d = json.loads(body)
            for lst in d["tickets"].values():
                for t in lst:
                    t["title"] = t["title"] or TITLES.get(t["key"], "")
            body = json.dumps(d)
        r.fulfill(response=resp, body=body)
    page.route("**/api/blueprint", freeze_route)
    page.route("**/api/tickets", freeze_route)
    for k in PIN:
        page.route(f"**/api/tickets/{k}", freeze_route)
    page._extra_css = extra_css
    return c, page


def go(page, hashpath, settle=2200):
    page.goto(BASE + hashpath)
    page.wait_for_timeout(settle)
    page.evaluate("document.fonts.ready")
    css = HIDE_RUNNER + getattr(page, "_extra_css", "")
    page.add_style_tag(content=css)
    page.wait_for_timeout(300)


def box(page, sel, i=0):
    return page.evaluate("""([s,i]) => { const e=document.querySelectorAll(s)[i]; if(!e) return null; const r=e.getBoundingClientRect();
      return {x:r.left+scrollX, y:r.top+scrollY, w:r.width, h:r.height}; }""", [sel, i])


def full(page, name):
    page.screenshot(path=str(OUT / f"{name}.png"), full_page=True)
    layout[name] = {"pageH": page.evaluate("document.documentElement.scrollHeight")}


def el(page, sel, name, i=0, transparent=False):
    loc = page.locator(sel).nth(i)
    loc.screenshot(path=str(OUT / f"{name}.png"), omit_background=transparent)
    layout[name] = box(page, sel, i)


with sync_playwright() as p:
    b = p.chromium.launch(channel="chrome")

    # ---- the line, Day (S2, S3, S9, S10)
    c, pg = ctx(b, "light")
    go(pg, "#/blueprint")
    full(pg, "line-day")
    for k in ("map-card", "map-head", "ledger"):
        layout[k] = box(pg, "." + k)
    layout["stat-lead"] = box(pg, ".ledger .stat.lead")
    layout["toggle"] = box(pg, ".top-right .seg")
    # geometry of the line itself, in map-card coordinates (the film draws the track from this path data)
    layout["line"] = pg.evaluate("""() => {
      const card=document.querySelector('.map-card').getBoundingClientRect();
      const svg=document.querySelector('.line-map'); const s=svg.getBoundingClientRect();
      const tr=svg.querySelector('path.track:not(.drawn)');
      return { svg:{x:s.left-card.left, y:s.top-card.top, w:s.width, h:s.height},
        track: tr.getAttribute('d'), trackLen: tr.getTotalLength(),
        sidings: [...svg.querySelectorAll('path.siding')].map(p=>p.getAttribute('d')),
        stations: [...svg.querySelectorAll('.station')].map(g=>{const c=g.querySelector('.ring'); const r=c.getBoundingClientRect();
          return {id:g.querySelector('title').textContent.split(/[:(]/)[0].trim(), person:g.classList.contains('person'), busy:g.classList.contains('busy'),
            cx:r.left+r.width/2-s.left, cy:r.top+r.height/2-s.top}}),
        tokens: [...svg.querySelectorAll('.token:not(.more)')].map(t=>{const r=t.getBoundingClientRect();
          return {key:t.getAttribute('aria-label').split(' ')[0], person:t.classList.contains('person'), x:r.left-s.left, y:r.top-s.top, w:r.width, h:r.height}})
      }; }""")
    c.close()

    # map-card layers at 2x: the panel alone, the stations layer (transparent), each token at 4x
    c, pg = ctx(b, "light", extra_css=".line-map,.map-head,.swipe,.offline{visibility:hidden!important}")
    go(pg, "#/blueprint"); el(pg, ".map-card", "map-panel"); c.close()
    c, pg = ctx(b, "light", extra_css=TRANSPARENT_CARD + ".line-map .track,.line-map .siding,.line-map .token,.line-map .halo{display:none!important}")
    go(pg, "#/blueprint"); el(pg, ".map-card", "map-stations", transparent=True); c.close()
    # the same stations with the person rings at rest (neutral), to warm them up on screen
    c, pg = ctx(b, "light", extra_css=TRANSPARENT_CARD + ".line-map .track,.line-map .siding,.line-map .token,.line-map .halo{display:none!important}"
                ".line-map .station.person .ring{stroke:var(--stage-muted)!important;stroke-opacity:.6!important} .line-map .station.person text{fill:var(--stage-muted)!important}")
    go(pg, "#/blueprint"); el(pg, ".map-card", "map-stations-rest", transparent=True); c.close()
    # plates are shot on their real dark panel (corners match), with the track and halos hidden behind them and the
    # sticky header hidden (scrolling an element into view can otherwise park it under the header)
    PLATES = ".top{display:none!important} .line-map .track,.line-map .siding,.line-map .halo,.line-map .station{visibility:hidden!important}"
    c, pg = ctx(b, "light", dsf=4, extra_css=PLATES)
    go(pg, "#/blueprint", settle=3200)
    n = pg.locator(".line-map .token:not(.more)").count()
    for i in range(n):
        key = pg.locator(".line-map .token:not(.more)").nth(i).get_attribute("aria-label").split(" ")[0]
        el(pg, ".line-map .token:not(.more)", f"token-{key}", i)
    c.close()
    c, pg = ctx(b, "light", dsf=4, extra_css=TRANSPARENT_CARD)
    go(pg, "#/blueprint")
    el(pg, ".ledger .stat.lead", "stat-lead-4x")
    el(pg, ".brand .mark", "brand-mark-4x", transparent=True)
    el(pg, ".top-right .seg", "toggle-day-4x")
    c.close()

    # ---- the line, Night (S9, S10)
    c, pg = ctx(b, "dark")
    go(pg, "#/blueprint"); full(pg, "line-night"); c.close()
    c, pg = ctx(b, "dark", dsf=4, extra_css=TRANSPARENT_CARD)
    go(pg, "#/blueprint")
    el(pg, ".ledger .stat.lead", "stat-lead-night-4x")
    el(pg, ".top-right .seg", "toggle-night-4x")
    c.close()
    c, pg = ctx(b, "dark", dsf=4, extra_css=".top{display:none!important} .line-map .track,.line-map .siding,.line-map .halo,.line-map .station{visibility:hidden!important}")
    go(pg, "#/blueprint", settle=3200)
    i6 = pg.evaluate("[...document.querySelectorAll('.line-map .token:not(.more)')].findIndex(t=>t.getAttribute('aria-label').startsWith('FACT-6'))")
    el(pg, ".line-map .token:not(.more)", "token-FACT-6-night", i6)
    c.close()

    # ---- Your move (S4): empty and typed (never submitted)
    c, pg = ctx(b, "light")
    go(pg, "#/runs/FACT-7")
    full(pg, "run7")
    layout["yours"] = box(pg, ".yours"); layout["yours-textarea"] = box(pg, ".yours textarea")
    layout["yours-post"] = box(pg, ".yours button.btn", 0)
    c.close()
    c, pg = ctx(b, "light", dsf=4)
    go(pg, "#/runs/FACT-7")
    el(pg, ".yours", "yours-empty-4x")
    el(pg, ".yours > header", "yours-head-4x")
    pg.locator(".yours textarea").fill("1. Members of the project")
    pg.wait_for_timeout(200)
    el(pg, ".yours", "yours-typed-4x")
    c.close()

    # ---- Route (S5): FACT-1 full route, laid out at full length
    c, pg = ctx(b, "light", dsf=4, extra_css=".route{position:fixed!important;left:20px!important;top:220px!important;z-index:99;background:#fff;padding:8px 24px!important;overflow:visible!important;width:max-content!important;-webkit-mask-image:none!important;mask-image:none!important}")
    go(pg, "#/runs/FACT-1")
    el(pg, ".route", "route-4x")
    layout["route-size"] = pg.evaluate("() => { const r=document.querySelector('.route').getBoundingClientRect(); return {w:r.width,h:r.height} }")
    layout["route-stations"] = pg.evaluate("""() => { const r=document.querySelector('.route').getBoundingClientRect();
      return [...document.querySelectorAll('.route li')].map(li=>{const i=li.querySelector('i').getBoundingClientRect();
        return {name:li.textContent.trim(), x:i.left+i.width/2-r.left, person:li.classList.contains('person'), now:li.classList.contains('now')}}) }""")
    c.close()

    # ---- Agents and the open record (S6)
    c, pg = ctx(b, "light")
    go(pg, "#/runs/FACT-1")
    pg.locator(".tabs button", has_text="Agents").first.click(); pg.wait_for_timeout(500)
    pg.locator("#tabpanel tr.click").first.click(); pg.wait_for_timeout(1200)
    full(pg, "run1-agents")
    layout["agents-table"] = box(pg, "#tabpanel table")
    layout["agent-rows"] = pg.evaluate("""() => [...document.querySelectorAll('#tabpanel tbody tr')].map(r=>{const b=r.getBoundingClientRect(); return {x:b.left+scrollX,y:b.top+scrollY,w:b.width,h:b.height}})""")
    layout["record"] = box(pg, "#tabpanel h3")
    layout["record-text"] = pg.evaluate("() => [...document.querySelectorAll('#tabpanel pre')].map(p=>p.textContent.slice(0,1500))")
    c.close()
    c, pg = ctx(b, "light", dsf=4)
    go(pg, "#/runs/FACT-1")
    pg.locator(".tabs button", has_text="Agents").first.click(); pg.wait_for_timeout(500)
    n = pg.locator("#tabpanel tbody tr").count()
    for i in range(n):
        el(pg, "#tabpanel tbody tr", f"agent-row-{i}", i)
    c.close()

    # ---- Dashboard spend (S7)
    c, pg = ctx(b, "light", tab="Spending")
    go(pg, "#/dashboard"); full(pg, "dash-spend")
    layout["spend-chart"] = box(pg, "section.card:has(.chart)")
    c.close()
    c, pg = ctx(b, "light", dsf=4, tab="Spending")
    go(pg, "#/dashboard"); el(pg, "section.card:has(.chart)", "spend-chart-4x"); c.close()

    # ---- Scorers (S8)
    c, pg = ctx(b, "light")
    go(pg, "#/scorers"); full(pg, "scorers")
    layout["matrix"] = box(pg, ".matrix")
    layout["matrix-rows"] = pg.evaluate("""() => [...document.querySelectorAll('.matrix tbody tr')].map(r=>{const b=r.getBoundingClientRect(); return {x:b.left+scrollX,y:b.top+scrollY,w:b.width,h:b.height}})""")
    layout["matrix-fails"] = pg.evaluate("""() => [...document.querySelectorAll('.matrix td.cell-fail')].map(c=>{const b=c.getBoundingClientRect(); return {x:b.left+scrollX,y:b.top+scrollY,w:b.width,h:b.height}})""")
    c.close()
    c, pg = ctx(b, "light", dsf=4)
    go(pg, "#/scorers"); el(pg, ".matrix tbody tr", "matrix-row-4x", 0); c.close()

    b.close()

(OUT / "layout.json").write_text(json.dumps(layout, indent=1))
print("captured:", sorted(x.name for x in OUT.glob("*.png")))
