from typing import Annotated, Literal, Self

from lens_gateway.core.urls import canonicalize_base_url
from lens_gateway.models.protocols import ChannelProxyMode, ProtocolKind
from lens_gateway.models.upstream_rules import HeaderRule, ParamOverrideRule
from lens_gateway.models.validation import ContextWindow, StrictBaseModel
from pydantic import AfterValidator, Field, HttpUrl, field_validator, model_validator


def require_non_empty_text(value: str) -> str:
    trimmed_text = value.strip()
    if not trimmed_text:
        raise ValueError("Value cannot be empty")
    return trimmed_text


def canonicalize_text_list(values: list[str]) -> list[str]:
    unique_values: list[str] = []
    for value in values:
        item = require_non_empty_text(value)
        if item not in unique_values:
            unique_values.append(item)
    if not unique_values:
        raise ValueError("At least one value is required")
    return unique_values


def parse_legacy_credential_scopes(
    payload: object, *, reference_field: Literal["id", "ref"] = "id"
) -> object:
    """Convert legacy shared credential scopes to explicit base URL scopes."""
    if not isinstance(payload, dict):
        return payload
    credentials = payload.get("credentials", [])
    addresses = payload.get("base_urls", [])
    if (
        not isinstance(credentials, list)
        or not credentials
        or not all(isinstance(item, dict) for item in credentials)
        or not isinstance(addresses, list)
        or not all(isinstance(item, dict) for item in addresses)
    ):
        return payload
    scope_field = f"base_url_{reference_field}s"
    legacy_field = f"base_url_{reference_field}"
    if any(scope_field in item for item in credentials):
        if any(scope_field not in item or legacy_field in item for item in credentials):
            raise ValueError(f"Use {scope_field} for every credential")
        return payload

    bindings: list[str] = []
    for credential in credentials:
        bound = credential.get(legacy_field, "")
        if not isinstance(bound, str):
            raise ValueError(f"{legacy_field} must be a string")
        bindings.append(bound.strip())
    owned = set(bindings) - {""}
    business_addresses = [
        item[reference_field]
        for item in addresses
        if item.get(reference_field) and item.get("kind") != "models"
    ]
    shared = [address for address in business_addresses if address not in owned]
    catalog = next(
        (
            item[reference_field]
            for item in addresses
            if item.get(reference_field) and item.get("kind") == "models"
        ),
        None,
    )
    converted: list[dict[str, object]] = []
    for credential, bound in zip(credentials, bindings, strict=True):
        scope = [bound] if bound else list(shared)
        if catalog and any(address in business_addresses for address in scope):
            scope.append(catalog)
        converted.append(
            {
                **{
                    key: value
                    for key, value in credential.items()
                    if key != legacy_field
                },
                scope_field: list(dict.fromkeys(scope)),
            }
        )
    return {**payload, "credentials": converted}


def _canonicalize_site_tags(values: list[str]) -> list[str]:
    canonical_tags: list[str] = []
    for value in values:
        tag = value.strip()
        if not tag:
            raise ValueError("Site tags cannot be empty")
        if len(tag) > 80:
            raise ValueError("Site tags cannot exceed 80 characters")
        if tag not in canonical_tags:
            canonical_tags.append(tag)
    if len(canonical_tags) > 20:
        raise ValueError("Sites cannot have more than 20 tags")
    return canonical_tags


SiteTags = Annotated[list[str], AfterValidator(_canonicalize_site_tags)]

SiteCredentialRateSource = Literal["none", "sub2api", "newapi"]
# Endpoint purpose is independent from the URL value: two purposes may share
# one URL, while the purpose determines which gateway operation can use it.
SiteBaseUrlKind = Literal[
    "default",
    "openai_chat",
    "openai_responses",
    "openai_embedding",
    "openai_image",
    "anthropic",
    "gemini",
    "jev",
    "rerank",
    "models",
    "china",
    "protocol",
]


class SiteBaseUrl(StrictBaseModel):
    id: str
    url: HttpUrl
    sort_order: int = Field(default=0, ge=0)
    kind: SiteBaseUrlKind = "default"

    _canonicalize_url = field_validator("url", mode="before")(canonicalize_base_url)


class SiteBaseUrlInput(StrictBaseModel):
    id: str | None = None
    url: HttpUrl
    kind: SiteBaseUrlKind = "default"

    _canonicalize_url = field_validator("url", mode="before")(canonicalize_base_url)


class SiteCredential(StrictBaseModel):
    id: str
    name: str
    api_key: str = Field(min_length=1)
    sort_order: int = Field(default=0, ge=0)
    base_url_ids: list[str] | None
    rate_source: SiteCredentialRateSource = "none"
    rate_protocol_config_id: str = ""
    rate_group: str = ""
    rate_multiplier: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    rate_observed_at: str | None = None
    rate_last_synced_at: str | None = None
    rate_last_error: str = ""


class SiteCredentialInput(StrictBaseModel):
    id: str | None = None
    name: str
    api_key: str = Field(min_length=1)
    base_url_ids: list[str] | None
    rate_source: SiteCredentialRateSource = "none"
    rate_protocol_config_id: str = ""
    rate_group: str = ""

    _validate_base_url_ids = field_validator("base_url_ids")(
        lambda value: canonicalize_text_list(value) if value else value
    )

    @model_validator(mode="after")
    def validate_rate_config(self) -> Self:
        self.rate_protocol_config_id = self.rate_protocol_config_id.strip()
        self.rate_group = self.rate_group.strip()
        if self.rate_source == "none":
            self.rate_protocol_config_id = ""
            self.rate_group = ""
            return self
        if not self.rate_protocol_config_id:
            raise ValueError("Rate protocol config is required")
        if self.rate_source == "newapi" and not self.rate_group:
            raise ValueError("NewAPI rate group is required")
        if self.rate_source == "sub2api":
            self.rate_group = ""
        return self


class SiteModel(StrictBaseModel):
    id: str
    credential_id: str
    credential_name: str = ""
    model_name: str
    enabled: bool = True
    sort_order: int = Field(default=0, ge=0)
    protocol: ProtocolKind | None = None
    context_window: ContextWindow | None = None
    upstream_context_window: ContextWindow | None = None


class SiteModelInput(StrictBaseModel):
    id: str | None = None
    credential_id: str = Field(min_length=1)
    model_name: str = Field(min_length=1)
    enabled: bool = True
    protocol: ProtocolKind = ProtocolKind.OPENAI_CHAT
    context_window: ContextWindow | None = None
    upstream_context_window: ContextWindow | None = None


class SiteProtocolConfig(StrictBaseModel):
    id: str
    base_url_id: str = Field(min_length=1)
    protocols: list[ProtocolKind] = Field(default_factory=list)
    credential_ids: list[str] = Field(default_factory=list)
    models: list[SiteModel] = Field(default_factory=list)


class SiteProtocolConfigInput(StrictBaseModel):
    id: str | None = None
    base_url_id: str = Field(min_length=1)
    protocols: list[ProtocolKind] = Field(default_factory=list)
    models: list[SiteModelInput] = Field(default_factory=list)


class SiteConfig(StrictBaseModel):
    _parse_legacy_scopes = model_validator(mode="before")(
        parse_legacy_credential_scopes
    )

    id: str
    name: str
    enabled: bool
    supports_model_listing: bool = True
    tags: SiteTags
    updated_at: str | None = None
    proxy_mode: ChannelProxyMode = ChannelProxyMode.INHERIT
    channel_proxy: str = ""
    headers: list[HeaderRule] = Field(default_factory=list)
    param_override: list[ParamOverrideRule] = Field(default_factory=list)
    base_urls: list[SiteBaseUrl] = Field(default_factory=list)
    credentials: list[SiteCredential] = Field(default_factory=list)
    protocols: list[SiteProtocolConfig] = Field(default_factory=list)


class _SitePayload(StrictBaseModel):
    _parse_legacy_scopes = model_validator(mode="before")(
        parse_legacy_credential_scopes
    )

    name: str
    supports_model_listing: bool = True
    tags: SiteTags = Field(default_factory=list)
    proxy_mode: ChannelProxyMode = ChannelProxyMode.INHERIT
    channel_proxy: str = ""
    headers: list[HeaderRule] = Field(default_factory=list)
    param_override: list[ParamOverrideRule] = Field(default_factory=list)
    base_urls: list[SiteBaseUrlInput] = Field(default_factory=list)
    credentials: list[SiteCredentialInput] = Field(default_factory=list)
    protocols: list[SiteProtocolConfigInput] = Field(default_factory=list)


class SiteCreate(_SitePayload):
    pass


class SiteUpdate(_SitePayload):
    pass


class SiteEnabledUpdate(StrictBaseModel):
    enabled: bool
