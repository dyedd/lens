import json
import re
from typing import Literal, Self

from pydantic import Field, field_validator, model_validator

from lens_gateway.models.validation import StrictBaseModel, validate_regex_pattern

_HEADER_NAME_PATTERN = re.compile(r"^[!#$%&'*+.^_`|~0-9A-Za-z-]+$")


def validate_header_name(name: str) -> str:
    value = name.strip()
    if not value or not _HEADER_NAME_PATTERN.fullmatch(value):
        raise ValueError("Invalid HTTP header name")
    return value


def validate_header_value(value: str) -> str:
    value = value.strip()
    if any(char in value for char in "\r\n\x00"):
        raise ValueError("HTTP header values must not contain CR, LF, or NUL")
    return value


class HeaderRuleMatch(StrictBaseModel):
    path_regex: str | None = None
    model_regex: str | None = None
    protocol_regex: str | None = None

    @field_validator("path_regex", "model_regex", "protocol_regex")
    @classmethod
    def validate_regex(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return validate_regex_pattern(value, error_label="header rule regex")


class HeaderRule(StrictBaseModel):
    name: str
    action: Literal["remove", "override", "append"]
    value: str = ""
    match: HeaderRuleMatch | None = None

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        return validate_header_name(value)

    @field_validator("value")
    @classmethod
    def validate_value(cls, value: str) -> str:
        return validate_header_value(value)

    @model_validator(mode="after")
    def validate_action(self) -> Self:
        if self.action in {"override", "append"} and not self.value:
            raise ValueError("Header override and append rules require value")
        return self


class ParamOverrideRule(StrictBaseModel):
    path: str = Field(min_length=1, max_length=200)
    action: Literal["set", "delete"]
    value: object = None

    @field_validator("path")
    @classmethod
    def validate_path(cls, value: str) -> str:
        value = value.strip()
        parts = value.split(".")
        if any(
            not part or not re.fullmatch(r"(?:[A-Za-z_][A-Za-z0-9_]*|[0-9]+)", part)
            for part in parts
        ):
            raise ValueError("Invalid parameter override path")
        if parts[0] == "model":
            raise ValueError("model cannot be overridden")
        return value

    @model_validator(mode="after")
    def validate_action(self) -> Self:
        if self.action == "set" and self.value is None:
            raise ValueError("Parameter set rules require value")
        return self


class UpstreamHeadersConfig(StrictBaseModel):
    rules: list[HeaderRule] = Field(default_factory=list, max_length=100)


class UpstreamParamOverrideConfig(StrictBaseModel):
    rules: list[ParamOverrideRule] = Field(default_factory=list, max_length=100)


def _serialize_rules_config_json(
    value: str,
    config_type: type[UpstreamHeadersConfig | UpstreamParamOverrideConfig],
) -> str:
    raw_value = value.strip()
    payload: object = json.loads(raw_value) if raw_value else {}
    config = config_type.model_validate(payload)
    return json.dumps(config.model_dump(mode="json"), ensure_ascii=True)


def serialize_upstream_headers_config_json(value: str) -> str:
    return _serialize_rules_config_json(value, UpstreamHeadersConfig)


def serialize_upstream_param_override_config_json(value: str) -> str:
    return _serialize_rules_config_json(value, UpstreamParamOverrideConfig)
