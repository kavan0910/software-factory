"""Factory-as-code (layer 00): typed schemas for factory.yaml, the blueprint, agents and the tool registry, a loader,
and the cross-file checks behind `factory validate`.

    cfg = load_factory(root)        # raises FactoryConfigError with every problem found
    problems = validate(root)       # [] when valid
"""

from __future__ import annotations

import re
from collections import deque
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator


class FactoryConfigError(Exception):
    def __init__(self, problems: list[str]):
        super().__init__("\n".join(problems))
        self.problems = problems


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------- blueprint ----------


class StateSpec(Strict):
    desc: str = ""
    handler: str | None = None
    human: bool = False
    terminal: bool = False
    global_: bool = Field(False, alias="global")


class Transition(Strict):
    from_: str = Field(alias="from")
    to: str
    when: str | None = None


class ClarifyPolicy(Strict):
    max_questions: int = 5
    max_rounds: int = 3
    remind_after_h: float = 24
    block_after_h: float = 72


class Policies(Strict):
    clarify: ClarifyPolicy = ClarifyPolicy()
    spec: dict[str, int] = {"max_lines": 15}
    rework: dict[str, int] = {"max_loops": 3}
    # Documentation of the line's limits; the budget the factory enforces is factory.yaml's budget_usd, and
    # `factory validate` refuses the two disagreeing (MNT-1).
    budget_usd: dict[str, float] = {"soft": 15, "hard": 30}


class Blueprint(Strict):
    version: int
    start: str
    states: dict[str, StateSpec]
    transitions: list[Transition]
    policies: Policies = Policies()

    def allowed(self, src: str, dst: str) -> bool:
        if self.states.get(dst) and self.states[dst].global_ and not self.states[src].terminal:
            return True
        return any(t.from_ == src and t.to == dst for t in self.transitions)


# ---------- agents, tools, factory ----------


class AgentSpec(Strict):
    role: str
    title: str
    model: str
    stages: list[str]
    outputs: dict[str, str] = {}
    skills: list[str] = []
    # PLANNED: checked against tools/ by `factory validate`, but no harness gives an agent tools yet; every agent
    # call is one JSON reply (harness/real.py). Declared here so the definition is ready when that changes.
    tools: list[str] = []
    prompt: str


class ToolSpec(Strict):
    name: str
    kind: Literal["cli", "mcp", "http"]
    desc: str
    command: str | None = None
    server: str | None = None
    key_keychain: str | None = None
    runs_in: Literal["host", "sandbox"]


class ModelSpec(Strict):
    id: str
    input: float
    output: float
    cache_read: float = 0.0


class JiraSpec(Strict):
    site: str = ""
    email: str = ""
    token_keychain: str = "factory/jira"


class GitHubIssuesSpec(Strict):
    repos: dict[str, str] = {}  # tracker prefix -> owner/repo: with PAY: acme/payments-api, issue #12 is PAY-12
    label: str = "factory"  # an open issue with this label is a ticket
    login: str = ""  # so is one assigned to this account; empty: only the label counts
    token_keychain: str = "factory/github-issues"  # account `token`; without one, the gh CLI's sign-in is used

    @staticmethod
    def parse_repos(text: str) -> dict[str, str]:
        """'PAY=acme/payments-api, WEB=acme/web' -> {prefix: repo}. The settings page keeps the mapping as one line."""
        pairs = [p.strip() for p in text.split(",") if p.strip()]
        out: dict[str, str] = {}
        for p in pairs:
            prefix, eq, repo = (x.strip() for x in p.partition("="))
            if not eq:
                raise ValueError(f"'{p}' should look like PAY=owner/repo")
            if prefix in out:
                raise ValueError(f"the prefix {prefix} is used twice")
            out[prefix] = repo
        return out

    @field_validator("repos")
    @classmethod
    def _repos_ok(cls, v: dict[str, str]) -> dict[str, str]:
        for prefix, repo in v.items():
            if not re.fullmatch(r"[A-Z][A-Z0-9]{1,9}", prefix):
                raise ValueError(
                    f"'{prefix}' is not a prefix: 2 to 10 capital letters or digits, starting with a letter"
                )
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/(?!\.{1,2}$)[A-Za-z0-9._-]{1,100}", repo):
                raise ValueError(f"'{repo}' is not a GitHub repo: write it as owner/repo")
        if len({r.lower() for r in v.values()}) != len(v):
            raise ValueError("a repo can have only one prefix")
        return v

    @field_validator("label")
    @classmethod
    def _label_ok(cls, v: str) -> str:
        if not re.fullmatch(r"[^,\x00-\x1f\x7f]{1,50}", v) or v != v.strip() or v.lower().startswith("factory:"):
            raise ValueError("a label is up to 50 characters, without commas, and not one of the `factory: ` statuses")
        return v

    @field_validator("login")
    @classmethod
    def _login_ok(cls, v: str) -> str:
        if v and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,38}", v):
            raise ValueError(f"'{v}' is not a GitHub login")
        return v


class TrackerSpec(Strict):
    kind: Literal["local", "jira", "github"] = "local"
    poll_minutes: float = 3
    bot: str
    projects: list[str]
    issue_types: list[str]
    jira: JiraSpec = JiraSpec()
    github: GitHubIssuesSpec = GitHubIssuesSpec()

    @model_validator(mode="after")
    def _jira_needs_site(self) -> TrackerSpec:
        if self.kind == "jira" and not (self.jira.site and self.jira.email):
            raise ValueError("tracker.kind is jira but tracker.jira.site / email are empty")
        return self

    @model_validator(mode="after")
    def _github_needs_repos(self) -> TrackerSpec:
        if self.kind == "github" and not self.github.repos:
            raise ValueError("tracker.kind is github but tracker.github.repos is empty")
        if self.kind == "github" and set(self.projects) != set(self.github.repos):
            raise ValueError("tracker.projects must list the same prefixes as tracker.github.repos")
        return self


class HarnessSpec(Strict):
    default: Literal["fake", "sdk", "claude-cli", "gemini"] = "fake"
    allow_real_calls: bool = False
    fake_scripts: str | None = None  # folder of scripted outputs for the fake model (demo and benchmark seeds)
    gemini: dict[str, ModelSpec] = {}  # tier (opus / sonnet / haiku) -> the Gemini model and price used for it
    max_output_tokens: int = Field(32768, ge=1024, le=65536)  # per Gemini call, so one reply can't blow a budget
    max_call_usd: float = Field(2.0, gt=0, le=30)  # per Claude call (Agent SDK and claude -p) (COST-1)


class RunnerSpec(Strict):
    kind: Literal["docker", "local"] = "docker"
    cpus: float = 2
    memory: str = "4g"
    sandbox: str = "sandbox/sandbox.py"
    timeout_s: float = 900


class PathsSpec(Strict):
    state_db: str
    tracker_db: str
    runs: str
    runs_retention_days: int = 90
    work: str = ".factory-state.nosync/work"  # clones and per-ticket worktrees


class HookTrigger(Strict):
    """What fires a hook: a blueprint transition (any of from/to/when that is set must match) or a tool call."""

    transition: bool = False
    from_: str | None = Field(None, alias="from")
    to: str | None = None
    when: str | None = None
    tool: str | None = None  # "edit" (every agent write goes through the orchestrator as an edit)


class HookSpec(Strict):
    """R6.7: a deterministic command on a transition or a tool call. Exit 0 passes; anything else fails, and a
    blocking hook then stops the transition (or rejects the edit) and records why."""

    name: str = Field(pattern=r"^[a-z0-9][a-z0-9-]*$")
    desc: str = ""
    trigger: HookTrigger  # (not `on`: YAML 1.1 reads a bare `on` key as true)
    paths: list[str] = []  # fire only when a changed file (or the edited path) matches one of these globs
    run: str  # shell command; {factory} is the factory root. Context: $FACTORY_HOOK_CONTEXT (a JSON file)
    blocking: bool = True
    timeout_s: int = Field(60, ge=1, le=900)


class ObjectiveSpec(Strict):
    """A machine-checkable objective. sentry: unresolved issues matching `query` <= target. command: exits 0 in a
    fresh checkout of the repo's main. security: open flaws of `severity` or worse <= target. metric: a dotted path in
    `factory metrics` compared with target by `op`."""

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,39}$")
    desc: str
    kind: Literal["sentry", "command", "metric", "security"]
    severity: Literal["critical", "high", "medium", "low"] = "high"
    query: str = "is:unresolved"
    run: str = ""
    metric: str = ""
    op: Literal["<=", ">="] = "<="
    target: float = 0


class CharterScope(Strict):
    project: str = ""  # tracker project; defaults to the first of tracker.projects
    issue_type: str = "Bug"
    paths: list[str] = []  # what the manager may file tickets about (a hint in its prompt)
    max_open_tickets: int = Field(2, ge=1, le=10)
    budget_usd_per_heartbeat: float = Field(1.0, gt=0, le=20)


class CharterSpec(Strict):
    """R6.1: a standing goal on a heartbeat. The manager only files tickets; every change still runs the line."""

    name: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,39}$")
    title: str
    owner: str  # the person who answers and approves this charter's tickets
    repo: str
    enabled: bool = False
    heartbeat_min: int = Field(60, ge=15, le=1440)
    max_rejected_in_a_row: int = Field(3, ge=1, le=10)
    objectives: list[ObjectiveSpec] = Field(min_length=1, max_length=6)
    scope: CharterScope = CharterScope()


class RecipeSpec(Strict):
    """R6.6: a chore on a schedule. `change`: the commands edit the repo (or, with `agent`, the Dev does, from
    `prompt`) and the result runs the chore lane to a PR (no questions, pre-approved spec and plan, a smaller budget,
    the PR review kept). `check`: the commands only check; a failure files a ticket with their output."""

    name: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,39}$")
    title: str
    desc: str = ""
    repo: str
    enabled: bool = False
    kind: Literal["change", "check"]
    every_h: float = Field(24, ge=1, le=24 * 30)  # 24 = nightly
    run: list[str] = []  # shell commands in the repo (the sandbox for changes; a fresh main checkout for checks)
    agent: bool = False  # change by the Dev from `prompt` instead of commands
    prompt: str = ""
    paths: list[str] = []  # a change recipe may only touch these globs (anything else is reverted)
    issue_type: str = "Task"
    budget_usd: float = Field(5, gt=0, le=30)
    retire_after_closed: int = Field(3, ge=1, le=10)  # PRs closed without merging in a row, then retired


class GitHostSpec(Strict):
    """Where PRs go. `gh`: GitHub through the gh CLI. `local`: a file-backed stand-in in the state directory (the
    demo instance: PRs are recorded, merged with `factory demo merge`, and never reach GitHub)."""

    kind: Literal["gh", "local"] = "gh"


class EnableSpec(Strict):
    """Turn on charters or recipes for this instance without editing their files (the demo overlay uses it)."""

    charters: list[str] = []
    recipes: list[str] = []


class SentrySpec(Strict):
    """Where `sentry` objectives read issues. `local` = the stand-in table (no Sentry account yet); `api` = Sentry's
    REST API with a token from the macOS Keychain."""

    kind: Literal["local", "api"] = "local"
    url: str = "https://sentry.io"
    org: str = ""
    project: str = "pilot-tasktracker"
    token_keychain: str = "factory/sentry"


class ReleaseSpec(Strict):
    """R6.3: merged -> deploy -> canary -> released on the staging host, rolled back when the error budget breaks."""

    enabled: bool = False
    staging: Literal["docker", "local"] = "docker"  # docker: an image per release on 127.0.0.1; local: a process
    error_budget: float = Field(0.02, ge=0, le=1)  # max share of canary requests answered 5xx (or not at all)
    p95_ms: float = Field(1500, gt=0)  # and the canary's p95 latency
    journeys: int = Field(10, ge=1, le=500)  # canary journeys (the repo profile's `release.traffic`, n times)
    incident_budget_usd: float = Field(10, gt=0)  # a hot-fix ticket's hard budget (smaller than a feature's)
    flag_steps: list[int] = [10, 50, 100]  # a feature flag's rollout, percent of users; [] leaves new flags off
    flag_step_hours: float = Field(1, ge=0)  # the shortest time between two steps
    flag_cleanup_days: float = Field(14, gt=0)  # fully on for this long: ask for the flag to be removed

    @field_validator("flag_steps")
    @classmethod
    def _steps(cls, v: list[int]) -> list[int]:
        if v and (sorted(set(v)) != v or v[0] < 1 or v[-1] != 100):
            raise ValueError("release.flag_steps must rise and end at 100, such as [10, 50, 100]")
        return v


class RepoSpec(Strict):
    url: str
    profile: str = ".factory/profile.yaml"
    default_branch: str = "main"
    hooks: list[HookSpec] = []
    # Path glob -> formatter command, run in the sandbox on the Dev's changed files that match; "{files}" is them.
    format: dict[str, str] = {}
    # Besides the ticket's creator, who may /approve a spec or /approve-plan a plan on this repo (tracker user ids).
    approvers: list[str] = []


class TrustSpec(Strict):
    default_level: Literal["L0", "L1", "L2"] = "L0"
    l1_streak: int = 5
    l1_pattern_pass_rate: float = 0.9
    # LRN-3: L1 also needs reviews to agree with the plans: the human_feedback pass rate (review rounds, reverts).
    l1_review_pass_rate: float = 0.8
    l2_after_l1_tickets: int = 10
    veto_window_h: float = 2


class ClarificationSpec(Strict):
    default_level: Literal["C0", "C1", "C2"] = "C0"
    c1_hit_rate: float = 0.8
    c2_hit_rate: float = 0.9
    window_tickets: int = 8
    min_window: int = 4  # tickets of evidence before a profile can level up
    low_confidence: float = 0.6
    c1_max_questions: int = 2
    c1_max_correction_rate: float = 0.2  # assumptions corrected at /approve less than 1 time in 5
    c2_after_clean_c1: int = 3  # tickets at C1 with no corrected assumption
    gap_days: float = 60  # no ticket in the combination for this long: drop one level
    # Levels go UP on the lower confidence bound of the hit rate, not the raw rate (LRN-2): 4/4 lucky guesses are not
    # 100% evidence. 0 turns it off. Step-downs still use the raw rate, so the factory backs off fast.
    promotion_confidence_z: float = Field(1.5, ge=0, le=3)


class GuardrailSpec(Strict):
    """Input guardrails (guardrails.py): personal data is masked before any text reaches a model."""

    enabled: bool = True
    kinds: list[str] = [
        "email", "phone", "ssn", "credit_card", "iban", "ip", "dob", "url_credentials", "secret", "name", "address",
    ]  # fmt: skip
    allow: list[str] = []  # regexes (full match) that are never masked, e.g. 'noreply@example\.com'
    skip_keys: list[str] = []  # agent input keys left unmasked, on top of the built-in code-carrying ones
    mask_documents: bool = True  # also mask uploaded documents before they are chunked and stored

    @field_validator("kinds")
    @classmethod
    def _known(cls, v: list[str]) -> list[str]:
        from .guardrails import ALL_KINDS

        bad = sorted(set(v) - set(ALL_KINDS))
        if bad:
            raise ValueError(f"unknown guardrail kinds {bad}; choose from {list(ALL_KINDS)}")
        return v


class RagSpec(Strict):
    """A project's documents (packages/knowledge), retrieved as background for the agents that read requirements."""

    enabled: bool = True
    embedder: Literal["hash", "fastembed"] = "hash"  # fastembed: by meaning (`uv sync --extra semantic`), then reindex
    dim: int = Field(512, ge=64, le=4096)
    chunk_chars: int = Field(1200, ge=200)
    overlap_chars: int = Field(150, ge=0)
    top_k: int = Field(4, ge=1, le=20)
    min_score: float | None = Field(None, ge=0, le=1)  # none: the embedder's own floor (their scales differ)
    agents: list[str] = ["pm", "tpm", "lead"]  # who gets a `knowledge` input
    max_chars: int = Field(6000, ge=500)  # a ceiling on what one call is given

    @model_validator(mode="after")
    def _overlap(self):
        if self.overlap_chars >= self.chunk_chars // 2:
            raise ValueError("rag.overlap_chars must be under half of rag.chunk_chars")
        return self


class SubsystemsSpec(Strict):
    """Which part does the work (parts.py): `builtin`, `off`, or `package.module:function` for another one."""

    knowledge: str = "builtin"
    security: str = "builtin"
    planning: str = "builtin"
    release: str = "builtin"
    execution: str = "builtin"

    @field_validator("*", mode="before")
    @classmethod
    def _off(cls, v):
        return "off" if v is False else v  # YAML reads a bare `off` as false


class ConfluenceSpec(Strict):
    """Confluence Cloud as a source of knowledge (packages/knowledge). The console's Integrations page fills in the
    site and the email too, and wins. Which space belongs to which project is set per project, by an admin."""

    site: str = ""  # https://yourteam.atlassian.net
    email: str = ""  # the account whose token is in the keychain, under factory/confluence
    sync_every_h: float = Field(6, ge=0)  # 0: only when someone asks
    max_pages: int = Field(2000, ge=1)  # per space; a bigger one is refused whole rather than read in part


class SystemMapSpec(Strict):
    """What each repo serves, calls and is for (packages/knowledge). Read from git, never by running a repo."""

    enabled: bool = True
    every_min: float = Field(10, ge=0)  # how often each default branch is looked at; it is read again only if it moved
    max_chars: int = Field(9000, ge=1000)  # of it that one agent call may be given


class ScorerSpec(Strict):
    """scorers/<name>.yaml: one online eval. `code` checks run in Python (no tokens); `llm` and `hybrid` add a judge
    (the `scorer` agent, Haiku) that reads the condensed run. A hybrid score is the lower of the two, so a judge can
    never wave through a hard rule the code found broken."""

    name: str
    title: str
    kind: Literal["code", "llm", "hybrid"]
    model: str = "haiku"
    threshold: float = Field(ge=0, le=1)
    desc: str
    owner: str  # the agent whose behaviour this scorer grades
    improves: str  # the factory file a fix usually lands in (a hint for the improver)
    rubric: str = ""


class LessonsSpec(Strict):
    embedder: Literal["hash", "fastembed"] = "hash"
    top_k: int = 5
    max_tokens: int = 1000
    live_after_helped: int = 2
    retire_after_unhelpful: int = 5
    retire_below_rate: float = Field(0.2, ge=0, le=1)  # helped / served, once served retire_after_unhelpful times
    trial_per_call: int = 1  # pending lessons served on trial, so they can prove themselves


class SelfImprovementSpec(Strict):
    repo_url: str = ""  # the factory repo (the improver opens PRs here)
    base: str = "main"
    subdir: str = "factory"  # where factory.yaml lives inside that repo
    min_failures: int = 3  # one bad run is noise; a pattern across three is worth an Opus proposal (LRN-1)
    window_days: float = 14
    # Never scorers/: the improver must not be able to change how its own work is graded (LRN-1). In factory.yaml it
    # may only touch the keys in factory_yaml_keys, never budgets, guards, trust or this section.
    editable: list[str] = ["agents/", "skills/", "stages/", "tools/", "factory.yaml"]
    factory_yaml_keys: list[str] = ["models"]


class GateSpec(Strict):
    quality_tolerance: float = 0.02  # a change may lose at most this much quality on any replayed stage
    cost_tolerance: float = 0.10  # and raise cost by at most this share (longer prompts cost a little more)


class BenchmarksSpec(Strict):
    dir: str = "benchmarks"  # cases/, variants/, suites/
    out: str = "runs.nosync/_bench"
    spend_cap_usd: float = 25  # a benchmark run refuses to start above this estimate with a real harness
    gate: GateSpec = GateSpec()


class VariantSpec(Strict):
    """benchmarks/variants/<name>.yaml: an overlay on the factory definition."""

    name: str
    desc: str = ""
    models: dict[str, str] = {}  # agent role -> model tier
    drop_skills: dict[str, list[str]] = {}  # agent role -> skills removed ("does quality drop without skill X?")
    harness: Literal["fake", "sdk", "claude-cli"] | None = None


class SuiteSpec(Strict):
    """benchmarks/suites/<name>.yaml: which stage to replay, against which variants, on which cases."""

    name: str
    stage: Literal["clarify", "spec", "plan", "implement", "review", "source-review"]
    desc: str = ""
    variants: list[str] = Field(min_length=1)
    cases: list[str] | Literal["all"] = "all"


class MonitorSpec(Strict):
    days: float = 14
    check_every_h: float = 6


class DesignSpec(Strict):
    """Pictures on tickets, for the PM and the Dev (design.py). Off by default: unlike text, a picture is not masked for
    personal data before it goes to the model."""

    images: bool = False
    max_images: int = Field(4, ge=1, le=10)
    max_mb: float = Field(3.5, gt=0, le=3.7)  # the model provider's own limit is 5 MB once encoded
    hosts: list[str] = [  # where a picture linked in a ticket may come from; redirects are held to the same list
        "github.com",
        "user-images.githubusercontent.com",
        "private-user-images.githubusercontent.com",
        "github-production-user-asset-6210df.s3.amazonaws.com",
    ]
    figma_keychain: str = "factory/figma"  # a read-only Figma token, for links to a frame


class CatchUpSpec(Strict):
    """While a pull request waits for review: merge main in when it conflicts, or when main changed the same files, and
    verify again (catchup.py). `max_updates` per ticket, so a busy main cannot keep one ticket working for ever."""

    enabled: bool = True
    max_updates: int = Field(3, ge=0, le=20)


class VerifySpec(Strict):
    e2e: bool = True
    perf: bool = True


class SecuritySpec(Strict):
    """Stored proofs of known flaws, re-run on every change (packages/security). `block`: the severities at which a
    flaw the change brings back stops it; anything below is advice."""

    enabled: bool = False
    block: list[Literal["critical", "high", "medium", "low"]] = ["critical", "high"]
    changed_routes: bool = True  # also attack the routes a change can reach, for flaws nobody has reported yet
    scan_after_risky_merge: bool = False  # run the scanners when a merge touched routes, dependencies or the build
    attackers: int = Field(1, ge=1, le=6)  # red-team agents that plan and attack at once, sharing one request budget
    # Source scans by the runner (packages/security). 0: only on request. The review calls a model, so it is off here
    # unless asked for, and stops at its cap.
    scan_every_h: float = Field(0, ge=0)
    scan_review: bool = False
    scan_max_usd: float = Field(5, gt=0)


class FactorySpec(Strict):
    name: str
    version: str
    blueprint: str
    agents_dir: str = "agents"
    tools_dir: str = "tools"
    skills_dir: str = "skills"
    scorers_dir: str = "scorers"
    tracker: TrackerSpec
    harness: HarnessSpec = HarnessSpec()
    models: dict[str, ModelSpec]
    # soft/hard: per ticket. daily: every agent call in a rolling 24h, budgeted or not (scorer, improver, benchmark,
    # charter), after which the whole line pauses (COST-1).
    budget_usd: dict[str, float]
    # Tickets advanced in parallel by the one runner (SCL-1): worker threads, each with its own DB connection, each
    # ticket claimed under an expiring lease. 1 keeps the line serial. Perf vs main is serialised whatever this is.
    concurrency: int = Field(1, ge=1, le=8)
    paths: PathsSpec
    runner: RunnerSpec = RunnerSpec()
    verify: VerifySpec = VerifySpec()
    catch_up: CatchUpSpec = CatchUpSpec()
    design: DesignSpec = DesignSpec()
    security: SecuritySpec = SecuritySpec()
    repos: dict[str, RepoSpec]
    # GitHub login -> tracker user id, so a PR comment can be matched to the ticket's creator (SEC-3). Without an
    # entry, only a writer on the repo may send `/factory fix this`.
    identities: dict[str, str] = {}
    trust: TrustSpec = TrustSpec()
    clarification: ClarificationSpec = ClarificationSpec()
    guardrails: GuardrailSpec = GuardrailSpec()
    subsystems: SubsystemsSpec = SubsystemsSpec()
    rag: RagSpec = RagSpec()
    confluence: ConfluenceSpec = ConfluenceSpec()
    system_map: SystemMapSpec = SystemMapSpec()
    lessons: LessonsSpec = LessonsSpec()
    self_improvement: SelfImprovementSpec = SelfImprovementSpec()
    monitor: MonitorSpec = MonitorSpec()
    benchmarks: BenchmarksSpec = BenchmarksSpec()
    hooks: list[HookSpec] = []
    charters_dir: str = "charters"
    sentry: SentrySpec = SentrySpec()
    release: ReleaseSpec = ReleaseSpec()
    automations_dir: str = "automations"
    githost: GitHostSpec = GitHostSpec()
    enable: EnableSpec = EnableSpec()


# Stages an agent can declare that are not ticket states: they run beside the line (Phase 3).
OFFLINE_STAGES = {"score", "retro", "improve", "recon", "exploit", "triage", "charter"}
OFFLINE_STAGES |= {"source-review", "source-advocate", "source-defend", "source-judge", "security-chat"}
# Stages that run inside a blueprint state and are charged to the ticket: QA seals scenarios at the top of implement.
INLINE_STAGES = {"seal": "implement", "postmortem": "released"}
HOOK_TOOLS = {"edit"}


class Factory(BaseModel):
    """The loaded, cross-checked factory definition."""

    root: Path
    spec: FactorySpec
    blueprint: Blueprint
    agents: dict[str, AgentSpec]
    tools: dict[str, ToolSpec]
    skills: set[str]
    scorers: dict[str, ScorerSpec] = {}
    charters: dict[str, CharterSpec] = {}
    recipes: dict[str, RecipeSpec] = {}
    added_repos: set[str] = set()  # the ones in spec.repos that came from the console, not from factory.yaml

    def path(self, rel: str) -> Path:
        return (self.root / rel).resolve()

    def model_for(self, role: str) -> ModelSpec:
        return self.spec.models[self.agents[role].model]


# ---------- loading ----------


_FAST_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)  # libyaml when it is there: the same values, faster


def _yaml(path: Path) -> object:
    with path.open() as f:
        try:
            return yaml.load(f.read(), Loader=_FAST_LOADER)
        except yaml.YAMLError:  # read again by the Python loader, whose messages name the file and show the line
            f.seek(0)
            return yaml.safe_load(f)


def _load(path: Path, model: type[BaseModel], problems: list[str]):
    try:
        return model.model_validate(_yaml(path))
    except FileNotFoundError:
        problems.append(f"{path}: file not found")
    except yaml.YAMLError as e:
        problems.append(f"{path}: invalid YAML: {e}")
    except ValidationError as e:
        for err in e.errors():
            loc = ".".join(str(p) for p in err["loc"])
            problems.append(f"{path.name}: {loc}: {err['msg']}")
    return None


def _check_blueprint(bp: Blueprint, problems: list[str]) -> None:
    names = set(bp.states)
    if bp.start not in names:
        problems.append(f"blueprint: start state '{bp.start}' is not declared")
    for t in bp.transitions:
        for end in (t.from_, t.to):
            if end not in names:
                problems.append(f"blueprint: transition {t.from_} -> {t.to} uses undeclared state '{end}'")
    seen: set[tuple[str, str, str | None]] = set()
    for t in bp.transitions:
        key = (t.from_, t.to, t.when)
        if key in seen:
            problems.append(f"blueprint: duplicate transition {t.from_} -> {t.to} ({t.when})")
        seen.add(key)
    for name, s in bp.states.items():
        if s.terminal and any(t.from_ == name for t in bp.transitions):
            problems.append(f"blueprint: terminal state '{name}' has outgoing transitions")
    # every non-global state must be reachable from start
    if bp.start in names:
        reach, queue = {bp.start}, deque([bp.start])
        while queue:
            cur = queue.popleft()
            for t in bp.transitions:
                if t.from_ == cur and t.to not in reach:
                    reach.add(t.to)
                    queue.append(t.to)
        for name, s in bp.states.items():
            if name not in reach and not s.global_:
                problems.append(f"blueprint: state '{name}' is unreachable from '{bp.start}'")


def _check_hooks(spec: FactorySpec, bp: Blueprint | None, problems: list[str]) -> None:
    scopes = [("hooks", spec.hooks)] + [(f"repos.{n}.hooks", r.hooks) for n, r in spec.repos.items()]
    for where, hooks in scopes:
        seen: set[str] = set()
        for h in hooks:
            label = f"factory.yaml {where}: '{h.name}'"
            if h.name in seen:
                problems.append(f"{label} is declared twice")
            seen.add(h.name)
            if h.trigger.transition == bool(h.trigger.tool):
                problems.append(f"{label} needs exactly one of trigger.transition: true or trigger.tool")
            if h.trigger.tool and h.trigger.tool not in HOOK_TOOLS:
                problems.append(f"{label}: tool '{h.trigger.tool}' is not one of {sorted(HOOK_TOOLS)}")
            for st in (h.trigger.from_, h.trigger.to):
                if st and bp is not None and st not in bp.states:
                    problems.append(f"{label}: state '{st}' is not in the blueprint")
            if h.trigger.when and bp is not None and h.trigger.when not in {t.when for t in bp.transitions}:
                problems.append(f"{label}: no blueprint transition has when '{h.trigger.when}'")


def _deep_merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        out[k] = _deep_merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def instance_dir() -> Path | None:
    """FACTORY_INSTANCE: a separate factory instance (e.g. the demo) with its own state, runs and work dirs, and an
    optional overlay.yaml merged over factory.yaml. The definition (agents, blueprint, scorers) stays shared."""
    import os

    v = os.environ.get("FACTORY_INSTANCE")
    return Path(v).expanduser().resolve() if v else None


def _load_spec(root: Path, problems: list[str]) -> FactorySpec | None:
    inst = instance_dir()
    if inst is None:
        return _load(root / "factory.yaml", FactorySpec, problems)
    try:
        data = _yaml(root / "factory.yaml")
        if (inst / "overlay.yaml").exists():
            data = _deep_merge(data, _yaml(inst / "overlay.yaml") or {})
        data["paths"] = {
            **data.get("paths", {}),
            "state_db": str(inst / "factory.db"),
            "tracker_db": str(inst / "tracker.db"),
            "runs": str(inst / "runs"),
            "work": str(inst / "work"),
        }
        return FactorySpec.model_validate(data)
    except (FileNotFoundError, yaml.YAMLError) as e:
        problems.append(f"instance {inst}: {e}")
    except ValidationError as e:
        for err in e.errors():
            problems.append(f"instance overlay: {'.'.join(str(x) for x in err['loc'])}: {err['msg']}")
    return None


def _check_agents(
    spec: FactorySpec,
    bp: Blueprint | None,
    agents: dict[str, AgentSpec],
    tools: dict[str, ToolSpec],
    skills: set[str],
    problems: list[str],
) -> None:
    for role in ("pm", "tpm", "lead"):
        if role not in agents:
            problems.append(f"agents: required agent '{role}' is missing")
    for a in agents.values():
        if a.model not in spec.models:
            problems.append(f"agents/{a.role}.yaml: model '{a.model}' is not in factory.yaml models")
        for st in a.stages:
            if bp is not None and st not in bp.states and st not in OFFLINE_STAGES and st not in INLINE_STAGES:
                problems.append(f"agents/{a.role}.yaml: stage '{st}' is not a blueprint state")
        for t in a.tools:
            if t not in tools:
                problems.append(f"agents/{a.role}.yaml: tool '{t}' is not in the registry ({spec.tools_dir}/)")
        for s in a.skills:
            if s not in skills:
                problems.append(f"agents/{a.role}.yaml: skill '{s}' has no {spec.skills_dir}/{s}/SKILL.md")


def _load_scorers(
    root: Path, spec: FactorySpec, agents: dict[str, AgentSpec], problems: list[str]
) -> dict[str, ScorerSpec]:
    scorers: dict[str, ScorerSpec] = {}
    for f in sorted((root / spec.scorers_dir).glob("*.yaml")):
        sc = _load(f, ScorerSpec, problems)
        if sc is None:
            continue
        if sc.name != f.stem:
            problems.append(f"{f.name}: name '{sc.name}' must match the file name")
        if sc.model not in spec.models:
            problems.append(f"scorers/{f.name}: model '{sc.model}' is not in factory.yaml models")
        if sc.owner not in agents:
            problems.append(f"scorers/{f.name}: owner '{sc.owner}' is not an agent")
        if not (root / sc.improves).exists():
            problems.append(f"scorers/{f.name}: improves '{sc.improves}' does not exist")
        if sc.kind != "code" and not sc.rubric.strip():
            problems.append(f"scorers/{f.name}: a {sc.kind} scorer needs a rubric for its judge")
        scorers[sc.name] = sc
    return scorers


def _check_clone_dirs(spec: FactorySpec, problems: list[str]) -> None:
    # A clone lives in a folder named after the last part of the address, so two repos ending the same way would share
    # one clone and trample each other's branches.
    seen_dirs: dict[str, str] = {}
    for rname, r in spec.repos.items():
        folder = r.url.rstrip("/").split("/")[-1].removesuffix(".git")
        if folder in seen_dirs:
            problems.append(
                f"repos '{seen_dirs[folder]}' and '{rname}' both end in '{folder}': they would share one clone"
            )
        seen_dirs.setdefault(folder, rname)


def _load_charters(root: Path, spec: FactorySpec, problems: list[str]) -> dict[str, CharterSpec]:
    charters: dict[str, CharterSpec] = {}
    for f in sorted((root / spec.charters_dir).glob("*.yaml")):
        ch = _load(f, CharterSpec, problems)
        if ch is None:
            continue
        where = f"{spec.charters_dir}/{f.name}"
        if ch.name != f.stem:
            problems.append(f"{where}: name '{ch.name}' must match the file name")
        if ch.repo not in spec.repos:
            problems.append(f"{where}: repo '{ch.repo}' is not in factory.yaml repos")
        if ch.scope.project and ch.scope.project not in spec.tracker.projects:
            problems.append(f"{where}: project '{ch.scope.project}' is not in tracker.projects")
        if ch.scope.issue_type not in spec.tracker.issue_types:
            problems.append(f"{where}: issue type '{ch.scope.issue_type}' is not in tracker.issue_types")
        if len({o.id for o in ch.objectives}) != len(ch.objectives):
            problems.append(f"{where}: objective ids must be unique")
        for o in ch.objectives:
            if o.kind == "command" and not o.run.strip():
                problems.append(f"{where}: objective '{o.id}' (command) needs `run`")
            if o.kind == "metric" and not o.metric.strip():
                problems.append(f"{where}: objective '{o.id}' (metric) needs `metric`")
        charters[ch.name] = ch
    return charters


def _load_recipes(root: Path, spec: FactorySpec, problems: list[str]) -> dict[str, RecipeSpec]:
    recipes: dict[str, RecipeSpec] = {}
    for f in sorted((root / spec.automations_dir).glob("*.yaml")):
        rc = _load(f, RecipeSpec, problems)
        if rc is None:
            continue
        where = f"{spec.automations_dir}/{f.name}"
        if rc.name != f.stem:
            problems.append(f"{where}: name '{rc.name}' must match the file name")
        if rc.repo not in spec.repos:
            problems.append(f"{where}: repo '{rc.repo}' is not in factory.yaml repos")
        if rc.issue_type not in spec.tracker.issue_types:
            problems.append(f"{where}: issue type '{rc.issue_type}' is not in tracker.issue_types")
        if rc.agent and not rc.prompt.strip():
            problems.append(f"{where}: an agent recipe needs a prompt")
        if not rc.agent and not rc.run:
            problems.append(f"{where}: a recipe needs `run` commands (or agent: true with a prompt)")
        if rc.kind == "check" and rc.agent:
            problems.append(f"{where}: a check recipe runs commands, not an agent")
        recipes[rc.name] = rc
    return recipes


def _check_budget(spec: FactorySpec, bp: Blueprint | None, problems: list[str]) -> None:
    for key in ("soft", "hard"):
        if key not in spec.budget_usd:
            problems.append(f"factory.yaml: budget_usd.{key} is required")
    if {"soft", "hard"} <= spec.budget_usd.keys() and spec.budget_usd["soft"] >= spec.budget_usd["hard"]:
        problems.append("factory.yaml: budget_usd.soft must be below budget_usd.hard")
    if bp is not None:  # one budget, not two that drift apart (MNT-1): the blueprint's copy must match factory.yaml
        for key in ("soft", "hard"):
            if key in bp.policies.budget_usd and bp.policies.budget_usd[key] != spec.budget_usd.get(key):
                problems.append(
                    f"blueprint policies.budget_usd.{key} ({bp.policies.budget_usd[key]:g}) differs from factory.yaml "
                    f"budget_usd.{key} ({spec.budget_usd.get(key, 0):g}); factory.yaml is the one enforced"
                )


def load_factory(root: str | Path = ".") -> Factory:
    root = Path(root).resolve()
    problems: list[str] = []
    spec = _load_spec(root, problems)
    if spec is None:
        raise FactoryConfigError(problems)

    bp = _load(root / spec.blueprint, Blueprint, problems)
    if bp is not None:
        _check_blueprint(bp, problems)

    agents: dict[str, AgentSpec] = {}
    for f in sorted((root / spec.agents_dir).glob("*.yaml")):
        a = _load(f, AgentSpec, problems)
        if a is None:
            continue
        if a.role != f.stem:
            problems.append(f"{f.name}: role '{a.role}' must match the file name")
        agents[a.role] = a

    tools: dict[str, ToolSpec] = {}
    for f in sorted((root / spec.tools_dir).glob("*.yaml")):
        t = _load(f, ToolSpec, problems)
        if t is not None:
            tools[t.name] = t

    skills = {p.parent.name for p in (root / spec.skills_dir).glob("*/SKILL.md")}

    _check_agents(spec, bp, agents, tools, skills, problems)
    scorers = _load_scorers(root, spec, agents, problems)
    if any(sc.kind != "code" for sc in scorers.values()) and "scorer" not in agents:
        problems.append("agents: judged scorers need agents/scorer.yaml")
    _check_hooks(spec, bp, problems)
    _check_clone_dirs(spec, problems)
    from .parts import problem

    for part, name in spec.subsystems:
        if why := problem(part, name):
            problems.append(why)
    charters = _load_charters(root, spec, problems)
    recipes = _load_recipes(root, spec, problems)
    for name in spec.enable.charters:
        if name in charters:
            charters[name] = charters[name].model_copy(update={"enabled": True})
        else:
            problems.append(f"enable.charters: no charter {name!r}")
    for name in spec.enable.recipes:
        if name in recipes:
            recipes[name] = recipes[name].model_copy(update={"enabled": True})
        else:
            problems.append(f"enable.recipes: no recipe {name!r}")
    if charters and "charter" not in agents:
        problems.append("agents: charters need agents/charter.yaml")
    _check_budget(spec, bp, problems)

    if problems:
        raise FactoryConfigError(problems)
    return Factory(
        root=root,
        spec=spec,
        blueprint=bp,
        agents=agents,
        tools=tools,
        skills=skills,
        scorers=scorers,
        charters=charters,
        recipes=recipes,
    )


def validate(root: str | Path = ".") -> list[str]:
    try:
        load_factory(root)
        return []
    except FactoryConfigError as e:
        return e.problems
