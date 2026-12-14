import React from "react";
import { AbsoluteFill, interpolate, useCurrentFrame } from "remotion";
import { b } from "../timeline";
import { C, SANS, GREENG, out, inOut } from "../look";
import { Void, Rise, Grad, Center, Glass, Pill, Check, lerp, titleStyle, subStyle, monoStyle, Reflect } from "../kit";

/* 12–15  Verify: five rings lock around the change, one per beat. */
const RINGS = ["Suites", "End-to-end", "Performance", "QA", "Security"];
export const Verify: React.FC = () => {
  const f = useCurrentFrame();
  const tilt = interpolate(f, [0, 166], [0, 14]);
  const scale = interpolate(f, [0, 166], [1.06, 0.96]);
  const R0 = 150, DR = 52;
  return (
    <Void glow={0.7} gx={32} gy={50}>
      <AbsoluteFill style={{ perspective: 1800 }}>
        <div style={{ position: "absolute", left: 620, top: 540, transform: `translate(-50%,-50%) rotateX(${tilt}deg) rotateY(${-tilt}deg) scale(${scale})` }}>
          <svg width={1000} height={1000} viewBox="-500 -500 1000 1000" style={{ position: "absolute", left: -500, top: -500, overflow: "visible" }}>
            <defs>
              <filter id="rg" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="7" /></filter>
            </defs>
            {RINGS.map((name, i) => {
              const r = R0 + i * DR;
              const at = b(i);
              const p = lerp(f, at, at + 12, 0, 1, out);
              const flash = interpolate(f, [at + 6, at + 10, at + 30], [0, 1, 0.35], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
              const circ = 2 * Math.PI * r;
              const rot = -90 + (1 - p) * -140;
              const col = p >= 1 ? C.green : "#ffffff";
                            return (
                <g key={name}>
                  <circle r={r} fill="none" stroke="rgba(255,255,255,0.07)" strokeWidth={2} />
                  <circle r={r} fill="none" stroke={col} strokeWidth={10} opacity={0.5 * flash} filter="url(#rg)" strokeDasharray={`${circ * p} ${circ}`} transform={`rotate(${rot})`} />
                  <circle r={r} fill="none" stroke={col} strokeWidth={3.5} strokeLinecap="round" strokeDasharray={`${circ * p} ${circ}`} transform={`rotate(${rot})`} />
                  <g opacity={lerp(f, at + 6, at + 16, 0, 1)}>
                    <text x={0} y={-r - 10} textAnchor="middle" stroke="#000" strokeWidth={8} paintOrder="stroke" fill={p >= 1 ? "#d2d2d7" : "#86868b"} fontFamily={SANS} fontWeight={500} fontSize={34} letterSpacing="-0.02em">{name}</text>
                  </g>
                </g>
              );
            })}
          </svg>
          {/* the change at the centre */}
          <div style={{ position: "absolute", left: -120, top: -120 }}>
            <Glass w={240} h={240} r={120}>
              <div style={{ display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", height: "100%", gap: 6 }}>
                <span style={monoStyle(22, "#a1a1a6")}>FACT-12</span>
                <span style={{ fontFamily: SANS, fontWeight: 600, fontSize: 34, color: C.white, letterSpacing: "-0.03em" }}>
                  <span style={{ color: C.green }}>+142</span> <span style={{ color: "#a1a1a6" }}>−8</span>
                </span>
              </div>
            </Glass>
          </div>
        </div>
      </AbsoluteFill>
      <div style={{ position: "absolute", left: 1180, top: 0, bottom: 0, display: "flex", flexDirection: "column", justifyContent: "center" }}>
        <Rise at={b(5)} dur={24}>
          <div style={{ ...titleStyle(124), lineHeight: 1.02 }}>Checked</div>
        </Rise>
        <Rise at={b(5) + 5} dur={24}>
          <div style={{ ...titleStyle(124), lineHeight: 1.08 }}><Grad bg={GREENG}>five ways.</Grad></div>
        </Rise>
        <Rise at={b(7)} dur={24}>
          <div style={{ ...subStyle(44), marginTop: 26, maxWidth: 620 }}>Before a person ever sees it.</div>
        </Rise>
      </div>
    </Void>
  );
};

/* 15–17  Sealed scenarios: tests the builder never sees. */
const SCEN = ["a project with 50,000 tasks", "a viewer who cannot export", "commas and quotes in titles"];
export const Sealed: React.FC = () => {
  const f = useCurrentFrame();
  const close = lerp(f, b(4), b(4) + 9, 0, 1, inOut);
  const push = interpolate(f, [0, 111], [1.0, 1.05]);
  return (
    <Void glow={0.6} gy={44}>
      <AbsoluteFill style={{ alignItems: "center", justifyContent: "center", perspective: 2000 }}>
        <div style={{ transform: `translateY(-80px) rotateX(10deg) scale(${push})`, position: "relative" }}>
          <Reflect gap={18} strength={0.14}>
            <Glass w={920} h={420} r={44} edge={1 + close * 0.6} sweep={lerp(f, b(4) + 4, b(6.5), 0, 1)}>
              {/* the scenarios drop in */}
              <div style={{ position: "absolute", left: 60, right: 60, top: 54, display: "flex", flexDirection: "column", gap: 18 }}>
                {SCEN.map((s, i) => {
                  const at = b(i * 1.2);
                  const p = lerp(f, at, at + 14, 0, 1, out);
                  return (
                    <div key={s} style={{ opacity: p, transform: `translateY(${(1 - p) * -60}px)`, height: 70, borderRadius: 20, background: "rgba(255,255,255,0.07)", boxShadow: "inset 0 0 0 1px rgba(255,255,255,0.1)", display: "flex", alignItems: "center", gap: 18, padding: "0 26px" }}>
                      <span style={monoStyle(22, "#86868b")}>scenario</span>
                      <span style={{ fontFamily: SANS, fontSize: 30, color: C.white, letterSpacing: "-0.02em" }}>{s}</span>
                    </div>
                  );
                })}
              </div>
              {/* the lid */}
              <div style={{ position: "absolute", inset: 0, transform: `translateY(${(1 - close) * -100}%)`, background: "linear-gradient(170deg, #3a3a3c 0%, #1c1c1e 60%, #111 100%)", boxShadow: "inset 0 1px 0 rgba(255,255,255,0.35)", display: "flex", alignItems: "center", justifyContent: "center", gap: 22 }}>
                <svg width={64} height={64} viewBox="0 0 48 48" fill="none" stroke="#f5f5f7" strokeWidth={2.8} strokeLinecap="round" strokeLinejoin="round">
                  <rect x="11" y="21" width="26" height="19" rx="4" />
                  <path d={`M17 21v-5a7 7 0 0 1 14 0v5`} />
                </svg>
                <span style={{ fontFamily: SANS, fontWeight: 600, fontSize: 52, letterSpacing: "-0.04em", color: C.white }}>Sealed</span>
              </div>
            </Glass>
          </Reflect>
        </div>
      </AbsoluteFill>
      <Center y={370}>
        <Rise at={b(4.5)} dur={24}>
          <div style={titleStyle(84)}>Plus tests it never sees.</div>
        </Rise>
      </Center>
    </Void>
  );
};

/* 17–20  The pull request lands. Ready for review. */
const CHECKS: [string, string][] = [
  ["Tests", "48 passed"],
  ["End-to-end", "6 flows"],
  ["Performance", "within 2% of main"],
  ["QA", "5 of 5 criteria met"],
  ["Security", "no findings"],
];
export const PullRequest: React.FC = () => {
  const f = useCurrentFrame();
  const land = lerp(f, 0, 22, 0, 1, out);
  const fade = lerp(f, b(10), b(11.6), 1, 0, inOut);
  const drift = interpolate(f, [0, 166], [0, -30]);
  return (
    <Void glow={0.75 * fade} gy={46} tint="48,209,88">
      <AbsoluteFill style={{ alignItems: "center", justifyContent: "center", perspective: 2000, opacity: fade }}>
        <div style={{ transform: `translateY(${-10 + (1 - land) * -420 + drift}px) rotateX(${(1 - land) * 30 + 6}deg)`, opacity: land }}>
          <Glass w={1080} h={560} r={44} sweep={lerp(f, 14, 60, 0, 1)}>
            <div style={{ padding: "52px 64px" }}>
              <div style={{ display: "flex", alignItems: "center", gap: 18 }}>
                <svg width={40} height={40} viewBox="0 0 48 48" fill="none" stroke={C.green} strokeWidth={3} strokeLinecap="round"><circle cx="14" cy="12" r="5" /><circle cx="14" cy="38" r="5" /><circle cx="34" cy="38" r="5" /><path d="M14 17v16M34 33V20a6 6 0 0 0-6-6h-6" /></svg>
                <span style={monoStyle(24, "#a1a1a6")}>#128 · factory/FACT-12 → main</span>
              </div>
              <div style={{ fontFamily: SANS, fontWeight: 600, fontSize: 54, letterSpacing: "-0.035em", color: C.white, marginTop: 22 }}>Export a project’s tasks as CSV</div>
              <div style={{ marginTop: 34, display: "flex", flexDirection: "column", gap: 16 }}>
                {CHECKS.map(([k, v], i) => {
                  const at = 18 + i * 6;
                  const p = lerp(f, at, at + 10, 0, 1);
                  return (
                    <div key={k} style={{ display: "flex", alignItems: "center", gap: 20, opacity: 0.25 + 0.75 * p }}>
                      <Check size={34} p={p} />
                      <span style={{ fontFamily: SANS, fontWeight: 500, fontSize: 30, color: C.white, width: 230, letterSpacing: "-0.02em" }}>{k}</span>
                      <span style={{ fontFamily: SANS, fontSize: 30, color: C.grey, letterSpacing: "-0.015em" }}>{v}</span>
                    </div>
                  );
                })}
              </div>
            </div>
            <div style={{ position: "absolute", right: 56, top: 52, opacity: lerp(f, b(4), b(4) + 10, 0, 1), transform: `scale(${0.9 + 0.1 * lerp(f, b(4), b(4) + 14, 0, 1)})` }}>
              <Pill size={26} color="#30d158" bg="rgba(48,209,88,0.14)">Ready for review</Pill>
            </div>
          </Glass>
        </div>
      </AbsoluteFill>
      <Center y={390} style={{ opacity: fade }}>
        <Rise at={b(5)} dur={24}>
          <div style={titleStyle(76)}>A pull request, <span style={{ color: "#a1a1a6" }}>ready for you.</span></div>
        </Rise>
      </Center>
    </Void>
  );
};
