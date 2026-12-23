"""Who may call which route. Every /api route is listed here with one rule; a route that is not listed is refused.

Rules
  admin             an account with the admin role
  settings          admin or manager account: whole-factory settings and controls (not project data)
  member            any signed-in account; the handler filters what it returns to the person's projects
  ticket:<role>     the ticket in the URL is in a project where the person has at least <role> (404 otherwise)
  project:<role>    the project in the URL, at least <role> there (404 otherwise)
  handler           the handler decides (it needs the request body)
  (the prefixes in auth.py: /api/users and /api/invites are admin; /api/byo and /api/integrations are settings)

Open local mode (no account exists yet, no public URL) skips all of this: one person on one laptop.
"""

from __future__ import annotations

from starlette.routing import Match

from .. import auth, projects

ROUTES: dict[tuple[str, str], str] = {
    # the line and its tickets
    ("GET", "/api/state"): "member",
    ("GET", "/api/tickets"): "member",
    ("POST", "/api/tickets"): "handler",
    ("GET", "/api/tickets/{key}"): "ticket:viewer",
    ("GET", "/api/tickets/{key}/runs/{agent}/{attempt}"): "ticket:viewer",
    ("GET", "/api/tickets/{key}/artifact"): "ticket:viewer",
    ("GET", "/api/tickets/{key}/versions"): "ticket:viewer",
    ("GET", "/api/tickets/{key}/changes"): "ticket:viewer",
    ("GET", "/api/tickets/{key}/pages/{side}/{n}"): "ticket:viewer",
    ("POST", "/api/tickets/{key}/steer"): "ticket:operator",
    ("POST", "/api/tickets/{key}/answer"): "ticket:operator",
    ("POST", "/api/tickets/{key}/pause"): "ticket:operator",
    ("POST", "/api/tickets/{key}/resume"): "ticket:operator",
    ("POST", "/api/tickets/{key}/artifacts/{kind}/{version}/comments"): "ticket:operator",
    ("POST", "/api/tickets/{key}/hooks/retry"): "ticket:operator",
    ("POST", "/api/tickets/{key}/tpm-note"): "ticket:operator",
    ("GET", "/api/hooks"): "handler",
    ("GET", "/api/blueprint"): "member",
    ("GET", "/api/metrics"): "member",
    ("GET", "/api/scorers"): "member",
    ("POST", "/api/guardrails/preview"): "member",
    # about the whole factory, not one project
    ("GET", "/api/benchmarks"): "admin",
    ("GET", "/api/definition"): "admin",
    ("GET", "/api/definition/file"): "admin",
    ("GET", "/api/releases"): "admin",
    ("GET", "/api/recipes"): "admin",
    ("GET", "/api/charters"): "admin",
    ("POST", "/api/charters/{name}/{what}"): "admin",
    ("GET", "/api/log"): "admin",
    # open flaws: each handler keeps to the repos of the person's projects; acting on one needs operator there
    ("GET", "/api/security"): "member",
    ("POST", "/api/security/scan"): "member",
    ("POST", "/api/security/ask"): "member",
    ("GET", "/api/security/proof/{fid}"): "member",
    ("POST", "/api/security/source/{fid}/dismiss"): "member",
    ("POST", "/api/security/source/{fid}/file"): "member",
    ("POST", "/api/hold/release"): "settings",
    ("POST", "/api/line/{what}"): "settings",
    # each project's documents: the project is in the query, the body or the document, so the handler asks the role
    ("GET", "/api/knowledge"): "handler",
    ("POST", "/api/knowledge"): "handler",
    ("DELETE", "/api/knowledge/{doc}"): "handler",
    ("PATCH", "/api/knowledge/{doc}"): "admin",
    ("POST", "/api/knowledge/search"): "handler",
    ("POST", "/api/knowledge/reindex"): "handler",
    ("PUT", "/api/projects/{id}/confluence"): "admin",  # the factory's account may read more than the person can
    ("POST", "/api/projects/{id}/confluence/sync"): "project:manager",
    # projects and repos
    ("GET", "/api/projects"): "member",
    ("POST", "/api/projects"): "admin",
    ("GET", "/api/projects/{id}"): "project:viewer",
    ("PATCH", "/api/projects/{id}"): "project:manager",
    ("DELETE", "/api/projects/{id}"): "admin",
    ("PUT", "/api/projects/{id}/repos"): "admin",
    ("GET", "/api/projects/{id}/readiness"): "project:viewer",
    ("POST", "/api/projects/{id}/readiness"): "project:operator",
    ("GET", "/api/projects/{id}/system"): "project:viewer",
    ("POST", "/api/projects/{id}/system/refresh"): "project:operator",
    ("GET", "/api/projects/{id}/decisions"): "project:viewer",
    ("POST", "/api/projects/{id}/decisions"): "project:operator",
    ("POST", "/api/projects/{id}/decisions/{decision}/activate"): "project:manager",
    ("POST", "/api/projects/{id}/decisions/{decision}/retire"): "project:manager",
    ("POST", "/api/projects/{id}/members"): "project:manager",
    ("PATCH", "/api/projects/{id}/members/{user_id}"): "project:manager",
    ("DELETE", "/api/projects/{id}/members/{user_id}"): "project:manager",
    ("GET", "/api/repos"): "admin",
    ("POST", "/api/repos"): "admin",
    ("DELETE", "/api/repos/{name}"): "admin",
}


def rule_for(method: str, template: str) -> str | None:
    if template.startswith(auth.USER_ADMIN_PREFIXES):
        return "admin"
    if template.startswith(auth.SETTINGS_PREFIXES):
        return "settings"
    if template in auth.PUBLIC_API:
        return "public"
    return ROUTES.get(("GET" if method == "HEAD" else method, template))


def match(app, scope) -> tuple[object, dict] | None:
    for r in app.router.routes:
        m, child = r.matches(scope)
        if m == Match.FULL:
            return r, child.get("path_params", {})
    return None


def check(app, con, request, user: dict | None, access: projects.Access) -> tuple[int, str] | None:
    """None when allowed, else (status, message)."""
    hit = match(app, request.scope)
    if hit is None:
        return None  # no such route: the app answers 404 itself
    route, params = hit
    rule = rule_for(request.method, route.path)
    if rule is None:
        return 403, "this route has no access rule"  # fail closed: a new endpoint must be classified
    if rule in ("public", "handler"):
        return None
    if rule == "admin":
        return None if access.everything else (403, "only an admin can do that")
    if rule == "settings":
        ok = access.everything or (user is not None and user["role"] in ("admin", "manager"))
        return None if ok else (403, "only an admin or a manager can do that")
    if rule == "member":
        return None
    kind, _, need = rule.partition(":")
    try:
        if kind == "ticket":
            projects.require_ticket(con, access, params["key"], need)
        elif kind == "project":
            projects.require_project(con, access, params["id"], need)
    except projects.ProjectError as e:
        return e.status, str(e)
    return None
