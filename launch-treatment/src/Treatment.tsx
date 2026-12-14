import React from "react";
import { AbsoluteFill, Audio, Sequence, staticFile, useCurrentFrame, interpolate } from "remotion";
import { SCENES, barF, TOTAL } from "./timeline";
import { loadFonts } from "./look";
import { Ticket, Assign, CardIn, Line, Questions, Guess, Spec, Team, Plan } from "./scenes/actA";
import { Room, Verify, Catch, Shows, Merge, Canary } from "./scenes/actB";
import { OneMore, AsksLess, Wrong, Lessons, Fixes, Wide, End } from "./scenes/actC";
import { Sfx, duck } from "./sfx";

loadFonts();

export const MAP: Record<string, React.FC> = {
  Ticket, Assign, CardIn, Line, Questions, Guess, Spec, Team, Plan, Room, Verify, Catch, Shows, Merge, Canary,
  OneMore, AsksLess, Wrong, Lessons, Fixes, Wide, End,
};
// Hard cuts into and out of the paper cards and the black "One more thing"; soft dissolves elsewhere.
const HARD = new Set(["Assign", "CardIn", "Line", "OneMore", "AsksLess", "End"]);
export const XF = 8;
export const MUSIC = { src: "audio/music/tonight-edit.mp3", volume: 0.4 };

export const Shot: React.FC<{ dur: number; soft: boolean; children: React.ReactNode }> = ({ dur, soft, children }) => {
  const f = useCurrentFrame();
  const o = soft ? interpolate(f, [dur, dur + XF], [1, 0], { extrapolateLeft: "clamp", extrapolateRight: "clamp" }) : 1;
  return <AbsoluteFill style={{ opacity: o }}>{children}</AbsoluteFill>;
};

export type Props = { music: boolean };
export const Treatment: React.FC<Props> = ({ music }) => (
  <AbsoluteFill style={{ background: "#0a0a09" }}>
    {SCENES.map((s, i) => {
      const C = MAP[s.id];
      const from = barF(s.from);
      const dur = barF(s.to) - from;
      const next = SCENES[i + 1];
      const soft = !!next && !HARD.has(next.id) && !HARD.has(s.id);
      return (
        <Sequence key={s.id} name={s.title} from={from} durationInFrames={dur + (soft ? XF : 0)}>
          <Shot dur={dur} soft={soft}><C /></Shot>
        </Sequence>
      );
    })}
    {music && <Audio name="music: Tonight (edit, with silences)" src={staticFile(MUSIC.src)} volume={(f) => MUSIC.volume * duck(f)} />}
    <Sfx />
  </AbsoluteFill>
);
export { TOTAL };
