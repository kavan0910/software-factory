import React from "react";
import { AbsoluteFill, interpolate, useCurrentFrame, Sequence } from "remotion";
import { b } from "../timeline";
import { C, SANS, YOU, SILVER, GREENG, out, inOut } from "../look";
import { Void, Rise, Grad, Center, Glass, Pill, Check, Avatar, Mark, lerp, titleStyle, subStyle, monoStyle } from "../kit";
import { LineFloor, STATIONS } from "./act1";
import { Gauge } from "./act4";

/* 36–38  You decide what ships: three orange gates rise on the line. */
export const YouDecide: React.FC = () => {
  const f = useCurrentFrame();
  const pan = interpolate(f, [0, 111], [620, -760], { easing: inOut });
  const g = (at: number) => lerp(f, at, at + 14, 0, 1, out);
  const gates = [
    { at: 1, label: "Approve the spec", p: g(b(1)) },
    { at: 2, label: "Approve the plan", p: g(b(2)) },
    { at: 6, label: "Merge", p: g(b(5)) },
  ];
  return (
    <Void glow={0.55} gy={70} tint="255,159,10">
      <LineFloor lit={7} pan={pan} gates={gates} />
      <Center y={-350}>
        <Rise at={0} dur={18} blur={22}>
          <div style={titleStyle(150)}><Grad bg={YOU}>You</Grad> decide what ships.</div>
        </Rise>
      </Center>
    </Void>
  );
};

/* 38–40  The window: a display rises with the line on it. People merge. */
export const People: React.FC = () => {
  const f = useCurrentFrame();
  const rise = lerp(f, 0, 30, 0, 1, out);
  const press = lerp(f, b(5), b(5) + 6, 0, 1, inOut);
  const merged = lerp(f, b(5.4), b(5.4) + 10, 0, 1, out);
  const cx = interpolate(lerp(f, b(2), b(4.6), 0, 1, inOut), [0, 1], [1500, 1238]);
  const cy = interpolate(lerp(f, b(2), b(4.6), 0, 1, inOut), [0, 1], [1040, 786]);
  const tilt = interpolate(f, [0, 111], [16, 6]);
  return (
    <Void glow={0.6} gy={80}>
      <AbsoluteFill style={{ perspective: 2400 }}>
        <div style={{ position: "absolute", left: 260, top: 380, transform: `translateY(${(1 - rise) * 260}px) rotateX(${tilt}deg)`, transformOrigin: "50% 100%", opacity: rise }}>
          <Glass w={1400} h={780} r={34} sweep={lerp(f, 10, 70, 0, 1)}>
            <div style={{ display: "flex", alignItems: "center", gap: 12, padding: "22px 30px", borderBottom: "1px solid rgba(255,255,255,0.08)" }}>
              {[0, 1, 2].map((i) => <div key={i} style={{ width: 14, height: 14, borderRadius: 14, background: "rgba(255,255,255,0.18)" }} />)}
              <span style={{ ...monoStyle(20, "#6e6e73"), marginLeft: 18 }}>factory console · the line</span>
            </div>
            {/* the line, as the console draws it */}
            <div style={{ position: "relative", height: 210, margin: "34px 60px 0" }}>
              <div style={{ position: "absolute", left: 0, right: 0, top: 60, height: 3, background: "rgba(255,255,255,0.85)", boxShadow: "0 0 14px rgba(255,255,255,0.5)" }} />
              {STATIONS.map((s, i) => (
                <div key={s} style={{ position: "absolute", left: `${(i / 6) * 100}%`, top: 40, transform: "translateX(-50%)", display: "flex", flexDirection: "column", alignItems: "center", gap: 18 }}>
                  <div style={{ width: 40, height: 40, borderRadius: 40, border: "3px solid #f5f5f7", background: i === 6 ? "rgba(48,209,88,0.3)" : "rgba(255,255,255,0.12)", boxSizing: "border-box" }} />
                  <span style={{ fontFamily: SANS, fontWeight: 500, fontSize: 22, color: "#d2d2d7", whiteSpace: "nowrap" }}>{s}</span>
                </div>
              ))}
            </div>
            {/* the pull request, waiting for a person */}
            <div style={{ margin: "10px 60px 0", borderRadius: 24, background: "rgba(255,255,255,0.05)", boxShadow: "inset 0 0 0 1px rgba(255,255,255,0.1)", padding: "30px 36px", display: "flex", alignItems: "center", gap: 24 }}>
              <Check size={40} p={1} />
              <div style={{ flex: 1 }}>
                <div style={{ fontFamily: SANS, fontWeight: 600, fontSize: 34, color: C.white, letterSpacing: "-0.03em" }}>#128 Export a project’s tasks as CSV</div>
                <div style={{ ...subStyle(24), marginTop: 6 }}>{merged > 0.5 ? "Merged by alice" : "All checks passed · waiting for a person"}</div>
              </div>
              <div style={{ position: "relative", padding: "18px 40px", borderRadius: 18, background: merged > 0.5 ? "rgba(255,255,255,0.12)" : "linear-gradient(135deg, #ff9f0a, #ff6a3d)", color: merged > 0.5 ? "#f5f5f7" : "#1c1c1e", fontFamily: SANS, fontWeight: 600, fontSize: 30, transform: `scale(${1 - press * 0.05 + merged * 0.05})`, boxShadow: merged > 0.5 ? "none" : "0 0 40px rgba(255,159,10,0.45)", minWidth: 120, textAlign: "center" }}>
                {merged > 0.5 ? "Merged" : "Merge"}
              </div>
            </div>
          </Glass>
        </div>
        {/* the person's cursor */}
        <svg width={44} height={44} viewBox="0 0 24 24" style={{ position: "absolute", left: cx, top: cy, opacity: lerp(f, b(1.6), b(2.2), 0, 1), transform: `scale(${1 - press * 0.12})`, filter: "drop-shadow(0 4px 10px rgba(0,0,0,0.6))" }}>
          <path d="M4 2l15 9.5-6.5 1.5L16 20l-2.8 1.3-3.4-7L4 18z" fill="#fff" stroke="#1c1c1e" strokeWidth={1.2} strokeLinejoin="round" />
        </svg>
      </AbsoluteFill>
      <Center y={-400}>
        <Rise at={b(0.5)} dur={22}>
          <div style={titleStyle(84)}>The factory never merges. <Grad bg={YOU}>People do.</Grad></div>
        </Rise>
      </Center>
    </Void>
  );
};

/* 40–44  Recap: one word per bar, each on its own small object. */
const RecapWord: React.FC<{ word: string; obj: React.ReactNode; bg?: string }> = ({ word, obj, bg = SILVER }) => (
  <Void glow={0.5} gy={44}>
    <Center y={-30}>
      <Rise at={0} dur={14} y={0} blur={18} scale={0.9}>{obj}</Rise>
      <div style={{ height: 56 }} />
      <Rise at={2} dur={14} y={24} blur={18}>
        <div style={titleStyle(200)}><Grad bg={bg}>{word}</Grad></div>
      </Rise>
    </Center>
  </Void>
);
export const Recap: React.FC = () => {
  const f = useCurrentFrame();
  const i = Math.min(3, Math.floor(f / b(4)));
  const local = f - b(4) * i;
  const fade = lerp(f, b(14), b(15.8), 1, 0, inOut); // the dip before the final drop
  const R = 70;
  const objs = [
    <Glass key="0" w={180} h={180} r={44}><div style={{ display: "flex", alignItems: "center", justifyContent: "center", height: "100%", ...monoStyle(64, C.green) }}>{"✓"}</div></Glass>,
    <svg key="1" width={180} height={180} viewBox="-90 -90 180 180">{[0, 1, 2].map((k) => <circle key={k} r={R - k * 20} fill="none" stroke={C.green} strokeWidth={6} opacity={1 - k * 0.25} />)}</svg>,
    <Glass key="2" w={260} h={150} r={75}><div style={{ display: "flex", alignItems: "center", justifyContent: "center", height: "100%" }}><svg width={64} height={64} viewBox="0 0 48 48" fill="none" stroke="#f5f5f7" strokeWidth={2.8} strokeLinecap="round" strokeLinejoin="round"><rect x="11" y="21" width="26" height="19" rx="4" /><path d="M17 21v-5a7 7 0 0 1 14 0v5" /></svg></div></Glass>,
    <Gauge key="3" v={0.96} p={lerp(local, 0, 30, 0, 1, inOut)} size={180} />,
  ];
  const words = ["Builds.", "Verifies.", "Predicts.", "Learns."];
  return (
    <AbsoluteFill style={{ opacity: i === 3 ? fade : 1 }}>
      {i > 0 && local < 10 && (
        <AbsoluteFill style={{ opacity: 1 - local / 10, transform: `scale(${1 + local * 0.004})` }}>
          <Seq at={b(4) * (i - 1)} key={"p" + i}>
            <RecapWord word={words[i - 1]} obj={objs[i - 1]} bg={i - 1 === 1 ? GREENG : SILVER} />
          </Seq>
        </AbsoluteFill>
      )}
      <Seq at={b(4) * i} key={i}>
        <RecapWord word={words[i]} obj={objs[i]} bg={i === 1 ? GREENG : SILVER} />
      </Seq>
    </AbsoluteFill>
  );
};
/** Shift a subtree's clock so its frame 0 is `at`. */
const Seq: React.FC<{ at: number; children: React.ReactNode }> = ({ at, children }) => (
  <Sequence from={at} layout="none">{children}</Sequence>
);

/* 44–51  Finale: the mark and the name on the final drop, then the music rings out. */
export const Finale: React.FC = () => {
  const f = useCurrentFrame();
  const draw = lerp(f, 0, 26, 0, 1, out);
  const flash = interpolate(f, [0, 3, 24], [0, 1, 0], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  const end = lerp(f, b(23), b(27.3), 1, 0, inOut);
  return (
    <AbsoluteFill style={{ opacity: end }}>
      <Void glow={0.8} gy={42}>
        <Center y={-60}>
          <Rise at={0} dur={20} y={0} blur={24} scale={0.85}>
            <Mark size={190} draw={draw} glow={1 + flash * 1.6} />
          </Rise>
          <div style={{ height: 56 }} />
          <Rise at={b(0.5)} dur={22} blur={20}>
            <div style={titleStyle(170)}>Software Factory</div>
          </Rise>
          <div style={{ height: 34 }} />
          <Rise at={b(4)} dur={24}>
            <div style={subStyle(58)}>Write the ticket. <span style={{ color: C.white }}>Review the pull request.</span></div>
          </Rise>
          <div style={{ height: 70 }} />
          <Rise at={b(8)} dur={24}>
            <div style={{ ...monoStyle(34, "#d2d2d7"), padding: "16px 34px", borderRadius: 999, boxShadow: "inset 0 0 0 1px rgba(255,255,255,0.18)", background: "rgba(255,255,255,0.05)" }}>
              <span style={{ color: C.grey }}>$ </span>factory console
            </div>
          </Rise>
        </Center>
      </Void>
    </AbsoluteFill>
  );
};

export { Pill, Avatar };
