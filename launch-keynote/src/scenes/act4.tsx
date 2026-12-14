import React from "react";
import { AbsoluteFill, interpolate, useCurrentFrame } from "remotion";
import { b } from "../timeline";
import { C, SANS, YOU, out, inOut } from "../look";
import { Void, Rise, Grad, Center, Glass, Pill, Check, Avatar, lerp, titleStyle, subStyle, monoStyle } from "../kit";
import { ActTitle } from "./act3";

export const Learns: React.FC = () => <ActTitle text="It learns." slow />;

/* The eight scorers, from factory/scorers/*.yaml. One falls short. */
export const SCORERS: { name: string; v: number }[] = [
  { name: "Spec coverage", v: 1 },
  { name: "Stage compliance", v: 1 },
  { name: "Assumption accuracy", v: 0.94 },
  { name: "Pattern conformance", v: 0.9 },
  { name: "Redundant tests", v: 0.92 },
  { name: "Scope creep", v: 0.58 },
  { name: "Verbosity", v: 0.88 },
  { name: "Human feedback", v: 0.95 },
];
export const RED = 5;

export const Gauge: React.FC<{ v: number; p: number; red?: boolean; size?: number }> = ({ v, p, red, size = 132 }) => {
  const R = size / 2 - 10;
  const circ = 2 * Math.PI * R;
  const col = red && p > 0.98 ? C.red : "#f5f5f7";
  return (
    <svg width={size} height={size} viewBox={`${-size / 2} ${-size / 2} ${size} ${size}`}>
      <circle r={R} fill="none" stroke="rgba(255,255,255,0.09)" strokeWidth={12} />
      <circle r={R} fill="none" stroke={col} strokeWidth={12} strokeLinecap="round" strokeDasharray={`${circ * v * p} ${circ}`} transform="rotate(-90)" />
      <text y={11} textAnchor="middle" fill={col} fontFamily={SANS} fontWeight={600} fontSize={size * 0.24} letterSpacing="-0.03em">{Math.round(v * p * 100)}</text>
    </svg>
  );
};

/* 29–31  Every run, graded eight ways. */
export const Graded: React.FC = () => {
  const f = useCurrentFrame();
  const W = 196, GAP = 18;
  const total = 8 * W + 7 * GAP;
  const redLift = lerp(f, b(6), b(6) + 14, 0, 1, out);
  return (
    <Void glow={0.5} gy={60}>
      <div style={{ position: "absolute", left: (1920 - total) / 2, top: 430, display: "flex", gap: GAP, perspective: 2000 }}>
        {SCORERS.map((s, i) => {
          const at = 6 + i * Math.round(b(0.5));
          const app = lerp(f, at, at + 16, 0, 1, out);
          const fill = lerp(f, at + 6, at + 34, 0, 1, inOut);
          const isRed = i === RED;
          return (
            <div key={s.name} style={{ opacity: app * (isRed ? 1 : 1 - 0.55 * redLift), transform: `translateY(${(1 - app) * 50 + (isRed ? -redLift * 36 : 0)}px) scale(${isRed ? 1 + redLift * 0.06 : 1})` }}>
              <Glass w={W} h={300} r={34} tint={isRed && redLift > 0 ? "255,69,58" : "255,255,255"}>
                <div style={{ display: "flex", flexDirection: "column", alignItems: "center", paddingTop: 40, gap: 26 }}>
                  <Gauge v={s.v} p={fill} red={isRed} />
                  <div style={{ fontFamily: SANS, fontWeight: 500, fontSize: 24, lineHeight: 1.2, color: C.white, textAlign: "center", letterSpacing: "-0.02em", padding: "0 14px" }}>{s.name}</div>
                </div>
              </Glass>
            </div>
          );
        })}
      </div>
      <Center y={-300}>
        <Rise at={b(1)} dur={22}>
          <div style={titleStyle(96)}>Every run, graded eight ways.</div>
        </Rise>
      </Center>
    </Void>
  );
};

/* 31–33  A lesson lifts off a merged run and reaches the next ticket. */
export const Lessons: React.FC = () => {
  const f = useCurrentFrame();
  const t = lerp(f, b(1.5), b(5), 0, 1, inOut);
  const lx = interpolate(t, [0, 1], [200, 1180]);
  const ly = 640 - Math.sin(t * Math.PI) * 230;
  const live = lerp(f, b(5.5), b(5.5) + 10, 0, 1, out);
  const app = lerp(f, 0, 18, 0, 1, out);
  return (
    <Void glow={0.5} gy={62}>
      <div style={{ position: "absolute", left: 150, top: 440, opacity: app }}>
        <Glass w={640} h={440} r={40}>
          <div style={{ padding: "40px 48px" }}>
            <div style={{ display: "flex", alignItems: "center", gap: 14 }}>
              <span style={monoStyle(24, "#a1a1a6")}>FACT-12</span>
              <Pill size={20} color="#d2d2d7">Merged</Pill>
            </div>
            <div style={{ fontFamily: SANS, fontWeight: 600, fontSize: 40, color: C.white, letterSpacing: "-0.03em", marginTop: 18 }}>Export tasks as CSV</div>
            <div style={{ ...subStyle(26), marginTop: 12 }}>The Lead’s retro, at merge</div>
          </div>
        </Glass>
      </div>
      <div style={{ position: "absolute", left: 1130, top: 440, opacity: app }}>
        <Glass w={640} h={440} r={40} edge={1 + live * 0.5}>
          <div style={{ padding: "40px 48px" }}>
            <div style={{ display: "flex", alignItems: "center", gap: 14 }}>
              <span style={monoStyle(24, "#a1a1a6")}>FACT-19</span>
              <Pill size={20} color="#d2d2d7">New</Pill>
            </div>
            <div style={{ fontFamily: SANS, fontWeight: 600, fontSize: 40, color: C.white, letterSpacing: "-0.03em", marginTop: 18 }}>Export a sprint report</div>
            <div style={{ ...subStyle(26), marginTop: 12 }}>The PM and Lead start here</div>
          </div>
        </Glass>
      </div>
      {/* the lesson */}
      <div style={{ position: "absolute", left: lx, top: ly, transform: `rotate(${Math.sin(t * Math.PI) * -3}deg) scale(${1 + Math.sin(t * Math.PI) * 0.06})`, opacity: app }}>
        <Glass w={540} h={170} r={28} sweep={lerp(f, b(2), b(4.5), 0, 1)} style={{ boxShadow: "inset 0 1px 0 rgba(255,255,255,0.5), inset 0 0 0 1px rgba(255,255,255,0.2), 0 30px 80px rgba(0,0,0,0.7)" }}>
          <div style={{ padding: "26px 32px" }}>
            <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
              <span style={monoStyle(20, "#86868b")}>lesson</span>
              <span style={{ fontFamily: SANS, fontWeight: 500, fontSize: 20, color: live > 0.5 ? "#f5f5f7" : "#86868b" }}>{live > 0.5 ? "served · on trial" : "pending"}</span>
            </div>
            <div style={{ fontFamily: SANS, fontWeight: 500, fontSize: 32, color: C.white, letterSpacing: "-0.02em", marginTop: 10, lineHeight: 1.2 }}>Exports follow view permission.</div>
          </div>
        </Glass>
      </div>
      <Center y={-330}>
        <Rise at={b(0.5)} dur={22}>
          <div style={titleStyle(90)}>Every merge teaches the next ticket.</div>
        </Rise>
      </Center>
    </Void>
  );
};

/* 33–36  When it falls short, it improves its own playbook. A person approves. */
export const Improves: React.FC = () => {
  const f = useCurrentFrame();
  const morph = lerp(f, b(1), b(2.5), 0, 1, inOut);
  const lines = (i: number) => lerp(f, b(3) + i * 5, b(3) + i * 5 + 10, 0, 1);
  const approve = lerp(f, b(7), b(7) + 12, 0, 1, out);
  const end = lerp(f, b(10.5), b(12), 0, 1, inOut);
  const w = interpolate(morph, [0, 1], [196, 1080]);
  const h = interpolate(morph, [0, 1], [300, 450]);
  return (
    <Void glow={0.55 + end * 0.8} gy={58} tint={approve > 0 ? "255,159,10" : "255,69,58"}>
      <AbsoluteFill style={{ alignItems: "center", justifyContent: "center", transform: `translateY(90px) scale(${1 + end * 0.6})`, opacity: 1 - end }}>
        <Glass w={w} h={h} r={34 + morph * 8} tint={morph < 0.5 ? "255,69,58" : "255,255,255"}>
          {morph < 0.4 && (
            <div style={{ display: "flex", flexDirection: "column", alignItems: "center", paddingTop: 40, gap: 26, opacity: 1 - morph / 0.4 }}>
              <Gauge v={0.58} p={1} red />
              <div style={{ fontFamily: SANS, fontWeight: 500, fontSize: 24, color: C.white }}>Scope creep</div>
            </div>
          )}
          {morph > 0.6 && (
            <div style={{ padding: "46px 58px", opacity: (morph - 0.6) / 0.4 }}>
              <div style={{ display: "flex", alignItems: "center", gap: 16 }}>
                <span style={monoStyle(24, "#a1a1a6")}>improver → software-factory</span>
                <Pill size={20} color="#d2d2d7">Pull request #131</Pill>
              </div>
              <div style={{ fontFamily: SANS, fontWeight: 600, fontSize: 48, letterSpacing: "-0.035em", color: C.white, marginTop: 16 }}>Stay inside the plan’s file list</div>
              <div style={{ marginTop: 28, borderRadius: 18, background: "rgba(0,0,0,0.35)", padding: "20px 26px", display: "flex", flexDirection: "column", gap: 8, ...monoStyle(25, C.white) }}>
                <div style={{ opacity: lines(0), color: "#86868b" }}>agents/dev.yaml</div>
                <div style={{ opacity: lines(1), color: "#ff6961" }}>−  change what the plan needs</div>
                <div style={{ opacity: lines(2), color: C.green }}>+  touch only files the plan lists</div>
              </div>
              <div style={{ display: "flex", alignItems: "center", gap: 16, marginTop: 30, opacity: approve, transform: `translateY(${(1 - approve) * 16}px)` }}>
                <Avatar letter="A" size={46} />
                <span style={{ fontFamily: SANS, fontWeight: 500, fontSize: 30, color: C.white }}>Approved by a person</span>
                <Check size={36} p={approve} color="#ff9f0a" />
              </div>
            </div>
          )}
        </Glass>
      </AbsoluteFill>
      <Center y={-370} style={{ opacity: 1 - end }}>
        <Rise at={b(1)} dur={22}>
          <div style={titleStyle(84)}>When it falls short,</div>
        </Rise>
        <Rise at={b(2)} dur={22}>
          <div style={titleStyle(84)}>it improves its own playbook.</div>
        </Rise>
      </Center>
    </Void>
  );
};

export { Grad, YOU };
