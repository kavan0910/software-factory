"""A release part that shares nothing with ours: it says what it was told to say, and puts nothing up."""

from swf_records.parts import Live, StagingError


class Stage:
    kind = "elsewhere"

    def __init__(self):
        self.up, self.failing, self.refuses, self.ran = {}, False, False, []

    def start(self, id, tree, how, env):
        if self.refuses:
            raise StagingError("no room")
        self.ran.append(("start", id, (tree / "calc").is_dir()))
        live = Live(f"https://staging.example/{id}")
        self.up[live.ref] = id
        return live

    def canary(self, live, how, journeys, tag="", budget=None):
        failed = {"method": "GET", "path": "/api/div", "status": 500, "body": "", "json": None}
        n = journeys if self.failing else 0
        return {
            "requests": journeys, "errors": n, "error_rate": n / journeys, "p95_ms": 5.0,
            "failures": [failed] if n else [], "stopped_early": False, "planned": journeys,
        }  # fmt: skip

    def alive(self, live):
        return live.ref in self.up

    def logs(self, live):
        return "its log"

    def stop(self, live):
        self.up.pop(live.ref, None)


def make(settings):
    return Stage()
