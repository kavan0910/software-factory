"""Real harnesses behind the same interface. Both refuse to run unless factory.yaml sets harness.allow_real_calls,
so nothing spends money by accident. Neither has been exercised live yet (the POC runs on FakeHarness until real
calls are approved).

- SdkHarness: Claude Agent SDK (`pip install claude-agent-sdk`), API key from Keychain service factory/anthropic.
- ClaudeCliHarness: Claude Code headless (`claude -p --output-format json`) on the operator's login.

Both ask for a single JSON object matching the output schema and parse it from the reply; the run_agent wrapper
validates it and retries once on a schema error.
"""

from __future__ import annotations

import asyncio
import json
import re
import subprocess
import time

from ..config import AgentSpec, ModelSpec
from .base import AgentCall, RawResult, RealCallsDisabled, Usage, price


def task_prompt(call: AgentCall) -> str:
    schema = json.dumps(call.schema.model_json_schema(), separators=(",", ":"))
    return (
        f"Stage: {call.stage}. Ticket {call.ticket}, attempt {call.attempt}.\n"
        f"Inputs (JSON):\n{json.dumps(call.inputs, default=str)}\n\n"
        f"Reply with ONE JSON object that matches this JSON Schema, and nothing else:\n{schema}"
    )


def parse_json_object(text: str) -> dict:
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    raw = fenced.group(1) if fenced else text[text.find("{") : text.rfind("}") + 1]
    if not raw:
        raise ValueError("no JSON object in the model reply")
    return json.loads(raw)


class SdkHarness:
    name = "sdk"

    def __init__(self, allow_real_calls: bool, keychain_service: str = "factory/anthropic"):
        self.allow = allow_real_calls
        self.service = keychain_service

    def run(self, call: AgentCall, agent: AgentSpec, model: ModelSpec, system_prompt: str) -> RawResult:
        if not self.allow:
            raise RealCallsDisabled("harness.allow_real_calls is false in factory.yaml")
        import keyring

        key = keyring.get_password(self.service, "api-key")
        if not key:
            raise RealCallsDisabled(f"no Anthropic API key in Keychain service {self.service!r} (account 'api-key')")
        try:
            from claude_agent_sdk import ClaudeAgentOptions, ResultMessage, query  # type: ignore
        except ImportError as e:  # pragma: no cover
            raise RealCallsDisabled("claude-agent-sdk is not installed (uv add claude-agent-sdk)") from e

        async def go() -> tuple[str, dict, float, list[dict]]:
            opts = ClaudeAgentOptions(
                system_prompt=system_prompt,
                model=model.id,
                max_turns=1,
                allowed_tools=[],
                env={"ANTHROPIC_API_KEY": key},
            )
            text, usage, cost, transcript = "", {}, 0.0, []
            async for msg in query(prompt=task_prompt(call), options=opts):
                transcript.append({"type": type(msg).__name__, "repr": repr(msg)[:4000]})
                for block in getattr(msg, "content", []) or []:
                    text += getattr(block, "text", "") or ""
                if isinstance(msg, ResultMessage):
                    usage, cost = msg.usage or {}, msg.total_cost_usd or 0.0
            return text, usage, cost, transcript

        t0 = time.time()
        text, u, cost, transcript = asyncio.run(go())
        usage = Usage(
            model=model.id,
            tokens_in=u.get("input_tokens", 0),
            tokens_out=u.get("output_tokens", 0),
            tokens_cached=u.get("cache_read_input_tokens", 0),
            duration_s=round(time.time() - t0, 2),
        )
        usage.cost_usd = cost or price(model, usage.tokens_in, usage.tokens_out, usage.tokens_cached)
        return RawResult(output=parse_json_object(text), usage=usage, transcript=transcript)


class ClaudeCliHarness:
    name = "claude-cli"

    def __init__(self, allow_real_calls: bool, binary: str = "claude", timeout_s: int = 600, max_call_usd: float = 2.0):
        # Flags checked against `claude --help` (2026-12): -p, --output-format json, --model, --system-prompt,
        # --tools "", --no-session-persistence, --max-budget-usd.
        self.allow, self.binary, self.timeout, self.max_call_usd = allow_real_calls, binary, timeout_s, max_call_usd

    def run(self, call: AgentCall, agent: AgentSpec, model: ModelSpec, system_prompt: str) -> RawResult:
        if not self.allow:
            raise RealCallsDisabled("harness.allow_real_calls is false in factory.yaml")
        cmd = [
            self.binary,
            "-p",
            task_prompt(call),
            "--output-format",
            "json",
            "--model",
            model.id,
            "--system-prompt",
            system_prompt,
            "--tools",
            "",  # no built-in tools: the agent answers once with JSON; commands run in the sandbox, not here
            "--no-session-persistence",
            "--max-budget-usd",
            f"{self.max_call_usd:g}",
        ]
        t0 = time.time()
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=self.timeout)
        if proc.returncode != 0:
            raise RuntimeError(f"claude -p failed ({proc.returncode}): {proc.stderr[-2000:]}")
        res = json.loads(proc.stdout)
        u = res.get("usage", {})
        usage = Usage(
            model=model.id,
            tokens_in=u.get("input_tokens", 0),
            tokens_out=u.get("output_tokens", 0),
            tokens_cached=u.get("cache_read_input_tokens", 0),
            duration_s=round(res.get("duration_ms", (time.time() - t0) * 1000) / 1000, 2),
        )
        usage.cost_usd = res.get("total_cost_usd") or price(
            model, usage.tokens_in, usage.tokens_out, usage.tokens_cached
        )
        transcript = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": cmd[2]},
            {"role": "assistant", "content": res.get("result", "")},
        ]
        return RawResult(output=parse_json_object(res.get("result", "")), usage=usage, transcript=transcript)
