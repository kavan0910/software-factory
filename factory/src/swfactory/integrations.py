"""Third-party integrations an admin sets up from the console (Jira, GitHub Issues, Sentry, the git host, Slack,
Confluence)
instead of editing factory.yaml and the Keychain by hand.

Where things live (the repo is public, so nothing secret goes anywhere a file or a reply could carry it):
  - Tokens go to the OS keychain under the service names the adapters already read: Jira `factory/jira` (account =
    the Jira email), Sentry `factory/sentry` (account = the org), GitHub `factory/github` and GitHub Issues
    `factory/github-issues` (account `token`), Slack `factory/slack` (account `token`; the secret is the whole
    webhook address), Confluence `factory/confluence` (account = the email).
  - The state database's `control` table holds the non-secret values as JSON (`integration_<id>`), an enabled flag
    (`integration_<id>_enabled`), the last four characters of each token (`integration_<id>_hint_<key>`) and the
    last test result (`integration_<id>_status`).
  - `apply_overrides(factory)` copies enabled settings over `factory.spec` so the existing builders pick them up.
    Slack and Confluence have nothing there: alerts.py and confluence.py read their settings when they need them.
No function here returns or logs a token except `read_secret`, which the adapters' own keychain read replaces.
"""

from __future__ import annotations

import contextlib
import ipaddress
import json
import re
import sqlite3
import subprocess
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from pydantic import ValidationError

from . import credentials, db
from .config import Factory, GitHubIssuesSpec

_TRANSPORT = None  # tests set an httpx transport here; None means the real network
_TIMEOUT = 10


class IntegrationError(ValueError):
    """Bad input or an unusable keychain; the message is safe to show a person (it never contains a secret)."""


@dataclass(frozen=True)
class Field_:
    key: str
    label: str
    type: str  # text | url | secret | select | bool
    required: bool = False
    help: str = ""
    options: tuple[str, ...] | None = None
    pattern: str | None = None  # a text or secret field must fullmatch this
    default: str = ""  # shown until something is saved
    max_len: int = 300


@dataclass(frozen=True)
class Integration:
    id: str
    name: str
    kind: str  # tracker | monitoring | githost | alerts | knowledge
    fields: tuple[Field_, ...]
    docs: str
    service: str  # keychain service
    account_from: str | None = None  # the field whose value is the keychain account (else the fixed "token")
    extra: dict = field(default_factory=dict)


_SLUG = r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}"
SLACK_WEBHOOK = r"https://hooks\.slack\.com/services/[A-Za-z0-9]+/[A-Za-z0-9]+/[A-Za-z0-9]+"

REGISTRY: dict[str, Integration] = {
    "jira": Integration(
        "jira",
        "Jira",
        "tracker",
        (
            Field_("site", "Jira site", "url", True, "e.g. https://yourteam.atlassian.net"),
            Field_("email", "Account email", "text", True, "The Atlassian account the token belongs to"),
            Field_(
                "projects",
                "Project keys",
                "text",
                False,
                "Comma separated, e.g. PIL,OPS",
                pattern=r"[A-Z][A-Z0-9_]{1,19}(\s*,\s*[A-Z][A-Z0-9_]{1,19})*",
            ),
            Field_("token", "API token", "secret", True, "Stored in this computer's keychain, never in a file"),
        ),
        "Create an API token at id.atlassian.com/manage-profile/security/api-tokens, then paste it with the email of "
        "the same Atlassian account. Enabling Jira makes it the ticket tracker.",
        "factory/jira",
        "email",
    ),
    "github-issues": Integration(
        "github-issues",
        "GitHub Issues",
        "tracker",
        (
            Field_(
                "repos",
                "Repositories",
                "text",
                True,
                "Prefix=owner/repo, comma separated. With PAY=acme/payments-api, issue #12 is ticket PAY-12",
                max_len=3000,
            ),
            Field_(
                "label", "Start label", "text", False, "An issue with this label becomes a ticket (factory if empty)"
            ),
            Field_(
                "login",
                "Bot login",
                "text",
                False,
                "Optional: issues assigned to this GitHub account become tickets too. Empty: only the label counts",
            ),
            Field_(
                "token",
                "Access token",
                "secret",
                False,
                "Optional, kept in the keychain: a fine-grained token with Issues read and write. Without one, the "
                "gh CLI's sign-in is used",
            ),
        ),
        "Label an issue and the factory works on it; only people with write access can start one. On a public repo "
        "everyone can read what the factory posts: its questions, the spec and the costs. Enabling GitHub Issues "
        "makes it the ticket tracker.",
        "factory/github-issues",
    ),
    "sentry": Integration(
        "sentry",
        "Sentry",
        "monitoring",
        (
            Field_("url", "Sentry URL", "url", True, "https://sentry.io, or your self-hosted address"),
            Field_("org", "Organization slug", "text", True, "The slug in your Sentry URL", pattern=_SLUG),
            Field_(
                "project", "Project slug", "text", True, "The project whose issues the charters read", pattern=_SLUG
            ),
            Field_("token", "Auth token", "secret", True, "Needs project:read and event:read; kept in the keychain"),
        ),
        "In Sentry open Settings > Developer Settings > Internal Integrations, create one with read access to "
        "projects and issues, and paste its token. Enabling Sentry makes charters read real issues.",
        "factory/sentry",
        "org",
    ),
    "github": Integration(
        "github",
        "GitHub",
        "githost",
        (
            Field_(
                "kind",
                "Git host",
                "select",
                True,
                "gh opens real pull requests; local only records them",
                ("gh", "local"),
            ),
            Field_("token", "Access token", "secret", False, "Optional: a fine-grained token for the connection test"),
        ),
        "Real pull requests go through the gh CLI, so run `gh auth login` on this machine. Optionally paste a "
        "fine-grained personal access token here to verify the connection from the console.",
        "factory/github",
    ),
    "slack": Integration(
        "slack",
        "Slack",
        "alerts",
        (
            Field_(
                "webhook",
                "Webhook URL",
                "secret",
                True,
                "It starts with https://hooks.slack.com/services/. Stored in this computer's keychain, never in a file",
                pattern=SLACK_WEBHOOK,
            ),
            Field_(
                "address",
                "Console address",
                "url",
                False,
                "Where the links in the messages open, e.g. https://machine.tailnet.ts.net. Leave it empty to use the "
                "address the console was started with",
            ),
            Field_("gates", "A ticket waits for answers or an approval", "bool", default="true"),
            Field_("problems", "A ticket is blocked, escalated, over budget or held", "bool", default="true"),
            Field_("pr", "A pull request is ready for review", "bool", default="true"),
        ),
        "In Slack, create an app with Incoming Webhooks switched on, add a webhook for the channel you want and paste "
        "its address. Messages carry a link to the ticket; opening it still needs a console sign-in.",
        "factory/slack",
        extra={"test_label": "Send a test message"},
    ),
    "confluence": Integration(
        "confluence",
        "Confluence",
        "knowledge",
        (
            Field_("site", "Confluence site", "url", True, "e.g. https://yourteam.atlassian.net"),
            Field_("email", "Account email", "text", True, "The Atlassian account the token belongs to"),
            Field_("token", "API token", "secret", True, "Stored in this computer's keychain, never in a file"),
        ),
        "Use an account that can read only the spaces the factory may use: everyone in a project sees the pages read "
        "for it, whoever may open them in Confluence. Create its API token at "
        "id.atlassian.com/manage-profile/security/api-tokens. Then give each project its space on the Knowledge page.",
        "factory/confluence",
        "email",
    ),
}


# ---------- validation ----------

_BAD_HOSTS = {"metadata.google.internal", "metadata", "instance-data"}
_CTRL = re.compile(r"[\x00-\x1f\x7f]")
_EMAIL = re.compile(r"[^@\s]{1,64}@[A-Za-z0-9.-]{1,255}\.[A-Za-z]{2,}")
_HOST = re.compile(r"[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*")


def _check_url(label: str, raw: str) -> str:
    raw = raw.strip()
    if not raw or _CTRL.search(raw) or " " in raw:
        raise IntegrationError(f"{label}: enter a web address such as https://example.com")
    if "://" not in raw:
        raw = "https://" + raw
    try:
        u = urlsplit(raw)
        port = u.port
    except ValueError:
        raise IntegrationError(f"{label}: that is not a valid address") from None
    if u.scheme not in ("http", "https"):
        raise IntegrationError(f"{label}: only http and https addresses are allowed")
    if u.username is not None or u.password is not None or "@" in u.netloc:
        raise IntegrationError(f"{label}: the address must not contain a username or password")
    if u.path not in ("", "/") or u.query or u.fragment:
        raise IntegrationError(f"{label}: use just the site address, without a path")
    host = (u.hostname or "").lower().rstrip(".")
    if not host:
        raise IntegrationError(f"{label}: the address has no host")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        if host in _BAD_HOSTS or not _HOST.fullmatch(host):
            raise IntegrationError(f"{label}: that host is not allowed") from None
    else:
        if ip.is_link_local or ip.is_unspecified or ip.is_multicast or ip.is_reserved or str(ip) == "fd00:ec2::254":
            raise IntegrationError(f"{label}: that address is not allowed (link-local or metadata range)")
        if getattr(ip, "ipv4_mapped", None) and ip.ipv4_mapped.is_link_local:
            raise IntegrationError(f"{label}: that address is not allowed (link-local or metadata range)")
    netloc = f"[{host}]" if ":" in host else host
    return f"{u.scheme}://{netloc}" + (f":{port}" if port else "")


def _check_value(f: Field_, raw) -> str:
    if not isinstance(raw, str):
        raise IntegrationError(f"{f.label}: expected text")
    v = raw.strip()
    if not v:
        if f.required:
            raise IntegrationError(f"{f.label} is required")
        return ""
    if f.type == "url":
        return _check_url(f.label, v)
    if _CTRL.search(v) or len(v) > f.max_len:
        raise IntegrationError(f"{f.label}: contains characters that are not allowed")
    if f.type == "select":
        if v not in (f.options or ()):
            raise IntegrationError(f"{f.label}: choose one of {', '.join(f.options or ())}")
    elif f.type == "bool":
        if v.lower() not in ("true", "false", "1", "0", ""):
            raise IntegrationError(f"{f.label}: expected true or false")
        v = "true" if v.lower() in ("true", "1") else "false"
    elif f.key == "email":
        if not _EMAIL.fullmatch(v):
            raise IntegrationError(f"{f.label}: that does not look like an email address")
    elif f.pattern and not re.fullmatch(f.pattern, v):
        raise IntegrationError(f"{f.label}: that is not in the expected format")
    return v


def _check_secret(f: Field_, raw) -> str:
    if not isinstance(raw, str):
        raise IntegrationError(f"{f.label}: expected text")
    v = raw.strip()
    if f.pattern and not (len(v) <= 512 and re.fullmatch(f.pattern, v)):
        raise IntegrationError(f"{f.label}: that is not in the expected format. {f.help}")
    if not re.fullmatch(r"[\x21-\x7e]{8,512}", v):
        raise IntegrationError(f"{f.label}: paste only the token, with no spaces or quotes (8 to 512 characters)")
    return v


def _github_issues(v: dict[str, str]) -> GitHubIssuesSpec:
    """The saved values as the tracker's settings, with a message a person can act on when they don't make sense."""
    try:
        repos = GitHubIssuesSpec.parse_repos(v["repos"])
        return GitHubIssuesSpec(repos=repos, label=v.get("label") or "factory", login=v.get("login", ""))
    except ValidationError as e:
        raise IntegrationError(e.errors()[0]["msg"].removeprefix("Value error, ")) from None
    except ValueError as e:
        raise IntegrationError(str(e)) from None


def _confluence_site(raw: str) -> str:
    from swf_knowledge.confluence import ConfluenceError, check_site

    try:
        return check_site(raw)
    except ConfluenceError as e:
        raise IntegrationError(str(e)) from None


# ---------- storage ----------


def _get(integration_id: str) -> Integration:
    try:
        return REGISTRY[integration_id]
    except KeyError:
        raise IntegrationError(f"unknown integration {integration_id!r}") from None


def _saved(con: sqlite3.Connection, i: Integration) -> dict[str, str]:
    try:
        d = json.loads(db.get_control(con, f"integration_{i.id}") or "{}")
    except ValueError:
        d = {}
    return {k: v for k, v in d.items() if isinstance(v, str)} if isinstance(d, dict) else {}


def _enabled(con: sqlite3.Connection, i: Integration) -> bool:
    return db.get_control(con, f"integration_{i.id}_enabled") == "1"


def _hint(con: sqlite3.Connection, i: Integration, key: str) -> str | None:
    return db.get_control(con, f"integration_{i.id}_hint_{key}") or None


def _account(i: Integration, values: dict[str, str]) -> str:
    return values.get(i.account_from, "") if i.account_from else "token"


def _kr():
    try:
        return credentials._keyring()
    except credentials.KeyProblem as e:
        raise IntegrationError(str(e)) from None


def read_secret(i: Integration, values: dict[str, str]) -> str | None:
    acct = _account(i, values)
    if not acct:
        return None
    try:
        return _kr().get_password(i.service, acct) or None
    except IntegrationError:
        return None
    except Exception:
        return None


def is_enabled(con: sqlite3.Connection, integration_id: str) -> bool:
    return _enabled(con, _get(integration_id))


def saved_values(con: sqlite3.Connection, integration_id: str) -> dict[str, str]:
    """The saved settings that are not secret."""
    return _saved(con, _get(integration_id))


def _is_configured(con: sqlite3.Connection, i: Integration, values: dict[str, str]) -> bool:
    for f in i.fields:
        if not f.required:
            continue
        if f.type == "secret":
            if not _hint(con, i, f.key):
                return False
        elif not values.get(f.key):
            return False
    return True


def _item(con: sqlite3.Connection, f: Factory, i: Integration) -> dict:
    values = _saved(con, i)
    configured = _is_configured(con, i, values)
    status = db.get_control(con, f"integration_{i.id}_status")
    state = "unset" if not configured else (status if status in ("ok", "error") else "configured")
    spec_defaults = _spec_values(f, i)
    fields = []
    for fd in i.fields:
        secret = fd.type == "secret"
        fields.append(
            {
                "key": fd.key,
                "label": fd.label,
                "type": fd.type,
                "required": fd.required,
                "help": fd.help,
                "options": list(fd.options) if fd.options else None,
                "value": None if secret else (values.get(fd.key) or spec_defaults.get(fd.key) or fd.default or None),
                "secret_hint": _hint(con, i, fd.key) if secret else None,
            }
        )
    return {
        "id": i.id,
        "name": i.name,
        "kind": i.kind,
        "enabled": _enabled(con, i),
        "configured": configured,
        "status": state,
        "fields": fields,
        "docs": i.docs,
        "test_label": i.extra.get("test_label"),
    }


def _spec_values(f: Factory, i: Integration) -> dict[str, str]:
    """What factory.yaml says today, shown as a starting point before anything is saved."""
    s = f.spec
    if i.id == "jira":
        return {"site": s.tracker.jira.site, "email": s.tracker.jira.email, "projects": ",".join(s.tracker.projects)}
    if i.id == "github-issues":
        gh = s.tracker.github
        return {"repos": ", ".join(f"{k}={r}" for k, r in gh.repos.items()), "label": gh.label, "login": gh.login}
    if i.id == "sentry":
        return {"url": s.sentry.url, "org": s.sentry.org, "project": s.sentry.project}
    if i.id == "github":
        return {"kind": s.githost.kind}
    if i.id == "confluence":
        return {"site": s.confluence.site, "email": s.confluence.email}
    return {}


def describe(con: sqlite3.Connection, factory: Factory) -> list[dict]:
    ours = factory.spec.subsystems.knowledge == "builtin"  # nothing else reads Confluence
    return [_item(con, factory, i) for i in REGISTRY.values() if ours or i.id != "confluence"]


def describe_one(con: sqlite3.Connection, factory: Factory, integration_id: str) -> dict:
    return _item(con, factory, _get(integration_id))


def save(
    con: sqlite3.Connection,
    factory: Factory,
    integration_id: str,
    values: dict[str, str] | None,
    secrets: dict[str, str] | None,
    enabled: bool,
) -> dict:
    i = _get(integration_id)
    values, secrets = values or {}, secrets or {}
    if not isinstance(values, dict) or not isinstance(secrets, dict):
        raise IntegrationError("values and secrets must be objects")
    by_key = {f.key: f for f in i.fields}
    for k in (*values, *secrets):
        if k not in by_key:
            raise IntegrationError(f"unknown field {k!r}")
    for k in values:
        if by_key[k].type == "secret":
            raise IntegrationError(f"{by_key[k].label} is a secret: send it under secrets")
    for k in secrets:
        if by_key[k].type != "secret":
            raise IntegrationError(f"{by_key[k].label} is not a secret: send it under values")

    old = _saved(con, i)
    new: dict[str, str] = {}
    for f in i.fields:
        if f.type == "secret":
            continue
        # a field that was not sent keeps what was saved; one sent empty is cleared
        new[f.key] = _check_value(f, values[f.key]) if f.key in values else old.get(f.key, "")
        if not new[f.key] and f.required and (f.key in values or enabled):
            raise IntegrationError(f"{f.label} is required")
    if i.id == "github-issues" and new["repos"]:
        _github_issues(new)
    if i.id == "confluence" and new["site"]:
        new["site"] = _confluence_site(new["site"])
    if enabled and i.kind == "tracker":
        for o in REGISTRY.values():
            if o.kind == "tracker" and o.id != i.id and _enabled(con, o):
                raise IntegrationError(f"{o.name} is the ticket tracker now: turn it off first")
    cleaned_secrets = {k: _check_secret(by_key[k], v) for k, v in secrets.items() if isinstance(v, str) and v.strip()}
    for k, v in secrets.items():
        if not isinstance(v, str):
            raise IntegrationError(f"{by_key[k].label}: expected text")

    old_acct, new_acct = _account(i, old), _account(i, new)
    kr = _kr()
    for f in i.fields:
        if f.type != "secret":
            continue
        tok = cleaned_secrets.get(f.key)
        if tok is None and _hint(con, i, f.key) and old_acct and new_acct and old_acct != new_acct:
            tok = kr.get_password(i.service, old_acct)  # the account changed (new email or org): carry the token over
            if tok is None:
                db.set_control(con, f"integration_{i.id}_hint_{f.key}", "")
        if tok is not None:
            if not new_acct:
                raise IntegrationError("fill in the account fields before saving the token")
            try:
                kr.set_password(i.service, new_acct, tok)
            except Exception as e:
                raise IntegrationError(
                    f"this computer has no usable keychain, so the token can't be stored safely ({type(e).__name__})"
                ) from None
            db.set_control(con, f"integration_{i.id}_hint_{f.key}", credentials.hint(tok))
            if old_acct and old_acct != new_acct:
                with contextlib.suppress(Exception):
                    kr.delete_password(i.service, old_acct)
    if enabled:
        for f in i.fields:
            if f.required and f.type == "secret" and not _hint(con, i, f.key):
                raise IntegrationError(f"{f.label} is required before this can be switched on")
    db.set_control(con, f"integration_{i.id}", json.dumps(new, sort_keys=True))
    db.set_control(con, f"integration_{i.id}_enabled", "1" if enabled else "")
    db.set_control(con, f"integration_{i.id}_status", "")
    return _item(con, factory, i)


def forget_secret(con: sqlite3.Connection, integration_id: str, key: str, factory: Factory | None = None) -> None:
    i = _get(integration_id)
    f = next((x for x in i.fields if x.key == key), None)
    if f is None or f.type != "secret":
        raise IntegrationError(f"{key!r} is not a secret field of {i.name}")
    acct = _account(i, _saved(con, i))
    if acct:
        try:
            _kr().delete_password(i.service, acct)
        except IntegrationError:
            raise
        except Exception:  # already gone: the goal is "no token stored"
            pass
    db.set_control(con, f"integration_{i.id}_hint_{key}", "")
    db.set_control(con, f"integration_{i.id}_status", "")
    if f.required:
        db.set_control(con, f"integration_{i.id}_enabled", "")  # can't stay on without its token


# ---------- test ----------


def _http_check(method_url: str, *, base: str, auth=None, headers=None) -> tuple[int, dict]:
    import httpx

    with httpx.Client(
        base_url=base, auth=auth, headers=headers or {}, timeout=_TIMEOUT, transport=_TRANSPORT, follow_redirects=False
    ) as c:
        r = c.get(method_url)
    try:
        body = r.json()
    except ValueError:
        body = {}
    return r.status_code, body if isinstance(body, dict) else {}


def _verdict(code: int, what: str) -> dict:
    if 200 <= code < 300:
        return {"ok": True, "detail": what}
    if code in (401, 403):
        return {"ok": False, "detail": f"rejected the credentials (HTTP {code})"}
    if code == 404:
        return {"ok": False, "detail": "not found (HTTP 404): check the address and names"}
    return {"ok": False, "detail": f"unexpected answer (HTTP {code})"}


def _run_test(con: sqlite3.Connection, i: Integration, values: dict[str, str]) -> dict:
    if i.id == "github" and values.get("kind", "gh") == "local":
        return {"ok": True, "detail": "local stand-in: pull requests are recorded here and never reach GitHub"}
    token = read_secret(i, values)
    if i.id == "jira":
        if not token:
            return {"ok": False, "detail": "no token is stored"}
        code, body = _http_check("/rest/api/3/myself", base=values["site"], auth=(values["email"], token))
        name = str(body.get("displayName") or "")[:80]
        return _verdict(code, f"signed in to Jira{' as ' + name if name else ''}")
    if i.id == "sentry":
        if not token:
            return {"ok": False, "detail": "no token is stored"}
        code, body = _http_check(
            f"/api/0/projects/{values['org']}/{values['project']}/",
            base=values["url"],
            headers={"Authorization": f"Bearer {token}"},
        )
        return _verdict(code, "Sentry project reachable")
    if i.id == "github-issues":
        return _test_github_issues(_github_issues(values), token)
    if i.id == "github":
        if token:
            code, body = _http_check(
                "/user",
                base="https://api.github.com",
                headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
            )
            who = str(body.get("login") or "")[:80]
            return _verdict(code, f"GitHub accepted the token{' for ' + who if who else ''}")
        try:
            p = subprocess.run(["gh", "auth", "status"], capture_output=True, text=True, timeout=_TIMEOUT)
        except (OSError, subprocess.SubprocessError):
            return {"ok": False, "detail": "the gh CLI is not available; install it or paste a token"}
        if p.returncode == 0:
            return {"ok": True, "detail": "the gh CLI is signed in"}
        return {"ok": False, "detail": "the gh CLI is not signed in: run `gh auth login`"}
    if i.id == "confluence":
        if not token:
            return {"ok": False, "detail": "no token is stored"}
        from swf_knowledge.confluence import Confluence, ConfluenceError

        try:
            name = Confluence(values["site"], values["email"], token, _TRANSPORT, lambda s: None).check_account()
        except ConfluenceError as e:
            return {"ok": False, "detail": str(e)}
        return {"ok": True, "detail": f"signed in to Confluence{' as ' + name if name else ''}"}
    if i.id == "slack":
        from . import alerts

        if not token:
            return {"ok": False, "detail": "no webhook is stored"}
        code = alerts.post_slack(
            token, f"Test message from the Software Factory. Alerts will link to {alerts.console_url(con)}/console/"
        )
        return _verdict(code, "message sent, look in the channel")
    return {"ok": False, "detail": "nothing to test"}


def _test_github_issues(spec: GitHubIssuesSpec, token: str | None) -> dict:
    from .tracker import TrackerUnavailable
    from .tracker.github import API, gh_auth_token

    try:
        token = token or gh_auth_token()
    except TrackerUnavailable as e:
        return {"ok": False, "detail": str(e)}
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
    code, body = _http_check("/user", base=API, headers=headers)
    if code != 200:
        return _verdict(code, "")
    who, public = str(body.get("login") or "")[:80], []
    for repo in spec.repos.values():
        code, body = _http_check(f"/repos/{repo}", base=API, headers=headers)
        if code != 200:
            return {"ok": False, "detail": f"{repo}: {_verdict(code, '')['detail'] or 'no answer'}"}
        if not body.get("has_issues", True):
            return {"ok": False, "detail": f"{repo}: issues are turned off in its settings"}
        if not (body.get("permissions") or {}).get("push"):
            return {"ok": False, "detail": f"{repo}: {who} can read it but not write to it"}
        if not body.get("private", False):
            public.append(repo)
    n = len(spec.repos)
    detail = f"signed in to GitHub as {who}, {n} repo{'s' if n != 1 else ''} reachable"
    if public:
        detail += f". Public, so everyone can read the factory's comments: {', '.join(public)}"
    return {"ok": True, "detail": detail}


def test(con: sqlite3.Connection, factory: Factory, integration_id: str) -> dict:
    i = _get(integration_id)
    values = _saved(con, i)
    if not _is_configured(con, i, values):
        return {"ok": False, "detail": "save the required settings first"}
    try:
        res = _run_test(con, i, values)
    except Exception as e:  # network errors can echo URLs and headers: name the class only
        res = {"ok": False, "detail": f"could not reach it ({type(e).__name__})"}
    db.set_control(con, f"integration_{i.id}_status", "ok" if res["ok"] else "error")
    return res


# ---------- overrides ----------


def apply_overrides(factory: Factory) -> None:
    """Copy enabled, saved settings over factory.spec. With nothing saved this changes nothing, and it never creates
    the state database."""
    path = factory.path(factory.spec.paths.state_db)
    if not path.exists():
        return
    con = db.connect(path)
    try:
        for i in REGISTRY.values():
            if _enabled(con, i) and _is_configured(con, i, saved := _saved(con, i)):
                _apply(factory, i, saved)
    except sqlite3.Error:
        return
    finally:
        con.close()


def _apply(factory: Factory, i: Integration, v: dict[str, str]) -> None:
    s = factory.spec
    if i.id == "jira":
        s.tracker.kind = "jira"
        s.tracker.jira.site, s.tracker.jira.email = v["site"], v["email"]
        s.tracker.jira.token_keychain = i.service
        projects = [p.strip() for p in v.get("projects", "").split(",") if p.strip()]
        if projects:
            s.tracker.projects = projects
    elif i.id == "github-issues":
        s.tracker.github = _github_issues(v)
        s.tracker.kind, s.tracker.projects = "github", list(s.tracker.github.repos)
    elif i.id == "sentry":
        s.sentry.kind = "api"
        s.sentry.url, s.sentry.org, s.sentry.project = v["url"], v["org"], v["project"]
        s.sentry.token_keychain = i.service
    elif i.id == "github":
        s.githost.kind = v.get("kind", "gh")  # type: ignore[assignment]
