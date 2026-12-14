import React from "react";
import { AbsoluteFill, interpolate, useCurrentFrame } from "remotion";
import { b } from "../timeline";
import { K, SANS, MONO, inOut, Stage, Super, Panel, Mono, Chip, Avatar, Dot, Check, Cross, Lock, Cursor, Cam, lerp } from "../kit";

/* 10 · A glass box closes around the worktree. The walls carry the sandbox rules (sandbox/README.md). */
const RULES = ["no secrets", "allowlisted network", "2 CPUs", "thrown away after"];
export const Room: React.FC = () => {
  const f = useCurrentFrame();
  const close = lerp(f, b(0.5), b(3), 0, 1, inOut);
  const ry = interpolate(f, [0, 206], [-28, -16]);
  const W = 820, H = 470, D = 560;
  const wall = (w: number, h: number, t: string, o: number) => (
    <div style={{ position: "absolute", left: -w / 2, top: -h / 2, width: w, height: h, opacity: o, borderRadius: 6, background: "linear-gradient(160deg, rgba(242,241,239,0.10), rgba(242,241,239,0.03) 60%, rgba(242,241,239,0.06))", boxShadow: "inset 0 0 0 2px rgba(242,241,239,0.22)", transform: t }} />
  );
  const off = (1 - close) * 700;
  return (
    <Stage>
      <AbsoluteFill style={{ perspective: 2000, perspectiveOrigin: "50% 40%" }}>
        <div style={{ position: "absolute", left: 960, top: 430, transformStyle: "preserve-3d", transform: `rotateX(-14deg) rotateY(${ry}deg)` }}>
          {/* the worktree, inside */}
          <div style={{ position: "absolute", left: -300, top: -170, transform: "translateZ(0px)" }}>
            <Panel w={600} pad={30} style={{ background: "#121211" }}>
              <Mono size={24} color={K.ink}>pilot · worktree FACT-8</Mono>
              <div style={{ marginTop: 16, display: "flex", flexDirection: "column", gap: 8 }}>
                {["app/", "  api/export.py", "  api/tasks.py", "tests/", "  test_export.py"].map((l) => (
                  <Mono key={l} size={26} color={l.trim().endsWith("/") ? K.muted : K.ink}>{l.replace(/ /g, " ")}</Mono>
                ))}
              </div>
            </Panel>
          </div>
          {/* the walls fly in and close */}
          {wall(W, H, `translateZ(${D / 2 + off}px)`, close)}
          {wall(W, H, `translateZ(${-D / 2 - off}px)`, close)}
          {wall(D, H, `translateX(${-W / 2 - off}px) rotateY(90deg)`, close)}
          {wall(D, H, `translateX(${W / 2 + off}px) rotateY(90deg)`, close)}
          {wall(W, D, `translateY(${-H / 2 - off}px) rotateX(90deg)`, close)}
        </div>
      </AbsoluteFill>
      {/* the rules, set one per beat once the room is shut */}
      <div style={{ position: "absolute", left: 0, right: 0, top: 790, display: "flex", justifyContent: "center", gap: 22 }}>
        {RULES.map((r, i) => {
          const p = lerp(f, b(3.4 + i * 0.6), b(3.4 + i * 0.6) + 10, 0, 1);
          return <span key={r} style={{ opacity: p, transform: `translateY(${(1 - p) * 12}px)`, fontFamily: MONO, fontSize: 30, color: K.ink, background: "rgba(242,241,239,0.06)", boxShadow: `inset 0 0 0 1px ${K.hair2}`, borderRadius: 999, padding: "10px 24px" }}>{r}</span>;
        })}
      </div>
      <Super at={b(7)} text="It builds in a sealed room" scrim={false} />
    </Stage>
  );
};

/* 11–12 · Verify. Four rows tick green and it looks done. Then the sealed scenario slides in, red. */
const ROWS: [string, string][] = [["Tests", "46 passed"], ["Lint", "clean"], ["End-to-end", "6 flows"], ["Performance", "within 10% of main"]];
const VerifyPanel: React.FC<{ f: number; tickAt: (i: number) => number; sealed?: number; packet?: number; v2?: boolean }> = ({ f, tickAt, sealed = 0, packet = 0, v2 }) => (
  <Panel w={1180} pad={44}>
    <div style={{ display: "flex", alignItems: "center", gap: 16 }}>
      <Mono size={26} color={K.ink}>{v2 ? "verify-2" : "verify-1"}</Mono><Mono size={22}>FACT-8 · QA, E2E, Perf and Security, all at once</Mono>
    </div>
    <div style={{ display: "flex", flexDirection: "column", gap: 10, marginTop: 24 }}>
      {ROWS.map(([k, v], i) => {
        const p = lerp(f, tickAt(i), tickAt(i) + 8, 0, 1);
        return (
          <div key={k} style={{ display: "flex", alignItems: "center", gap: 22, height: 70, padding: "0 22px", borderRadius: 14, background: K.surface2, opacity: 0.35 + 0.65 * p }}>
            <Check p={p} size={38} />
            <span style={{ fontSize: 34, fontWeight: 500, width: 300, letterSpacing: "-0.02em" }}>{k}</span>
            <span style={{ fontSize: 32, color: K.ink2 }}>{v}</span>
          </div>
        );
      })}
      <div style={{ height: 70, position: "relative" }}>
        <div style={{ position: "absolute", inset: 0, display: "flex", alignItems: "center", gap: 22, padding: "0 22px", borderRadius: 14, background: v2 ? K.surface2 : "rgba(242,112,111,0.08)", boxShadow: v2 ? "none" : "inset 0 0 0 1px rgba(242,112,111,0.45)", opacity: sealed, transform: `translateX(${(1 - sealed) * 1300}px)` }}>
          {v2 ? <Check p={lerp(f, tickAt(4), tickAt(4) + 8, 0, 1)} size={38} /> : <Cross size={38} />}
          <span style={{ fontSize: 34, fontWeight: 500, width: 300, letterSpacing: "-0.02em", display: "flex", alignItems: "center", gap: 12 }}><Lock size={28} />Sealed</span>
          <span style={{ fontSize: 32, color: v2 ? K.ink2 : K.ink }}>a title with a comma and quotes</span>
          {!v2 && <span style={{ marginLeft: "auto", fontFamily: MONO, fontSize: 24, color: K.fail }}>failed</span>}
        </div>
      </div>
    </div>
    {packet > 0 && (
      <div style={{ marginTop: 22, display: "flex", alignItems: "center", gap: 16, opacity: packet }}>
        <Mono size={24}>back to the Dev:</Mono>
        <Chip tone="fail" size={24}>criterion 1 failed</Chip>
        <Mono size={24} style={{ marginLeft: "auto" }}>the scenario stays sealed</Mono>
      </div>
    )}
  </Panel>
);

export const Verify: React.FC = () => {
  const f = useCurrentFrame();
  return (
    <Stage>
      <Cam rx={6} s={interpolate(f, [0, 137], [1, 1.03])}>
        <AbsoluteFill style={{ alignItems: "center", paddingTop: 120 }}>
          <VerifyPanel f={f} tickAt={(i) => b(1 + i * 1.5)} />
        </AbsoluteFill>
        <Dot x={330} y={292 + Math.min(3, Math.floor(Math.max(0, f - b(1)) / b(1.5))) * 80} o={lerp(f, b(0.5), b(1), 0, 1)} />
      </Cam>
    </Stage>
  );
};

export const Catch: React.FC = () => {
  const f = useCurrentFrame();
  const slide = lerp(f, 6, 22, 0, 1);
  const packet = lerp(f, b(6), b(6) + 12, 0, 1);
  const push = lerp(f, 0, 206, 0, 1, inOut);
  return (
    <Stage hy={60}>
      <Cam rx={6 - push * 3} s={1.03 + push * 0.08} y={push * -40}>
        <AbsoluteFill style={{ alignItems: "center", paddingTop: 120 }}>
          <VerifyPanel f={f + 999} tickAt={() => 0} sealed={slide} packet={packet} />
        </AbsoluteFill>
      </Cam>
      <Super at={b(1.5)} outAt={b(7.5)} text="Tests it never saw" />
      <Super at={b(8.2)} text="So it can’t game them" scrim={false} />
    </Stage>
  );
};

/* 13 · Fast: verify-2 all green, the report, the pull request opens with the report attached. */
export const Shows: React.FC = () => {
  const f = useCurrentFrame();
  const out1 = lerp(f, b(3), b(3.6), 0, 1, inOut);
  const pr = lerp(f, b(3.4), b(4.2), 0, 1);
  return (
    <Stage>
      <Cam rx={5} s={1.02}>
        <AbsoluteFill style={{ alignItems: "center", paddingTop: 120, opacity: 1 - out1, transform: `scale(${1 - out1 * 0.06}) translateY(${-out1 * 40}px)` }}>
          <VerifyPanel f={f} tickAt={(i) => 2 + i * 5} sealed={1} v2 />
        </AbsoluteFill>
        <AbsoluteFill style={{ alignItems: "center", paddingTop: 130, opacity: pr, transform: `translateY(${(1 - pr) * 60}px)` }}>
          <Panel w={1240} pad={50}>
            <div style={{ display: "flex", alignItems: "center", gap: 16 }}>
              <Chip tone="pass" size={24}>Open</Chip>
              <Mono size={26}>pull request #14 · factory/FACT-8 → main</Mono>
            </div>
            <div style={{ fontSize: 58, fontWeight: 600, letterSpacing: "-0.035em", marginTop: 20 }}>Export a project’s tasks as CSV</div>
            <div style={{ display: "flex", gap: 18, marginTop: 30, alignItems: "center" }}>
              <div style={{ padding: "18px 26px", borderRadius: 14, background: K.surface2, boxShadow: `inset 0 0 0 1px ${K.hair2}`, display: "flex", gap: 14, alignItems: "center" }}>
                <Mono size={28} color={K.ink}>report.md</Mono><Mono size={22}>attached</Mono>
              </div>
              <span style={{ fontSize: 28, color: K.ink2 }}>Every criterion, with its evidence</span>
            </div>
          </Panel>
        </AbsoluteFill>
      </Cam>
      <Super at={b(4.2)} text="Then it shows its work" />
    </Stage>
  );
};

/* 14 · Macro on the merge box. A person's cursor, amber. Click. */
export const Merge: React.FC = () => {
  const f = useCurrentFrame();
  const mv = lerp(f, b(0.5), b(3.6), 0, 1, inOut);
  const cx = interpolate(mv, [0, 1], [1560, 1290]);
  const cy = interpolate(mv, [0, 1], [900, 322]);
  const press = lerp(f, b(4), b(4) + 4, 0, 1) * (1 - lerp(f, b(4) + 5, b(4) + 9, 0, 1));
  const merged = lerp(f, b(4.3), b(4.3) + 8, 0, 1);
  const hover = lerp(f, b(3.2), b(3.8), 0, 1);
  return (
    <Stage>
      <Cam s={1.12} rx={5} y={-10}>
        <AbsoluteFill style={{ alignItems: "center", paddingTop: 260 }}>
          <Panel w={1100} pad={40}>
            <div style={{ display: "flex", alignItems: "center", gap: 20 }}>
              <Check size={44} />
              <div style={{ flex: 1 }}>
                <div style={{ fontSize: 36, fontWeight: 600, letterSpacing: "-0.025em" }}>All checks have passed</div>
                <div style={{ fontSize: 26, color: K.ink2, marginTop: 4 }}>{merged > 0.5 ? "Merged by alice" : "This branch has no conflicts with main"}</div>
              </div>
              <div style={{ padding: "22px 34px", borderRadius: 14, fontSize: 30, fontWeight: 600, background: merged > 0.5 ? K.surface2 : hover > 0 ? K.person : K.surface2, color: merged > 0.5 ? K.ink : hover > 0.5 ? "#1a0d05" : K.ink, boxShadow: merged > 0.5 ? `inset 0 0 0 1px ${K.hair2}` : `0 0 ${50 * hover}px rgba(242,106,36,${0.5 * hover}), inset 0 0 0 1px ${K.hair2}`, transform: `scale(${1 - press * 0.04})` }}>
                {merged > 0.5 ? "Merged" : "Merge pull request"}
              </div>
            </div>
          </Panel>
        </AbsoluteFill>
        <Cursor x={cx} y={cy} o={lerp(f, b(0.3), b(0.8), 0, 1)} press={press} />
      </Cam>
      <Super at={b(1)} outAt={b(7.2)} text="It never merges its own work" />
    </Stage>
  );
};

/* 15 · After the merge: deploy, canary. A planted bad release (`factory release exercise --plant bad-summary`):
   the error line breaks the budget, it rolls back on its own and opens an incident with the failing request. */
export const Canary: React.FC = () => {
  const f = useCurrentFrame();
  const stages = ["merged", "deploy", "canary"];
  const spikeAt = b(4);
  const W = 1100, H = 250;
  const N = 60;
  const pts: string[] = [];
  const reveal = lerp(f, b(1.5), b(7), 0, 1, (x) => x);
  for (let i = 0; i <= N; i++) {
    const t = i / N;
    if (t > reveal) break;
    // 0% on stable, a spike over budget, then back to 0% after the rollback
    const e = t < 0.42 ? 0.02 : t < 0.5 ? 0.02 + (t - 0.42) / 0.08 * 0.9 : t < 0.6 ? 0.92 - (t - 0.5) / 0.1 * 0.9 : 0.02;
    pts.push(`${t * W},${H - e * H}`);
  }
  const rolled = lerp(f, b(6.3), b(6.3) + 10, 0, 1);
  const inc = lerp(f, b(7.5), b(7.5) + 14, 0, 1);
  const hot = f > spikeAt - 6 && f < b(6.3);
  return (
    <Stage hy={40}>
      <Cam rx={6} s={interpolate(f, [0, 206], [1, 1.04])}>
        <div style={{ position: "absolute", left: 360, top: 70, display: "flex", gap: 18, alignItems: "center" }}>
          {stages.map((s, i) => (
            <React.Fragment key={s}>
              <span style={{ opacity: lerp(f, b(i * 0.5), b(i * 0.5) + 8, 0.3, 1) }}><Chip size={28} tone={i === 2 && rolled > 0.5 ? "fail" : "plain"}>{s}</Chip></span>
              {i < 2 && <span style={{ width: 60, height: 2, background: K.hair2 }} />}
            </React.Fragment>
          ))}
          <span style={{ marginLeft: 18, opacity: rolled }}><Chip size={28} tone="pass">rolled back · stable</Chip></span>
        </div>
        <div style={{ position: "absolute", left: 360, top: 170 }}>
          <Panel w={1200} pad={40}>
            <div style={{ display: "flex", alignItems: "center", gap: 16 }}>
              <span style={{ fontSize: 30, fontWeight: 600 }}>Canary · 5xx share</span>
              <Mono size={22}>error budget 1%</Mono>
              <span style={{ marginLeft: "auto" }}><Chip size={20}>Demo data</Chip></span>
            </div>
            <svg width={W} height={H + 20} style={{ marginTop: 24, overflow: "visible" }}>
              <line x1={0} x2={W} y1={H - 0.1 * H} y2={H - 0.1 * H} stroke={K.muted} strokeDasharray="8 8" strokeWidth={2} />
              <polyline points={pts.join(" ")} fill="none" stroke={K.pass} strokeWidth={5} strokeLinejoin="round" strokeLinecap="round" />
              <polyline points={pts.slice(Math.round(0.42 * N), Math.round(0.6 * N) + 1).join(" ")} fill="none" stroke={K.fail} strokeWidth={6} strokeLinejoin="round" strokeLinecap="round" opacity={hot || rolled > 0 ? 1 : 0} />
            </svg>
          </Panel>
        </div>
        <div style={{ position: "absolute", left: 560, top: 640, opacity: inc, transform: `translateY(${(1 - inc) * 40}px)` }}>
          <Panel w={1000} pad={30}>
            <div style={{ display: "flex", alignItems: "center", gap: 14 }}>
              <Chip tone="fail" size={22}>incident</Chip>
              <span style={{ fontSize: 30, fontWeight: 500 }}>Canary over its error budget · ZeroDivisionError</span>
            </div>
            <Mono size={22} style={{ display: "block", marginTop: 12 }}>hot-fix ticket filed, with the failing request as a curl line</Mono>
          </Panel>
        </div>
      </Cam>
      <Super at={b(6.5)} text="And if it breaks, it rolls back" />
    </Stage>
  );
};

export { SANS, Avatar };
