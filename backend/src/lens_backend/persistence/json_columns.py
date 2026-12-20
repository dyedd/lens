from __future__ import annotations

import logging

from lens_gateway.core.errors import StoredDataError
from pydantic import TypeAdapter, ValidationError

STRING_LIST = TypeAdapter(list[str])


def load_json_column[T](raw: str, schema: TypeAdapter[T], column: str) -> T:
    try:
        return schema.validate_json(raw)
    except ValidationError as exc:
        # Column values may hold credentials, so log only the column name.
        logging.getLogger(__name__).error("Invalid stored JSON in %s", column)
        raise StoredDataError() from exc


def load_allowed_models(raw: str | None) -> list[str]:
    models = load_json_column(raw or "[]", STRING_LIST, "allowed_models_json")
    return list(dict.fromkeys(model.strip() for model in models if model.strip()))


def load_base_url_ids(raw: str | None) -> list[str] | None:
    return (
        load_json_column(raw, STRING_LIST, "base_url_ids_json")
        if raw is not None
        else None
    )
