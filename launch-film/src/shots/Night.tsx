// S9 theme-switch-moves A (demos/interaction/theme-switch-moves/ThemeSweepToggle.tsx): the real Day and Night
// captures share one camera; a 15° edge sweeps from the toggle across the page and leaves Night behind it.
// Causality: the edge starts at the toggle ~6f after the press; the camera is already pulling out, so both
// themes share the frame mid-sweep. Used once (a feature beat, not a transition).
import { AbsoluteFill, useCurrentFrame, Easing, interpolate } from 'remotion'
import { PageCam, type CamKey } from '../lib/PageCam'
import { T, ramp } from '../look'
import { ClickRipple, Cutout, LAYOUT, Pointer, type Box } from '../parts'

const T15 = Math.tan((15 * Math.PI) / 180)
export const Night: React.FC<{ dur: number }> = ({ dur }) => {
  const f = useCurrentFrame()
  const tg = LAYOUT.toggle as Box
  const moon = { x: tg.x + tg.w / 2, y: tg.y + tg.h / 2 }
  const PRESS = 20, SW0 = 26, SW1 = 90
  const keys: CamKey[] = [{ frame: 0, cx: 1440, cy: 180, zoom: 2 }, { frame: SW0, cx: 1440, cy: 180, zoom: 2 }, { frame: SW0 + 30, cx: 960, cy: 540, zoom: 1 }]
  const ease = Easing.bezier(0.45, 0, 0.2, 1)
  // the edge's x at the vertical middle of the frame, in screen space
  const p = interpolate(f, [SW0, SW1], [1990, -520], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp', easing: Easing.bezier(0.55, 0.05, 0.35, 1) })
  const clip = f < SW0 ? 'polygon(0 0, 0 0, 0 0)' : f >= SW1 ? 'none' : `polygon(${p - 540 * T15}px -10px, 2000px -10px, 2000px 1090px, ${p + 540 * T15}px 1090px)`
  const edgeO = ramp(f, SW0, SW0 + 3) * (1 - ramp(f, SW1 - 8, SW1))
  // pointer: comes in from below-left onto the moon, presses, then leaves
  const camZ = 2, toScreen = (x: number, y: number) => ({ x: 960 + (x - 1440) * camZ, y: 540 + (y - 180) * camZ })
  const sm = toScreen(moon.x, moon.y)
  const pin = ramp(f, 0, PRESS - 2, 0, 1, Easing.bezier(0.25, 0.1, 0.25, 1)), away = ramp(f, PRESS + 6, PRESS + 18)
  const ptr = { x: interpolate(pin, [0, 1], [sm.x - 300, sm.x]) - away * 200, y: interpolate(pin, [0, 1], [sm.y + 260, sm.y]) + away * 260 }
  return (
    <AbsoluteFill>
      <PageCam src="textures/line-day.png" pageH={LAYOUT['line-day'].pageH} keys={keys} ease={ease}>
        <Cutout src="toggle-day-4x" box={tg} />
      </PageCam>
      <AbsoluteFill style={{ clipPath: clip }}>
        <PageCam src="textures/line-night.png" pageH={LAYOUT['line-night'].pageH} keys={keys} ease={ease}>
          <Cutout src="toggle-night-4x" box={tg} />
        </PageCam>
      </AbsoluteFill>
      {edgeO > 0 && (
        <svg width={1920} height={1080} style={{ position: 'absolute', inset: 0, opacity: edgeO }}>
          <line x1={p - 540 * T15 - 0} y1={0} x2={p + 540 * T15} y2={1080} stroke={T.stageInk} strokeWidth={2} />
          <line x1={p - 540 * T15 + 6} y1={0} x2={p + 540 * T15 + 6} y2={1080} stroke={T.ink} strokeWidth={10} opacity={0.12} />
        </svg>
      )}
      {f < PRESS + 18 && <ClickRipple x={sm.x} y={sm.y} at={PRESS} scale={1.2} />}
      {f < PRESS + 18 && <Pointer x={ptr.x} y={ptr.y} press={f >= PRESS && f < PRESS + 5 ? 1 : 0} scale={1.5} />}
    </AbsoluteFill>
  )
}
