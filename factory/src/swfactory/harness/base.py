"""Harness interface (layer 03): run one agent on typed inputs and get a typed output plus usage. Implementations:
FakeHarness (scripted, no spend), SdkHarness (Claude Agent SDK), ClaudeCliHarness (claude -p) and GeminiHarness
(Google Gemini REST).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from pydantic import BaseModel

from ..config import AgentSpec, ModelSpec


@dataclass
class Usage:
    model: str
    tokens_in: int = 0
    tokens_out: int = 0
    tokens_cached: int = 0
    cost_usd: float = 0.0
    duration_s: float = 0.0


def price(m: ModelSpec, tokens_in: int, tokens_out: int, tokens_cached: int = 0) -> float:
    return round((tokens_in * m.input + tokens_out * m.output + tokens_cached * m.cache_read) / 1_000_000, 6)


@dataclass
class AgentCall:
    ticket: str
    role: str
    stage: str
    attempt: int
    inputs: dict
    schema: type[BaseModel]
    pictures: list = field(default_factory=list)  # design.Picture: what the ticket shows, in the order `inputs` names


@dataclass
class RawResult:
    """What a harness returns before the output is validated against the schema."""

    output: dict
    usage: Usage
    transcript: list[dict] = field(default_factory=list)


class Harness(Protocol):
    name: str

    def run(self, call: AgentCall, agent: AgentSpec, model: ModelSpec, system_prompt: str) -> RawResult: ...


class RealCallsDisabled(RuntimeError):
    """Raised by real harnesses while factory.yaml harness.allow_real_calls is false."""


class OverBudget(RuntimeError):
    def __init__(self, ticket: str, spent: float, hard: float):
        super().__init__(f"{ticket}: spent ${spent:.2f}, hard budget ${hard:.2f}")
        self.ticket, self.spent, self.hard = ticket, spent, hard


class DailyBudgetExceeded(RuntimeError):
    """Spend across every agent call in the last 24h reached budget_usd.daily (COST-1). The line is paused, not the
    ticket: no ticket is at fault, and a person decides whether to raise the cap or wait."""

    def __init__(self, spent: float, daily: float):
        super().__init__(f"spent ${spent:.2f} in the last 24h across every agent call; daily cap ${daily:.2f}")
        self.spent, self.daily = spent, daily


class AgentOutputInvalid(RuntimeError):
    pass
