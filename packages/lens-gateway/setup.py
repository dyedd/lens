from email import message_from_string
from pathlib import Path

from setuptools import setup

ROOT = Path(__file__).resolve().parent
VERSION_FILE = ROOT.parents[1] / "VERSION.txt"


def _read_version() -> str:
    if VERSION_FILE.is_file():
        return VERSION_FILE.read_text(encoding="utf-8").strip()
    pkg_info = ROOT / "PKG-INFO"
    if pkg_info.is_file():
        metadata = message_from_string(pkg_info.read_text(encoding="utf-8"))
        version = metadata.get("Version")
        if version:
            return version.strip()
    raise RuntimeError(f"Version file not found: {VERSION_FILE}")


setup(version=_read_version())
