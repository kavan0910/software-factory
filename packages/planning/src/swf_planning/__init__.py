"""Turns a request into questions, a spec and a plan. It proposes: a person approves, and somebody else builds."""

from .part import Planner


def make(settings=None) -> Planner:
    return Planner()


__all__ = ["Planner", "make"]
