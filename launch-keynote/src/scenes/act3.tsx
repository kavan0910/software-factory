import React from "react";
import { AbsoluteFill, interpolate, useCurrentFrame } from "remotion";
import { b } from "../timeline";
import { C, SANS, YOU, SILVER, GREENG, out, inOut } from "../look";
import { Void, Rise, Grad, Center, Glass, Pill, Check, Avatar, lerp, titleStyle, subStyle, monoStyle } from "../kit";

/** Act title: a single silver statement that presses in. */
export const ActTitle: React.FC<{ text: string; slow?: boolean }> = ({ text, slow }) => {
  const f = useCurrentFrame();
  const d = slow ? 30 : 14;
  const s = interpolate(f, [0, d, 55], [1.1, 1.0, 0.985], { extrapolateRight: "clamp", easing: out });
  return (
    <Void glow={0.35}>
      <Center>
        <Rise at={0} dur={d} y={0} blur={slow ? 30 : 22}>
          <div style={{ ...titleStyle(230), transform: `scale(${s})` }}><Grad bg={SILVER}>{text}</Grad></div>
        </Rise>
      </Center>
    </Void>
  );
};
export const Predicts: React.FC = () => <ActTitle text="It predicts." />;

/* The question card and the sealed prediction, shared by Seal and Check. */
const QuestionCard: React.FC = () => (
  <Glass w={780} h={330} r={40}>
    <div style={{ padding: "44px 52px" }}>
      <div style={{ display: "flex", alignItems: "center", gap: 16 }}>
        <Avatar letter="P" size={44} person={false} />
        <span style={{ fontFamily: SANS, fontWeight: 500, fontSize: 26, color: C.white }}>PM</span>
        <span style={{ fontFamily: SANS, fontSize: 24, color: C.grey }}>asks alice · question 1 of 5</span>
      </div>
      <div style={{ fontFamily: SANS, fontWeight: 600, fontSize: 50, letterSpacing: "-0.035em", lineHeight: 1.12, color: C.white, marginTop: 34 }}>
        Which users should be able to export?
      </div>
    </div>
  </Glass>
);

const Capsule: React.FC<{ conf: number; seal: number; open: number; match: number }> = ({ conf, seal, open, match }) => {
  const lid = seal * (1 - open);
  return (
    <Glass w={700} h={330} r={165} edge={1 + lid}>
      <div style={{ padding: "54px 80px" }}>
        <div style={monoStyle(22, "#86868b")}>predicted answer</div>
        <div style={{ fontFamily: SANS, fontWeight: 600, fontSize: 42, letterSpacing: "-0.03em", color: C.white, marginTop: 14, lineHeight: 1.15 }}>
          Anyone who can view the project.
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: 18, marginTop: 30 }}>
          <div style={{ width: 300, height: 8, borderRadius: 8, background: "rgba(255,255,255,0.12)", overflow: "hidden" }}>
            <div style={{ width: `${conf * 86}%`, height: "100%", background: "#f5f5f7", borderRadius: 8 }} />
          </div>
          <span style={{ fontFamily: SANS, fontWeight: 500, fontSize: 26, color: C.white, fontVariantNumeric: "tabular-nums" }}>{Math.round(conf * 86)}% sure</span>
        </div>
      </div>
      {/* the seal: a silver shutter with its hash */}
      <div style={{ position: "absolute", inset: 0, borderRadius: 165, overflow: "hidden", opacity: lid > 0 ? 1 : 0 }}>
        <div style={{ position: "absolute", inset: 0, clipPath: `inset(0 ${100 - lid * 100}% 0 0)`, background: "linear-gradient(165deg, #48484a 0%, #2c2c2e 45%, #1c1c1e 100%)", boxShadow: "inset 0 1px 0 rgba(255,255,255,0.45)", display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", gap: 12 }}>
          <svg width={56} height={56} viewBox="0 0 48 48" fill="none" stroke="#f5f5f7" strokeWidth={2.8} strokeLinecap="round" strokeLinejoin="round">
            <rect x="11" y="21" width="26" height="19" rx="4" /><path d="M17 21v-5a7 7 0 0 1 14 0v5" />
          </svg>
          <span style={monoStyle(26, "#d2d2d7")}>sealed · 9f2c 4e1a b07d</span>
        </div>
      </div>
      {match > 0 && (
        <div style={{ position: "absolute", right: 70, top: 44, opacity: match, transform: `scale(${0.85 + 0.15 * match})`, display: "flex", alignItems: "center", gap: 10 }}>
          <Check size={36} p={match} />
          <span style={{ fontFamily: SANS, fontWeight: 600, fontSize: 30, color: C.green }}>Match</span>
        </div>
      )}
    </Glass>
  );
};

/* 21–23  It predicts your answer, and seals it. */
export const Seal: React.FC = () => {
  const f = useCurrentFrame();
  const qp = lerp(f, 0, 20, 0, 1, out);
  const cp = lerp(f, b(2), b(2) + 20, 0, 1, out);
  const conf = lerp(f, b(2.5), b(4.5), 0, 1, inOut);
  const seal = lerp(f, b(5), b(5) + 10, 0, 1, inOut);
  const orbit = interpolate(f, [0, 111], [-4, 3]);
  return (
    <Void glow={0.6} gy={58}>
      <AbsoluteFill style={{ perspective: 2200 }}>
        <div style={{ position: "absolute", left: 150, top: 400, opacity: qp, transform: `translateX(${(1 - qp) * -60}px) rotateY(${orbit + 8}deg)` }}>
          <QuestionCard />
        </div>
        <div style={{ position: "absolute", left: 1040, top: 400, opacity: cp, transform: `translateX(${(1 - cp) * 80}px) rotateY(${orbit - 8}deg)` }}>
          <Capsule conf={conf} seal={seal} open={0} match={0} />
        </div>
      </AbsoluteFill>
      <Center y={-330}>
        <Rise at={0} dur={22} outAt={b(4.6)} outDur={8}>
          <div style={titleStyle(84)}>Before it asks, it predicts <Grad bg={YOU}>your</Grad> answer.</div>
        </Rise>
      </Center>
      <Center y={-330}>
        <Rise at={b(5.2)} dur={20}>
          <div style={titleStyle(84)}>And seals it.</div>
        </Rise>
      </Center>
    </Void>
  );
};

/* 23–24  The reply arrives. The seal opens. A match. */
export const CheckScene: React.FC = () => {
  const f = useCurrentFrame();
  const reply = lerp(f, 0, 14, 0, 1, out);
  const open = lerp(f, b(1.4), b(1.4) + 8, 0, 1, inOut);
  const match = lerp(f, b(2), b(2) + 10, 0, 1, out);
  return (
    <Void glow={0.6} gy={58}>
      <AbsoluteFill style={{ perspective: 2200 }}>
        <div style={{ position: "absolute", left: 150, top: 400, transform: `rotateY(${3 + 8}deg)` }}>
          <QuestionCard />
        </div>
        <div style={{ position: "absolute", left: 230, top: 770, opacity: reply, transform: `translateY(${(1 - reply) * 40}px)`, display: "flex", alignItems: "center", gap: 18 }}>
          <Avatar letter="A" size={52} />
          <div style={{ padding: "18px 30px", borderRadius: 30, background: "linear-gradient(135deg, rgba(255,159,10,0.24), rgba(255,55,95,0.18))", boxShadow: "inset 0 0 0 1px rgba(255,159,10,0.4)", fontFamily: SANS, fontWeight: 500, fontSize: 34, color: C.white, letterSpacing: "-0.02em" }}>
            Anyone with view access.
          </div>
        </div>
        <div style={{ position: "absolute", left: 1040, top: 400, transform: `rotateY(${3 - 8}deg)` }}>
          <Capsule conf={1} seal={1} open={open} match={match} />
        </div>
      </AbsoluteFill>
      <Center y={-330}>
        <Rise at={b(0.5)} dur={20}>
          <div style={titleStyle(84)}>Then it checks itself.</div>
        </Rise>
      </Center>
    </Void>
  );
};

/* 24–28  Confidence: the more it knows you, the less it asks. Corrected once, it asks again.
   Rules from clarify.py: C1 at a hit rate of 80%+, C2 at 90%+; a corrected assumption steps the level down. */
const LEVELS = [
  { q: 5, c: "C0", t: "Asks up to five questions." },
  { q: 2, c: "C1", t: "Asks only the blockers." },
  { q: 0, c: "C2", t: "Asks nothing. States its assumptions." },
];
export const Confidence: React.FC = () => {
  const f = useCurrentFrame();
  const corr = lerp(f, b(12), b(12) + 10, 0, 1, out); // bar 27: a person corrects it
  const hit = interpolate(f, [0, b(3.2), b(4), b(7.2), b(8), b(11.5), b(12), b(12) + 12], [0.62, 0.8, 0.8, 0.91, 0.91, 0.92, 0.92, 0.87], { extrapolateLeft: "clamp", extrapolateRight: "clamp", easing: inOut });
  const lvl = f < b(4) ? 0 : f < b(8) ? 1 : f < b(12) ? 2 : 1;
  const L = LEVELS[lvl];
  const changeAt = lvl === 0 ? -100 : lvl === 1 ? (f < b(12) ? b(4) : b(12)) : b(8);
  const dig = lerp(f, changeAt, changeAt + 12, 0, 1, out);
  const up = lvl === 1 && f >= b(12);
  const R = 210;
  const circ = 2 * Math.PI * R;
  const tick = (t: number, label: string, active: boolean) => {
    const a = (t * 360 - 90) * (Math.PI / 180);
    const x = Math.cos(a) * (R + 46), y = Math.sin(a) * (R + 46);
    return (
      <g key={t}>
        <line x1={Math.cos(a) * (R - 24)} y1={Math.sin(a) * (R - 24)} x2={Math.cos(a) * (R + 24)} y2={Math.sin(a) * (R + 24)} stroke={active ? "#f5f5f7" : "#6e6e73"} strokeWidth={3} />
        <text x={x} y={y + 10} textAnchor="end" fill={active ? "#f5f5f7" : "#86868b"} fontFamily={SANS} fontWeight={500} fontSize={30} letterSpacing="-0.02em">{label}</text>
      </g>
    );
  };
  return (
    <Void glow={0.55} gy={60}>
      {/* the hit-rate ring: the machine's own score, always white */}
      <div style={{ position: "absolute", left: 330, top: 320 }}>
        <svg width={520} height={520} viewBox="-260 -260 520 520" style={{ overflow: "visible" }}>
          <circle r={R} fill="none" stroke="rgba(255,255,255,0.08)" strokeWidth={26} />
          <circle r={R} fill="none" stroke="#f5f5f7" strokeWidth={26} strokeLinecap="round" strokeDasharray={`${circ * hit} ${circ}`} transform="rotate(-90)" />
          {tick(0.8, "80%  blockers only", lvl >= 1)}
          {tick(0.9, "90%  no questions", lvl === 2)}
        </svg>
        <div style={{ position: "absolute", inset: 0, display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center" }}>
          <div style={{ ...titleStyle(110), fontVariantNumeric: "tabular-nums" }}>{Math.round(hit * 100)}%</div>
          <div style={subStyle(30)}>guessed right</div>
        </div>
      </div>
      {/* the question count */}
      <div style={{ position: "absolute", left: 1010, top: 300, width: 840 }}>
        <div style={subStyle(36)}>Questions per ticket</div>
        <div style={{ display: "flex", alignItems: "flex-end", gap: 34, marginTop: 4 }}>
          <div style={{ position: "relative", height: 280, width: 190, overflow: "hidden" }}>
            {lvl > 0 && dig < 1 && (
              <div style={{ position: "absolute", top: 0, ...titleStyle(280), lineHeight: "280px", transform: `translateY(${dig * (up ? 280 : -280)}px)`, opacity: 1 - dig }}>{up ? 0 : LEVELS[lvl - 1].q}</div>
            )}
            <div key={lvl + (up ? "u" : "")} style={{ position: "absolute", top: 0, ...titleStyle(280), lineHeight: "280px", transform: `translateY(${(1 - dig) * (up ? -280 : 280)}px)`, opacity: lvl === 0 ? 1 : dig }}>{L.q}</div>
          </div>
          <div style={{ paddingBottom: 46 }}>
            <Pill size={30}>{L.c}</Pill>
          </div>
        </div>
        <div key={"t" + lvl + (up ? "u" : "")} style={{ ...titleStyle(56), letterSpacing: "-0.035em", whiteSpace: "normal", marginTop: 10, opacity: lvl === 0 ? 1 : dig }}>{L.t}</div>
        {corr > 0 && (
          <div style={{ display: "flex", alignItems: "center", gap: 14, marginTop: 26, opacity: corr, transform: `translateY(${(1 - corr) * 14}px)` }}>
            <Avatar letter="A" size={44} />
            <span style={{ fontFamily: SANS, fontWeight: 500, fontSize: 32, letterSpacing: "-0.02em" }}><Grad bg={YOU}>alice corrected an assumption</Grad></span>
          </div>
        )}
      </div>
      <Center y={-410}>
        <Rise at={b(0)} dur={22} outAt={b(11.4)} outDur={8}>
          <div style={titleStyle(84)}>The more it knows <Grad bg={YOU}>you</Grad>, the less it asks.</div>
        </Rise>
      </Center>
      <Center y={-410}>
        <Rise at={b(12)} dur={18}>
          <div style={titleStyle(84)}>Corrected once? <span style={{ color: "#a1a1a6" }}>It asks again.</span></div>
        </Rise>
      </Center>
    </Void>
  );
};

export { GREENG };
