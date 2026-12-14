import React from "react";
import { AbsoluteFill, Audio, Sequence, staticFile } from "remotion";
import { SCENES, barF, TOTAL } from "./timeline";
import { loadFonts } from "./look";
import { ColdOpen, StepBack, Name, Team, Line, Build } from "./scenes/act1";
import { Verify, Sealed, PullRequest } from "./scenes/act2";
import { Predicts, Seal, CheckScene, Confidence } from "./scenes/act3";
import { Learns, Graded, Lessons, Improves } from "./scenes/act4";
import { YouDecide, People, Recap, Finale } from "./scenes/act5";
import { Sfx, duck } from "./sfx";
import { useCurrentFrame, interpolate } from "remotion";

// Every scene dissolves out over the next one (XF frames) and carries a slow push-in, so nothing sits still.
const XF = 10;
export const Shot: React.FC<{ dur: number; last: boolean; children: React.ReactNode }> = ({ dur, last, children }) => {
  const f = useCurrentFrame();
  const push = interpolate(f, [0, dur + XF], [1, last ? 1.035 : 1.025]);
  const o = last ? 1 : interpolate(f, [dur, dur + XF], [1, 0], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  return <AbsoluteFill style={{ opacity: o, transform: `scale(${push})` }}>{children}</AbsoluteFill>;
};

loadFonts();

export const MAP: Record<string, React.FC> = {
  ColdOpen, StepBack, Name, Team, Line, Build, Verify, Sealed, PullRequest,
  Predicts, Seal, Check: CheckScene, Confidence, Learns, Graded, Lessons, Improves,
  YouDecide, People, Recap, Finale,
};

export type KeynoteProps = { music: boolean };
// The music edit is one file, cut on the 8-bar phrase with a 0.1 s crossfade (see TREATMENT.md).
export const MUSIC = { src: "audio/music/cat-walk-edit.mp3", volume: 0.62 };

export const Keynote: React.FC<KeynoteProps> = ({ music }) => {
  return (
    <AbsoluteFill style={{ background: "#000" }}>
      {SCENES.map((s) => {
        const C = MAP[s.id];
        const from = barF(s.from);
        const dur = (s.id === "Finale" ? TOTAL : barF(s.to)) - from;
        const last = s.id === "Finale";
        return (
          <Sequence key={s.id} name={s.id} from={from} durationInFrames={dur + (last ? 0 : XF)}>
            <Shot dur={dur} last={last}><C /></Shot>
          </Sequence>
        );
      })}
      {music && (
        <Audio name="music: Cat Walk (edit: src bars 4–32 + 40–63)" src={staticFile(MUSIC.src)} volume={(f) => MUSIC.volume * duck(f)} />
      )}
      <Sfx />
    </AbsoluteFill>
  );
};
