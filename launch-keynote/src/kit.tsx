import React from "react";
import { AbsoluteFill, interpolate, useCurrentFrame } from "remotion";
import { C, SANS, MONO, out, inOut, SILVER } from "./look";

const clamp = { extrapolateLeft: "clamp", extrapolateRight: "clamp" } as const;
export const lerp = (f: number, a: number, b: number, x: number, y: number, ease = out) =>
  interpolate(f, [a, b], [x, y], { ...clamp, easing: ease });

/** True-black void with an optional soft pool of light. */
export const Void: React.FC<{ glow?: number; gx?: number; gy?: number; tint?: string; children?: React.ReactNode }> = ({
  glow = 0, gx = 50, gy = 55, tint = "255,255,255", children,
}) => (
  <AbsoluteFill style={{ overflow: "hidden" }}>
    {glow > 0 && (
      <AbsoluteFill
        style={{ background: `radial-gradient(60% 55% at ${gx}% ${gy}%, rgba(${tint},${0.11 * glow}) 0%, rgba(${tint},${0.035 * glow}) 40%, rgba(0,0,0,0) 72%)` }}
      />
    )}
    {children}
  </AbsoluteFill>
);

/** Rise out of a blur. Blur and opacity live on this wrapper so gradient text inside stays clean. */
export const Rise: React.FC<{
  at: number; dur?: number; outAt?: number; outDur?: number; y?: number; blur?: number; scale?: number;
  style?: React.CSSProperties; children: React.ReactNode;
}> = ({ at, dur = 22, outAt, outDur = 12, y = 36, blur = 16, scale = 1, style, children }) => {
  const f = useCurrentFrame();
  let p = lerp(f, at, at + dur, 0, 1);
  let o = lerp(f, at, at + dur * 0.7, 0, 1, inOut);
  let bl = (1 - p) * blur;
  let ty = (1 - p) * y;
  if (outAt !== undefined && f >= outAt) {
    const q = lerp(f, outAt, outAt + outDur, 0, 1, inOut);
    o *= 1 - q;
    bl += q * 10;
    ty -= q * 14;
  }
  const s = scale + (1 - scale) * p;
  return (
    <div style={{ opacity: o, filter: bl > 0.05 ? `blur(${bl}px)` : undefined, transform: `translateY(${ty}px) scale(${s})`, ...style }}>
      {children}
    </div>
  );
};

/** Gradient-filled text. Never put a filter on this element; animate a wrapper instead. */
export const Grad: React.FC<{ bg?: string; children: React.ReactNode; style?: React.CSSProperties }> = ({ bg = SILVER, children, style }) => (
  <span style={{ background: bg, WebkitBackgroundClip: "text", backgroundClip: "text", color: "transparent", WebkitTextFillColor: "transparent", paddingBottom: "0.12em", ...style }}>
    {children}
  </span>
);

export const titleStyle = (size = 180): React.CSSProperties => ({
  fontFamily: SANS, fontWeight: 600, fontSize: size, letterSpacing: "-0.05em", lineHeight: 1.02, color: C.white, whiteSpace: "nowrap",
});
export const subStyle = (size = 58): React.CSSProperties => ({
  fontFamily: SANS, fontWeight: 500, fontSize: size, letterSpacing: "-0.025em", lineHeight: 1.18, color: C.grey,
});
export const monoStyle = (size = 26, color = C.grey): React.CSSProperties => ({
  fontFamily: MONO, fontWeight: 400, fontSize: size, letterSpacing: "0", color,
});

/** Centered type block. */
export const Center: React.FC<{ y?: number; children: React.ReactNode; style?: React.CSSProperties }> = ({ y = 0, children, style }) => (
  <AbsoluteFill style={{ alignItems: "center", justifyContent: "center", textAlign: "center", transform: `translateY(${y}px)`, ...style }}>
    {children}
  </AbsoluteFill>
);

/** A line of words that rise one after another. */
export const Words: React.FC<{ text: string; at: number; step?: number; style?: React.CSSProperties; outAt?: number; bg?: string; gradWords?: number[] }> = ({
  text, at, step = 4, style, outAt, bg, gradWords,
}) => {
  const ws = text.split(" ");
  return (
    <div style={{ display: "flex", gap: "0.24em", justifyContent: "center", ...style }}>
      {ws.map((w, i) => (
        <Rise key={i} at={at + i * step} outAt={outAt} y={28} blur={14}>
          {bg && (!gradWords || gradWords.includes(i)) ? <Grad bg={bg}>{w}</Grad> : w}
        </Rise>
      ))}
    </div>
  );
};

/**
 * Lit glass: no backdrop-filter (nothing behind it on a black void, and slow headless).
 * Layered frost, a 1px lit edge, an inner top highlight and a moving specular band.
 */
export const Glass: React.FC<{
  w: number; h: number; r?: number; sweep?: number; tint?: string; edge?: number; style?: React.CSSProperties; children?: React.ReactNode;
}> = ({ w, h, r = 36, sweep = -1, tint = "255,255,255", edge = 1, style, children }) => (
  <div
    style={{
      position: "relative", width: w, height: h, borderRadius: r, overflow: "hidden",
      background: `linear-gradient(160deg, rgba(${tint},0.16) 0%, rgba(${tint},0.06) 38%, rgba(${tint},0.035) 70%, rgba(${tint},0.08) 100%)`,
      boxShadow: `inset 0 1px 0 rgba(255,255,255,${0.34 * edge}), inset 0 0 0 1px rgba(255,255,255,${0.12 * edge}), inset 0 -40px 80px rgba(0,0,0,0.25), 0 40px 120px rgba(0,0,0,0.6)`,
      ...style,
    }}
  >
    {/* top sheen */}
    <div style={{ position: "absolute", inset: 0, background: "linear-gradient(180deg, rgba(255,255,255,0.10) 0%, rgba(255,255,255,0) 30%)" }} />
    {/* specular band */}
    {sweep > -1 && sweep < 2 && (
      <div
        style={{
          position: "absolute", top: -h * 0.5, bottom: -h * 0.5, width: Math.max(160, w * 0.28), left: interpolate(sweep, [0, 1], [-w * 0.5, w * 1.2]),
          transform: "rotate(18deg)",
          background: "linear-gradient(90deg, rgba(255,255,255,0) 0%, rgba(255,255,255,0.16) 45%, rgba(255,255,255,0.28) 50%, rgba(255,255,255,0.16) 55%, rgba(255,255,255,0) 100%)",
        }}
      />
    )}
    <div style={{ position: "relative", width: "100%", height: "100%" }}>{children}</div>
  </div>
);

/** A soft mirror of its children on the floor below. */
export const Reflect: React.FC<{ children: React.ReactNode; gap?: number; strength?: number }> = ({ children, gap = 10, strength = 0.22 }) => (
  <div style={{ position: "relative" }}>
    {children}
    <div
      style={{
        position: "absolute", left: 0, right: 0, top: `calc(100% + ${gap}px)`, transform: "scaleY(-1)", opacity: strength, pointerEvents: "none",
        WebkitMaskImage: "linear-gradient(to top, rgba(0,0,0,0.9) 0%, rgba(0,0,0,0) 38%)", maskImage: "linear-gradient(to top, rgba(0,0,0,0.9) 0%, rgba(0,0,0,0) 38%)",
      }}
    >
      {children}
    </div>
  </div>
);

/** Software Factory mark: a lit tile with the line running through it, three stations, the last one landing. */
export const Mark: React.FC<{ size?: number; draw?: number; glow?: number }> = ({ size = 160, draw = 1, glow = 1 }) => {
  const s = size;
  return (
    <div style={{ position: "relative", width: s, height: s }}>
      <div
        style={{
          position: "absolute", inset: 0, borderRadius: s * 0.27,
          background: "linear-gradient(155deg, #2c2c2e 0%, #121214 55%, #1c1c1e 100%)",
          boxShadow: `inset 0 1px 0 rgba(255,255,255,0.4), inset 0 0 0 1px rgba(255,255,255,0.12), 0 ${s * 0.18}px ${s * 0.5}px rgba(0,0,0,0.7), 0 0 ${s * 0.6 * glow}px rgba(255,140,60,${0.18 * glow})`,
        }}
      />
      <svg width={s} height={s} viewBox="0 0 100 100" style={{ position: "absolute", inset: 0 }}>
        <defs>
          <linearGradient id="mk" gradientUnits="userSpaceOnUse" x1="18" y1="50" x2="82" y2="50">
            <stop offset="0" stopColor="#f5f5f7" stopOpacity="0.55" />
            <stop offset="0.7" stopColor="#ffffff" />
            <stop offset="1" stopColor="#ff9f0a" />
          </linearGradient>
        </defs>
        <line x1="18" y1="50" x2={18 + 64 * draw} y2="50" stroke="url(#mk)" strokeWidth="4" strokeLinecap="round" />
        <circle cx="30" cy="50" r={draw > 0.15 ? 5 : 0} fill="#f5f5f7" />
        <circle cx="50" cy="50" r={draw > 0.45 ? 5 : 0} fill="#f5f5f7" />
        <circle cx="76" cy="50" r={draw > 0.85 ? 9 : 0} fill="#ff9f0a" />
        <circle cx="76" cy="50" r={draw > 0.85 ? 4 : 0} fill="#1c1c1e" />
      </svg>
    </div>
  );
};

/** Small label pill used on glass. */
export const Pill: React.FC<{ children: React.ReactNode; color?: string; bg?: string; size?: number }> = ({ children, color = C.white, bg = "rgba(255,255,255,0.1)", size = 22 }) => (
  <span style={{ fontFamily: SANS, fontWeight: 500, fontSize: size, color, background: bg, borderRadius: 999, padding: `${size * 0.28}px ${size * 0.7}px`, letterSpacing: "-0.01em", whiteSpace: "nowrap" }}>
    {children}
  </span>
);

/** A green check in a disc. */
export const Check: React.FC<{ size?: number; p?: number; color?: string }> = ({ size = 40, p = 1, color = C.green }) => (
  <svg width={size} height={size} viewBox="0 0 40 40">
    <circle cx="20" cy="20" r="19" fill={color} opacity={0.18 * p} />
    <circle cx="20" cy="20" r="19" fill="none" stroke={color} strokeWidth="1.5" opacity={p} />
    <path d="M12 20.5l5.2 5.2L28.5 14" fill="none" stroke={color} strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" strokeDasharray="26" strokeDashoffset={26 * (1 - p)} />
  </svg>
);

export const Avatar: React.FC<{ letter: string; size?: number; person?: boolean }> = ({ letter, size = 44, person = true }) => (
  <div
    style={{
      width: size, height: size, borderRadius: size, display: "flex", alignItems: "center", justifyContent: "center",
      background: person ? "linear-gradient(135deg, #ffb340, #ff375f)" : "linear-gradient(135deg, #e5e5ea, #8e8e93)",
      color: person ? "#fff" : "#1c1c1e", fontFamily: SANS, fontWeight: 600, fontSize: size * 0.46,
    }}
  >
    {letter}
  </div>
);

/** Scene-level fade to black, from frame a to b. */
export const useFadeOut = (a: number, b: number) => {
  const f = useCurrentFrame();
  return lerp(f, a, b, 1, 0, inOut);
};

export { clamp, MONO };
