import { flushSync } from "react-dom";

/** Runs a DOM change as a cross-fade where the browser has View Transitions and motion is welcome.
 *  Moving between two console pages skips it: a view transition holds the page still while it plays, and people change
 *  pages there all day. The app brings its own, interruptible, entrance (App.tsx). */
export function transition(change: () => void) {
  const inside = !!document.querySelector(".shell") && window.location.pathname.startsWith("/console");
  const doc = document as Document & { startViewTransition?: (cb: () => void) => unknown };
  if (!inside && doc.startViewTransition && !window.matchMedia("(prefers-reduced-motion: reduce)").matches)
    doc.startViewTransition(() => flushSync(change));
  else flushSync(change);
}
