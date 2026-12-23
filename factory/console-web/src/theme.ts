import { useCallback, useEffect, useState } from "react";

export type Theme = "light" | "dark" | "auto";

const read = (): Theme => {
  try {
    const s = localStorage.getItem("theme");
    if (s === "dark" || s === "auto") return s;
  } catch {
    /* private window */
  }
  return "light";
};

const paint = (p: Theme) => {
  const t = p === "auto" ? (window.matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark") : p;
  document.documentElement.dataset.theme = t;
  document.querySelector('meta[name="color-scheme"]')?.setAttribute("content", t);
};

/** Day, Night or System, one choice for the whole app. */
export function useTheme() {
  const [theme, setTheme] = useState<Theme>(read);
  const choose = useCallback((next: Theme) => {
    try {
      localStorage.setItem("theme", next);
    } catch {
      /* private window */
    }
    setTheme(next);
    paint(next);
  }, []);
  // Follow the system (when "System"), another tab, and coming Back to this page.
  useEffect(() => {
    const sync = () => {
      setTheme(read());
      paint(read());
    };
    sync();
    const mq = window.matchMedia("(prefers-color-scheme: light)");
    window.addEventListener("storage", sync);
    window.addEventListener("pageshow", sync);
    mq.addEventListener("change", sync);
    return () => {
      window.removeEventListener("storage", sync);
      window.removeEventListener("pageshow", sync);
      mq.removeEventListener("change", sync);
    };
  }, []);
  return [theme, choose] as const;
}
