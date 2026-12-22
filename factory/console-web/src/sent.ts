import { useSyncExternalStore } from "react";
import type { TicketRow } from "./api";

/** Tickets this person has just answered. The runner needs a few seconds to pick a reply up (or longer, when it is
 *  stopped), and until then the server still says "waiting". This remembers the reply, so nobody is asked twice.
 *  An entry lives until the ticket makes its next move. */
type Sent = Record<string, { at: number; what: string }>;
const KEY = "factory.sent";
const read = (): Sent => { try { return JSON.parse(sessionStorage.getItem(KEY) ?? "{}"); } catch { return {}; } };
let sent: Sent = typeof window === "undefined" ? {} : read();
const subs = new Set<() => void>();
const put = (next: Sent) => {
  sent = next;
  try { sessionStorage.setItem(KEY, JSON.stringify(sent)); } catch { /* private window */ }
  subs.forEach((f) => f());
};

export const markSent = (key: string, at: number, what: string) => put({ ...sent, [key]: { at, what } });
/** Forget replies whose ticket has moved since. */
export function pruneSent(rows: TicketRow[]) {
  const keep = Object.fromEntries(Object.entries(sent).filter(([k, s]) => rows.some((r) => r.key === k && r.updated_at <= s.at && r.human)));
  if (Object.keys(keep).length !== Object.keys(sent).length) put(keep);
}
export const useSent = () => useSyncExternalStore((f) => { subs.add(f); return () => subs.delete(f); }, () => sent);
