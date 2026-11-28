"""Entry point for ytr."""

from __future__ import annotations

import logging
import sys

log = logging.getLogger(__name__)


def main() -> None:
    """Run the ytr command-line application."""
    try:
        from ytr.cli import app
    except PermissionError:
        print("Error: cannot access current directory.", file=sys.stderr)
        sys.exit(1)
    app()
