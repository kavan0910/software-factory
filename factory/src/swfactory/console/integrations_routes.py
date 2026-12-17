"""Admin routes for third-party integrations. The caller enforces admin-only access and CSRF for /api/integrations."""

from __future__ import annotations

import time

from fastapi import HTTPException

from .. import db, integrations


def register(app, *, con, f, wake=lambda: None) -> None:
    def guard(fn, *a):
        try:
            return fn(*a)
        except integrations.IntegrationError as e:
            msg = str(e)
            raise HTTPException(404 if msg.startswith("unknown integration") else 400, msg) from None

    @app.get("/api/integrations")
    def list_integrations():
        return {"items": integrations.describe(con, f)}

    @app.put("/api/integrations/{integration_id}")
    def save_integration(integration_id: str, body: dict):
        enabled = bool(body.get("enabled", False))
        item = guard(
            integrations.save, con, f, integration_id, body.get("values") or {}, body.get("secrets") or {}, enabled
        )
        db.event(con, None, "integration_saved", time.time(), id=integration_id, enabled=item["enabled"])
        wake()
        return item

    @app.post("/api/integrations/{integration_id}/test")
    def test_integration(integration_id: str):
        return guard(integrations.test, con, f, integration_id)

    @app.delete("/api/integrations/{integration_id}/secrets/{key}")
    def forget_integration_secret(integration_id: str, key: str):
        guard(integrations.forget_secret, con, integration_id, key)
        db.event(con, None, "integration_secret_removed", time.time(), id=integration_id, key=key)
        wake()
        return integrations.describe_one(con, f, integration_id)
