"""Moved to the base package, which every part shares: swf_base.embedding. This name is the same module."""

import sys

from swf_base import embedding

sys.modules[__name__] = embedding
