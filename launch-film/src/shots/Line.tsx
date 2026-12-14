// S2 the signature: the line, drawn from its own blueprint.
// Recipe: draw-svg-trace (demos/ui-entrance/draw-svg-trace/DrawSvgTrace.tsx), path variant — a pen with a thicker
// head and a solid tip runs the real track (the console's own `path.track` d, captured), 90f in-out; at the close it
// tightens for 2f and settles. Then the sidings dash in, the ticket plates settle onto their stations, the person
// gates warm to orange and their halos breathe, and the product's own runner light makes one pass.
// Layers, back to front: the captured panel → our SVG (halos, sidings, track, pen) → the captured stations → plates.
import { Img, staticFile, useCurrentFrame, Easing, interpolate } from 'remotion'
import { T, ramp, PRODUCT } from '../look'
import { LAYOUT, Paper } from '../parts'

const CARD = LAYOUT['map-card'] as { w: number; h: number }
const L = LAYOUT.line as {
  svg: { x: number; y: number; w: number; h: number }; track: string; trackLen: number; sidings: string[]
  stations: { id: string; person: boolean; busy: boolean; cx: number; cy: number }[]
  tokens: { key: string; person: boolean; x: number; y: number; w: number; h: number }[]
}
const S = 1766 / CARD.w // the card settles at 92% of the frame width
const LEFT = (1920 - CARD.w * S) / 2
const TOP = (1080 - CARD.h * S) / 2 - 22

// local frames (the shot starts at 0)
const RISE: [number, number] = [0, 20]
const DRAW: [number, number] = [40, 130]
const RUN: [number, number] = [160, 250]

export const Line: React.FC<{ dur: number }> = ({ dur }) => {
  const f = useCurrentFrame()
  const rise = ramp(f, RISE[0], RISE[1], 0, 1, PRODUCT)
  const p = interpolate(f, DRAW, [0, 1], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp', easing: Easing.inOut(Easing.cubic) })
  const close = f < DRAW[1] + 2 ? ramp(f, DRAW[1], DRAW[1] + 2) : 1 - ramp(f, DRAW[1] + 2, DRAW[1] + 8)
  const penOp = interpolate(p, [0, 0.02, 0.97, 0.995], [0, 1, 1, 0], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' })
  const sidings = ramp(f, 128, 146)
  const warm = ramp(f, 136, 158)
  const push = 1 + 0.06 * ramp(f, DRAW[0], RUN[1], 0, 1, Easing.inOut(Easing.quad))
  const run = interpolate(f, RUN, [0, 100], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp', easing: Easing.bezier(0.45, 0, 0.55, 1) })
  const runOp = interpolate(f, [RUN[0], RUN[0] + 6, RUN[1] - 10, RUN[1]], [0, 1, 1, 0], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' })
  const breathe = 0.78 + 0.22 * Math.sin(((f - 150) / 96) * Math.PI * 2) // 3.2s, the console's own breathing halo

  return (
    <Paper>
      <div style={{ position: 'absolute', left: 0, top: 0, width: 1920, height: 1080, transform: `scale(${push})`, transformOrigin: '960px 520px' }}>
        <div style={{
          position: 'absolute', left: LEFT, top: TOP, width: CARD.w, height: CARD.h, transform: `translateY(${(1 - rise) * 260}px) scale(${S})`,
          transformOrigin: '0 0', opacity: rise, borderRadius: 16, overflow: 'hidden',
          boxShadow: `0 ${30 * rise}px ${70 * rise}px -30px rgba(11,11,10,${0.45 * rise})`,
        }}>
          <Img src={staticFile('textures/map-panel.png')} style={{ position: 'absolute', inset: 0, width: CARD.w, height: CARD.h }} />
          <svg width={L.svg.w} height={L.svg.h} viewBox={`0 0 ${L.svg.w} ${L.svg.h}`} style={{ position: 'absolute', left: L.svg.x, top: L.svg.y, overflow: 'visible' }}>
            {L.stations.filter((s) => s.busy).map((s) => (
              <circle key={s.id} cx={s.cx} cy={s.cy} r={16} fill={s.person ? 'rgba(240,113,49,0.16)' : 'rgba(255,255,255,0.06)'}
                opacity={warm * (s.person ? breathe : 1)} />
            ))}
            {L.sidings.map((d, i) => (
              <path key={i} d={d} fill="none" stroke={T.stageMuted} strokeWidth={1.25} strokeDasharray="3 5" strokeLinecap="round" opacity={0.7 * sidings} />
            ))}
            <path d={L.track} fill="none" stroke={T.stageInk} strokeWidth={2 + close * 1.6} strokeLinecap="round" strokeLinejoin="round"
              pathLength={1} strokeDasharray="1" strokeDashoffset={1 - p} opacity={0.85 + close * 0.15} />
            {penOp > 0 && (
              <path d={L.track} fill="none" stroke={T.stageInk} strokeWidth={4.5} strokeLinecap="round"
                pathLength={1} strokeDasharray="0.018 0.982" strokeDashoffset={0.018 - p} opacity={penOp} />
            )}
          </svg>
          {/* pen tip and runner light ride the same path, via CSS motion paths in the SVG's coordinate space */}
          <div style={{ position: 'absolute', left: L.svg.x, top: L.svg.y, width: L.svg.w, height: L.svg.h }}>
            {penOp > 0 && (
              <div style={{ position: 'absolute', left: 0, top: 0, width: 10, height: 10, marginLeft: -5, marginTop: -5, borderRadius: '50%', background: T.stageInk,
                offsetPath: `path('${L.track}')`, offsetDistance: `${p * 100}%`, offsetRotate: '0deg', opacity: penOp,
                boxShadow: '0 2px 6px rgba(0,0,0,0.5)' } as React.CSSProperties} />
            )}
          </div>
          <Img src={staticFile('textures/map-stations-rest.png')} style={{ position: 'absolute', inset: 0, width: CARD.w, height: CARD.h, opacity: 1 - warm }} />
          <Img src={staticFile('textures/map-stations.png')} style={{ position: 'absolute', inset: 0, width: CARD.w, height: CARD.h, opacity: warm }} />
          {L.tokens.map((t, i) => {
            const d = 132 + i * 4
            const k = ramp(f, d, d + 14, 0, 1, PRODUCT)
            return (
              <Img key={t.key} src={staticFile(`textures/token-${t.key}.png`)}
                style={{ position: 'absolute', left: L.svg.x + t.x, top: L.svg.y + t.y, width: t.w, height: t.h, opacity: k, transform: `translateY(${(1 - k) * -10}px)` }} />
            )
          })}
          <div style={{ position: 'absolute', left: L.svg.x, top: L.svg.y, width: L.svg.w, height: L.svg.h, pointerEvents: 'none' }}>
            {runOp > 0 && (
              <div style={{ position: 'absolute', left: 0, top: 0, offsetPath: `path('${L.track}')`, offsetDistance: `${run}%`, offsetRotate: '0deg', opacity: runOp } as React.CSSProperties}>
                <div style={{ position: 'absolute', left: -9, top: -9, width: 18, height: 18, borderRadius: '50%', background: T.stageInk, opacity: 0.25, filter: 'blur(4px)' }} />
                <div style={{ position: 'absolute', left: -3.5, top: -3.5, width: 7, height: 7, borderRadius: '50%', background: T.stageInk }} />
              </div>
            )}
          </div>
        </div>
      </div>
    </Paper>
  )
}
