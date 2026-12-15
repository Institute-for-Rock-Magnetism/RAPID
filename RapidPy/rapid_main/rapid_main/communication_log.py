"""Moved to :mod:`rapidpy_common.communication_log`. This name is kept for existing imports.

The old name is an alias of the same module object, so classes, private helpers
and monkeypatches are shared by both import paths.
"""
import sys

from rapidpy_common import communication_log as _module

sys.modules[__name__] = _module
