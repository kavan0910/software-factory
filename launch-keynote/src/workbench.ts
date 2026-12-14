// Workbench manifest (video-shotcraft workbench: `node workbench/scripts/open.mjs <this project>`).
// Every table comes from the film itself (SCENES, CUES, MUSIC), so there is no second copy of the timing.
// Type is part of each scene's picture (Apple-style), so scenes are clips; their motion timing is fixed.
import { createElement, type FC } from "react";
import { Keynote, MAP, MUSIC, Shot } from "./Keynote";
import { SCENES, barF, TOTAL } from "./timeline";
import { CUES, S, OUT, level } from "./sfx";

export const WORKBENCH = {
  name: "Software Factory · keynote launch film",
  fps: 30, width: 1920, height: 1080,
  total: TOTAL,
  background: "#000000",
  shots: SCENES.map((s) => {
    const from = barF(s.from);
    const duration = (s.id === "Finale" ? TOTAL : barF(s.to)) - from;
    const last = s.id === "Finale";
    // Same wrapper as the film (slow push-in). The 10-frame dissolve between scenes is not modelled as a clip overlap.
    const C: FC<{ duration?: number }> = ({ duration: d = duration }) => createElement(Shot, { dur: d, last, children: createElement(MAP[s.id]) });
    C.displayName = s.id;
    return { id: s.id, label: `${s.id} (bars ${s.from}–${s.to})`, from, duration, component: C, durationProp: "duration" };
  }),
  transitions: [],
  captions: [],
  overlays: [],
  sfx: CUES.map((c) => {
    const from = Math.max(0, c.t - Math.round(S[c.k].peak * 30) - OUT);
    return { from, duration: 150, src: `audio/sfx/${S[c.k].f}`, volume: level(c), label: c.label };
  }),
  bgm: [{ from: 0, duration: TOTAL, src: MUSIC.src, volume: MUSIC.volume }],
  original: () => Keynote({ music: true }),
};
