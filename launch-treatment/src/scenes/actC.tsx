import React from "react";
import { AbsoluteFill, Img, interpolate, staticFile, useCurrentFrame } from "remotion";
import { b } from "../timeline";
import { K, SANS, MONO, inOut, ease, Stage, Rise, Super, Panel, Mono, Chip, Avatar, Dot, Check, Cross, Mark, Cam, lerp } from "../kit";
import { XS, TOP, BOT, Halo } from "./actA";

/* 16 · Black. A small super. Silence. */
export const OneMore: React.FC = () => (
  <AbsoluteFill style={{ background: "#000", alignItems: "center", justifyContent: "center" }}>
    <Rise at={b(1)} dur={22}>
      <div style={{ fontFamily: SANS, fontWeight: 500, fontSize: 64, letterSpacing: "-0.03em", color: K.ink }}>One more thing</div>
    </Rise>
  </AbsoluteFill>
);

/* 17 · The landing page's clarification chart (site/src/sections/Clarify.tsx), rebuilt large. Each column is
   a ticket from one creator: amber squares are questions she answered, ink squares are assumptions she approved.
   The line is the prediction hit rate over the last 8 tickets. An illustration of the mechanism, not results. */
type Tk = { id: string; lvl: 0 | 1 | 2; q: number; a: number; miss: number };
export const T: Tk[] = [
  { id: "04", lvl: 0, q: 5, a: 0, miss: 3 }, { id: "05", lvl: 0, q: 4, a: 0, miss: 1 }, { id: "06", lvl: 0, q: 5, a: 0, miss: 1 },
  { id: "07", lvl: 0, q: 4, a: 0, miss: 0 }, { id: "08", lvl: 0, q: 3, a: 0, miss: 0 }, { id: "09", lvl: 0, q: 4, a: 0, miss: 0 },
  { id: "10", lvl: 0, q: 4, a: 0, miss: 0 }, { id: "11", lvl: 1, q: 2, a: 3, miss: 0 }, { id: "12", lvl: 1, q: 1, a: 4, miss: 0 },
  { id: "13", lvl: 1, q: 2, a: 3, miss: 0 }, { id: "14", lvl: 2, q: 0, a: 5, miss: 0 }, { id: "15", lvl: 2, q: 0, a: 4, miss: 0 },
  { id: "16", lvl: 2, q: 1, a: 4, miss: 0 }, { id: "17", lvl: 2, q: 0, a: 3, miss: 0 },
  { id: "18", lvl: 2, q: 0, a: 4, miss: 1 }, { id: "19", lvl: 1, q: 2, a: 2, miss: 0 },
];
export const RATE = T.map((_, i) => {
  const w = T.slice(Math.max(0, i - 7), i + 1);
  const tot = w.reduce((n, t) => n + t.q + t.a, 0), miss = w.reduce((n, t) => n + t.miss, 0);
  return Math.round(((tot - miss) / tot) * 100);
});
const LEVEL = ["C0 · asks", "C1 · only blockers", "C2 · asks nothing"];

export const Chart: React.FC<{ shown: number; f: number }> = ({ shown }) => {
  const X0 = 190, CW = 80, SQ = 36, GAP = 8;
  const BASE = 720; // bottom of the squares
  const yR = (r: number) => 420 - ((r - 60) / 40) * 260; // 60%..100% → y 420..160
  const n = Math.floor(shown);
  const cur = T[Math.max(0, Math.min(T.length - 1, n - 1))];
  const line = RATE.slice(0, n).map((r, i) => `${X0 + i * CW + SQ / 2},${yR(r)}`).join(" ");
  const head = n > 0 ? { x: X0 + (n - 1) * CW + SQ / 2, y: yR(RATE[n - 1]) } : null;
  const W = T.slice(0, 14).length * CW;
  return (
    <>
      {[[80, "80%  only blockers"], [90, "90%  no questions"]].map(([t, l]) => (
        <React.Fragment key={t as number}>
          <div style={{ position: "absolute", left: X0 - 20, width: W, top: yR(t as number), height: 0, borderTop: `2px dashed ${K.hair2}` }} />
          <div style={{ position: "absolute", left: X0 - 20, top: yR(t as number) - 40, fontFamily: SANS, fontWeight: 500, fontSize: 28, color: K.ink2 }}>{l}</div>
        </React.Fragment>
      ))}
      <svg width={1920} height={1080} style={{ position: "absolute", inset: 0 }}>
        <polyline points={line} fill="none" stroke={K.ink} strokeWidth={4} strokeLinejoin="round" />
      </svg>
      {head && <Dot x={head.x} y={head.y} />}
      {T.slice(0, n).map((t, i) => {
        const p = Math.min(1, shown - i);
        const cells: ("q" | "a")[] = [...Array(t.q).fill("q"), ...Array(t.a).fill("a")];
        return (
          <div key={t.id} style={{ position: "absolute", left: X0 + i * CW, top: 0, opacity: p }}>
            {cells.map((c, j) => (
              <div key={j} style={{ position: "absolute", top: BASE - (j + 1) * (SQ + GAP), width: SQ, height: SQ, borderRadius: 6, transform: `scale(${0.6 + 0.4 * p})`, background: c === "q" ? K.person : "rgba(242,241,239,0.85)", boxShadow: j >= cells.length - t.miss ? `0 0 0 3px ${K.fail}` : "none" }} />
            ))}
            <div style={{ position: "absolute", top: BASE + 14, width: SQ + 30, left: -15, textAlign: "center", fontFamily: MONO, fontSize: 20, color: K.muted }}>{t.id}</div>
          </div>
        );
      })}
      <div style={{ position: "absolute", left: X0 - 20, top: 52, display: "flex", gap: 22, alignItems: "center" }}>
        <span style={{ width: 24, height: 24, borderRadius: 5, background: K.person }} /><span style={{ fontSize: 28, color: K.ink2 }}>a question she answered</span>
        <span style={{ width: 24, height: 24, borderRadius: 5, background: "rgba(242,241,239,0.85)", marginLeft: 16 }} /><span style={{ fontSize: 28, color: K.ink2 }}>an assumption she approved</span>
        <span style={{ marginLeft: 16 }}><Chip size={20}>Illustration</Chip></span>
      </div>
      {/* the readout, large enough to read muted */}
      <div style={{ position: "absolute", left: 1400, top: 150, width: 440, opacity: n > 0 ? 1 : 0 }}>
        <div style={{ fontSize: 30, color: K.ink2 }}>Guessed right</div>
        <div style={{ fontWeight: 600, fontSize: 120, letterSpacing: "-0.05em", lineHeight: 1, fontVariantNumeric: "tabular-nums" }}>{RATE[Math.max(0, n - 1)]}%</div>
        <div style={{ fontSize: 30, color: K.ink2, marginTop: 34 }}>Questions on this ticket</div>
        <div style={{ fontWeight: 600, fontSize: 120, letterSpacing: "-0.05em", lineHeight: 1, color: cur.q > 0 ? K.personText : K.ink }}>{cur.q}</div>
        <div style={{ fontWeight: 600, fontSize: 50, letterSpacing: "-0.03em", marginTop: 34 }}>{LEVEL[cur.lvl]}</div>
        {cur.id === "16" && <div style={{ fontSize: 30, color: K.ink2, marginTop: 10 }}>It touches sign-in, so it asked anyway</div>}
      </div>
    </>
  );
};

export const AsksLess: React.FC = () => {
  const f = useCurrentFrame();
  const shown = interpolate(f, [b(1), b(15)], [0, 14], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  return (
    <Stage hy={30}>
      <Cam rx={interpolate(f, [0, 343], [8, 2])} s={interpolate(f, [0, 343], [1.0, 1.03])}>
        <Chart shown={shown} f={f} />
      </Cam>
      <Super at={b(3)} text="It asks less as it learns you" />
    </Stage>
  );
};

/* 18 · FACT-18 at C2: the spec states its assumptions. alice corrects one at /approve. It steps back to C1. */
export const Wrong: React.FC = () => {
  const f = useCurrentFrame();
  const corr = lerp(f, b(2), b(2) + 12, 0, 1);
  const down = lerp(f, b(4), b(4) + 10, 0, 1);
  return (
    <Stage>
      <Cam rx={5} s={interpolate(f, [0, 137], [1.02, 1.07])}>
        <AbsoluteFill style={{ alignItems: "center", paddingTop: 90 }}>
          <Panel w={1400} pad={46}>
            <div style={{ display: "flex", alignItems: "center", gap: 16 }}>
              <Mono size={26} color={K.ink}>spec.md</Mono><Mono size={22}>FACT-18 · Due-date reminders</Mono>
              <span style={{ marginLeft: "auto", position: "relative" }}>
                <span style={{ opacity: 1 - down }}><Chip size={24}>C2 · no question round</Chip></span>
                <span style={{ position: "absolute", right: 0, top: 0, opacity: down, whiteSpace: "nowrap" }}><Chip size={24}>C1 · asks the blockers again</Chip></span>
              </span>
            </div>
            <div style={{ marginTop: 26, padding: "24px 28px", borderRadius: 16, background: K.surface2, boxShadow: `inset 0 0 0 1px ${K.hair2}` }}>
              <div style={{ fontSize: 28, fontWeight: 600, color: K.ink2 }}>Assumptions</div>
              <div style={{ fontSize: 36, marginTop: 14, letterSpacing: "-0.02em", position: "relative" }}>
                <span style={{ textDecoration: corr > 0.5 ? "line-through" : "none", textDecorationColor: K.person, color: corr > 0.5 ? K.muted : K.ink }}>Remind the day before at 9:00</span>
                <Mono size={22} style={{ marginLeft: 18 }}>from an earlier answer</Mono>
              </div>
              <div style={{ fontSize: 36, marginTop: 10, letterSpacing: "-0.02em" }}>Reminders go to the assignee</div>
            </div>
          </Panel>
          <div style={{ display: "flex", alignItems: "center", gap: 16, marginTop: 26, alignSelf: "flex-start", marginLeft: 260, opacity: corr, transform: `translateY(${(1 - corr) * 18}px)` }}>
            <Avatar who="A" size={46} />
            <div style={{ padding: "14px 26px", borderRadius: 14, background: K.personSoft, boxShadow: "inset 0 0 0 1px rgba(242,106,36,0.5)", fontSize: 32, color: K.ink }}>
              9:00 in the assignee’s time zone, weekdays only
            </div>
          </div>
        </AbsoluteFill>
      </Cam>
      <Super at={b(0.5)} text="Wrong once, and it asks again" />
    </Stage>
  );
};

/* 18b · At merge the Lead's retro writes a lesson from alice's correction. It starts pending and is served to the
   PM and Lead on the next ticket; it goes live after it helps 2 tickets (README, Phase 3). */
export const Lessons: React.FC = () => {
  const f = useCurrentFrame();
  const app = lerp(f, 0, 16, 0, 1);
  const t = lerp(f, b(2), b(5), 0, 1, inOut);
  const lx = interpolate(t, [0, 1], [190, 1030]);
  const ly = 520 - Math.sin(t * Math.PI) * 170;
  const served = lerp(f, b(5.2), b(5.2) + 10, 0, 1);
  const card = (key: string, title: string, sub: string, x: number, lit = 0) => (
    <div style={{ position: "absolute", left: x, top: 260, opacity: app }}>
      <Panel w={700} h={470} pad={40} lit={lit}>
        <Mono size={24}>{key}</Mono>
        <div style={{ fontSize: 44, fontWeight: 600, letterSpacing: "-0.03em", marginTop: 12 }}>{title}</div>
        <div style={{ fontSize: 28, color: K.ink2, marginTop: 8 }}>{sub}</div>
      </Panel>
    </div>
  );
  return (
    <Stage>
      <Cam rx={5} s={interpolate(f, [0, 137], [1, 1.04])}>
        {card("FACT-18 · merged", "Due-date reminders", "The Lead’s retro, at merge", 150)}
        {card("FACT-19 · new", "Snooze a reminder", "The PM and Lead start here", 1010, served)}
        <div style={{ position: "absolute", left: lx, top: ly, opacity: lerp(f, b(0.6), b(1.2), 0, 1), transform: `rotate(${Math.sin(t * Math.PI) * -2}deg)` }}>
          <Panel w={640} pad={28} style={{ background: "#232321", boxShadow: `inset 0 0 0 1px ${K.hair2}, 0 30px 70px rgba(0,0,0,0.8)` }}>
            <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
              <Mono size={22}>lesson</Mono>
              <Chip size={20}>{served > 0.5 ? "served · on trial" : "pending"}</Chip>
            </div>
            <div style={{ fontSize: 32, fontWeight: 500, marginTop: 12, letterSpacing: "-0.02em", lineHeight: 1.25 }}>Reminders: 9:00 in the assignee’s time zone, weekdays only</div>
          </Panel>
          <Dot x={-24} y={40} />
        </div>
      </Cam>
      <Super at={b(0.5)} text="Every merge teaches the next ticket" size={88} />
    </Stage>
  );
};

/* 19 · Scores tick; Verbosity fails (FACT-3, 0.00); the improver opens a pull request against the factory itself:
   software-factory#1, its real title and change. A person merges it. */
const SC: [string, number][] = [
  ["Spec coverage", 1], ["Stage compliance", 1], ["Assumption accuracy", 1], ["Pattern conformance", 1],
  ["Redundant tests", 1], ["Scope creep", 1], ["Human feedback", 1], ["Verbosity", 0],
];
export const Fixes: React.FC = () => {
  const f = useCurrentFrame();
  const pr = lerp(f, b(6.5), b(7.5), 0, 1);
  const merged = lerp(f, b(11), b(11) + 10, 0, 1);
  return (
    <Stage>
      <Cam rx={6} s={interpolate(f, [0, 274], [1, 1.04])}>
        <div style={{ position: "absolute", left: 180, top: 80, opacity: 1 - pr * 0.75, filter: pr > 0.02 ? `blur(${pr * 4}px)` : undefined }}>
          <Panel w={1560} pad={40}>
            <div style={{ display: "flex", alignItems: "center", gap: 16 }}>
              <span style={{ fontSize: 30, fontWeight: 600 }}>Scorers</span><Mono size={22}>8 online evals grade every run · FACT-3</Mono>
            </div>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(4, minmax(0,1fr))", gap: 14, marginTop: 24 }}>
              {SC.map(([n, v], i) => {
                const at = b(0.5) + i * 6;
                const p = lerp(f, at, at + 10, 0, 1);
                const bad = v < 0.8;
                return (
                  <div key={n} style={{ height: 120, borderRadius: 14, background: bad && p > 0.9 ? "rgba(242,112,111,0.08)" : K.surface2, boxShadow: bad && p > 0.9 ? "inset 0 0 0 1px rgba(242,112,111,0.5)" : "none", padding: "16px 20px", boxSizing: "border-box", opacity: 0.3 + 0.7 * p }}>
                    <div style={{ fontSize: 26, color: K.ink2 }}>{n}</div>
                    <div style={{ display: "flex", alignItems: "center", gap: 12, marginTop: 10 }}>
                      {bad ? <Cross size={30} /> : <Check size={30} p={p} />}
                      <span style={{ fontFamily: MONO, fontSize: 34, color: bad ? K.fail : K.ink }}>{(v * p).toFixed(2)}</span>
                    </div>
                  </div>
                );
              })}
            </div>
          </Panel>
        </div>
        <div style={{ position: "absolute", left: 260, top: 230, opacity: pr, transform: `translateY(${(1 - pr) * 80}px)` }}>
          <Panel w={1400} pad={46} style={{ boxShadow: `inset 0 0 0 1px ${K.hair2}, 0 60px 120px -20px rgba(0,0,0,0.95)` }}>
            <div style={{ display: "flex", alignItems: "center", gap: 14 }}>
              <Chip size={22}>pull request</Chip><Mono size={24}>software-factory #1 · opened by the improver</Mono>
              <span style={{ position: "relative", width: 30, height: 22, marginLeft: 10 }}><Dot x={11} y={11} /></span>
            </div>
            <div style={{ fontSize: 44, fontWeight: 600, letterSpacing: "-0.03em", lineHeight: 1.18, marginTop: 18 }}>[improver] Improve Verbosity: Ask each question in one sentence of at most 20 words</div>
            <div style={{ marginTop: 24, display: "flex", gap: 16, alignItems: "center" }}>
              <Mono size={26} color={K.ink}>factory/skills/brevity/SKILL.md</Mono><Mono size={26} color={K.pass}>+5</Mono>
              <Mono size={24} style={{ marginLeft: 18 }}>factory validate passes</Mono>
            </div>
            <div style={{ display: "flex", alignItems: "center", gap: 16, marginTop: 28, paddingTop: 22, borderTop: `1px solid ${K.hair}`, opacity: 0.35 + 0.65 * merged }}>
              <Avatar who="K" size={44} />
              <span style={{ fontSize: 30, fontWeight: 500 }}>{merged > 0.5 ? "Merged by a person" : "Waiting for a person to review"}</span>
              {merged > 0.5 && <Check size={34} color={K.person} p={merged} />}
            </div>
          </Panel>
        </div>
      </Cam>
      <Super at={b(8)} text="And it fixes how it works" small="Every change, through a pull request you approve" smallAt={b(11.5)} />
    </Stage>
  );
};

/* 20 · Wide: the real console's line (dark theme), framed as a window. Tickets move; amber pulses where people act.
   Pull back until it is a small, quiet object in the dark. Seeded demo data, labelled as such. */
export const Wide: React.FC = () => {
  const f = useCurrentFrame();
  const t = lerp(f, 0, 206, 0, 1, inOut);
  const k = interpolate(t, [0, 1], [0.78, 0.36]);
  const W = 2968, H = 1576 + 110;
  const dots = [0, 0.25, 0.5, 0.75].map((ph, i) => {
    const u = ((f / 206) * 0.8 + ph) % 1;
    const seg = u * 16;
    const idx = Math.floor(seg), fr = seg - idx;
    const pos = (j: number) => (j <= 8 ? [XS[j], TOP] : [XS[16 - j], BOT]);
    const [x1, y1] = pos(idx), [x2, y2] = pos(Math.min(16, idx + 1));
    return <Dot key={i} x={x1 + (x2 - x1) * fr} y={110 + y1 + (y2 - y1) * fr} size={32} />;
  });
  const pulse = 0.5 + 0.5 * Math.sin(f / 9);
  return (
    <Stage hy={45}>
      <div style={{ position: "absolute", left: 960 - (W / 2) * k, top: 430 - (H / 2) * k, width: W, height: H, transform: `scale(${k})`, transformOrigin: "0 0", borderRadius: 44, overflow: "hidden", background: "#121211", boxShadow: `0 0 0 3px ${K.hair2}, 0 80px 200px rgba(0,0,0,0.9)` }}>
        <div style={{ height: 110, display: "flex", alignItems: "center", gap: 22, padding: "0 50px", borderBottom: `2px solid ${K.hair}` }}>
          <Mark size={56} />
          <span style={{ fontFamily: SANS, fontWeight: 600, fontSize: 40, color: K.ink }}>Software Factory</span>
          <Mono size={32}>the line</Mono>
          <span style={{ marginLeft: "auto" }}><Chip size={30}>Demo data</Chip></span>
        </div>
        <Img src={staticFile("caps/line-panel.png")} style={{ width: 2968, height: 1576, display: "block" }} />
        <div style={{ position: "absolute", left: 0, top: 110, width: W, height: 1576 }}>
          {[XS[2], XS[4], XS[6]].map((x) => <Halo key={x} x={x} y={TOP} p={0.5 + 0.5 * pulse} amber />)}
          <Halo x={XS[6]} y={BOT} p={0.5 + 0.5 * pulse} amber />
        </div>
        {dots}
      </div>
      <Super at={b(4)} text="A factory that answers to you" />
    </Stage>
  );
};

/* 21 · The lockup on paper, then the call to action. */
export const End: React.FC = () => {
  const f = useCurrentFrame();
  const draw = lerp(f, 6, 40, 0, 1);
  return (
    <AbsoluteFill style={{ background: K.paper, alignItems: "center", justifyContent: "center" }}>
      <div style={{ display: "flex", flexDirection: "column", alignItems: "center", transform: `scale(${interpolate(f, [0, 206], [1, 1.03])})` }}>
        <Rise at={4} dur={20} y={0}><Mark size={150} ink={K.paperInk} draw={draw} /></Rise>
        <Rise at={b(1)} dur={22}>
          <div style={{ fontFamily: SANS, fontWeight: 600, fontSize: 130, letterSpacing: "-0.05em", color: K.paperInk, marginTop: 26 }}>Software Factory</div>
        </Rise>
        <Rise at={b(3)} dur={22}>
          <div style={{ display: "flex", alignItems: "center", gap: 26, marginTop: 34 }}>
            <span style={{ fontFamily: SANS, fontWeight: 500, fontSize: 58, letterSpacing: "-0.03em", color: K.paperInk2 }}>Write the ticket. <span style={{ color: K.paperInk }}>Review the pull request.</span></span>
          </div>
        </Rise>
      </div>
      <Rise at={b(6)} dur={20} style={{ position: "absolute", bottom: 150 }}>
        <span style={{ fontFamily: MONO, fontSize: 36, color: K.paperInk, background: "#efeeec", borderRadius: 12, padding: "12px 26px", boxShadow: "inset 0 0 0 1px rgba(20,18,16,0.16)" }}>factory console</span>
      </Rise>
      <div style={{ position: "absolute", bottom: 56, fontFamily: SANS, fontSize: 26, color: K.paperInk2, opacity: lerp(f, b(6), b(7), 0, 1) }}>
        Demonstration with a scripted model; results vary.
      </div>
    </AbsoluteFill>
  );
};

export { ease, Cross };
