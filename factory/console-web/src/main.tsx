import React from "react";
import ReactDOM from "react-dom/client";
import "@fontsource-variable/geist";
import "@fontsource-variable/geist-mono";
import "./shell.css";
import "./styles.css";
import App from "./App";

// Surfaces light up where the pointer is (hover-capable devices only; see .lit in styles.css).
window.addEventListener("pointermove", (e) => {
  if (e.pointerType !== "mouse") return;
  const card = (e.target as HTMLElement).closest?.(".lit") as HTMLElement | null;
  if (!card) return;
  const r = card.getBoundingClientRect();
  card.style.setProperty("--mx", `${e.clientX - r.left}px`);
  card.style.setProperty("--my", `${e.clientY - r.top}px`);
});

// Regions that scroll sideways (wide tables on a phone) take keyboard focus, so they can be scrolled without a mouse.
const focusScrollers = () =>
  document.querySelectorAll<HTMLElement>(".table-wrap, .map-scroll, .tabs, .board-filter").forEach((el) => {
    const scrollable = el.scrollWidth > el.clientWidth + 1;
    if (scrollable && !el.hasAttribute("tabindex")) el.setAttribute("tabindex", "0");
    el.toggleAttribute("data-overflow", scrollable);
    const sel = el.querySelector<HTMLElement>('[aria-selected="true"]');
    if (scrollable && sel && el.dataset.sel !== sel.textContent) {
      el.dataset.sel = sel.textContent ?? "";
      el.scrollLeft = sel.offsetLeft - (el.clientWidth - sel.offsetWidth) / 2;
    }
    if (!scrollable && el.getAttribute("tabindex") === "0" && !el.classList.contains("map-scroll")) el.removeAttribute("tabindex");
  });
new MutationObserver(() => requestAnimationFrame(focusScrollers)).observe(document.getElementById("root")!, { childList: true, subtree: true });
window.addEventListener("resize", focusScrollers);
// The page nav says when more pages sit past its edge (it is links, so it never needs its own tab stop).
const navFade = () => document.querySelectorAll<HTMLElement>(".nav").forEach((n) => n.toggleAttribute("data-overflow", n.scrollWidth > n.clientWidth + 1 && n.scrollLeft + n.clientWidth < n.scrollWidth - 2));
new MutationObserver(() => requestAnimationFrame(navFade)).observe(document.getElementById("root")!, { childList: true, subtree: true });
window.addEventListener("resize", navFade);
document.addEventListener("scroll", (e) => { if ((e.target as HTMLElement).classList?.contains("nav")) navFade(); }, true);

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
