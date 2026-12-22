import { useCallback, useEffect, useRef, useState } from "react";

/** Run-store notes are machine-written ("1 questions"); tidy them for people without rewriting the record. */
export const tidy = (why: string) =>
  why
    .replace(/\b1 questions\b/g, "1 question")
    .replace("fresh context or a hard trigger: ask", "asks everything: new to this creator, repo or work type, or a hard trigger")
    .replace(/'([^']+?)' with: /g, "“$1”: ")
    .replace(/'([^']+?)'/g, "“$1”");

export type LineState = {
  version: string;
  runner: { alive: boolean; last_beat_s_ago: number | null };
  line: "running" | "paused";
  held: string[];
  harness: string;
  byo?: string | null;
  waiting: string[];
  now: number;
};

export type TicketRow = {
  key: string;
  title: string;
  project: string | null;
  project_name: string | null;
  repos: string[];
  your_role: string | null;
  state: string;
  human: boolean; held?: boolean;
  terminal: boolean;
  creator: string;
  source: string;
  work_type: string | null;
  paused: boolean;
  cost_usd: number;
  pr: { number: number; url: string } | null;
  draft: boolean;
  updated_at: number;
  created_at: number;
  last: { from_state: string | null; to_state: string; why: string; at: number } | null;
};

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, { credentials: "same-origin", ...init });
  const body = await res.json().catch(() => ({}));
  // Signed out (session ended, or never began): tell the auth gate, which drops to the sign-in screen.
  if (res.status === 401 && !path.startsWith("/api/auth/")) window.dispatchEvent(new Event("factory:unauth"));
  if (!res.ok) throw new Error(message(body) || `${res.status} ${res.statusText}`);
  return body as T;
}

/** FastAPI sends `detail` as a string, or as a list of validation errors; either way, say it in words. */
function message(body: { detail?: unknown; error?: string }): string {
  const d = body.detail;
  if (typeof d === "string") return d;
  if (Array.isArray(d)) return d.map((x) => `${(x.loc ?? []).slice(1).join(".") || "request"}: ${x.msg}`).join("; ");
  return body.error ?? "";
}

/** Reads try again quietly when the server stumbles (parallel reads now and then trip its one database connection). */
export async function get<T>(path: string): Promise<T> {
  for (let tries = 0; ; tries++) {
    try { return await request<T>(path); } catch (e) {
      if (tries >= 2 || !/^Error: 50\d /.test(String(e))) throw e;
      await new Promise((r) => setTimeout(r, 200 * (tries + 1)));
    }
  }
}

/** Writes carry X-Factory: 1 so another site in the browser can't trigger them (the server checks it). */
export const post = <T,>(path: string, body?: unknown) =>
  request<T>(path, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Factory": "1" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });

const write = (method: string) => <T,>(path: string, body?: unknown) =>
  request<T>(path, {
    method,
    headers: { "Content-Type": "application/json", "X-Factory": "1" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
export const put = write("PUT");
export const patch = write("PATCH");

export const del = <T,>(path: string) => request<T>(path, { method: "DELETE", headers: { "X-Factory": "1" } });

/** Polls /api/state and returns it; `version` changes whenever anything happens on the line. */
export function useLine(intervalMs = 1200, enabled = true) {
  const [state, setState] = useState<LineState | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (!enabled) {
      // signed out, or on the public landing page: ask for nothing and keep nothing from the app in memory
      setState(null);
      setError(null);
      return;
    }
    let alive = true;
    const tick = async () => {
      try {
        const s = await get<LineState>("/api/state");
        if (alive) {
          setState(s);
          setError(null);
        }
      } catch (e) {
        if (alive) setError(String(e).replace(/^Error: /, ""));
      }
    };
    tick();
    const id = window.setInterval(tick, intervalMs);
    return () => {
      alive = false;
      window.clearInterval(id);
    };
  }, [intervalMs, enabled]);
  return { state, error };
}

/** Fetches `path` and refetches whenever the line's version changes. */
export function useLive<T>(path: string | null, version: string | undefined) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const seq = useRef(0);
  const load = useCallback(async () => {
    if (!path) return;
    const n = ++seq.current;
    try {
      const d = await get<T>(path);
      if (n === seq.current) {
        setData(d);
        setError(null);
      }
    } catch (e) {
      if (n === seq.current) setError(String(e).replace(/^Error: /, ""));
    }
  }, [path]);
  useEffect(() => {
    load();
  }, [load, version]);
  return { data, error, reload: load };
}

/** Money in one format: three decimals below a dollar, whole dollars for whole amounts (budgets read "$15"). */
export const usd = (n: number | null | undefined, digits = 3) =>
  n === null || n === undefined ? "–" : Number.isInteger(n) && n >= 1 ? `$${n}`
    : `$${(Math.round((n + Number.EPSILON) * 10 ** digits) / 10 ** digits).toFixed(digits)}`;

export function ago(ts: number | null | undefined, now = Date.now() / 1000) {
  if (!ts) return "–";
  const s = Math.max(0, now - ts);
  if (s < 60) return `${Math.round(s)}s ago`;
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} d ago`;
}

export const clock = (ts: number) =>
  new Date(ts * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" });

export const label = (state: string) => state.replace(/-/g, " ");
