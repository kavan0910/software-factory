import { continueRender, delayRender, staticFile, Easing } from "remotion";

export const C = {
  black: "#000000",
  white: "#f5f5f7",
  grey: "#86868b",
  dim: "#424245",
  green: "#30d158",
  red: "#ff453a",
  orange: "#ff9f0a",
};
// Orange → rose: the person. Silver: the machine.
export const YOU = "linear-gradient(100deg, #ffb340 0%, #ff7a3d 45%, #ff375f 100%)";
export const SILVER = "linear-gradient(180deg, #ffffff 0%, #d2d2d7 45%, #8e8e93 100%)";
export const GREENG = "linear-gradient(180deg, #7dffa4 0%, #30d158 100%)";

export const SANS = "Geist, -apple-system, Helvetica, sans-serif";
export const MONO = "GeistMono, ui-monospace, Menlo, monospace";

export const out = Easing.bezier(0.16, 1, 0.3, 1);
export const inOut = Easing.bezier(0.65, 0, 0.35, 1);
export const soft = Easing.bezier(0.33, 0, 0.2, 1);

let loaded = false;
export const loadFonts = () => {
  if (loaded || typeof document === "undefined") return;
  loaded = true;
  const h = delayRender("fonts", { timeoutInMilliseconds: 90000, retries: 2 });
  const faces = [
    new FontFace("Geist", `url(${staticFile("fonts/Geist-300_600.woff2")})`, { weight: "300 600" }),
    new FontFace("GeistMono", `url(${staticFile("fonts/GeistMono-400.woff2")})`, { weight: "400 500" }),
  ];
  let done = false;
  const finish = () => { if (!done) { done = true; continueRender(h); } };
  Promise.all(faces.map((f) => f.load()))
    .then((fs) => { fs.forEach((f) => document.fonts.add(f)); finish(); })
    .catch(finish);
};

/** Deterministic pseudo-random, seeded from an index. */
export const rnd = (seed: number) => {
  let t = (seed * 2654435761 + 0x6d2b79f5) >>> 0;
  t = Math.imul(t ^ (t >>> 15), t | 1);
  t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
  return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
};
