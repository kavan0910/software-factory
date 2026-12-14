// Workbench manifest (video-shotcraft workbench). Every table comes from the film itself (SCENES, CUES, MUSIC).
// Supers are part of each scene's picture, so scenes are clips; motion timing stays fixed.
import { createElement, type FC } from "react";
import { Treatment, MAP, MUSIC, Shot } from "./Treatment";
import { SCENES, barF, TOTAL } from "./timeline";
import { CUES, S, OUT } from "./sfx";

export const WORKBENCH = {
  name: "Software Factory · treatment cut (2:15)",
  fps: 30, width: 1920, height: 1080,
  total: TOTAL,
  background: "#0a0a09",
  shots: SCENES.map((s) => {
    const from = barF(s.from);
    const duration = barF(s.to) - from;
    const C: FC<{ duration?: number }> = ({ duration: d = duration }) => createElement(Shot, { dur: d, soft: false, children: createElement(MAP[s.id]) });
    C.displayName = s.id;
    return { id: s.id, label: s.title, from, duration, component: C, durationProp: "duration" };
  }),
  transitions: [], captions: [], overlays: [],
  sfx: CUES.map((c) => {
    const from = Math.max(0, c.t - Math.round(S[c.k].peak * 30) - OUT);
    return { from, duration: 150, src: `audio/sfx/${S[c.k].f}`, volume: c.v, label: c.label };
  }),
  bgm: [{ from: 0, duration: TOTAL, src: MUSIC.src, volume: MUSIC.volume }],
  original: () => Treatment({ music: true }),
};
