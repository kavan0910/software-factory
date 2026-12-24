"""A security part that shares nothing with ours: the smallest thing factory.yaml can name in its place."""

from swf_records.parts import Attacked


class Guard:
    def __init__(self):
        self.asked, self.told, self.ticks, self.breaks = [], [], 0, False
        self.answers = []  # what `check` says next; then: nothing to attack

    def check(self, ticket, repo, tree, out, changed):
        if self.breaks:
            raise RuntimeError("boom")
        self.asked.append((ticket, repo, tuple(changed)))
        code = [f for f in changed if f.endswith(".py")]
        return self.answers.pop(0) if self.answers and code else Attacked()

    def close(self, ticket, repo):
        return "none"

    def merged(self, ticket, repo, files, routes):
        self.told.append((ticket, tuple(files), routes))

    def goal(self, repo, severity):
        return {"value": 0, "evidence": []}

    def filed(self, signal, ticket):
        self.told.append((signal, ticket))

    def findings(self, repos):
        return []

    def tick(self):
        self.ticks += 1


def make(settings):
    return Guard()


def unfinished(settings):
    return object()
