import React from "react";
import { AbsoluteFill, Img, interpolate, staticFile, useCurrentFrame } from "remotion";
import { b } from "../timeline";
import { K, SANS, MONO, ease, inOut, Stage, Rise, Super, Panel, Mono, Chip, Avatar, Dot, Check, Lock, Cam, lerp, typed } from "../kit";

const TITLE = "Export a project’s tasks as CSV";
const DESC = "People want to download a project’s tasks as a CSV file to share them or open them in a spreadsheet.";

/* The golden ticket, as the tracker shows it. */
const TicketCard: React.FC<{ caret?: boolean; assignee?: number }> = ({ caret, assignee = 0 }) => (
  <Panel w={1180} pad={56}>
    <div style={{ display: "flex", alignItems: "center", gap: 16 }}>
      <Mono size={26}>FACT-8</Mono>
      <Chip>Story</Chip>
    </div>
    <div style={{ fontWeight: 600, fontSize: 68, letterSpacing: "-0.035em", lineHeight: 1.08, marginTop: 26 }}>
      {TITLE}
      {caret && <span style={{ display: "inline-block", width: 5, height: 64, background: K.ink, marginLeft: 8, verticalAlign: "-8px" }} />}
    </div>
    <div style={{ fontSize: 30, color: K.ink2, lineHeight: 1.4, marginTop: 20, letterSpacing: "-0.01em", maxWidth: 1000 }}>{DESC}</div>
    <div style={{ display: "flex", gap: 64, marginTop: 44, paddingTop: 30, borderTop: `1px solid ${K.hair}` }}>
      <div style={{ display: "flex", alignItems: "center", gap: 16 }}>
        <Mono size={24}>reporter</Mono><Avatar who="A" size={40} /><span style={{ fontSize: 30, fontWeight: 500 }}>alice</span>
      </div>
      <div style={{ display: "flex", alignItems: "center", gap: 16 }}>
        <Mono size={24}>assignee</Mono>
        <div style={{ position: "relative", height: 44, width: 300 }}>
          <span style={{ position: "absolute", top: 4, fontSize: 30, color: K.muted, opacity: 1 - assignee }}>Unassigned</span>
          <span style={{ position: "absolute", top: 4, fontSize: 30, fontWeight: 500, display: "flex", alignItems: "center", gap: 12, opacity: assignee, transform: `translateY(${(1 - assignee) * 14}px)` }}>
            <Avatar who="F" person={false} size={40} />factory-bot
          </span>
        </div>
      </div>
    </div>
  </Panel>
);

/* 1 · Black. The ticket fades up, macro on the title. A cursor blinks once. */
export const Ticket: React.FC = () => {
  const f = useCurrentFrame();
  const up = lerp(f, 2, 34, 0, 1, inOut);
  const s = interpolate(f, [0, 103], [1.42, 1.3]);
  const caret = f > 52 && f < 72;
  return (
    <Stage haze={up}>
      <Cam s={s} x={interpolate(f, [0, 103], [250, 215])} y={interpolate(f, [0, 103], [170, 140])} rx={6}>
        <AbsoluteFill style={{ alignItems: "center", justifyContent: "center", opacity: up, filter: `blur(${(1 - up) * 6}px)` }}>
          <TicketCard caret={caret} />
        </AbsoluteFill>
      </Cam>
    </Stage>
  );
};

/* 2 · The assignee becomes factory-bot. The green dot appears and starts to travel. */
export const Assign: React.FC = () => {
  const f = useCurrentFrame();
  const s = interpolate(f, [0, 103], [1.0, 0.93], { easing: inOut });
  const as = lerp(f, b(1.5), b(1.5) + 10, 0, 1);
  const dotIn = lerp(f, b(3.2), b(3.2) + 8, 0, 1);
  const dx = interpolate(f, [b(3.2), 103], [40, 1500], { extrapolateLeft: "clamp", extrapolateRight: "clamp", easing: Easing2 });
  return (
    <Stage>
      <Cam s={s} rx={4} y={-40}>
        <AbsoluteFill style={{ alignItems: "center", justifyContent: "center" }}>
          <TicketCard assignee={as} />
        </AbsoluteFill>
      </Cam>
      <div style={{ position: "absolute", left: 0, right: 0, top: 930, height: 2, background: `linear-gradient(90deg, rgba(99,204,143,0.5), rgba(99,204,143,0) ${Math.min(100, (dx / 1920) * 100 + 4)}%)`, opacity: dotIn * 0.6, clipPath: `inset(0 ${100 - (dx / 1920) * 100}% 0 0)` }} />
      <Dot x={dx} y={931} o={dotIn} />
    </Stage>
  );
};
const Easing2 = inOut;

/* 3 · Hard cut to a paper card. Silence. */
export const CardIn: React.FC = () => (
  <AbsoluteFill style={{ background: K.paper, alignItems: "center", justifyContent: "center" }}>
    <div style={{ fontFamily: SANS, fontWeight: 600, fontSize: 118, letterSpacing: "-0.045em", lineHeight: 1.06, color: K.paperInk, textAlign: "center" }}>
      Tickets in<br />
      <span style={{ color: K.paperInk2 }}>Reviewed pull requests out</span>
    </div>
  </AbsoluteFill>
);

/* ---------------------------------------------------------------------------------------------- */
/* The line: the real console (dark theme), the panel "Every ticket, at its station".               */
/* Station centres in the 2x capture (2968 × 1576).                                                 */
/* ---------------------------------------------------------------------------------------------- */
export const LINE_IMG = { w: 2968, h: 1576 };
export const TOP = 288, BOT = 964;
export const XS = [160, 482, 806, 1128, 1450, 1774, 2096, 2418, 2742];
export const Halo: React.FC<{ x: number; y: number; p: number; amber?: boolean }> = ({ x, y, p, amber }) => (
  <div style={{ position: "absolute", left: x - 60, top: y - 60, width: 120, height: 120, borderRadius: 120, opacity: p, background: `radial-gradient(circle, ${amber ? "rgba(242,106,36,0.55)" : "rgba(99,204,143,0.55)"} 0%, rgba(0,0,0,0) 65%)` }} />
);
/** Place the capture so that image point (px, py) sits at screen (sx, sy), at scale k. */
export const LineShot: React.FC<{ px: number; py: number; k: number; sx?: number; sy?: number; children?: React.ReactNode }> = ({ px, py, k, sx = 960, sy = 470, children }) => (
  <div style={{ position: "absolute", left: sx - px * k, top: sy - py * k, width: LINE_IMG.w, height: LINE_IMG.h, transform: `scale(${k})`, transformOrigin: "0 0" }}>
    <Img src={staticFile("caps/line-panel.png")} style={{ width: LINE_IMG.w, height: LINE_IMG.h, borderRadius: 28 }} />
    {children}
  </div>
);

/* 4 · A slow dolly along the line. The dot reaches clarify and the camera holds there. */
export const Line: React.FC = () => {
  const f = useCurrentFrame();
  const t = lerp(f, 0, 190, 0, 1, inOut);
  const px = interpolate(t, [0, 1], [300, 640]);
  const k = interpolate(t, [0, 1], [1.05, 0.82]);
  const travel = lerp(f, b(1), b(6), 0, 1, inOut);
  const x = interpolate(travel, [0, 1], [XS[0], XS[1]]);
  return (
    <Stage>
      <Cam rx={14} ry={-6} origin="50% 60%">
        <LineShot px={px} py={TOP + 60} k={k} sy={420}>
          <Halo x={XS[0]} y={TOP} p={1 - travel * 0.6} />
          <Halo x={XS[1]} y={TOP} p={lerp(f, b(6), b(6) + 10, 0, 1)} />
          <Dot x={x} y={TOP} size={30} />
        </LineShot>
      </Cam>
      <Super at={b(6)} text="Every step between, automatic" />
    </Stage>
  );
};

/* 5 · The thread: three short numbered questions type in. Push in on question 2. */
export const QUESTIONS = [
  "What should the user see when this works as intended?",
  "Which columns should the export include, and in what order?",
  "Which users should be able to use this?",
];
export const Questions: React.FC = () => {
  const f = useCurrentFrame();
  const push = lerp(f, b(4.5), b(8), 0, 1, inOut);
  return (
    <Stage>
      <Cam s={1 + push * 0.22} y={push * -10} rx={5} origin="50% 62%">
        <AbsoluteFill style={{ alignItems: "center", paddingTop: 120 }}>
          <Panel w={1400} pad={52}>
            <div style={{ display: "flex", alignItems: "center", gap: 16 }}>
              <Avatar who="F" person={false} size={46} />
              <span style={{ fontSize: 30, fontWeight: 500 }}>factory-bot</span>
              <Mono size={24}>PM · on FACT-8</Mono>
            </div>
            <div style={{ fontSize: 34, color: K.ink2, marginTop: 28 }}>A few questions before we build this:</div>
            <div style={{ marginTop: 22, display: "flex", flexDirection: "column", gap: 20 }}>
              {QUESTIONS.map((q, i) => {
                const at = b(1 + i);
                const dim = i === 2 ? 0 : push;
                return (
                  <div key={q} style={{ display: "flex", gap: 22, fontSize: 42, fontWeight: 500, letterSpacing: "-0.02em", lineHeight: 1.25, minHeight: 54, opacity: 1 - dim * 0.65, filter: dim > 0.02 ? `blur(${dim * 3}px)` : undefined }}>
                    <span style={{ color: K.muted, width: 34 }}>{f >= at ? `${i + 1}.` : ""}</span>
                    <span>{typed(q, f, at, 4.2)}</span>
                  </div>
                );
              })}
            </div>
          </Panel>
        </AbsoluteFill>
      </Cam>
      <Super at={b(1)} text="It asks first" />
    </Stage>
  );
};

/* 6 · Split frame. Left: the question as alice sees it, and her reply. Right: the guess the factory sealed
   before it asked. The prediction text is the scripted PM's own (harness/fake.py). */
export const Guess: React.FC = () => {
  const f = useCurrentFrame();
  const reply = lerp(f, b(2), b(2) + 12, 0, 1);
  const slide = lerp(f, b(3.2), b(3.2) + 16, 0, 1);
  const match = lerp(f, b(6), b(6) + 10, 0, 1);
  return (
    <Stage>
      <Cam rx={4} s={interpolate(f, [0, 206], [1, 1.04])}>
        <div style={{ position: "absolute", left: 110, top: 120 }}>
          <Panel w={820} pad={46}>
            <Mono size={24}>FACT-8 · question 3 of 3</Mono>
            <div style={{ fontSize: 44, fontWeight: 600, letterSpacing: "-0.03em", lineHeight: 1.18, marginTop: 18 }}>{QUESTIONS[2]}</div>
            <div style={{ display: "flex", alignItems: "flex-start", gap: 16, marginTop: 40, opacity: reply, transform: `translateY(${(1 - reply) * 18}px)` }}>
              <Avatar who="A" size={44} />
              <div style={{ padding: "16px 24px", borderRadius: 16, background: K.personSoft, boxShadow: "inset 0 0 0 1px rgba(242,106,36,0.45)", fontSize: 32, fontWeight: 500, letterSpacing: "-0.02em" }}>
                Members of the project
              </div>
            </div>
          </Panel>
        </div>
        <div style={{ position: "absolute", left: 1000, top: 150, opacity: slide, transform: `translateX(${(1 - slide) * 160}px)` }}>
          <Panel w={810} pad={46} style={{ background: "linear-gradient(160deg, #1f1f1d, #141413)" }}>
            <div style={{ display: "flex", alignItems: "center", gap: 14 }}>
              <Lock size={34} />
              <span style={{ fontSize: 32, fontWeight: 600 }}>Sealed guess</span>
              <Mono size={22} style={{ marginLeft: "auto" }}>sealed before the question was posted</Mono>
            </div>
            <div style={{ fontSize: 40, fontWeight: 500, letterSpacing: "-0.025em", marginTop: 26 }}>members of the project</div>
            <div style={{ display: "flex", gap: 24, marginTop: 24, alignItems: "center" }}>
              <Mono size={22}>confidence 0.70</Mono>
              <Mono size={22}>sha256 3f9a…c21e</Mono>
              <div style={{ marginLeft: "auto", display: "flex", alignItems: "center", gap: 10, opacity: match, transform: `scale(${0.9 + 0.1 * match})` }}>
                <Check p={match} size={34} /><span style={{ color: K.pass, fontSize: 28, fontWeight: 600 }}>Match</span>
              </div>
            </div>
          </Panel>
        </div>
      </Cam>
      <Super at={b(1)} text="It guesses the answer, and keeps it sealed" small="So it never sways yours" smallAt={b(6.5)} size={84} />
    </Stage>
  );
};

/* 7 · The spec, then /approve. The station turns from amber to green. */
const SPEC: [string, string, string][] = [
  ["a project member", "they choose Export", "a CSV of every task downloads"],
  ["the CSV", "it opens", "the columns are title, status, priority, due date"],
  ["someone outside the project", "they try to export", "they get no file"],
];
export const Spec: React.FC = () => {
  const f = useCurrentFrame();
  const under = lerp(f, b(1.5), b(2.5), 0, 1, inOut);
  const reply = lerp(f, b(3.5), b(3.5) + 10, 0, 1);
  const ok = lerp(f, b(4.2), b(4.2) + 10, 0, 1);
  return (
    <Stage>
      <Cam rx={5} s={interpolate(f, [0, 137], [1.02, 1.06])} y={-30}>
        <AbsoluteFill style={{ alignItems: "center", paddingTop: 70 }}>
          <Panel w={1460} pad={46}>
            <div style={{ display: "flex", alignItems: "center", gap: 16 }}>
              <Mono size={26} color={K.ink}>spec.md</Mono><Mono size={22}>v1 · FACT-8</Mono>
              <span style={{ marginLeft: "auto", position: "relative" }}>
                <span style={{ opacity: 1 - ok }}><Chip tone="person">awaiting approval</Chip></span>
                <span style={{ position: "absolute", right: 0, top: 0, opacity: ok }}><Chip tone="pass">approved</Chip></span>
              </span>
            </div>
            <div style={{ display: "flex", flexDirection: "column", gap: 14, marginTop: 26 }}>
              {SPEC.map(([g, w, t], i) => (
                <div key={i} style={{ fontSize: 31, lineHeight: 1.35, letterSpacing: "-0.015em", opacity: lerp(f, i * 5, i * 5 + 12, 0, 1) }}>
                  <span style={{ color: K.muted }}>Given</span> {g} · <span style={{ color: K.muted }}>when</span> {w} · <span style={{ color: K.muted }}>then</span> {t}
                </div>
              ))}
            </div>
            <div style={{ marginTop: 30, paddingTop: 24, borderTop: `1px solid ${K.hair}`, fontSize: 32, color: K.ink2 }}>
              Reply <span style={{ position: "relative", color: K.ink, fontFamily: MONO }}>/approve
                <svg width={190} height={22} viewBox="0 0 190 22" style={{ position: "absolute", left: -10, top: 36, overflow: "visible" }}>
                  <path d="M4 12 C 50 4, 120 18, 186 8" fill="none" stroke={K.person} strokeWidth={5} strokeLinecap="round" pathLength={1} strokeDasharray="1" strokeDashoffset={1 - under} />
                </svg>
              </span> to start the build
            </div>
          </Panel>
          <div style={{ display: "flex", alignItems: "center", gap: 16, marginTop: 26, alignSelf: "flex-start", marginLeft: 290, opacity: reply, transform: `translateY(${(1 - reply) * 18}px)` }}>
            <Avatar who="A" size={46} />
            <div style={{ padding: "14px 26px", borderRadius: 14, background: K.personSoft, boxShadow: "inset 0 0 0 1px rgba(242,106,36,0.5)", fontFamily: MONO, fontSize: 32, color: K.personText }}>/approve</div>
          </div>
        </AbsoluteFill>
      </Cam>
      <Super at={b(0.5)} text="Nothing is built until you approve" size={88} />
    </Stage>
  );
};

/* 8 · The team: one row per stretch of the line (the landing page roster), each handing on a file. */
const ROSTER: { grp: string; when: string; who: string[]; out: string }[] = [
  { grp: "Clarify", when: "before any code", who: ["PM", "TPM"], out: "spec.md" },
  { grp: "Build", when: "in its own worktree", who: ["Dev"], out: "diff + tests" },
  { grp: "Verify", when: "all four at once", who: ["QA", "E2E", "Perf", "Security"], out: "results ×4" },
  { grp: "Ship and run", when: "after the merge", who: ["Release", "Incident", "Charter"], out: "release.md" },
  { grp: "Score", when: "after each run", who: ["Scorers ×8", "Improver"], out: "improvement PRs" },
];
export const Team: React.FC = () => {
  const f = useCurrentFrame();
  const tilt = interpolate(f, [0, 274], [16, 4], { easing: inOut });
  const ty = interpolate(f, [0, 274], [40, -30], { easing: inOut });
  const ROW = 118;
  const active = Math.min(4, Math.max(0, Math.floor((f - b(0.5)) / b(2))));
  const dy = interpolate(f, [b(0.5), b(8.5)], [0, 4 * ROW], { extrapolateLeft: "clamp", extrapolateRight: "clamp", easing: inOut });
  return (
    <Stage>
      <Cam rx={tilt} y={ty} origin="50% 30%">
        <div style={{ position: "absolute", left: 170, top: 90, width: 1580 }}>
          {ROSTER.map((r, i) => {
            const at = b(0.5 + i * 2);
            const p = lerp(f, at, at + 14, 0, 1);
            return (
              <div key={r.grp} style={{ position: "absolute", top: i * ROW, left: 0, right: 0, height: ROW - 14, display: "flex", alignItems: "center", gap: 26, padding: "0 30px", borderRadius: 18, background: K.surface, boxShadow: `inset 0 0 0 1px ${i === active ? "rgba(99,204,143,0.35)" : K.hair}`, opacity: p, transform: `translateY(${(1 - p) * 30}px)` }}>
                <div style={{ width: 250 }}>
                  <div style={{ fontFamily: SANS, fontWeight: 600, fontSize: 38, letterSpacing: "-0.03em", color: K.ink }}>{r.grp}</div>
                  <Mono size={20}>{r.when}</Mono>
                </div>
                <div style={{ display: "flex", gap: 12, flex: 1, flexWrap: "wrap" }}>
                  {r.who.map((w) => <span key={w} style={{ fontFamily: SANS, fontWeight: 500, fontSize: 28, color: K.ink, background: K.surface2, boxShadow: `inset 0 0 0 1px ${K.hair2}`, borderRadius: 10, padding: "8px 18px" }}>{w}</span>)}
                </div>
                <Mono size={26} color={K.muted}>hands on</Mono>
                <div style={{ width: 300, textAlign: "right", opacity: lerp(f, at + 10, at + 22, 0, 1), transform: `translateX(${(1 - lerp(f, at + 10, at + 22, 0, 1)) * 40}px)` }}>
                  <span style={{ fontFamily: MONO, fontSize: 30, color: K.ink, background: "rgba(242,241,239,0.06)", boxShadow: `inset 0 0 0 1px ${K.hair2}`, borderRadius: 10, padding: "10px 18px" }}>{r.out}</span>
                </div>
              </div>
            );
          })}
          <Dot x={-34} y={(ROW - 14) / 2 + dy} o={lerp(f, b(0.5), b(1), 0, 1)} />
        </div>
      </Cam>
      <Super at={b(1.5)} outAt={b(8.2)} text="Specialists, each with one job" />
      <Super at={b(9)} text="Each hands on a file, not a chat history" size={84} scrim={false} />
    </Stage>
  );
};

/* 9 · The plan posts. At L1 a small or medium plan auto-approves after a 2-hour veto window (README, R4.1). */
export const Plan: React.FC = () => {
  const f = useCurrentFrame();
  const win = lerp(f, b(3), b(11), 0, 1, inOut);
  const lvl = lerp(f, b(9), b(9) + 12, 0, 1);
  const R = 120, C = 2 * Math.PI * R;
  const secs = Math.round(7200 * (1 - win));
  const hh = Math.floor(secs / 3600), mm = Math.floor((secs % 3600) / 60), ss = secs % 60;
  return (
    <Stage>
      <Cam rx={6} ry={interpolate(f, [0, 274], [-5, 3])} s={interpolate(f, [0, 274], [1, 1.04])}>
        <div style={{ position: "absolute", left: 150, top: 100 }}>
          <Panel w={1000} pad={46}>
            <div style={{ display: "flex", alignItems: "center", gap: 16 }}>
              <Mono size={26} color={K.ink}>plan.md</Mono><Mono size={22}>v1 · Lead · size M</Mono>
            </div>
            <div style={{ display: "flex", flexDirection: "column", gap: 18, marginTop: 26 }}>
              {["Add an export route for a project’s tasks", "Write the rows with the csv module", "Tests first: header, columns, permissions", "Files: api/export.py, tests/test_export.py"].map((s, i) => (
                <div key={s} style={{ display: "flex", gap: 20, fontSize: 32, letterSpacing: "-0.015em", opacity: lerp(f, b(0.5) + i * 6, b(0.5) + i * 6 + 12, 0, 1) }}>
                  <Mono size={28}>{i + 1}</Mono><span>{s}</span>
                </div>
              ))}
            </div>
          </Panel>
        </div>
        <div style={{ position: "absolute", left: 1240, top: 90, width: 520, display: "flex", flexDirection: "column", alignItems: "center", opacity: lerp(f, b(2.5), b(3), 0, 1) }}>
          <svg width={300} height={300} viewBox="-150 -150 300 300">
            <circle r={R} fill="none" stroke={K.hair2} strokeWidth={14} />
            <circle r={R} fill="none" stroke={K.ink} strokeWidth={14} strokeLinecap="round" strokeDasharray={`${C * win} ${C}`} transform="rotate(-90)" />
          </svg>
          <div style={{ position: "absolute", top: 108, fontFamily: MONO, fontSize: 46, color: K.ink, fontVariantNumeric: "tabular-nums" }}>{hh}:{String(mm).padStart(2, "0")}:{String(ss).padStart(2, "0")}</div>
          <div style={{ fontSize: 32, fontWeight: 500, marginTop: 18, color: K.ink }}>Veto window, then it goes ahead</div>
          <div style={{ fontSize: 26, color: K.ink2, marginTop: 6, textAlign: "center" }}>Large or sensitive plans always wait for you</div>
          <div style={{ marginTop: 22, opacity: lvl, transform: `translateY(${(1 - lvl) * 10}px)` }}>
            <Chip size={26}>L1 · earned</Chip>
          </div>
        </div>
      </Cam>
      <Super at={b(1)} text="Your gates. It earns the rest" />
    </Stage>
  );
};

export { ease };
