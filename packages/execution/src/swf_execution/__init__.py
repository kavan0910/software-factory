"""Builds an approved plan. It writes the change, and somebody else says whether it is good."""

from .part import Builder


def make(settings=None) -> Builder:
    return Builder()


__all__ = ["Builder", "make"]
