from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def run_cli(*arguments: str, database_url: str) -> subprocess.CompletedProcess[str]:
    environment = {
        **os.environ,
        "LENS_DATABASE_URL": database_url,
        "LENS_AUTH_SECRET_KEY": "x" * 32,
    }
    return subprocess.run(
        [sys.executable, "-m", "lens_backend.cli", *arguments],
        cwd=Path(__file__).parents[2],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )


def test_cli_migrates_checks_and_seeds_an_isolated_database(tmp_path: Path) -> None:
    database_url = f"sqlite+aiosqlite:///{(tmp_path / 'lens.db').as_posix()}"
    password_file = tmp_path / "admin-password"

    upgrade = run_cli("db", "upgrade", database_url=database_url)
    assert upgrade.returncode == 0, upgrade.stderr

    current = run_cli("db", "current", database_url=database_url)
    assert current.returncode == 0, current.stderr
    assert "head" in current.stdout

    check = run_cli("db", "check", database_url=database_url)
    assert check.returncode == 0, check.stderr

    seed = run_cli(
        "seed-admin",
        "--username",
        "e2e-admin",
        "--generate-password",
        "--password-file",
        str(password_file),
        database_url=database_url,
    )
    assert seed.returncode == 0, seed.stderr
    assert "seeded admin: e2e-admin" in seed.stdout
    assert password_file.read_text(encoding="utf-8").strip()
