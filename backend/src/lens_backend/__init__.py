"""Demo FastAPI backend and CLI for Lens."""

from pathlib import Path

__all__ = ["__version__"]

__version__ = (
    Path(__file__).with_name("VERSION.txt").read_text(encoding="utf-8").strip()
)
