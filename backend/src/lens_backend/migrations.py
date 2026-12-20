"""Alembic migration entry points for the demo backend."""

from pathlib import Path

from alembic import command
from alembic.config import Config

_PACKAGE_DIR = Path(__file__).resolve().parent
_ALEMBIC_INI = _PACKAGE_DIR / "alembic.ini"
_ALEMBIC_SCRIPT_LOCATION = _PACKAGE_DIR / "alembic"


def alembic_config() -> Config:
    config = Config(str(_ALEMBIC_INI))
    config.set_main_option("script_location", str(_ALEMBIC_SCRIPT_LOCATION))
    return config


def upgrade(revision: str = "head") -> None:
    command.upgrade(alembic_config(), revision)


def downgrade(revision: str = "-1") -> None:
    command.downgrade(alembic_config(), revision)


def create_revision(message: str, *, autogenerate: bool = True) -> None:
    command.revision(alembic_config(), message=message, autogenerate=autogenerate)


def current() -> None:
    command.current(alembic_config(), verbose=True)


def history() -> None:
    command.history(alembic_config(), verbose=True)


def stamp(revision: str = "head") -> None:
    command.stamp(alembic_config(), revision)


def check() -> None:
    command.check(alembic_config())
