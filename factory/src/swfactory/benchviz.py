"""The benchmark scatter (Fig 8): cost per case (x) against quality (y), one point per variant, target upper left.

Standalone dark HTML with an inline SVG: a validated 3-slot categorical palette (dark steps on #191919; checked
with the dataviz validator, all pairs), a distinct marker shape per variant as secondary encoding, direct labels, a
legend, a hover tooltip and a table view. At most 3 variants per chart (the palette's all-pairs cap); more are
listed in the table only.
"""

from __future__ import annotations

import html
import json

# The console's colour language: teal is the factory as it is (the "current" variant); every other variant is a
# neutral, told apart by its marker shape and its direct label (never by hue, so amber stays "a person acts").
CURRENT, VARIANTS = "#4fd1bd", ["#b9c3c0", "#8d9895"]
SHAPES = ["circle", "square", "diamond"]
W, H = 640, 360
PAD = {"l": 64, "r": 150, "t": 24, "b": 52}


def _marker(shape: str, x: float, y: float, color: str) -> str:
    ring = 'stroke="var(--surface-1)" stroke-width="2"'
    if shape == "circle":
        return f'<circle cx="{x:.1f}" cy="{y:.1f}" r="7" fill="{color}" {ring}/>'
    if shape == "square":
        return f'<rect x="{x - 6.5:.1f}" y="{y - 6.5:.1f}" width="13" height="13" rx="2" fill="{color}" {ring}/>'
    return (
        f'<path d="M{x:.1f} {y - 8.5:.1f} L{x + 8.5:.1f} {y:.1f} L{x:.1f} {y + 8.5:.1f} L{x - 8.5:.1f} {y:.1f} Z" '
        f'fill="{color}" {ring}/>'
    )


def _colour(names: list[str], i: int) -> str:
    if names[i] == "current":
        return CURRENT
    others = [n for n in names if n != "current"]
    return VARIANTS[others.index(names[i]) % len(VARIANTS)]


def _nice(x: float) -> float:
    """Round the axis end up to 1, 2, 2.5 or 5 x 10^k, so the 4 ticks land on round numbers."""
    import math

    k = 10 ** math.floor(math.log10(x / 4))
    step = next(m * k for m in (1, 2, 2.5, 5, 10) if m * k * 4 >= x)
    return step * 4


def scatter_svg(data: dict) -> str:
    s = data["summary"]
    names = list(s)[:3]
    costs = [s[n]["cost_per_case_usd"] for n in names]
    xmax = _nice(max(costs) * 1.1) if costs and max(costs) > 0 else 1.0
    iw, ih = W - PAD["l"] - PAD["r"], H - PAD["t"] - PAD["b"]

    def X(c):
        return PAD["l"] + c / xmax * iw

    def Y(q):  # a little headroom above 1.0 so points never sit on the frame
        return PAD["t"] + 12 + (1 - q) * (ih - 12)

    parts = [
        f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="Quality against cost per case for each variant" '
        'class="viz">'
    ]
    for q in (0, 0.25, 0.5, 0.75, 1.0):
        parts.append(
            f'<line x1="{PAD["l"]}" x2="{PAD["l"] + iw}" y1="{Y(q):.1f}" y2="{Y(q):.1f}" class="v-grid"/>'
            f'<text x="{PAD["l"] - 10}" y="{Y(q) + 4:.1f}" text-anchor="end" class="v-tick">{q:.2f}</text>'
        )
    for i in range(5):
        c = xmax * i / 4
        parts.append(f'<text x="{X(c):.1f}" y="{PAD["t"] + ih + 20}" text-anchor="middle" class="v-tick">${c:g}</text>')
    parts.append(
        f'<text x="{PAD["l"] + iw / 2}" y="{H - 10}" text-anchor="middle" class="v-axis">cost per case (USD)</text>'
        f'<text transform="translate(16 {PAD["t"] + ih / 2}) rotate(-90)" text-anchor="middle" class="v-axis">'
        "quality (0–1)</text>"
    )
    placed: list[tuple[float, float]] = []
    for i, n in enumerate(names):
        x, y = X(s[n]["cost_per_case_usd"]), Y(s[n]["quality"])
        tip = f"{n}: quality {s[n]['quality']:.2f}, ${s[n]['cost_per_case_usd']:.4f} per case, {s[n]['cases']} case(s)"
        parts.append(
            f'<g class="pt" data-tip="{html.escape(tip)}" tabindex="0"><circle cx="{x:.1f}" cy="{y:.1f}" r="16" '
            f'fill="transparent"/>{_marker(SHAPES[i], x, y, _colour(names, i))}</g>'
        )
        lx_, ly = x, y + 24  # below the point, centred; shift down only when another label is close by
        while any(abs(ly - py) < 15 and abs(lx_ - px) < 90 for px, py in placed):
            ly += 15
        placed.append((lx_, ly))
        parts.append(f'<text x="{lx_:.1f}" y="{ly:.1f}" text-anchor="middle" class="v-label">{html.escape(n)}</text>')
    lx = PAD["l"] + iw + 24
    for i, n in enumerate(names):
        ly = PAD["t"] + 10 + i * 24
        parts.append(_marker(SHAPES[i], lx, ly, _colour(names, i)))
        parts.append(f'<text x="{lx + 14}" y="{ly + 4}" class="v-legend">{html.escape(n)}</text>')
    hy = PAD["t"] + 10 + len(names) * 24 + 16
    parts.append(
        f'<text x="{lx - 8}" y="{hy}" class="v-hint">↖ target:</text>'
        f'<text x="{lx - 8}" y="{hy + 15}" class="v-hint">cheaper, better</text>'
    )
    parts.append("</svg>")
    return "".join(parts)


PAGE_CSS = (
    "body{background:#111;color:#efefef;font:14px system-ui,sans-serif;max-width:980px;margin:32px auto;"
    "padding:0 16px}table{border-collapse:collapse;width:100%;font-size:12px}"
    "td,th{border-bottom:1px solid #2e2e2e;padding:6px;text-align:left;vertical-align:top}.caption{color:#9c9c9c}"
)
CSS = """
.viz-root{color-scheme:dark;--surface-1:#191919;--text-primary:#efefef;--text-secondary:#9c9c9c;--grid:#2e2e2e}
.viz-root{background:var(--surface-1);color:var(--text-primary);border-radius:10px;padding:16px;position:relative}
.card .viz-root{background:transparent;padding:0}
.viz{width:100%;height:auto;font-family:ui-monospace,Menlo,monospace}
.viz .v-grid{stroke:var(--grid);stroke-width:1}
.viz .v-tick,.viz .v-legend{fill:var(--text-secondary);font-size:11px}
.viz .v-axis{fill:var(--text-secondary);font-size:12px}
.viz .v-hint{fill:var(--text-secondary);font-size:11px;font-style:italic}
.viz .v-label{fill:var(--text-primary);font-size:12px}
.viz .pt{cursor:default;outline:none}
.tip{position:absolute;pointer-events:none;background:#2a2a2a;color:var(--text-primary);border:1px solid #444;
  border-radius:6px;padding:6px 8px;font:12px ui-monospace,Menlo,monospace;display:none;white-space:nowrap}
"""
JS = """
document.querySelectorAll('.viz-root').forEach(function(root){
  var tip=root.querySelector('.tip');
  root.querySelectorAll('.pt').forEach(function(g){
    function show(e){var r=root.getBoundingClientRect(),b=g.getBoundingClientRect();tip.textContent=g.dataset.tip;
      tip.style.display='block';tip.style.left=(b.left-r.left+b.width/2+12)+'px';tip.style.top=(b.top-r.top-8)+'px';}
    g.addEventListener('mouseenter',show);g.addEventListener('focus',show);
    g.addEventListener('mouseleave',function(){tip.style.display='none'});
    g.addEventListener('blur',function(){tip.style.display='none'});
  });
});
"""


def figure(data: dict) -> str:
    """The scatter, its caption and its table view, as an HTML fragment (embeddable in a report)."""
    s = data["summary"]
    cap = (
        "Scripted model: every model variant returns the same output, so quality is equal by construction and only "
        "the simulated cost (priced at each tier's real rates) differs. Real calls give real quality."
        if data.get("scripted")
        else f"Harness: {', '.join(data.get('harness', []))}."
    )
    models = {v["name"]: v.get("models", {}) for v in data.get("variants", [])}
    rows = "".join(
        f"<tr><td>{html.escape(n)}</td><td>{html.escape(json.dumps(models.get(n, {})))}</td>"
        f"<td>{v['quality']:.3f}</td><td>${v['cost_per_case_usd']:.4f}</td><td>{v['cases']}</td></tr>"
        for n, v in s.items()
    )
    return (
        f'<div class="viz-root">{scatter_svg(data)}<div class="tip"></div></div>'
        f'<p class="caption">{html.escape(data["suite"])} · stage <b>{html.escape(data["stage"])}</b>. '
        f"{html.escape(cap)}</p>"
        "<details><summary>Table view</summary><table><thead><tr><th>Variant</th><th>Models</th><th>Quality</th>"
        f"<th>Cost per case</th><th>Cases</th></tr></thead><tbody>{rows}</tbody></table></details>"
    )


def report_html(data: dict) -> str:
    per_case = "".join(
        f"<tr><td>{html.escape(r['variant'])}</td><td>{html.escape(r['case'])}</td><td>{r['quality']:.3f}</td>"
        f"<td>${r['cost_usd']:.4f}</td><td>{r['tokens_in']}/{r['tokens_out']}</td><td>{r['seconds']}s</td>"
        f"<td><code>{html.escape(json.dumps(r['detail'], default=str)[:300])}</code></td></tr>"
        for r in data["results"]
    )
    return f"""<!doctype html><html lang="en" data-theme="dark"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Benchmark {html.escape(data["run_id"])}</title><style>{PAGE_CSS}{CSS}</style></head><body>
<h1>Benchmark: {html.escape(data["suite"])}</h1>{figure(data)}
<h2>Every replay</h2><table><thead><tr><th>Variant</th><th>Case</th><th>Quality</th><th>Cost</th><th>Tokens in/out</th>
<th>Time</th><th>Detail</th></tr></thead><tbody>{per_case}</tbody></table><script>{JS}</script></body></html>"""
