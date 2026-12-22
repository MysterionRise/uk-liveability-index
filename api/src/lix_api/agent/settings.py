"""Numbers read from the environment. A setting that is no number must not stop the app:
/health reports the caps, and Docker starts the map only once /health answers."""

import math
import os
from collections.abc import Callable
from typing import TypeVar

from lix_core.log import setup_logging

logger = setup_logging("agent.settings")

T = TypeVar("T")

# Said once per setting and value: Docker asks for /health every few seconds
_said: set[tuple[str, str]] = set()


def number(name: str, default: T, kind: Callable[[str], T] = int, misread: T | None = None) -> T:
    """The setting ``name`` as a number, and the default where it is empty or unset. Where
    it is no number, ``misread`` or else the default, with a line in the log: a cap that is
    off by default must not be off because of a typo."""
    written = os.environ.get(name, "").strip()
    if not written:
        return default
    try:
        value = kind(written)
        if math.isfinite(value) and value >= 0:
            return value
    except (ValueError, ArithmeticError):  # Decimal's own error is an ArithmeticError
        pass
    fallback = default if misread is None else misread
    if (name, written) not in _said:
        _said.add((name, written))
        logger.warning("%s is not a number the app can use: it counts as %s", name, fallback)
    return fallback
