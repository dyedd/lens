from typing import Annotated, Literal, cast

from lens_gateway.core.model_names import ModelPatternKind, classify_model_pattern
from lens_gateway.core.urls import canonicalize_base_url
from lens_gateway.models.protocols import ChannelProxyMode, ProtocolKind
from lens_gateway.models.upstream_rules import HeaderRule, ParamOverrideRule
from lens_gateway.models.validation import (
    ContextWindow,
    StrictBaseModel,
    validate_model_pattern,
)
from pydantic import AfterValidator, Field, HttpUrl, field_validator, model_validator

from lens_backend.models.sites import (
    SiteBaseUrlKind,
    SiteCredentialInput,
    canonicalize_text_list,
    parse_legacy_credential_scopes,
    require_non_empty_text,
)

ModelTestMode = Literal["direct", "codex", "claude", "agy"]
ProtocolDetectionStatus = Literal["detected", "inconclusive", "aborted"]


class SiteModelFetchRequest(StrictBaseModel):
    supports_model_listing: bool = True
    base_url_id: str = Field(default="preview", min_length=1)
    base_url: HttpUrl
    endpoint_kind: SiteBaseUrlKind = "default"
    protocol: ProtocolKind | None = None
    model_pattern: Annotated[str, AfterValidator(validate_model_pattern)] | None = None
    headers: list[HeaderRule] = Field(default_factory=list)
    proxy_mode: ChannelProxyMode = ChannelProxyMode.INHERIT
    channel_proxy: str = ""
    credentials: list[SiteCredentialInput] = Field(default_factory=list, max_length=20)
    credential_ids: list[str] = Field(default_factory=list, max_length=20)

    _canonicalize_base_url = field_validator("base_url", mode="before")(
        canonicalize_base_url
    )

    @model_validator(mode="after")
    def validate_model_listing(self) -> SiteModelFetchRequest:
        if not self.supports_model_listing and (
            self.model_pattern is None
            or any(
                classify_model_pattern(rule) is not ModelPatternKind.LITERAL
                for rule in self.model_pattern.splitlines()
                if rule.strip()
            )
        ):
            raise ValueError("Model listing is disabled; enter model names directly")
        return self

    @model_validator(mode="before")
    @classmethod
    def parse_legacy_scopes(cls, payload: object) -> object:
        if not isinstance(payload, dict):
            return payload
        converted = parse_legacy_credential_scopes(
            {
                **payload,
                "base_urls": [{"id": payload.get("base_url_id", "preview")}],
            }
        )
        return {
            key: value
            for key, value in cast(dict[str, object], converted).items()
            if key != "base_urls"
        }


ProtocolSource = Literal["endpoint", "catalog", "name", "default"]


class SiteModelFetchItem(StrictBaseModel):
    protocol_source: ProtocolSource
    credential_id: str
    credential_name: str = ""
    model_name: str
    protocol: ProtocolKind
    context_window: ContextWindow | None = None


class ModelContextDetectionRequest(StrictBaseModel):
    model_names: list[str] = Field(min_length=1, max_length=1000)

    _canonicalize_model_names = field_validator("model_names")(canonicalize_text_list)


class SiteModelTestCredential(StrictBaseModel):
    id: str = Field(min_length=1)
    name: str = ""
    api_key: str = Field(min_length=1)
    base_url_ids: list[str] | None = None


def _validate_credential_binding(
    credential: SiteModelTestCredential,
    base_url_id: str,
    *,
    purpose: str,
) -> None:
    scope = credential.base_url_ids
    if scope is not None and base_url_id not in scope:
        raise ValueError(f"Credential is not allowed for {purpose}")


class SiteModelTestRequest(StrictBaseModel):
    protocol: ProtocolKind
    base_url_id: str = Field(default="preview", min_length=1)
    base_url: HttpUrl
    headers: list[HeaderRule] = Field(default_factory=list)
    proxy_mode: ChannelProxyMode = ChannelProxyMode.INHERIT
    channel_proxy: str = ""
    param_override: list[ParamOverrideRule] = Field(default_factory=list)
    credential: SiteModelTestCredential
    model_name: str = Field(min_length=1)
    test_mode: ModelTestMode = "direct"

    _canonicalize_base_url = field_validator("base_url", mode="before")(
        canonicalize_base_url
    )
    _require_non_empty_text = field_validator("model_name")(require_non_empty_text)

    @model_validator(mode="after")
    def validate_credential_address(self) -> SiteModelTestRequest:
        _validate_credential_binding(
            self.credential, self.base_url_id, purpose="model testing"
        )
        return self


class SiteModelProtocolDetectionRequest(StrictBaseModel):
    supports_model_listing: bool = True
    base_url_id: str = Field(default="preview", min_length=1)
    base_url: HttpUrl
    endpoint_kind: SiteBaseUrlKind = "default"
    model_list_url: HttpUrl | None = None
    headers: list[HeaderRule] = Field(default_factory=list)
    proxy_mode: ChannelProxyMode = ChannelProxyMode.INHERIT
    channel_proxy: str = ""
    param_override: list[ParamOverrideRule] = Field(default_factory=list)
    credential: SiteModelTestCredential
    model_names: list[str] = Field(min_length=1, max_length=50)

    _canonicalize_base_url = field_validator("base_url", mode="before")(
        canonicalize_base_url
    )
    _canonicalize_model_names = field_validator("model_names")(canonicalize_text_list)

    @field_validator("model_list_url", mode="before")
    @classmethod
    def canonicalize_model_list_url(cls, value: object) -> object:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return canonicalize_base_url(str(value))

    @model_validator(mode="after")
    def validate_credential_address(self) -> SiteModelProtocolDetectionRequest:
        _validate_credential_binding(
            self.credential, self.base_url_id, purpose="protocol detection"
        )
        return self


class SiteModelProtocolDetectionResult(StrictBaseModel):
    model_name: str
    protocols: list[ProtocolKind] = Field(default_factory=list)
    status: ProtocolDetectionStatus = "detected"
    reason: str = ""


class SiteModelTestResult(StrictBaseModel):
    success: bool
    status_code: int | None = None
    latency_ms: int = Field(default=0, ge=0)
    model_name: str
    credential_id: str
    output_text: str = ""
    error_message: str = ""
    debug: dict[str, dict[str, object]] | None = None
