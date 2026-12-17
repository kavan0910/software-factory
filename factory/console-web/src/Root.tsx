import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useLine } from "./api";
import App from "./App";
import { AuthGate, AuthProvider, useAuth } from "./auth";
import Overview from "./overview/Overview";
import { parseRoute, type Route } from "./routes";
import { useTheme, type Theme } from "./theme";
import { transition } from "./transition";
// The two looks use the same class and token names, so only the sheet of the view on screen is in the document.
import shell from "./shell.css?inline";
import consoleCss from "./styles.css?inline";
import authCss from "./auth.css?inline";
import sideCss from "./sidebar.css?inline";
import overviewCss from "./overview/overview.css?inline";
import shotCss from "./overview/hero/console-shot.css?inline";
import clarifyCss from "./overview/sections/clarify.css?inline";
import lifecycleCss from "./overview/sections/lifecycle.css?inline";
import featuresCss from "./overview/sections/features.css?inline";

const SHEETS = {
  overview: [shotCss, clarifyCss, lifecycleCss, featuresCss, overviewCss, shell].join("\n"),
  console: [shell, consoleCss, authCss, sideCss].join("\n"),
};
const TITLES = { overview: "Software Factory — tickets in, reviewed pull requests out", console: "Software Factory console" };

const sheet = document.head.appendChild(document.createElement("style"));
sheet.id = "view-sheet";

const keyOf = (r: Route) => (r.view === "overview" ? "overview" : `console/${r.page}/${r.ticket ?? ""}${r.join ? "/join" : ""}${r.setup ? "/setup" : ""}`);

export default function Root() {
  return (
    <AuthProvider>
      <Views />
    </AuthProvider>
  );
}

function Views() {
  const [route, setRoute] = useState(parseRoute);
  const shown = useRef(route);
  const { me, user } = useAuth();
  // The landing page is public and shows nothing from the app: the factory is only asked about once the console is
  // open and the server has accepted whoever is looking (or no accounts exist yet, the open local mode).
  const appOpen = route.view === "console" && !!me && (!!user || !me.auth_required);
  const { state, error } = useLine(1200, appOpen);
  const [theme, choose] = useTheme();

  useLayoutEffect(() => {
    sheet.textContent = SHEETS[route.view];
    document.title = TITLES[route.view];
  }, [route.view]);

  // A link straight to a section (/#faq): the section only exists once React has drawn it, so go there then.
  useEffect(() => {
    const id = shown.current.view === "overview" ? window.location.hash.slice(1) : "";
    if (!id) return;
    const go = () => document.getElementById(id)?.scrollIntoView({ behavior: "instant" });
    const frame = requestAnimationFrame(go);
    document.fonts.ready.then(go);
    return () => cancelAnimationFrame(frame);
  }, []);

  useEffect(() => {
    const show = (y = 0) => {
      const next = parseRoute();
      if (keyOf(next) === keyOf(shown.current)) return;
      const moved = next.view !== shown.current.view;
      shown.current = next;
      transition(() => {
        setRoute(next);
        if (!moved) return;
        // after React has drawn the new view
        const place = () => {
          const id = next.view === "overview" ? window.location.hash.slice(1) : "";
          const el = id ? document.getElementById(id) : null;
          if (el) el.scrollIntoView({ behavior: "instant" });
          else window.scrollTo({ top: y, behavior: "instant" });
        };
        queueMicrotask(place);
        window.setTimeout(place, 80); // again once the view has measured itself (the miniature console resizes)
      });
    };
    // Links between the overview and the console change the view in place: one document, no reload.
    const click = (e: MouseEvent) => {
      if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
      const a = (e.target as Element).closest?.("a[href]") as HTMLAnchorElement | null;
      if (!a || a.target || a.hasAttribute("download")) return;
      const url = new URL(a.href);
      if (url.origin !== window.location.origin) return;
      const to = url.pathname === "/" ? "overview" : url.pathname === "/console/" ? "console" : null;
      const from = shown.current.view;
      if (!to || (to === from && (to === "console" || url.hash))) return; // an ordinary link, or a #fragment
      e.preventDefault();
      if (to === from) {
        if (window.location.hash) window.history.replaceState(null, "", "/");
        window.scrollTo({ top: 0, behavior: "smooth" });
        return;
      }
      window.history.replaceState({ y: window.scrollY }, "");
      window.history.pushState(null, "", url.pathname + url.search + url.hash);
      show();
    };
    const pop = (e: PopStateEvent) => show((e.state as { y?: number } | null)?.y);
    const hash = () => show();
    document.addEventListener("click", click);
    window.addEventListener("popstate", pop);
    window.addEventListener("hashchange", hash);
    return () => {
      document.removeEventListener("click", click);
      window.removeEventListener("popstate", pop);
      window.removeEventListener("hashchange", hash);
    };
  }, []);

  if (route.view === "console")
    return (
      <AuthGate join={route.join} setup={route.setup}>
        <App page={route.page} ticket={route.ticket} state={state} error={error} theme={theme} setTheme={choose} />
      </AuthGate>
    );
  // on the overview a theme change cross-fades, like a light switch
  return <Overview waiting={0} theme={theme} setTheme={(t: Theme) => transition(() => choose(t))} />;
}
