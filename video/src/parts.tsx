import { AbsoluteFill, OffthreadVideo, staticFile, useCurrentFrame, interpolate } from 'remotion'
import { T, EASE, SOFT, ramp, Rise, BlueprintGrid, Mark } from './look'

// ---------------------------------------------------------------- footage + camera
// A recorded clip of the real site, played through a slow 2D camera. Coordinates are the
// page's CSS px (1920×1080 viewport), whatever the clip's capture scale. The camera eases
// between keys; zoom never asks for more pixels than the capture has (2x clips allow ~2x).
export type CamKey = { f: number; x: number; y: number; z: number }

export function Footage({ src, startFrom = 0, keys }: { src: string; startFrom?: number; keys: CamKey[] }) {
  const f = useCurrentFrame()
  let k0 = keys[0], k1 = keys[keys.length - 1]
  for (let i = 0; i < keys.length - 1; i++) if (f >= keys[i].f && f <= keys[i + 1].f) { k0 = keys[i]; k1 = keys[i + 1] }
  const t = k1.f === k0.f ? 1 : interpolate(f, [k0.f, k1.f], [0, 1], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp', easing: SOFT })
  const z = k0.z + (k1.z - k0.z) * t
  // keep the frame inside the footage: the centre can't come closer to an edge than half the view
  const cx = Math.min(1920 - 960 / z, Math.max(960 / z, k0.x + (k1.x - k0.x) * t))
  const cy = Math.min(1080 - 540 / z, Math.max(540 / z, k0.y + (k1.y - k0.y) * t))
  return (
    <AbsoluteFill style={{ background: T.bg, overflow: 'hidden' }}>
      <div style={{ position: 'absolute', width: 1920, height: 1080, transformOrigin: '0 0', transform: `translate(${960 - cx * z}px, ${540 - cy * z}px) scale(${z})` }}>
        <OffthreadVideo src={staticFile(src)} startFrom={startFrom} muted style={{ width: 1920, height: 1080 }} />
      </div>
    </AbsoluteFill>
  )
}

// ---------------------------------------------------------------- caption
// Narration: Geist 58px (Q11: ≥56px effective), bottom-left on a floor scrim, a coloured
// square that says what kind of beat this is (blueprint = the plan, amber = a person acts).
export function Caption({ text, dur, tone = 'plan', sub }: { text: string; dur: number; tone?: 'plan' | 'gate' | 'pass'; sub?: string }) {
  const f = useCurrentFrame()
  const out = ramp(f, dur - 10, dur, 1, 0, SOFT)
  const sq = ramp(f, 4, 18)
  const color = tone === 'gate' ? T.gate : tone === 'pass' ? T.pass : T.plan
  return (
    <AbsoluteFill style={{ pointerEvents: 'none', opacity: out }}>
      <div style={{ position: 'absolute', left: 0, right: 0, bottom: 0, height: 420, background: `linear-gradient(to top, ${T.bg} 0%, rgba(6,8,13,0.86) 40%, rgba(6,8,13,0) 100%)` }} />
      <div style={{ position: 'absolute', left: 120, bottom: sub ? 130 : 96, maxWidth: 1500, fontFamily: T.font, fontWeight: 500, fontSize: 58, lineHeight: 1.12, letterSpacing: '-0.03em', color: T.text1, textWrap: 'balance' as never }}>
        <span style={{ display: 'inline-block', width: 16, height: 16, borderRadius: 4, background: color, marginRight: 22, transform: `translateY(-6px) scale(${sq})`, boxShadow: `0 0 24px ${color}` }} />
        <Rise text={text} start={6} stagger={2} />
      </div>
      {sub ? <div style={{ position: 'absolute', left: 158, bottom: 82, fontFamily: T.mono, fontSize: 32, color: T.text2, opacity: ramp(f, 22, 38) }}>{sub}</div> : null}
    </AbsoluteFill>
  )
}

// ---------------------------------------------------------------- title card (a breath between features)
export function TitleCard({ text, accent, dur }: { text: string; accent?: string; dur: number }) {
  const f = useCurrentFrame()
  const out = ramp(f, dur - 8, dur, 1, 0, SOFT)
  return (
    <AbsoluteFill style={{ background: T.bg, opacity: out }}>
      <BlueprintGrid opacity={ramp(f, 0, 30) * 0.9} />
      <div style={{ position: 'absolute', inset: 0, background: `radial-gradient(60% 60% at 50% 50%, transparent 0, ${T.bg} 80%)` }} />
      <AbsoluteFill style={{ alignItems: 'center', justifyContent: 'center' }}>
        <div style={{ fontFamily: T.font, fontWeight: 500, fontSize: 104, letterSpacing: '-0.045em', lineHeight: 1.02, color: T.text1, textAlign: 'center', maxWidth: 1500 }}>
          <Rise text={text} start={4} stagger={3} />
          {accent ? <div style={{ color: T.text3 }}><Rise text={accent} start={14} stagger={3} /></div> : null}
        </div>
      </AbsoluteFill>
    </AbsoluteFill>
  )
}

// ---------------------------------------------------------------- opening: the mark draws, the gate lamp lights, the name lands
export function Intro({ dur }: { dur: number }) {
  const f = useCurrentFrame()
  const draw = ramp(f, 4, 40, 0, 1, SOFT)
  const lamp = ramp(f, 40, 50)
  const out = ramp(f, dur - 8, dur, 1, 0, SOFT)
  return (
    <AbsoluteFill style={{ background: T.bg, opacity: out }}>
      <BlueprintGrid opacity={ramp(f, 0, 40) * 0.55} />
      <div style={{ position: 'absolute', inset: 0, background: `radial-gradient(50% 55% at 50% 50%, transparent 0, ${T.bg} 85%)` }} />
      <AbsoluteFill style={{ alignItems: 'center', justifyContent: 'center', flexDirection: 'column', gap: 36 }}>
        <div style={{ transform: `scale(${1 + (1 - ramp(f, 4, 60)) * 0.06})` }}><Mark size={168} draw={draw} lamp={lamp} /></div>
        <div style={{ fontFamily: T.font, fontWeight: 600, fontSize: 96, letterSpacing: '-0.04em', color: T.text1 }}>
          <Rise text="Software Factory" start={36} stagger={4} dur={24} />
        </div>
        <div style={{ fontFamily: T.mono, fontSize: 34, color: T.text2, opacity: ramp(f, 56, 70), transform: `translateY(${(1 - ramp(f, 56, 72)) * 10}px)` }}>
          a Jira-driven team of AI agents
        </div>
      </AbsoluteFill>
    </AbsoluteFill>
  )
}

// ---------------------------------------------------------------- the hero line over the floor
export function HeroLine({ start }: { start: number }) {
  const f = useCurrentFrame()
  return (
    <AbsoluteFill style={{ pointerEvents: 'none' }}>
      <div style={{ position: 'absolute', left: 0, right: 0, bottom: 0, height: 520, background: `linear-gradient(to top, ${T.bg} 0%, rgba(6,8,13,0.8) 45%, rgba(6,8,13,0) 100%)`, opacity: ramp(f, start - 10, start + 10) }} />
      <div style={{ position: 'absolute', left: 120, bottom: 96, fontFamily: T.font, fontWeight: 500, fontSize: 132, lineHeight: 0.96, letterSpacing: '-0.05em' }}>
        <div style={{ color: T.text1 }}><Rise text="Tickets in." start={start} stagger={4} dur={26} /></div>
        <div style={{ color: T.text2 }}><Rise text="Reviewed PRs out." start={start + 14} stagger={4} dur={26} /></div>
      </div>
    </AbsoluteFill>
  )
}

// ---------------------------------------------------------------- closing: the Lead's report, then the name
const ROWS: [string, string, string, 'text' | 'pass'][] = [
  ['PM + TPM', '1', 'Spec approved, 6 criteria', 'text'],
  ['Lead', '1', 'plan.json, 3 subtasks', 'text'],
  ['Dev', '2', '+212 −18, 7 tests', 'text'],
  ['QA · E2E · Perf · Security', '2', 'All passing', 'pass'],
]
export function Report({ dur }: { dur: number }) {
  const f = useCurrentFrame()
  const inT = ramp(f, 0, 26)
  const out = ramp(f, dur - 10, dur, 1, 0, SOFT)
  const criteria = Math.round(ramp(f, 70, 96, 0, 6, SOFT))
  const lamp = 0.55 + 0.45 * ramp(f, 100, 112)
  return (
    <AbsoluteFill style={{ background: T.bg, opacity: out }}>
      <BlueprintGrid opacity={0.5} />
      <div style={{ position: 'absolute', inset: 0, background: `radial-gradient(55% 60% at 50% 50%, transparent 0, ${T.bg} 85%)` }} />
      <AbsoluteFill style={{ alignItems: 'center', justifyContent: 'center' }}>
        <div style={{ width: 1180, padding: 44, borderRadius: 24, background: T.surface, boxShadow: `inset 0 0 0 1.5px ${T.line}, 0 60px 120px -40px rgba(0,0,0,0.7)`, fontFamily: T.font, color: T.text1,
          opacity: inT, transform: `translateY(${(1 - inT) * 60}px) scale(${0.96 + inT * 0.04})` }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', paddingBottom: 22, borderBottom: `1px solid ${T.line}` }}>
            <span style={{ fontFamily: T.mono, fontSize: 30 }}>report.md</span>
            <span style={{ fontSize: 30, color: T.text2 }}>PR #214 · Add CSV export to the task list</span>
          </div>
          {ROWS.map(([who, att, res, tone], i) => {
            const t = ramp(f, 22 + i * 9, 42 + i * 9)
            return (
              <div key={who} style={{ display: 'grid', gridTemplateColumns: '1fr 120px 1fr', alignItems: 'baseline', padding: '22px 0', borderBottom: `1px solid ${T.lineFaint}`, fontSize: 34,
                opacity: t, transform: `translateX(${(1 - t) * -24}px)` }}>
                <span>{who}</span>
                <span style={{ textAlign: 'center', color: T.text2, fontVariantNumeric: 'tabular-nums' }}>{att}</span>
                <span style={{ textAlign: 'right', color: tone === 'pass' ? T.pass : T.text2 }}>{res}</span>
              </div>
            )
          })}
          <div style={{ display: 'flex', alignItems: 'center', gap: 28, marginTop: 30, fontSize: 36, opacity: ramp(f, 64, 80) }}>
            <span style={{ color: T.pass, fontVariantNumeric: 'tabular-nums' }}>{criteria} of 6 acceptance criteria passed</span>
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 14, color: T.gate, opacity: ramp(f, 96, 108) }}>
              <i style={{ width: 16, height: 16, borderRadius: 8, background: T.gate, boxShadow: `0 0 ${24 * lamp}px ${8 * lamp}px rgba(255,181,71,${0.5 * lamp})` }} />
              Waiting on a reviewer
            </span>
          </div>
        </div>
      </AbsoluteFill>
    </AbsoluteFill>
  )
}

export function Lockup() {
  const f = useCurrentFrame()
  const land = ramp(f, 0, 14, 0, 1, EASE)
  return (
    <AbsoluteFill style={{ background: T.bg }}>
      <BlueprintGrid opacity={0.35 + 0.25 * ramp(f, 0, 30)} />
      <div style={{ position: 'absolute', inset: 0, background: `radial-gradient(45% 50% at 50% 48%, rgba(143,176,255,${0.1 * land}) 0, ${T.bg} 80%)` }} />
      <AbsoluteFill style={{ alignItems: 'center', justifyContent: 'center', flexDirection: 'column', gap: 30 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 34, transform: `scale(${1.18 - 0.18 * land})`, opacity: land }}>
          <Mark size={128} />
          <span style={{ fontFamily: T.font, fontWeight: 600, fontSize: 112, letterSpacing: '-0.045em', color: T.text1 }}>Software Factory</span>
        </div>
        <div style={{ fontFamily: T.font, fontWeight: 500, fontSize: 52, letterSpacing: '-0.03em', color: T.text2, opacity: ramp(f, 16, 30), transform: `translateY(${(1 - ramp(f, 16, 34)) * 14}px)` }}>
          Tickets in. Reviewed PRs out.
        </div>
        <div style={{ fontFamily: T.mono, fontSize: 30, color: T.text3, opacity: ramp(f, 30, 44) }}>a proof of concept</div>
      </AbsoluteFill>
    </AbsoluteFill>
  )
}
