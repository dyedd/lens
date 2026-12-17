from enum import Enum
from typing import Annotated, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from ..core.context_windows import ContextWindowSource
from ..core.model_group_matching import MAX_MATCH_REGEX_LENGTH, MatchRegexOperator
from .protocols import ProtocolKind, RoutingStrategy
from .regex_rules import RegexRuleIds
from .site_model_test import ModelTestMode
from .upstream_rules import HeaderRule, ParamOverrideRule
from .validation import ContextWindow, StrictBaseModel, validate_regex_pattern


def _canonicalize_fallback_group_ids(value: list[str] | None) -> list[str] | None:
    if value is None:
        return None
    result: list[str] = []
    seen: set[str] = set()
    for item in value:
        group_id = item.strip()
        if not group_id:
            raise ValueError("Fallback model group ids must not be empty")
        if group_id in seen:
            raise ValueError(f"Duplicate fallback model group id: {group_id}")
        seen.add(group_id)
        result.append(group_id)
    return result


def _canonicalize_match_regex(value: str | None) -> str | None:
    if value is None:
        return None
    pattern = value.strip().removeprefix("(?i)").strip()
    if len(pattern) > MAX_MATCH_REGEX_LENGTH:
        raise ValueError(
            "Model group match regex must be at most "
            f"{MAX_MATCH_REGEX_LENGTH} characters"
        )
    return validate_regex_pattern(pattern, error_label="model group match regex")


class ModelGroupItemState(str, Enum):
    READY = "ready"
    DISABLED = "disabled"
    INVALID = "invalid"
    UNAVAILABLE = "unavailable"


class ModelGroupMemberSource(str, Enum):
    """How a saved member joined its group."""

    MANUAL = "manual"
    # Legacy value kept so backups written before name-based grouping still import.
    RULE = "rule"
    PLACEMENT = "placement"


class ModelGroupItemReason(str, Enum):
    MANUAL_DISABLED = "manual_disabled"
    CHANNEL_NOT_FOUND = "channel_not_found"
    CHANNEL_DISABLED = "channel_disabled"
    CREDENTIAL_NOT_FOUND = "credential_not_found"
    CREDENTIAL_DISABLED = "credential_disabled"
    MODEL_NOT_FOUND = "model_not_found"
    MODEL_DISABLED = "model_disabled"


class RouteEntryBase(StrictBaseModel):
    enabled: bool = True
    billing_model_name: str | None = Field(
        default=None, min_length=1, max_length=200, pattern=r"\S"
    )


class GroupRouteEntry(RouteEntryBase):
    kind: Literal["group"]
    group_id: str = Field(min_length=1)


class ModelRouteEntry(RouteEntryBase):
    kind: Literal["model"]
    channel_id: str = Field(min_length=1)
    credential_id: str = Field(min_length=1)
    model_name: str = Field(min_length=1)


type RouteEntry = Annotated[
    GroupRouteEntry | ModelRouteEntry, Field(discriminator="kind")
]


class ModelGroup(StrictBaseModel):
    price_key: str | None = None
    id: str
    name: str
    strategy: RoutingStrategy
    route_entries: list[RouteEntry] | None = Field(default=None, min_length=1)
    pricing_group_id: str | None = None
    route_group_id: str = ""
    route_group_name: str = ""
    match_regex: str = Field(default="", max_length=MAX_MATCH_REGEX_LENGTH)
    match_regex_operator: MatchRegexOperator = "or"
    # Legacy shared-rule references; kept for old backups and upgrades.
    match_rule_ids: RegexRuleIds = Field(default_factory=list)
    param_override: list[ParamOverrideRule] = Field(default_factory=list)
    headers: list[HeaderRule] = Field(default_factory=list)
    fallback_group_ids: list[str] = Field(default_factory=list, max_length=20)
    context_window: ContextWindow | None = None
    input_price_per_million: float = 0.0
    image_input_price_per_million: float = 0.0
    output_price_per_million: float = 0.0
    cache_read_price_per_million: float = 0.0
    cache_write_price_per_million: float = 0.0
    image_price_per_image: float = 0.0
    pricing_mode: Literal["free", "tokens", "non_tokens"] = "free"
    manual_override: bool = False
    items: list["ModelGroupItem"] = Field(default_factory=list)
    excluded_items: list["ModelGroupItem"] = Field(default_factory=list)

    _validate_param_override = field_validator("param_override")(
        lambda value: [ParamOverrideRule.model_validate(item) for item in value]
    )
    _canonicalize_headers = field_validator("headers")(
        lambda value: [HeaderRule.model_validate(item) for item in value]
    )
    _validate_fallback_group_ids = field_validator("fallback_group_ids")(
        lambda value: _canonicalize_fallback_group_ids(value)
    )
    _canonicalize_match_regex = field_validator("match_regex")(
        _canonicalize_match_regex
    )

    @model_validator(mode="after")
    def clear_route_group_match_rules(self) -> "ModelGroup":
        if self.route_group_id.strip():
            self.match_regex = ""
            self.match_regex_operator = "or"
            self.match_rule_ids = []
        return self


class ModelGroupItem(StrictBaseModel):
    channel_id: str
    channel_name: str = ""
    protocol: ProtocolKind | None = None
    credential_id: str = Field(min_length=1)
    credential_name: str = ""
    credential_number: int = Field(default=0, ge=0)
    model_name: str
    enabled: bool = True
    source: ModelGroupMemberSource = ModelGroupMemberSource.MANUAL
    sort_order: int = Field(default=0, ge=0)


class ModelGroupItemView(ModelGroupItem):
    protocol_config_id: str
    site_id: str | None
    rate_source: Literal["none", "sub2api", "newapi"] = "none"
    rate_multiplier: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    state: ModelGroupItemState
    reasons: list[ModelGroupItemReason] = Field(default_factory=list)
    credential_mask: str = ""
    base_url: str = ""
    # Channel-specific context window; the group default covers None.
    context_window: int | None = None
    context_window_source: ContextWindowSource | None = None


class ModelGroupView(ModelGroup):
    missing_price_keys: list[str] = Field(default_factory=list)
    route_models: list[ModelGroupItemView] = Field(default_factory=list)
    client_protocols: list[ProtocolKind] = Field(default_factory=list)
    items: list[ModelGroupItemView] = Field(default_factory=list)
    excluded_items: list[ModelGroupItemView] = Field(default_factory=list)


class ModelGroupItemInput(StrictBaseModel):
    channel_id: str = Field(min_length=1)
    credential_id: str = Field(min_length=1)
    model_name: str = Field(min_length=1)
    enabled: bool = True
    source: ModelGroupMemberSource = ModelGroupMemberSource.MANUAL


class ModelGroupCreate(StrictBaseModel):
    name: str
    strategy: RoutingStrategy = RoutingStrategy.FAILOVER
    route_entries: list[RouteEntry] | None = Field(default=None, min_length=1)
    pricing_group_id: str | None = None
    route_group_id: str = ""
    match_regex: str = Field(default="", max_length=MAX_MATCH_REGEX_LENGTH)
    match_regex_operator: MatchRegexOperator = "or"
    param_override: list[ParamOverrideRule] = Field(default_factory=list)
    headers: list[HeaderRule] = Field(default_factory=list)
    fallback_group_ids: list[str] = Field(default_factory=list, max_length=20)
    context_window: ContextWindow | None = None
    items: list[ModelGroupItemInput] = Field(default_factory=list)
    excluded_items: list[ModelGroupItemInput] = Field(default_factory=list)

    _validate_param_override = field_validator("param_override")(
        lambda value: [ParamOverrideRule.model_validate(item) for item in value]
    )
    _canonicalize_headers = field_validator("headers")(
        lambda value: [HeaderRule.model_validate(item) for item in value]
    )
    _validate_fallback_group_ids = field_validator("fallback_group_ids")(
        lambda value: _canonicalize_fallback_group_ids(value)
    )
    _canonicalize_match_regex = field_validator("match_regex")(
        _canonicalize_match_regex
    )

    @model_validator(mode="after")
    def clear_route_group_match_rules(self) -> "ModelGroupCreate":
        if self.route_group_id.strip():
            self.match_regex = ""
            self.match_regex_operator = "or"
        return self


class ModelGroupUpdate(StrictBaseModel):
    name: str | None = None
    strategy: RoutingStrategy | None = None
    route_entries: list[RouteEntry] | None = Field(default=None, min_length=1)
    pricing_group_id: str | None = None
    route_group_id: str | None = None
    match_regex: str | None = Field(default=None, max_length=MAX_MATCH_REGEX_LENGTH)
    match_regex_operator: MatchRegexOperator | None = None
    param_override: list[ParamOverrideRule] | None = None
    headers: list[HeaderRule] | None = None
    fallback_group_ids: list[str] | None = Field(default=None, max_length=20)
    context_window: ContextWindow | None = None
    items: list[ModelGroupItemInput] | None = None
    excluded_items: list[ModelGroupItemInput] | None = None

    _validate_fallback_group_ids = field_validator("fallback_group_ids")(
        lambda value: _canonicalize_fallback_group_ids(value)
    )
    _canonicalize_match_regex = field_validator("match_regex")(
        _canonicalize_match_regex
    )
    _validate_param_override = field_validator("param_override")(
        lambda value: (
            [ParamOverrideRule.model_validate(item) for item in value]
            if value is not None
            else None
        )
    )
    _canonicalize_headers = field_validator("headers")(
        lambda value: (
            [HeaderRule.model_validate(item) for item in value]
            if value is not None
            else None
        )
    )


class ModelGroupCandidateSubitem(ModelGroupItemInput):
    protocol_config_id: str
    protocol: ProtocolKind


class ModelGroupCandidateItem(StrictBaseModel):
    site_id: str
    channel_name: str
    credential_id: str = Field(min_length=1)
    credential_name: str = ""
    credential_number: int = Field(default=0, ge=0)
    credential_mask: str = ""
    rate_source: Literal["none", "sub2api", "newapi"] = "none"
    rate_multiplier: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    base_url: str
    model_name: str
    protocol_config_id: str
    protocols: list[ProtocolKind] = Field(default_factory=list)
    items: list[ModelGroupCandidateSubitem] = Field(default_factory=list)


class ModelGroupCandidatesRequest(StrictBaseModel):
    items: list[ModelGroupItemInput] = Field(default_factory=list)


class ModelGroupCandidatesResponse(StrictBaseModel):
    candidates: list[ModelGroupCandidateItem] = Field(default_factory=list)
    evaluated_items: list[ModelGroupItemView] = Field(default_factory=list)


class ModelGroupModelTestRequest(StrictBaseModel):
    channel_id: str = Field(min_length=1)
    credential_id: str = Field(min_length=1)
    model_name: str = Field(min_length=1)
    test_mode: ModelTestMode = "direct"
    protocol: ProtocolKind | None = None


class UnplacedModelProvider(StrictBaseModel):
    site_id: str
    channel_name: str
    credential_id: str
    credential_name: str = ""
    credential_number: int = Field(default=0, ge=0)
    credential_mask: str = ""
    base_url: str
    protocols: list[ProtocolKind] = Field(default_factory=list)


class UnplacedModelView(StrictBaseModel):
    model_name: str
    match_key: str
    similar_group_ids: list[str] = Field(default_factory=list)
    similar_group_names: list[str] = Field(default_factory=list)
    similar_model_names: list[str] = Field(default_factory=list)
    providers: list[UnplacedModelProvider] = Field(default_factory=list)


class UnplacedModelsResponse(StrictBaseModel):
    items: list[UnplacedModelView] = Field(default_factory=list)


class ModelGroupRefView(StrictBaseModel):
    id: str
    name: str


class ModelGroupMemberChangeView(StrictBaseModel):
    group_id: str
    group_name: str
    channel_id: str
    channel_name: str = ""
    credential_id: str
    credential_name: str = ""
    model_name: str
    source: ModelGroupMemberSource = ModelGroupMemberSource.MANUAL


class ModelGroupReconcileReport(BaseModel):
    """Group-level outcome of one reconcile pass, in pipeline stage order."""

    added: list[ModelGroupMemberChangeView] = Field(default_factory=list)
    removed: list[ModelGroupMemberChangeView] = Field(default_factory=list)
    created_groups: list[ModelGroupRefView] = Field(default_factory=list)
    pending: list[UnplacedModelView] = Field(default_factory=list)

    @property
    def has_changes(self) -> bool:
        return bool(self.added or self.removed or self.created_groups)


class ModelGroupPlacementRequest(StrictBaseModel):
    model_names: list[str] | None = None
    # When set, join the names into this existing execution group instead of
    # creating conflict-free own groups.
    group_id: str = ""


class ModelGroupPlacementResponse(StrictBaseModel):
    created: list[ModelGroupView] = Field(default_factory=list)
    joined: list[ModelGroupMemberChangeView] = Field(default_factory=list)
    unplaced: list[UnplacedModelView] = Field(default_factory=list)


class UnplacedModelRemovalRequest(StrictBaseModel):
    model_names: list[str] = Field(min_length=1)


class UnplacedModelRemovalResponse(StrictBaseModel):
    deleted: int = 0


class ModelGroupMergeRequest(StrictBaseModel):
    target_group_id: str = Field(min_length=1)
