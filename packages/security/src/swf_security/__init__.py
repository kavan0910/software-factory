"""Finds flaws and shows them: attacks on a throwaway copy, scanners, and a review of the source.

It never attacks an address somebody names. A target is always built here, from a repo's own source, on a network of
its own."""

from .part import Security

__all__ = ["Security"]
