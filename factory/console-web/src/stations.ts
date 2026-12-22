import { label } from "./api";

/** Plain names for the stations of the line, the same words the landing page uses. The blueprint's own id stays in the
 *  tooltip and on the Definition page. A station the blueprint gains later falls back to its id, spelled out. */
const NAMES: Record<string, string> = {
  intake: "Intake", clarify: "Clarify", "awaiting-creator": "Answers", spec: "Spec", "awaiting-approval": "Approve spec",
  plan: "Plan", "awaiting-plan-approval": "Approve plan", implement: "Build", verify: "Verify", report: "Report", pr: "PR",
  "awaiting-review": "Review", merged: "Merged", deploy: "Deploy", canary: "Canary", released: "Released", monitor: "Monitor",
  done: "Done", rejected: "Rejected", "mission-plan": "Split", "awaiting-mission-approval": "Approve mission", mission: "Mission",
  blocked: "Blocked", escalated: "Escalated", "over-budget": "Over budget", "handed-off": "Handed off",
};
const cap = (s: string) => (s ? s[0].toUpperCase() + s.slice(1) : s);
export const station = (id: string) => NAMES[id] ?? cap(label(id));

const OFF = ["blocked", "escalated", "over-budget", "handed-off"];
export const isGate = (id: string) => id.startsWith("awaiting") || OFF.includes(id);
export const isOver = (id: string) => id === "done" || id === "rejected";

/** Gates a reply really moves: once answered, the ticket no longer needs the person. */
export const REPLY_MOVES = ["awaiting-creator", "awaiting-approval", "awaiting-plan-approval", "awaiting-mission-approval", "blocked"];
