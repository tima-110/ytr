"""ytr — Generic YouTube Research CLI."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("ytr")
except PackageNotFoundError:  # pragma: no cover - source tree without an install
    __version__ = "0.0.0"
