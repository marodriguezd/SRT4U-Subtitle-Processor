"""TOML parsing for the coherence, packaging and hardening guards.

``tomllib`` is standard library since Python 3.11 and the declared floor
is 3.14, so no backport is needed; this module only keeps the guards
reading ``pyproject.toml`` through one shared helper.
"""

import tomllib as _toml


def load(path):
    """Parse a TOML file from a path (same contract as ``tomllib.load``)."""
    with open(path, "rb") as handle:
        return _toml.load(handle)
