export type Page = "blueprint" | "runs" | "dashboard" | "scorers" | "benchmarks" | "knowledge" | "definition" | "projects" | "settings" | "users" | "security" | "system";
export type Route = { view: "overview" } | { view: "console"; page: Page; ticket?: string; join?: boolean; setup?: boolean };
export type Group = "Work" | "Measure" | "Set up";

export const PAGES: { id: Page; name: string; group: Group; icon: "line" | "runs" | "dashboard" | "scorers" | "benchmarks" | "doc" | "definition" | "settings" | "book" | "users" | "projects" | "shield" | "repo" }[] = [
  { id: "blueprint", name: "The line", icon: "line", group: "Work" },
  { id: "runs", name: "Runs", icon: "runs", group: "Work" },
  { id: "projects", name: "Projects", icon: "projects", group: "Work" },
  { id: "system", name: "System", icon: "repo", group: "Work" },
  { id: "security", name: "Security", icon: "shield", group: "Work" },
  { id: "dashboard", name: "Dashboard", icon: "dashboard", group: "Measure" },
  { id: "scorers", name: "Scorers", icon: "scorers", group: "Measure" },
  { id: "benchmarks", name: "Benchmarks", icon: "benchmarks", group: "Measure" },
  { id: "knowledge", name: "Knowledge", icon: "book", group: "Set up" },
  { id: "definition", name: "Definition", icon: "definition", group: "Set up" },
  { id: "users", name: "Users", icon: "users", group: "Set up" },
  { id: "settings", name: "Settings", icon: "settings", group: "Set up" },
];

/** The overview lives at /, where a #fragment is a section; the console lives at /console/, where it is a page. */
export function parseRoute(): Route {
  if (!window.location.pathname.startsWith("/console")) return { view: "overview" };
  const [p, t] = window.location.hash.replace(/^#\/?/, "").split("/");
  if (p === "join" || p === "setup") return { view: "console", page: "blueprint", join: p === "join", setup: p === "setup" };
  const page = PAGES.find((x) => x.id === p)?.id ?? "blueprint";
  return { view: "console", page, ticket: t ? decodeURIComponent(t) : undefined };
}
