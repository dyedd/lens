from enum import Enum
from typing import Annotated, Literal

from pydantic import Field

from lens_gateway.models.protocols import ProtocolKind
from lens_gateway.models.validation import (
    StrictBaseModel,
)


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


RouteEntry = Annotated[GroupRouteEntry | ModelRouteEntry, Field(discriminator="kind")]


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


class ModelGroupItemInput(StrictBaseModel):
    channel_id: str = Field(min_length=1)
    credential_id: str = Field(min_length=1)
    model_name: str = Field(min_length=1)
    enabled: bool = True
    source: ModelGroupMemberSource = ModelGroupMemberSource.MANUAL
