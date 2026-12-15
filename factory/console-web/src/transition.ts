import { flushSync } from "react-dom";

/** Runs a DOM change as a cross-fade where the browser has View Transitions and motion is welcome. */
export function transition(change: () => void) {
  const doc = document as Document & { startViewTransition?: (cb: () => void) => unknown };
  if (doc.startViewTransition && !window.matchMedia("(prefers-reduced-motion: reduce)").matches)
    doc.startViewTransition(() => flushSync(change));
  else flushSync(change);
}
