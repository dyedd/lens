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
    parser = argparse.ArgumentParser(
        description="Update the release and application versions together."
    )
    parser.add_argument(
        "--base-version", type=parse_version, help="Latest published version for CI"
    )
    parser.add_argument(
        "--package-changed",
        action="store_true",
        help="Also update the lens-gateway package version",
    )
    parser.add_argument("--dry-run", action="store_true", help="Print without writing")
    args = parser.parse_args()

    root = Path(__file__).resolve().parents[1]
    release_version_path = root / "VERSION.txt"
    app_version_path = root / "backend/src/lens_backend/VERSION.txt"
    package_version_path = root / "packages/lens-gateway/src/lens_gateway/VERSION.txt"
    feed_path = root / "docs/public/version.txt"
    release_version = _read_version(release_version_path)
    app_version = _read_version(app_version_path)
    if release_version != app_version:
        parser.error(
            "Release and application versions differ. "
            f"Release={release_version}, application={app_version}"
        )
    current = parse_version(release_version)
    base = args.base_version or current
    if current < base:
        parser.error(
            f"Release version {release_version} is behind the latest published version"
        )
    major, minor, patch = base
    next_version = release_version if current > base else f"{major}.{minor}.{patch + 1}"

    if not args.dry_run:
        release_version_path.write_text(next_version + "\n", encoding="utf-8")
        app_version_path.write_text(next_version + "\n", encoding="utf-8")
        feed_path.write_text(next_version + "\n", encoding="utf-8")
        if args.package_changed:
            package_version_path.write_text(next_version + "\n", encoding="utf-8")
    print(next_version)


if __name__ == "__main__":
    main()
