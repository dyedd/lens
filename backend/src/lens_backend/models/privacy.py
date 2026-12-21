"""Validated rule privacy settings and audit summaries."""

from lens_gateway.models.privacy import (
    PrivacyConfig,
    PrivacyHit,
)
from lens_gateway.models.validation import StrictBaseModel
from pydantic import Field


class PrivacyPreviewRequest(StrictBaseModel):
    text: str = Field(max_length=100_000)
    config: PrivacyConfig | None = None


class PrivacyPreviewResponse(StrictBaseModel):
    text: str
    hits: list[PrivacyHit]
    blocked: bool
