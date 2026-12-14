import { continueRender, delayRender, staticFile, Easing } from "remotion";

// The console's own dark theme (console-web/src/styles.css) and the landing page's paper (site/src/styles.css).
export const K = {
  bg: "#0a0a09",
  surface: "#151514",
  surface2: "#1c1c1a",
  ink: "#f2f1ef",
  ink2: "#b8b4ae",
  muted: "#949089",
  hair: "rgba(242,241,239,0.08)",
  hair2: "rgba(242,241,239,0.15)",
  person: "#f26a24", // amber: only where a person acts
  personText: "#f68a52",
  personSoft: "rgba(242,106,36,0.12)",
  pass: "#63cc8f", // the factory works / passed
  fail: "#f2706f",
  paper: "#f9f9f8",
  paperInk: "#0b0b0b",
  paperInk2: "#55514c",
};
export const SANS = "Geist, -apple-system, Helvetica, sans-serif";
export const MONO = "GeistMono, ui-monospace, Menlo, monospace";
export const ease = Easing.bezier(0.22, 1, 0.36, 1); // the site's --ease
export const inOut = Easing.bezier(0.65, 0, 0.35, 1);

let loaded = false;
export const loadFonts = () => {
  if (loaded || typeof document === "undefined") return;
  loaded = true;
  const h = delayRender("fonts", { timeoutInMilliseconds: 90000, retries: 2 });
  let done = false;
  const finish = () => { if (!done) { done = true; continueRender(h); } };
  const faces = [
    new FontFace("Geist", `url(${staticFile("fonts/Geist-300_600.woff2")})`, { weight: "300 600" }),
    new FontFace("GeistMono", `url(${staticFile("fonts/GeistMono-400.woff2")})`, { weight: "400 500" }),
  ];
  Promise.all(faces.map((f) => f.load())).then((fs) => { fs.forEach((f) => document.fonts.add(f)); finish(); }).catch(finish);
};
