import React from "react";
import { AbsoluteFill, interpolate, useCurrentFrame } from "remotion";
import { K, SANS, MONO, ease, inOut } from "./look";

const cl = { extrapolateLeft: "clamp", extrapolateRight: "clamp" } as const;
export const lerp = (f: number, a: number, b: number, x: number, y: number, e = ease) =>
  interpolate(f, [a, b], [x, y], { ...cl, easing: e });

/** Near-black stage with a faint lit haze, the console's dark world. */
export const Stage: React.FC<{ children?: React.ReactNode; haze?: number; hx?: number; hy?: number }> = ({ children, haze = 1, hx = 50, hy = 35 }) => (
  <AbsoluteFill style={{ overflow: "hidden", fontFamily: SANS, color: K.ink }}>
    <AbsoluteFill style={{ background: `radial-gradient(70% 60% at ${hx}% ${hy}%, rgba(242,241,239,${0.06 * haze}) 0%, rgba(242,241,239,0) 70%)` }} />
    {children}
  </AbsoluteFill>
);

/** Rise into place out of a soft blur; optional exit. */
export const Rise: React.FC<{ at: number; dur?: number; outAt?: number; outDur?: number; y?: number; blur?: number; style?: React.CSSProperties; children: React.ReactNode }> = ({
  at, dur = 18, outAt, outDur = 10, y = 24, blur = 10, style, children,
}) => {
  const f = useCurrentFrame();
  const p = lerp(f, at, at + dur, 0, 1);
  let o = lerp(f, at, at + dur * 0.7, 0, 1, inOut);
  let bl = (1 - p) * blur;
  let ty = (1 - p) * y;
  if (outAt !== undefined && f >= outAt) {
    const q = lerp(f, outAt, outAt + outDur, 0, 1, inOut);
    o *= 1 - q; bl += q * 8; ty -= q * 10;
  }
  return <div style={{ opacity: o, filter: bl > 0.05 ? `blur(${bl}px)` : undefined, transform: `translateY(${ty}px)`, ...style }}>{children}</div>;
};

/**
 * The super: one line of large type (about 9% of frame height), sentence case, no full stop.
 * Never more than one on screen. Sits low, on a soft scrim, so the picture stays clear above it.
 */
export const Super: React.FC<{ at: number; outAt?: number; text: React.ReactNode; small?: React.ReactNode; smallAt?: number; y?: number; size?: number; scrim?: boolean; color?: string }> = ({
  at, outAt, text, small, smallAt, y = 0, size = 92, scrim = true, color = K.ink,
}) => {
  const f = useCurrentFrame();
  const o = lerp(f, at, at + 12, 0, 1) * (outAt !== undefined ? lerp(f, outAt, outAt + 10, 1, 0) : 1);
  return (
    <AbsoluteFill style={{ justifyContent: "flex-end", alignItems: "center", paddingBottom: 92 - y, pointerEvents: "none" }}>
      {scrim && <AbsoluteFill style={{ background: "linear-gradient(to top, rgba(10,10,9,0.92) 0%, rgba(10,10,9,0.7) 26%, rgba(10,10,9,0) 46%)", opacity: o }} />}
      <div style={{ position: "relative", textAlign: "center", maxWidth: 1700 }}>
        <Rise at={at} outAt={outAt}>
          <div style={{ fontFamily: SANS, fontWeight: 600, fontSize: size, letterSpacing: "-0.04em", lineHeight: 1.04, color }}>{text}</div>
        </Rise>
        {small && (
          <Rise at={smallAt ?? at + 20} outAt={outAt}>
            <div style={{ fontFamily: SANS, fontWeight: 500, fontSize: 56, letterSpacing: "-0.025em", color: K.ink2, marginTop: 18 }}>{small}</div>
          </Rise>
        )}
      </div>
    </AbsoluteFill>
  );
};

/** A console surface: a quiet panel with a hairline edge. */
export const Panel: React.FC<{ w: number; h?: number; pad?: number; style?: React.CSSProperties; children?: React.ReactNode; lit?: number }> = ({ w, h, pad = 40, style, children, lit = 0 }) => (
  <div
    style={{
      width: w, height: h, boxSizing: "border-box", padding: pad, borderRadius: 20, background: K.surface,
      boxShadow: `inset 0 0 0 1px ${K.hair2}, inset 0 1px 0 rgba(255,255,255,0.06), 0 40px 90px -30px rgba(0,0,0,0.85)${lit ? `, 0 0 0 1px rgba(99,204,143,${0.5 * lit})` : ""}`,
      fontFamily: SANS, color: K.ink, ...style,
    }}
  >
    {children}
  </div>
);

export const Mono: React.FC<{ size?: number; color?: string; children: React.ReactNode; style?: React.CSSProperties }> = ({ size = 22, color = K.muted, children, style }) => (
  <span style={{ fontFamily: MONO, fontSize: size, color, letterSpacing: 0, ...style }}>{children}</span>
);

export const Chip: React.FC<{ children: React.ReactNode; tone?: "plain" | "person" | "pass" | "fail"; size?: number }> = ({ children, tone = "plain", size = 22 }) => {
  const c = { plain: [K.ink2, "rgba(242,241,239,0.06)", K.hair2], person: [K.personText, K.personSoft, "rgba(242,106,36,0.5)"], pass: [K.pass, "rgba(99,204,143,0.1)", "rgba(99,204,143,0.4)"], fail: [K.fail, "rgba(242,112,111,0.1)", "rgba(242,112,111,0.45)"] }[tone];
  return (
    <span style={{ fontFamily: MONO, fontSize: size, color: c[0], background: c[1], boxShadow: `inset 0 0 0 1px ${c[2]}`, borderRadius: 8, padding: `${size * 0.22}px ${size * 0.55}px`, whiteSpace: "nowrap" }}>{children}</span>
  );
};

/** A person is amber; the factory is ink. */
export const Avatar: React.FC<{ who: string; person?: boolean; size?: number }> = ({ who, person = true, size = 44 }) => (
  <div style={{ width: size, height: size, borderRadius: size, flex: "none", display: "flex", alignItems: "center", justifyContent: "center", background: person ? K.person : K.surface2, boxShadow: person ? "none" : `inset 0 0 0 1px ${K.hair2}`, color: person ? "#1a0d05" : K.ink, fontFamily: SANS, fontWeight: 600, fontSize: size * 0.42 }}>
    {who}
  </div>
);

/** The through-line: one green dot, the same size and colour in every shot. */
export const DOT = 22;
export const Dot: React.FC<{ x: number; y: number; o?: number; size?: number }> = ({ x, y, o = 1, size = DOT }) => (
  <div style={{ position: "absolute", left: x - size / 2, top: y - size / 2, width: size, height: size, borderRadius: size, background: K.pass, opacity: o, boxShadow: `0 0 ${size}px rgba(99,204,143,0.75), 0 0 ${size * 3}px rgba(99,204,143,0.3)` }} />
);

export const Check: React.FC<{ p?: number; size?: number; color?: string }> = ({ p = 1, size = 34, color = K.pass }) => (
  <svg width={size} height={size} viewBox="0 0 40 40" style={{ flex: "none" }}>
    <circle cx="20" cy="20" r="18" fill="none" stroke={color} strokeWidth="2" opacity={0.35 + 0.65 * p} />
    <path d="M12 20.5l5.2 5.2L28.5 14" fill="none" stroke={color} strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" strokeDasharray="26" strokeDashoffset={26 * (1 - p)} />
  </svg>
);
export const Cross: React.FC<{ size?: number }> = ({ size = 34 }) => (
  <svg width={size} height={size} viewBox="0 0 40 40" style={{ flex: "none" }}>
    <circle cx="20" cy="20" r="18" fill="rgba(242,112,111,0.12)" stroke={K.fail} strokeWidth="2" />
    <path d="M14 14l12 12M26 14L14 26" stroke={K.fail} strokeWidth="3" strokeLinecap="round" />
  </svg>
);
export const Lock: React.FC<{ size?: number; color?: string }> = ({ size = 34, color = K.ink }) => (
  <svg width={size} height={size} viewBox="0 0 48 48" fill="none" stroke={color} strokeWidth={3} strokeLinecap="round" strokeLinejoin="round" style={{ flex: "none" }}>
    <rect x="11" y="21" width="26" height="19" rx="4" /><path d="M17 21v-5a7 7 0 0 1 14 0v5" />
  </svg>
);

/** The person's pointer: amber, because a person acts. */
export const Cursor: React.FC<{ x: number; y: number; o?: number; press?: number }> = ({ x, y, o = 1, press = 0 }) => (
  <svg width={46} height={46} viewBox="0 0 24 24" style={{ position: "absolute", left: x, top: y, opacity: o, transform: `scale(${1 - press * 0.14})`, transformOrigin: "10% 10%", filter: "drop-shadow(0 6px 12px rgba(0,0,0,0.7))" }}>
    <path d="M4 2l15 9.5-6.5 1.5L16 20l-2.8 1.3-3.4-7L4 18z" fill={K.person} stroke="#1a0d05" strokeWidth={1.1} strokeLinejoin="round" />
  </svg>
);

/** The console's own mark (console-web App.tsx). */
export const Mark: React.FC<{ size?: number; ink?: string; draw?: number }> = ({ size = 120, ink = K.ink, draw = 1 }) => (
  <svg width={size} height={size} viewBox="0 0 20 20">
    <path d="M2 14h4.5L10 6l3.5 8H18" fill="none" stroke={ink} strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" pathLength={1} strokeDasharray="1" strokeDashoffset={1 - draw} />
    <circle cx="10" cy="5.5" r={2.4 * Math.min(1, draw * 1.4)} fill={K.person} />
  </svg>
);

/** Slow camera: a 3D tilt plus a push, applied to a whole picture. */
export const Cam: React.FC<{ rx?: number; ry?: number; s?: number; x?: number; y?: number; children: React.ReactNode; origin?: string }> = ({ rx = 0, ry = 0, s = 1, x = 0, y = 0, children, origin = "50% 50%" }) => (
  <AbsoluteFill style={{ perspective: 2200 }}>
    <AbsoluteFill style={{ transform: `translate(${x}px, ${y}px) rotateX(${rx}deg) rotateY(${ry}deg) scale(${s})`, transformOrigin: origin }}>{children}</AbsoluteFill>
  </AbsoluteFill>
);

/** Type out a string by frame. */
export const typed = (s: string, f: number, at: number, cps = 1.6) => s.slice(0, Math.max(0, Math.floor((f - at) * cps)));

export { K, SANS, MONO, ease, inOut, cl };
