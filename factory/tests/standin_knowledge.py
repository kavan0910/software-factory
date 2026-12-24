"""A knowledge part that shares nothing with ours: the smallest thing factory.yaml can name in its place."""

from swf_records import Check
from swf_records.parts import Questions, Subject, Verdict

MADE = []


class Notes:
    def __init__(self):
        self.projects, self.notes, self.ticks = {}, [], 0

    def know(self, read):
        now = {p.id: p.born for p in read()[0]}
        self.notes = [n for n in self.notes if now.get(n[0]) == self.projects.get(n[0])]
        self.projects = now

    def add(self, project, text):
        self.notes.append((project, text))

    def passages(self, about: Subject):
        words = set(about.text.lower().split())
        mine = [t for p, t in self.notes if p == about.project]
        return [{"source": "notes", "text": t} for t in mine if words & set(t.lower().split())]

    def context(self, about, want):
        return {"house_rules": ["Keep it small."]} if "decisions" in want else {}

    def questions(self, plan, project):
        return Questions([f"The notes say to ask about {plan.repo} first."])

    def callers(self, change, project, at, agreed, contract):
        return Verdict(Check(name="known callers", status="pass", detail="nobody else calls this"))

    def designs(self, change, project, agreed):
        return None

    def tick(self):
        self.ticks += 1


def make(settings):
    MADE.append(Notes())
    return MADE[-1]


def unfinished(settings):
    return object()
