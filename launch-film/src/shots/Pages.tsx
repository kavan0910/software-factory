// S3–S8: real-page shots. Each runs a PageCam (2.5D camera over a 2x full-page capture) and lays 4x element
// cutouts back into page space where the camera gets close (aesthetic rule Q2: sharp text needs a hi-res source).
import { AbsoluteFill, Img, staticFile, useCurrentFrame, Easing, interpolate } from 'remotion'
import { PageCam } from '../lib/PageCam'
import { T, ramp, EASE, PRODUCT } from '../look'
import { ClickRipple, Cutout, LAYOUT, Pointer, type Box } from '../parts'

const B = (k: string) => LAYOUT[k] as Box
const H = (k: string) => (LAYOUT[k] as { pageH: number }).pageH
const mid = (b: Box) => ({ x: b.x + b.w / 2, y: b.y + b.h / 2 })

// ------------------------------------------------------------------ S3 crane-rise-reveal (CraneRiseReveal.tsx)
// Start close on the orange 3 (hold ≥20f so it reads), crane out to the page top over ~76f with
// bezier(0.2,0,0.25,1), then hold ≥30f on the standard composition. No row wash (brief: no sweep light).
export const Gates: React.FC<{ dur: number }> = ({ dur }) => {
  const lead = B('stat-lead'); const c = mid(lead)
  return (
    <AbsoluteFill>
      <PageCam src="textures/line-day.png" pageH={H('line-day')} ease={Easing.bezier(0.2, 0, 0.25, 1)}
        keys={[{ frame: 0, cx: c.x + 40, cy: c.y, zoom: 2.6 }, { frame: 24, cx: c.x + 40, cy: c.y, zoom: 2.6 }, { frame: 100, cx: 960, cy: 560, zoom: 1 }]}>
        <Cutout src="stat-lead-4x" box={lead} />
      </PageCam>
    </AbsoluteFill>
  )
}

// ------------------------------------------------------------------ S4 type-and-filter, typing + click only
// 3f per character (the recipe's settled human speed), caret solid while typing then blinking, ~12f breath,
// pointer glides to the now-enabled Post reply, double ink ripple. The reply is never sent.
const REPLY = '1. Members of the project'
export const Move: React.FC<{ dur: number }> = ({ dur }) => {
  const f = useCurrentFrame()
  const yours = B('yours'); const ta = B('yours-textarea'); const post = B('yours-post'); const c = mid(yours)
  const TYPE0 = 20, CLICK = 125
  const n = Math.max(0, Math.min(REPLY.length, Math.floor((f - TYPE0) / 3)))
  const done = TYPE0 + REPLY.length * 3
  const typed = ramp(f, done + 4, done + 10) // the captured "typed" state (button enabled) takes over
  const caretOn = f >= TYPE0 && (f < done || Math.floor((f - done) / 8) % 2 === 0) && f < CLICK + 4
  const pt = ramp(f, 107, CLICK - 2, 0, 1, Easing.bezier(0.25, 0.1, 0.25, 1))
  const target = { x: post.x + post.w * 0.42, y: post.y + post.h * 0.4 }
  const px = interpolate(pt, [0, 1], [target.x + 260, target.x]); const py = interpolate(pt, [0, 1], [target.y + 140, target.y])
  const press = f >= CLICK && f < CLICK + 5 ? 1 : 0
  return (
    <AbsoluteFill>
      <PageCam src="textures/run7.png" pageH={H('run7')} keys={[{ frame: 0, cx: c.x + 90, cy: c.y + 10, zoom: 1.8 }, { frame: dur, cx: c.x + 90, cy: c.y + 10, zoom: 1.86 }]} ease={EASE}>
        <Cutout src="yours-empty-4x" box={yours} />
        {/* the placeholder is baked into the capture: cover the field's inside, then type over it */}
        <div style={{ position: 'absolute', left: ta.x + 1.5, top: ta.y + 1.5, width: ta.w - 3, height: ta.h - 3, background: '#fff', borderRadius: 7, opacity: 1 - typed }} />
        <div style={{ position: 'absolute', left: ta.x + 13, top: ta.y + 11, font: `400 14px/1.55 ${T.sans}`, color: T.ink, whiteSpace: 'pre', opacity: 1 - typed }}>
          {REPLY.slice(0, n)}<span style={{ display: 'inline-block', width: 1.5, height: 17, marginLeft: 1, verticalAlign: -3, background: T.ink, opacity: caretOn ? 1 : 0 }} />
        </div>
        <Cutout src="yours-typed-4x" box={yours} opacity={typed} />
        <ClickRipple x={target.x} y={target.y} at={CLICK} scale={0.8} />
        {f >= 107 && <Pointer x={px} y={py} press={press} scale={0.62} />}
      </PageCam>
    </AbsoluteFill>
  )
}

// ------------------------------------------------------------------ S5 timeline-travel (TimelineTravel.tsx)
// The route strip laid out at full length; the camera travels intake → monitor on the recipe's speed curve
// (input [0,.15,.88,1] → output [0,.055,.9,1]), brakes on today's station and pushes 1 → 1.2 in 10f, then holds.
export const Route: React.FC<{ dur: number }> = ({ dur }) => {
  const f = useCurrentFrame()
  const st = LAYOUT['route-stations'] as { name: string; x: number; now: boolean }[]
  const size = LAYOUT['route-size'] as { w: number; h: number }
  const Z = 3.6
  const x0 = st[0].x, x1 = st.find((s) => s.now)!.x
  const u = ramp(f, 12, 90, 0, 1, (t) => t)
  const travel = interpolate(u, [0, 0.15, 0.88, 1], [0, 0.055, 0.9, 1])
  const cx = x0 + 150 + (x1 - x0 - 150) * travel
  const push = 1 + 0.2 * ramp(f, 90, 100, 0, 1, EASE)
  const z = Z * push
  const head = ramp(f, 0, 14)
  return (
    <AbsoluteFill style={{ background: T.surface }}>
      <div style={{ position: 'absolute', left: 960 - cx * z, top: 600 - (size.h / 2) * z, width: size.w * z, height: size.h * z }}>
        <Img src={staticFile('textures/route-4x.png')} style={{ width: '100%', height: '100%' }} />
      </div>
      <div style={{ position: 'absolute', inset: 0, background: 'linear-gradient(90deg, #fff 0, rgba(255,255,255,0) 12%, rgba(255,255,255,0) 88%, #fff 100%)' }} />
      <div style={{ position: 'absolute', left: 150, top: 200, opacity: head, transform: `translateY(${(1 - head) * 12}px)` }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 22 }}>
          <span style={{ display: 'inline-flex', alignItems: 'center', height: 52, padding: '0 16px', borderRadius: 10, background: T.stage, color: T.stageInk, font: `500 30px ${T.mono}` }}>FACT-1</span>
          <span style={{ font: `400 64px/1.1 ${T.sans}`, letterSpacing: '-0.04em', color: T.ink }}>Task titles keep surrounding spaces</span>
        </div>
        <div style={{ marginTop: 18, font: `400 32px ${T.mono}`, color: T.muted }}>Route so far: {st.length} stations, merged by a person</div>
      </div>
    </AbsoluteFill>
  )
}

// ------------------------------------------------------------------ S6 row-embed (RowEmbed.tsx)
// Six agent rows fly in and seat into their real slots: perspective rotateX 16°→0 while dropping 120px,
// accelerating cues, an empty slot patch with a dashed frame until each lands, a 2px ink seam on landing.
// Meanwhile the camera pans down to the opened record: input, output, prompt, transcript.
const CUES = [10, 19, 27, 34, 40, 45]
export const Agents: React.FC<{ dur: number }> = ({ dur }) => {
  const f = useCurrentFrame()
  const rows = (LAYOUT['agent-rows'] as Box[]).slice(0, 6)
  const table = B('agents-table'); const rec = B('record')
  const cx = table.x + table.w / 2
  return (
    <AbsoluteFill>
      <PageCam src="textures/run1-agents.png" pageH={H('run1-agents')} ease={Easing.bezier(0.45, 0, 0.25, 1)}
        keys={[{ frame: 0, cx, cy: 1150, zoom: 1.2 }, { frame: 72, cx, cy: 1150, zoom: 1.2 }, { frame: 112, cx, cy: rec.y + 300, zoom: 1.2 }]}>
        {rows.map((r, i) => {
          const air = 1 - ramp(f, CUES[i], CUES[i] + 12, 0, 1, Easing.bezier(0.5, 0, 0.8, 0.75))
          const landed = f >= CUES[i] + 12
          const seam = landed ? ramp(f, CUES[i] + 12, CUES[i] + 17, 0, 1, Easing.out(Easing.cubic)) * (1 - ramp(f, CUES[i] + 17, CUES[i] + 25)) : 0
          const press = landed ? 1 + 0.005 * (1 - ramp(f, CUES[i] + 12, CUES[i] + 16)) : 0.995 + 0.065 * air
          return (
            <div key={i}>
              {!landed && (
                <div style={{ position: 'absolute', left: r.x, top: r.y, width: r.w, height: r.h, background: '#fff' }}>
                  <div style={{ position: 'absolute', inset: '6px 8px', border: `1px dashed ${T.hair2}`, borderRadius: 6 }} />
                </div>
              )}
              {f >= CUES[i] && (
                <Img src={staticFile(`textures/agent-row-${i}.png`)} style={{
                  position: 'absolute', left: r.x, top: r.y, width: r.w, height: r.h, opacity: Math.min(1, (1 - air) * 3),
                  transform: `perspective(900px) translateY(${-120 * air}px) rotateX(${16 * air}deg) scale(${press})`,
                  boxShadow: air > 0 ? `0 ${18 * air}px ${30 * air}px -12px rgba(11,11,10,${0.25 * air})` : undefined,
                }} />
              )}
              {seam > 0 && <div style={{ position: 'absolute', left: r.x + r.w * (0.5 - seam / 2), top: r.y + r.h - 2, width: r.w * seam, height: 2, background: T.ink, borderRadius: 1 }} />}
            </div>
          )
        })}
      </PageCam>
    </AbsoluteFill>
  )
}

// ------------------------------------------------------------------ S7 crash-zoom-punch (CrashZoomReal.tsx), hard stop
// Full page, a 3% pull-back, then a 6f push onto Spend per day. No rebound and no shake (brief: no overshoot).
export const Spend: React.FC<{ dur: number }> = ({ dur }) => {
  const f = useCurrentFrame()
  const chart = B('spend-chart'); const c = mid(chart)
  const pushing = f >= 36 && f < 42
  return (
    <AbsoluteFill>
      <PageCam src="textures/dash-spend.png" pageH={H('dash-spend')} ease={(t) => t}
        blur={pushing ? 2.2 : 0}
        keys={[
          { frame: 0, cx: 960, cy: 560, zoom: 1 }, { frame: 30, cx: 960, cy: 560, zoom: 1 },
          { frame: 36, cx: 960, cy: 560, zoom: 0.97 },
          { frame: 42, cx: c.x, cy: c.y, zoom: 1.58 }, { frame: dur, cx: c.x, cy: c.y, zoom: 1.6 },
        ]}>
        <Cutout src="spend-chart-4x" box={chart} />
      </PageCam>
    </AbsoluteFill>
  )
}

// ------------------------------------------------------------------ S8 scanline-annotate-focus (ScanlineAnnotateFocus.tsx)
// A 2px ink scan line crosses the score matrix at constant speed (zero easing). As it clears a failing cell,
// ink corner brackets gather on it from 76px out (no spring: the brief allows no overshoot).
export const Scorers: React.FC<{ dur: number }> = ({ dur }) => {
  const f = useCurrentFrame()
  const m = B('matrix'); const fails = LAYOUT['matrix-fails'] as Box[]
  const S0 = 6, S1 = 80
  const scanY = interpolate(f, [S0, S1], [m.y - 6, m.y + m.h + 6], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' })
  const scanOp = ramp(f, S0, S0 + 3) * (1 - ramp(f, S1 - 6, S1))
  const fireAt = (b: Box) => S0 + ((b.y + b.h - (m.y - 6)) / (m.h + 12)) * (S1 - S0)
  return (
    <AbsoluteFill>
      <PageCam src="textures/scorers.png" pageH={H('scorers')} keys={[{ frame: 0, cx: 720, cy: 420, zoom: 1.38 }, { frame: dur, cx: 720, cy: 424, zoom: 1.43 }]} ease={(t) => t}>
        {scanOp > 0 && <div style={{ position: 'absolute', left: m.x, top: scanY, width: m.w, height: 2, background: T.ink, opacity: 0.9 * scanOp }} />}
        {fails.map((b, i) => {
          const ft = Math.max(fireAt(b), i ? fireAt(fails[i - 1]) + 4 : 0)
          const g = ramp(f, ft, ft + 14, 0, 1, EASE)
          if (f < ft) return null
          const o = 76 * (1 - g) + 4, arm = 40 - 14 * g
          const corner = (x: number, y: number, sx: number, sy: number) => (
            <path d={`M ${x} ${y + sy * arm} L ${x} ${y} L ${x + sx * arm} ${y}`} fill="none" stroke={T.ink} strokeWidth={3} strokeLinecap="round" />
          )
          const x0 = b.x - o, y0 = b.y - o, x1 = b.x + b.w + o, y1 = b.y + b.h + o
          return (
            <svg key={i} style={{ position: 'absolute', left: 0, top: 0, width: 1920, height: 1200, overflow: 'visible', opacity: Math.min(1, g * 2) }}>
              {corner(x0, y0, 1, 1)}{corner(x1, y0, -1, 1)}{corner(x0, y1, 1, -1)}{corner(x1, y1, -1, -1)}
            </svg>
          )
        })}
      </PageCam>
    </AbsoluteFill>
  )
}
