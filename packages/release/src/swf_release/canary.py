"""The journeys a repo declares, sent to a version that nobody uses yet."""

from __future__ import annotations

import contextlib
import time

import httpx
from swf_records.releases import ReleaseProfile


def _fill(x, vars: dict):
    if isinstance(x, str):
        for k, v in vars.items():
            x = x.replace("{" + k + "}", str(v))
        return x
    if isinstance(x, dict):
        return {k: _fill(v, vars) for k, v in x.items()}
    if isinstance(x, list):
        return [_fill(v, vars) for v in x]
    return x


def _step(raw) -> dict:
    if isinstance(raw, str):
        method, _, path = raw.partition(" ")
        return {"method": method.upper(), "path": path} if path else {"method": "GET", "path": raw}
    return {"method": "GET", **raw}


def run_canary(base_url: str, prof: ReleaseProfile, journeys: int, tag: str = "", budget: float | None = None) -> dict:
    """Send the declared journeys; count 5xx and unanswered requests as errors. With `budget`, stop as soon as the
    errors exceed what the budget allows for the whole canary (it can no longer hold), to limit the exposure."""
    lat, errors, failures, total = [], 0, [], 0
    steps = [_step(s) for s in prof.traffic] or [{"method": "GET", "path": prof.health}]
    allowed = None if budget is None else budget * journeys * len(steps)
    stopped_early = False
    with httpx.Client(base_url=base_url, timeout=10) as c:
        for n in range(journeys):
            if allowed is not None and errors > allowed:
                stopped_early = True
                break
            vars = {"n": f"{tag}{n}{int(time.time() * 1000) % 100000}"}
            for st in steps:
                method, path = st["method"], _fill(st["path"], vars)
                headers = {"Authorization": f"Bearer {vars['token']}"} if st.get("auth") and "token" in vars else {}
                body = _fill(st.get("json"), vars)
                total += 1
                t0 = time.monotonic()
                try:
                    r = c.request(method, path, json=body, headers=headers)
                    status, text = r.status_code, r.text[:300]
                except httpx.HTTPError as e:
                    status, text = 0, f"{type(e).__name__}: {e}"[:300]
                lat.append((time.monotonic() - t0) * 1000)
                if status == 0 or status >= 500:
                    errors += 1
                    if len(failures) < 5:
                        failures.append({"method": method, "path": path, "status": status, "body": text, "json": body})
                    break  # the rest of this journey depends on this step
                for k, field in (st.get("save") or {}).items():
                    with contextlib.suppress(ValueError, KeyError, TypeError):
                        vars[k] = r.json()[field]
    lat.sort()
    p95 = lat[max(0, int(len(lat) * 0.95) - 1)] if lat else 0.0
    return {
        "requests": total,
        "errors": errors,
        "error_rate": round(errors / total, 4) if total else 1.0,
        "p95_ms": round(p95, 1),
        "failures": failures,
        "stopped_early": stopped_early,
        "planned": journeys * len(steps),
    }
