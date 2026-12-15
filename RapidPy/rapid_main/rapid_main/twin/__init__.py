"""Moved to :mod:`rapidpy_common.twin`. This package is kept for existing imports.

It stays a real package so that its submodules resolve to the aliases here and
never load a second copy of the twin classes.
"""
from . import feed, geometry, model, physics, producers, store
from rapidpy_common.twin import *
from rapidpy_common.twin import __all__
