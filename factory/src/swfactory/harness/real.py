"""Real harnesses behind the same interface. Both refuse to run unless factory.yaml sets harness.allow_real_calls,
so nothing spends money by accident.

- SdkHarness: Claude Agent SDK, API key from Keychain service factory/anthropic.
- ClaudeCliHarness: Claude Code headless (`claude -p --output-format json`) on the operator's login.

Both ask for a single JSON object matching the output schema and parse it from the reply; the run_agent wrapper
validates it and retries once on a schema error.
"""

from __future__ import annotations

import asyncio
import base64
import json
import re
import subprocess
import tempfile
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


def _b64(p) -> str:
    return base64.b64encode(p.data).decode()


async def _with_pictures(call: AgentCall):
    """The one user message of a call that carries pictures (the SDK takes these only as a stream)."""
    blocks = [
        {"type": "image", "source": {"type": "base64", "media_type": p.media_type, "data": _b64(p)}}
        for p in call.pictures
    ]
    content = [*blocks, {"type": "text", "text": task_prompt(call)}]
    yield {"type": "user", "message": {"role": "user", "content": content}, "parent_tool_use_id": None}


def parse_reply(text: str) -> dict:
    """The reply's JSON, or a marker that fails the schema check: that gets one retry, and the call's cost is still
    recorded and counted against the budget (raising here would lose it)."""
    try:
        return parse_json_object(text)
    except ValueError:
        return {"_unparseable": text[:4000]}


def parse_json_object(text: str) -> dict:
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    raw = fenced.group(1) if fenced else text[text.find("{") : text.rfind("}") + 1]
    if not raw:
        raise ValueError("no JSON object in the model reply")
    return json.loads(raw)


class SdkHarness:
    name = "sdk"

    def __init__(
        self,
        allow_real_calls: bool,
        keychain_service: str = "factory/anthropic",
        max_call_usd: float = 2.0,
        key: str | None = None,
    ):
        self.max_call_usd = max_call_usd  # the SDK stops a call that would cost more (COST-1)
        self.allow = allow_real_calls
        self.service = keychain_service
        self._key = key  # a person's own key (credentials.py); None reads the operator's Keychain entry

    def run(self, call: AgentCall, agent: AgentSpec, model: ModelSpec, system_prompt: str) -> RawResult:
        if not self.allow:
            raise RealCallsDisabled("harness.allow_real_calls is false in factory.yaml")
        key = self._key
        if not key:
            import keyring

            key = keyring.get_password(self.service, "api-key")
        if not key:
            raise RealCallsDisabled(
                f"no Anthropic API key: add yours in the console's Settings, or in Keychain service {self.service!r}"
            )
        try:
            from claude_agent_sdk import ClaudeAgentOptions, ResultError, ResultMessage, query
        except ImportError as e:  # pragma: no cover
            raise RealCallsDisabled("claude-agent-sdk is not installed: run `uv sync`") from e

        async def go() -> tuple[str, dict, float, list[dict]]:
            opts = ClaudeAgentOptions(
                system_prompt=system_prompt,
                model=model.id,
                max_turns=1,
                # The agent answers once, in JSON; commands run in the sandbox, never here. `allowed_tools=[]` would
                # only skip approvals: `tools=[]` is what takes the host's Bash and file tools away. No settings,
                # CLAUDE.md, hooks or MCP servers of the person running the factory are loaded either.
                tools=[],
                setting_sources=[],
                strict_mcp_config=True,
                max_budget_usd=self.max_call_usd,
                cwd=tempfile.gettempdir(),
                env={"ANTHROPIC_API_KEY": key},
            )
            text, usage, cost, transcript = "", {}, 0.0, []
            prompt = _with_pictures(call) if call.pictures else task_prompt(call)
            async for msg in query(prompt=prompt, options=opts):
                transcript.append({"type": type(msg).__name__, "repr": repr(msg)[:4000]})
                for block in getattr(msg, "content", []) or []:
                    text += getattr(block, "text", "") or ""
                if isinstance(msg, ResultMessage):
                    usage, cost = msg.usage or {}, msg.total_cost_usd or 0.0
            return text, usage, cost, transcript

        t0 = time.time()
        try:
            text, u, cost, transcript = asyncio.run(go())
        except ResultError as e:
            why = str(e.result or e)[:300]
            if e.api_error_status in (401, 403) or "credit balance" in why.lower():
                raise RealCallsDisabled(f"Anthropic refused the call ({why}): check the key in Settings") from None
            raise RuntimeError(f"Claude {model.id} failed: {why}") from None
        usage = Usage(
            model=model.id,
            tokens_in=u.get("input_tokens", 0),
            tokens_out=u.get("output_tokens", 0),
            tokens_cached=u.get("cache_read_input_tokens", 0),
            duration_s=round(time.time() - t0, 2),
        )
        usage.cost_usd = cost or price(model, usage.tokens_in, usage.tokens_out, usage.tokens_cached)
        return RawResult(output=parse_reply(text), usage=usage, transcript=transcript)


class ClaudeCliHarness:
    name = "claude-cli"

    def __init__(self, allow_real_calls: bool, binary: str = "claude", timeout_s: int = 600, max_call_usd: float = 2.0):
        # Flags checked against `claude --help` (2026-12): -p, --output-format json, --model, --system-prompt,
        # --tools "", --no-session-persistence, --max-budget-usd.
        self.allow, self.binary, self.timeout, self.max_call_usd = allow_real_calls, binary, timeout_s, max_call_usd

    def run(self, call: AgentCall, agent: AgentSpec, model: ModelSpec, system_prompt: str) -> RawResult:
        if not self.allow:
            raise RealCallsDisabled("harness.allow_real_calls is false in factory.yaml")
        prompt = task_prompt(call)
        if call.pictures:  # `claude -p` takes text only: say so, or the agent would pretend to have seen them
            prompt += "\n\nThe pictures named in the inputs could not be shown to you. Say so where it matters."
        cmd = [
            self.binary,
            "-p",
            prompt,
            "--output-format",
            "json",
            "--model",
            model.id,
            "--system-prompt",
            system_prompt,
            "--tools",
            "",  # no built-in tools: the agent answers once with JSON; commands run in the sandbox, not here
            "--no-session-persistence",
            # Nothing of the operator's own setup (CLAUDE.md, plugins, skills, MCP servers): it is not the agent's
            # business, and it made every call about 15,000 tokens longer.
            "--setting-sources",
            "",
            "--strict-mcp-config",
            "--disable-slash-commands",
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
        return RawResult(output=parse_reply(res.get("result", "")), usage=usage, transcript=transcript)


class GeminiHarness:
    """Google Gemini (REST generateContent), API key from Keychain service factory/gemini.

    The agents keep their Claude tiers (opus / sonnet / haiku) in agents/*.yaml; `harness.gemini` maps each tier to
    a Gemini model and its price, so switching providers never edits an agent. One call per agent, JSON out, like
    the other real harnesses. Thinking tokens are billed as output.
    """

    name = "gemini"
    URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

    def __init__(
        self,
        allow_real_calls: bool,
        models: dict[str, ModelSpec],
        keychain_service: str = "factory/gemini",
        timeout_s: float = 600,
        retries: int = 4,
        client=None,
        max_output_tokens: int = 32768,
        key: str | None = None,
    ):
        self.allow, self.models, self.service = allow_real_calls, models, keychain_service
        self._own_key = key  # a person's own key (credentials.py); None reads the operator's Keychain entry
        self.timeout, self.retries, self._client = timeout_s, retries, client
        self.max_output_tokens = max_output_tokens

    def _key(self) -> str:
        if self._own_key:
            return self._own_key
        import keyring

        key = keyring.get_password(self.service, "api-key")
        if not key:
            raise RealCallsDisabled(
                f"no Gemini API key: add yours in the console's Settings, or in Keychain service {self.service!r}"
            )
        return key

    def run(self, call: AgentCall, agent: AgentSpec, model: ModelSpec, system_prompt: str) -> RawResult:
        if not self.allow:
            raise RealCallsDisabled("harness.allow_real_calls is false in factory.yaml")
        gm = self.models.get(model.id)
        if gm is None:
            raise RealCallsDisabled(f"harness.gemini maps no Gemini model for {model.id!r}")
        import httpx

        prompt = task_prompt(call)
        body = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        *({"inlineData": {"mimeType": p.media_type, "data": _b64(p)}} for p in call.pictures),
                        {"text": prompt},
                    ],
                }
            ],
            "generationConfig": {"responseMimeType": "application/json", "maxOutputTokens": self.max_output_tokens},
        }
        client = self._client or httpx.Client(timeout=self.timeout)
        t0, res, last = time.time(), None, ""
        try:
            for i in range(self.retries + 1):
                r = client.post(self.URL.format(model=gm.id), headers={"x-goog-api-key": self._key()}, json=body)
                if r.status_code == 200:
                    res = r.json()
                    break
                last = f"{r.status_code}: {r.text[:1500]}"
                if r.status_code == 429 and "spending cap" in r.text.lower():
                    # Waiting will not help: the account's monthly cap is spent until someone raises it.
                    raise RealCallsDisabled(f"Gemini spending cap reached ({gm.id}); raise it at ai.studio/spend")
                if r.status_code not in (429, 500, 502, 503, 504) or i == self.retries:
                    break
                time.sleep(min(60, 4 * 2**i))
        finally:
            if self._client is None:
                client.close()
        if res is None:
            raise RuntimeError(f"Gemini {gm.id} failed: {last}")
        u = res.get("usageMetadata", {})
        cached = u.get("cachedContentTokenCount", 0)
        usage = Usage(
            model=gm.id,
            tokens_in=u.get("promptTokenCount", 0) - cached,
            tokens_out=u.get("candidatesTokenCount", 0) + u.get("thoughtsTokenCount", 0),
            tokens_cached=cached,
            duration_s=round(time.time() - t0, 2),
        )
        usage.cost_usd = price(gm, usage.tokens_in, usage.tokens_out, usage.tokens_cached)
        cand = (res.get("candidates") or [{}])[0]
        text = "".join(p.get("text", "") for p in cand.get("content", {}).get("parts", []) if not p.get("thought"))
        transcript = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt},
            {"role": "assistant", "content": text, "finish": cand.get("finishReason"), "usage": u},
        ]
        try:
            output = parse_json_object(text)
        except ValueError:  # an unparseable reply fails the schema check (one retry), and its cost is still recorded
            finish = cand.get("finishReason") or res.get("promptFeedback", {}).get("blockReason")
            output = {"_unparseable": text[:4000], "_finish": finish}
        return RawResult(output=output, usage=usage, transcript=transcript)
