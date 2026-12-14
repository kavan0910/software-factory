// "Tonight" fitted grid: 104.992 BPM, source downbeat at 1.497 s. The film is written in bars of the edit.
export const FPS = 30;
export const BEAT = (60 / 104.992) * FPS; // 17.144 f
export const BAR = BEAT * 4; // 68.58 f
export const barF = (n: number) => Math.round(n * BAR);
export const b = (n: number) => Math.round(n * BEAT);

// Music edit (public/audio/music/tonight-edit.mp3), in film bars:
// 0–4 silence (a pulse only) · 4–27 source 0–23 · 27–28 silence (the sealed catch) · 28–37 source 24–33
// · 37–39 silence ("One more thing", room tone) · 39–55 source 32–48 (the track's own hard ending) · 55–58 the final chord
export const SILENCES: [number, number][] = [[0, 4], [27, 28], [37, 39], [55, 58]];

export type SceneDef = { id: string; from: number; to: number; title: string };
const S = (id: string, from: number, to: number, title: string): SceneDef => ({ id, from, to, title });
export const SCENES: SceneDef[] = [
  S("Ticket", 0, 1.5, "1 · A ticket"),
  S("Assign", 1.5, 3, "2 · Assigned to the factory"),
  S("CardIn", 3, 4, "3 · Tickets in. Reviewed pull requests out"),
  S("Line", 4, 7, "4 · The line"),
  S("Questions", 7, 9, "5 · It asks first"),
  S("Guess", 9, 12, "6 · The sealed guess"),
  S("Spec", 12, 14, "7 · Nothing is built until you approve"),
  S("Team", 14, 18, "8 · Specialists"),
  S("Plan", 18, 22, "9 · Your gates"),
  S("Room", 22, 25, "10 · A sealed room"),
  S("Verify", 25, 27, "11 · Verify"),
  S("Catch", 27, 30, "12 · Tests it never saw"),
  S("Shows", 30, 32, "13 · It shows its work"),
  S("Merge", 32, 34, "14 · It never merges its own work"),
  S("Canary", 34, 37, "15 · It rolls back"),
  S("OneMore", 37, 39, "16 · One more thing"),
  S("AsksLess", 39, 44, "17 · It asks less as it learns you"),
  S("Wrong", 44, 46, "18 · Wrong once"),
  S("Lessons", 46, 48, "18b · Every merge teaches the next ticket"),
  S("Fixes", 48, 52, "19 · It fixes how it works"),
  S("Wide", 52, 55, "20 · A factory that answers to you"),
  S("End", 55, 58, "21 · Software Factory"),
];
export const TOTAL = barF(58);
