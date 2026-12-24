"""Puts a version on staging, sends it the traffic its repo declares, and says how it did."""

from .staging import DockerStaging, LocalStaging

__all__ = ["DockerStaging", "LocalStaging"]
