import React from "react";
import { AbsoluteFill, interpolate, useCurrentFrame } from "remotion";
import { b } from "../timeline";
import { C, SANS, MONO, YOU, out, inOut, soft, rnd } from "../look";
import { Void, Rise, Grad, Center, Glass, Reflect, Mark, Pill, Avatar, Check, lerp, titleStyle, subStyle, monoStyle, Words } from "../kit";

/* ------------------------------------------------------------------ */
/* The ticket card: the film's first object.                           */
/* ------------------------------------------------------------------ */
export const TicketCard: React.FC<{ sweep?: number }> = ({ sweep = -1 }) => (
  <Glass w={860} h={440} r={40} sweep={sweep}>
    <div style={{ padding: "48px 56px", display: "flex", flexDirection: "column", height: "100%", boxSizing: "border-box" }}>
      <div style={{ display: "flex", alignItems: "center", gap: 16 }}>
        <span style={monoStyle(24, "#a1a1a6")}>FACT-12</span>
        <Pill size={20} color="#d2d2d7">Feature</Pill>
      </div>
      <div style={{ fontFamily: SANS, fontWeight: 600, fontSize: 56, letterSpacing: "-0.035em", color: C.white, marginTop: 26, lineHeight: 1.08 }}>
        Export a project’s tasks as CSV
      </div>
      <div style={{ fontFamily: SANS, fontWeight: 400, fontSize: 28, color: C.grey, marginTop: 18, lineHeight: 1.35, letterSpacing: "-0.01em" }}>
        Owners want every task in a spreadsheet, with its status and assignee.
      </div>
      <div style={{ flex: 1 }} />
      <div style={{ display: "flex", alignItems: "center", gap: 16 }}>
        <Avatar letter="A" size={46} />
        <span style={{ fontFamily: SANS, fontWeight: 500, fontSize: 26, color: C.white }}>alice</span>
        <span style={{ fontFamily: SANS, fontSize: 24, color: C.grey }}>wrote this ticket</span>
      </div>
    </div>
  </Glass>
);

/* 0–2  Cold open: a sweep of light finds the ticket in the dark. */
export const ColdOpen: React.FC = () => {
  const f = useCurrentFrame();
  const lit = lerp(f, 0, 40, 0, 1, soft);
  const ry = interpolate(f, [0, 111], [-26, -14]);
  const rx = interpolate(f, [0, 111], [10, 6]);
  const z = interpolate(f, [0, 111], [-260, -120]);
  return (
    <Void glow={lit * 0.9} gy={42}>
      <AbsoluteFill style={{ alignItems: "center", justifyContent: "center", perspective: 1800 }}>
        <div style={{ transform: `translateY(-70px) translateZ(${z}px) rotateX(${rx}deg) rotateY(${ry}deg)`, opacity: lit, filter: `brightness(${0.4 + 0.6 * lit})` }}>
          <Reflect gap={24} strength={0.16}>
            <TicketCard sweep={interpolate(f, [8, 70], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp" })} />
          </Reflect>
        </div>
      </AbsoluteFill>
      <Center y={400}>
        <Rise at={b(3)} dur={26}>
          <div style={{ ...titleStyle(76), letterSpacing: "-0.04em" }}>It starts with a ticket.</div>
        </Rise>
      </Center>
    </Void>
  );
};

/* 2–4  You step back: the card lies down and a line of light shoots away from it. */
export const StepBack: React.FC = () => {
  const f = useCurrentFrame();
  const t = lerp(f, b(1), b(5), 0, 1, inOut);
  const rx = interpolate(t, [0, 1], [6, 72]);
  const ry = interpolate(t, [0, 1], [-14, 0]);
  const z = interpolate(t, [0, 1], [-120, -900]);
  const y = interpolate(t, [0, 1], [-70, 330]);
  const shoot = lerp(f, b(4.5), b(6.5), 0, 1, out);
  const headY = interpolate(shoot, [0, 1], [700, 520]);
  return (
    <Void glow={1 - 0.4 * t} gy={interpolate(t, [0, 1], [42, 80])}>
      <AbsoluteFill style={{ alignItems: "center", justifyContent: "center", perspective: 1800 }}>
        <div style={{ transform: `translateY(${y}px) translateZ(${z}px) rotateX(${rx}deg) rotateY(${ry}deg)` }}>
          <TicketCard />
        </div>
      </AbsoluteFill>
      {/* the line of light, from the card to the horizon */}
      <svg width={1920} height={1080} style={{ position: "absolute", inset: 0 }}>
        <defs>
          <linearGradient id="beam" gradientUnits="userSpaceOnUse" x1="960" y1="700" x2="960" y2="520">
            <stop offset="0" stopColor="#fff" stopOpacity="0.1" />
            <stop offset="1" stopColor="#fff" stopOpacity="1" />
          </linearGradient>
          <filter id="gl" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="6" /></filter>
        </defs>
        {shoot > 0 && (
          <g>
            <line x1={960} y1={700} x2={960} y2={headY} stroke="url(#beam)" strokeWidth={10} filter="url(#gl)" opacity={0.8} />
            <line x1={960} y1={700} x2={960} y2={headY} stroke="url(#beam)" strokeWidth={2.5} />
            <circle cx={960} cy={headY} r={7} fill="#fff" />
            <circle cx={960} cy={headY} r={26} fill="#fff" opacity={0.25} filter="url(#gl)" />
          </g>
        )}
      </svg>
      <Center y={-300}>
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <Rise at={b(0)} dur={24}>
            <div style={titleStyle(108)}><Grad bg={YOU}>You</Grad> write it.</div>
          </Rise>
          <Rise at={b(4)} dur={24}>
            <div style={{ ...titleStyle(108), color: "#a1a1a6" }}>Then you step back.</div>
          </Rise>
        </div>
      </Center>
    </Void>
  );
};

/* 4–6  The name. The beat enters. */
export const Name: React.FC = () => {
  const f = useCurrentFrame();
  const flash = interpolate(f, [0, 3, 22], [0, 1, 0], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  const draw = lerp(f, 2, 26, 0, 1, out);
  return (
    <Void glow={0.7} gy={44}>
      <Center y={-40}>
        <Rise at={0} dur={22} y={0} blur={24} scale={0.82}>
          <Mark size={170} draw={draw} glow={1 + flash * 1.6} />
        </Rise>
        <div style={{ height: 52 }} />
        <Rise at={b(1)} dur={22} blur={20}>
          <div style={titleStyle(150)}>Software Factory</div>
        </Rise>
        <div style={{ height: 30 }} />
        <Rise at={b(4)} dur={22}>
          <div style={subStyle(56)}>From ticket to pull request. On its own.</div>
        </Rise>
      </Center>
    </Void>
  );
};

/* Role glyphs, drawn on a 48-unit grid with a 2.6 stroke. */
const G: Record<string, React.ReactNode> = {
  PM: <path d="M10 14h28v16H22l-8 7v-7h-4z M22 19.5a3 3 0 1 1 3.5 3c-1 .3-1.5 1-1.5 2" />,
  TPM: <path d="M14 14h4M22 14h14M14 24h4M22 24h14M14 34h4M22 34h14" />,
  Lead: <path d="M24 8l4.5 10 10.5 1-8 7 2.5 10.5L24 31l-9.5 5.5L17 26l-8-7 10.5-1z" />,
  Dev: <path d="M18 15l-9 9 9 9M30 15l9 9-9 9M27 11l-6 26" />,
  QA: <path d="M12 14l3 3 5-6M24 14h12M12 26l3 3 5-6M24 26h12M12 37h8M24 37h12" />,
  E2E: <path d="M14 10l20 12-9 2.5L30 35l-4 2-5-10.5L14 32z" />,
  Perf: <path d="M9 31a15 15 0 0 1 30 0M24 31l7-10" />,
  Security: <path d="M24 8l13 5v10c0 9-6 15-13 18-7-3-13-9-13-18V13z M18 24l4 4 8-8" />,
  Scorer: <path d="M24 9a15 15 0 1 0 0 30 15 15 0 1 0 0-30z M24 17a7 7 0 1 0 0 14 7 7 0 1 0 0-14z M24 23v2" />,
  Improver: <path d="M24 38V12M14 21l10-10 10 10M14 38h20" />,
};
const ROLES = ["PM", "TPM", "Lead", "Dev", "QA", "E2E", "Perf", "Security", "Scorer", "Improver"];

/* 6–8  The team: ten glass tiles arrive out of the dark. */
export const Team: React.FC = () => {
  const f = useCurrentFrame();
  const orbit = interpolate(f, [0, 111], [14, -8]);
  const S = 176, GAP = 30;
  return (
    <Void glow={0.6} gy={40}>
      <AbsoluteFill style={{ alignItems: "center", justifyContent: "center", perspective: 2000 }}>
        <div style={{ transform: `translateY(-90px) rotateX(8deg) rotateY(${orbit}deg)`, transformStyle: "preserve-3d", position: "relative", width: 5 * S + 4 * GAP, height: 2 * S + GAP }}>
          {ROLES.map((r, i) => {
            const col = i % 5, row = Math.floor(i / 5);
            const at = 2 + i * 3 + Math.round(rnd(i + 3) * 3);
            const p = lerp(f, at, at + 26, 0, 1, out);
            const x = col * (S + GAP), y = row * (S + GAP);
            const curve = (col - 2) * -9;
            const zIn = -1400 - rnd(i) * 900;
            return (
              <div key={r} style={{ position: "absolute", left: x, top: y, opacity: lerp(f, at, at + 14, 0, 1), transform: `translateZ(${(1 - p) * zIn + Math.abs(col - 2) * 40}px) rotateY(${curve + (1 - p) * 40 * (col < 2 ? -1 : 1)}deg)` }}>
                <Glass w={S} h={S} r={38} sweep={lerp(f, 40 + i * 2, 80 + i * 2, 0, 1)}>
                  <div style={{ display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", height: "100%", gap: 16 }}>
                    <svg width={58} height={58} viewBox="0 0 48 48" fill="none" stroke="#f5f5f7" strokeWidth={2.6} strokeLinecap="round" strokeLinejoin="round">{G[r]}</svg>
                    <div style={{ fontFamily: SANS, fontWeight: 500, fontSize: 26, color: C.white, letterSpacing: "-0.02em" }}>{r}</div>
                  </div>
                </Glass>
              </div>
            );
          })}
        </div>
      </AbsoluteFill>
      <Center y={350}>
        <Rise at={b(3.5)} dur={24}>
          <div style={titleStyle(84)}>A whole team of agents.</div>
        </Rise>
      </Center>
    </Void>
  );
};

/* ------------------------------------------------------------------ */
/* The line of light: stations on a floor that runs to the horizon.   */
/* ------------------------------------------------------------------ */
export const STATIONS = ["Questions", "Spec", "Plan", "Build", "Verify", "Report", "Pull request"];
export const LineFloor: React.FC<{
  lit: number; // stations lit, float 0..7
  pan: number; // px
  gates?: { at: number; label: string; p: number }[];
  labels?: boolean;
}> = ({ lit, pan, gates = [], labels = true }) => {
  const SP = 470;
  const x0 = -((STATIONS.length - 1) * SP) / 2;
  const litW = Math.max(0, Math.min(STATIONS.length - 1, lit - 1)) * SP;
  return (
    <AbsoluteFill style={{ perspective: 2400, perspectiveOrigin: "50% 30%" }}>
      <div style={{ position: "absolute", left: "50%", top: "62%", transformStyle: "preserve-3d", transform: `rotateX(64deg) translateX(${pan}px)` }}>
        {/* the dark rail */}
        <div style={{ position: "absolute", left: x0 - 900, width: (STATIONS.length - 1) * SP + 1800, top: -2, height: 4, background: "linear-gradient(90deg, rgba(255,255,255,0), rgba(255,255,255,0.14) 20%, rgba(255,255,255,0.14) 80%, rgba(255,255,255,0))" }} />
        {/* the lit run */}
        <div style={{ position: "absolute", left: x0, width: litW, top: -3, height: 6, borderRadius: 3, background: "#fff", boxShadow: "0 0 18px 4px rgba(255,255,255,0.55), 0 0 60px 12px rgba(255,255,255,0.18)" }} />
        {STATIONS.map((s, i) => {
          const on = Math.max(0, Math.min(1, lit - i));
          const gate = gates.find((g) => g.at === i);
          const gp = gate ? gate.p : 0;
          const col = gate ? `rgba(255,159,10,${0.35 + 0.65 * gp})` : `rgba(255,255,255,${0.25 + 0.75 * on})`;
          return (
            <div key={s} style={{ position: "absolute", left: x0 + i * SP, top: 0, transformStyle: "preserve-3d" }}>
              <div style={{ position: "absolute", left: -34, top: -34, width: 68, height: 68, borderRadius: 68, border: `3px solid ${col}`, background: on > 0.5 ? (gate ? "rgba(255,159,10,0.25)" : "rgba(255,255,255,0.18)") : "rgba(255,255,255,0.03)", boxShadow: on > 0.5 || gp > 0.5 ? `0 0 ${40 * Math.max(on, gp)}px ${gate ? "rgba(255,159,10,0.8)" : "rgba(255,255,255,0.7)"}` : "none" }} />
              {gate && (
                <svg width={240} height={280} viewBox="-120 -270 240 280" style={{ position: "absolute", left: -120, top: 0, overflow: "visible", transformOrigin: "50% 0%", transform: "rotateX(-90deg) translateY(-270px)", opacity: gp }}>
                  <path d={`M-100 0 V${-150 * gp} A100 100 0 0 1 100 ${-150 * gp} V0`} fill="none" stroke="#ff9f0a" strokeOpacity={0.25} strokeWidth={22} strokeLinecap="round" />
                  <path d={`M-100 0 V${-150 * gp} A100 100 0 0 1 100 ${-150 * gp} V0`} fill="none" stroke="#ffb340" strokeWidth={5} strokeLinecap="round" />
                </svg>
              )}
              {labels && (
                <div style={{ position: "absolute", left: -200, width: 400, top: 0, transformOrigin: "50% 0%", transform: `rotateX(-90deg) translateY(${gate ? -330 : -150}px)`, textAlign: "center", fontFamily: SANS, fontWeight: 600, fontSize: 40, letterSpacing: "-0.03em", color: gate ? "#ffb340" : C.white, opacity: gate ? 0.35 + 0.65 * gp : 0.3 + 0.7 * on }}>
                  {gate ? gate.label : s}
                </div>
              )}
            </div>
          );
        })}
      </div>
    </AbsoluteFill>
  );
};

/* 8–10  The line: every step, automated. Stations ignite on the beat. */
export const Line: React.FC = () => {
  const f = useCurrentFrame();
  let lit = 0;
  for (let i = 0; i < 7; i++) lit += lerp(f, b(i), b(i) + 8, 0, 1, out);
  const pan = interpolate(f, [0, 111], [900, -900], { easing: inOut });
  return (
    <Void glow={0.5} gy={70}>
      <LineFloor lit={lit} pan={pan} />
      <Center y={-330}>
        <Rise at={b(1)} dur={22}>
          <div style={titleStyle(116)}>Every step. <span style={{ color: "#a1a1a6" }}>Automated.</span></div>
        </Rise>
      </Center>
    </Void>
  );
};

/* 10–12  Build: tests first, in a sandbox. Tests flip green on the riser. */
const TESTS = ["export includes a header row", "export streams large projects", "export respects view permission"];
export const Build: React.FC = () => {
  const f = useCurrentFrame();
  const ry = interpolate(f, [0, 111], [-10, -3]);
  const line = (at: number) => ({ opacity: lerp(f, at, at + 6, 0, 1), transform: `translateY(${(1 - lerp(f, at, at + 10, 0, 1)) * 10}px)` });
  return (
    <Void glow={0.6} gy={58}>
      <AbsoluteFill style={{ alignItems: "center", justifyContent: "center", perspective: 2000 }}>
        <div style={{ transform: `translateY(90px) rotateY(${ry}deg) rotateX(4deg)` }}>
          <Glass w={1180} h={560} r={34} sweep={lerp(f, b(5), b(7.5), 0, 1)}>
            <div style={{ display: "flex", gap: 12, padding: "26px 30px" }}>
              {[0, 1, 2].map((i) => <div key={i} style={{ width: 16, height: 16, borderRadius: 16, background: "rgba(255,255,255,0.18)" }} />)}
              <div style={{ flex: 1 }} />
              <span style={monoStyle(22, "#6e6e73")}>sandbox · network off</span>
            </div>
            <div style={{ padding: "8px 56px", display: "flex", flexDirection: "column", gap: 22, ...monoStyle(31, C.white) }}>
              <div style={line(b(0))}><span style={{ color: C.grey }}>$</span> factory build FACT-12</div>
              <div style={{ ...line(b(1)), color: C.grey }}>writing the tests first</div>
              {TESTS.map((t, i) => {
                const pass = lerp(f, b(5 + i), b(5 + i) + 6, 0, 1);
                return (
                  <div key={t} style={{ ...line(b(1.5) + i * 5), display: "flex", alignItems: "center", gap: 22 }}>
                    <span style={{ width: 92, color: pass > 0.5 ? C.green : C.red, fontWeight: 500 }}>{pass > 0.5 ? "pass" : "fail"}</span>
                    <span style={{ color: pass > 0.5 ? C.white : "#a1a1a6" }}>{t}</span>
                  </div>
                );
              })}
              <div style={{ ...line(b(3.5)), color: C.grey }}>writing the code</div>
            </div>
          </Glass>
        </div>
      </AbsoluteFill>
      <Center y={-400}>
        <Rise at={b(0.5)} dur={22}>
          <div style={titleStyle(100)}>Tests first. <span style={{ color: "#a1a1a6" }}>In a sandbox.</span></div>
        </Rise>
      </Center>
    </Void>
  );
};

export { Check, Words };
