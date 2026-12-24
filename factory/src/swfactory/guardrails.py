"""Moved to the base package, which every part shares: swf_base.masking. This name is the same module."""

import sys

from swf_base import masking

sys.modules[__name__] = masking
