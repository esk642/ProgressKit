"""Explicit, immutable presentation and estimation settings."""
from __future__ import annotations

from collections.abc import Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass
import json
import math

from .errors import InvalidProgressError


@dataclass(frozen=True)
class Style:
    width: int = 80
    bar_width: int = 16
    color: bool = False
    number_precision: int = 1

    def __post_init__(self):
        for name, minimum in (("width", 20), ("bar_width", 0), ("number_precision", 0)):
            value = getattr(self, name)
            if type(value) is not int or value < minimum:
                raise InvalidProgressError(f"{name} must be an integer >= {minimum}")
        if type(self.color) is not bool:
            raise InvalidProgressError("color must be bool")

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_file(cls, path):
        with open(path, encoding="utf8") as stream:
            values = json.load(stream)
        return _make_style(values, cls().to_dict())


@dataclass(frozen=True)
class Estimation:
    rate_window: float = 60.0
    max_samples: int = 256
    stale_after: float = 60.0

    def __post_init__(self):
        for name in ("rate_window", "stale_after"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
                raise InvalidProgressError(f"{name} must be positive and finite")
        if type(self.max_samples) is not int or self.max_samples < 3:
            raise InvalidProgressError("max_samples must be an integer >= 3")

    def to_dict(self):
        return asdict(self)


_current: ContextVar[Style | None] = ContextVar("progresskit_style", default=None)


def _make_style(values, base):
    if not isinstance(values, Mapping):
        raise InvalidProgressError("style must be a Style or mapping")
    unknown = set(values) - set(base)
    if unknown:
        raise InvalidProgressError(f"unknown style keys: {', '.join(map(str, unknown))}")
    return Style(**(base | dict(values)))


def resolve_style(value=None) -> Style:
    if isinstance(value, Style):
        return value
    base = _current.get() or Style()
    return base if value is None else _make_style(value, base.to_dict())


@contextmanager
def context(mapping):
    """Temporarily override appearance in the current context only."""
    token = _current.set(resolve_style(mapping))
    try:
        yield _current.get()
    finally:
        _current.reset(token)
