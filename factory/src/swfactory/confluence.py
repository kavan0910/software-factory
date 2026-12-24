"""How this factory signs in to Confluence for the knowledge part (packages/knowledge, which does the reading).

Settings come from the console (Settings > Integrations > Confluence) or `confluence:` in factory.yaml; the API token is
in the keychain (service `factory/confluence`, account = the email). A sync runs in its own process (`factory kb sync
--project P`), like the source scans: a big space takes minutes, and neither the tickets nor the console wait for it."""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass

from . import integrations

SOURCE = "confluence"


@dataclass(frozen=True)
class Settings:
    site: str
    email: str


def settings(f, con) -> Settings | None:
    """What an admin saved in the console, else factory.yaml, else None: not connected. Read each time, so a change
    works at once."""
    v = {"site": f.spec.confluence.site, "email": f.spec.confluence.email}
    if integrations.is_enabled(con, SOURCE):
        v = integrations.saved_values(con, SOURCE)
    return Settings(v["site"], v["email"]) if v.get("site") and v.get("email") else None


def connect(f, con):
    from swf_knowledge.confluence import Confluence, ConfluenceError

    s = settings(f, con)
    if s is None:
        raise ConfluenceError("Confluence is not connected: an admin does that in Settings > Integrations")
    token = integrations.read_secret(integrations.REGISTRY[SOURCE], {"email": s.email})
    if not token:
        raise ConfluenceError("there is no Confluence token in this computer's keychain")
    return Confluence(s.site, s.email, token, integrations._TRANSPORT)


def start_sync(f, project: str) -> subprocess.Popen:
    cmd = [sys.executable, "-m", "swfactory.cli", "--root", str(f.root), "kb", "sync", "--project", project]
    log = f.path(f.spec.paths.runs) / "kb-sync.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("ab") as out:
        return subprocess.Popen(cmd, stdout=out, stderr=out, stdin=subprocess.DEVNULL, env=os.environ.copy())
