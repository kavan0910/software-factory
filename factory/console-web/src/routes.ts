export type Page = "blueprint" | "runs" | "dashboard" | "scorers" | "benchmarks" | "knowledge" | "definition" | "projects" | "settings" | "users";
export type Route = { view: "overview" } | { view: "console"; page: Page; ticket?: string; join?: boolean; setup?: boolean };

export const PAGES: { id: Page; name: string; icon: "line" | "runs" | "dashboard" | "scorers" | "benchmarks" | "doc" | "definition" | "settings" | "book" | "users" | "projects" }[] = [
  { id: "blueprint", name: "The line", icon: "line" },
  { id: "runs", name: "Runs", icon: "runs" },
  { id: "dashboard", name: "Dashboard", icon: "dashboard" },
  { id: "scorers", name: "Scorers", icon: "scorers" },
  { id: "benchmarks", name: "Benchmarks", icon: "benchmarks" },
  { id: "knowledge", name: "Knowledge", icon: "book" },
  { id: "definition", name: "Definition", icon: "definition" },
  { id: "projects", name: "Projects", icon: "projects" },
  { id: "users", name: "Users", icon: "users" },
  { id: "settings", name: "Settings", icon: "settings" },
];

/** The overview lives at /, where a #fragment is a section; the console lives at /console/, where it is a page. */
export function parseRoute(): Route {
  if (!window.location.pathname.startsWith("/console")) return { view: "overview" };
  const [p, t] = window.location.hash.replace(/^#\/?/, "").split("/");
  if (p === "join" || p === "setup") return { view: "console", page: "blueprint", join: p === "join", setup: p === "setup" };
  const page = PAGES.find((x) => x.id === p)?.id ?? "blueprint";
  return { view: "console", page, ticket: t ? decodeURIComponent(t) : undefined };
}
