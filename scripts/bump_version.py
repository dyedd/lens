from __future__ import annotations

import argparse
import re
from pathlib import Path


def parse_version(value: str) -> tuple[int, int, int]:
    match = re.fullmatch(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)", value)
    if match is None:
        raise argparse.ArgumentTypeError(f"Expected major.minor.patch, got {value!r}")
    return int(match[1]), int(match[2]), int(match[3])


def _read_version(path: Path) -> str:
    return path.read_text(encoding="utf-8").strip()


def main() -> None:
    parser = argparse.ArgumentParser(description="Update the version in VERSION.txt.")
    parser.add_argument(
        "--base-version", type=parse_version, help="Latest published version for CI"
    )
    parser.add_argument("--dry-run", action="store_true", help="Print without writing")
    args = parser.parse_args()

    root = Path(__file__).resolve().parents[1]
    version_path = root / "VERSION.txt"
    current_version = _read_version(version_path)
    current = parse_version(current_version)
    base = args.base_version or current
    if current < base:
        parser.error(
            f"Version {current_version} is behind the latest published version"
        )
    major, minor, patch = base
    next_version = current_version if current > base else f"{major}.{minor}.{patch + 1}"

    if not args.dry_run:
        version_path.write_text(next_version + "\n", encoding="utf-8")
    print(next_version)


if __name__ == "__main__":
    main()
