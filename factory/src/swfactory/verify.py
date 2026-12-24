"""The code side of the verify stage is swf_checks, which the factory always runs itself, whoever wrote the change: a
part that builds never says whether its own work is good."""

from swf_checks.suites import (  # noqa: F401 - read from here
    PERF_MIN_MS,
    PERF_TOLERANCE,
    PerfResult,
    SuiteRun,
    VerifyOutcome,
    compare_perf,
    install,
    p95_from_locust,
    run_suites,
)
