from __future__ import annotations

from lens_gateway.models.protocols import ProtocolKind

from lens_backend.models.site_import import (
    ForeignSiteFormat,
    ForeignSiteImportPreview,
    ForeignSitePreview,
    SiteBatchImportRequest,
    SiteImportItem,
)
from lens_backend.service.admin.foreign_site_import.all_api_hub import (
    parse_all_api_hub_sites,
    parse_cli_proxy_api_sites,
)
from lens_backend.service.admin.foreign_site_import.ccload import (
    parse_ccload_sites,
    parse_sub2api_sites,
)
from lens_backend.service.admin.foreign_site_import.metapi import parse_metapi_sites
from lens_backend.service.admin.foreign_site_import.octopus import parse_octopus_sites
from lens_backend.service.admin.foreign_site_import.parsed import (
    ParsedForeignSites,
    UnknownForeignFormatError,
    detect_foreign_format,
)

_LENS_BACKUP_WARNING = (
    "This is a Lens backup file; restore it with the Lens backup import instead"
)

_PARSERS = {
    "metapi": parse_metapi_sites,
    "sub2api": parse_sub2api_sites,
    "octopus": parse_octopus_sites,
    "all_api_hub": parse_all_api_hub_sites,
    "cli_proxy_api": parse_cli_proxy_api_sites,
}


def build_foreign_site_import_preview(raw: bytes) -> ForeignSiteImportPreview:
    format_id, content = detect_foreign_format(raw)
    if format_id == "lens":
        return ForeignSiteImportPreview(
            format="lens",
            sites=[],
            warnings=[_LENS_BACKUP_WARNING],
            payload=None,
        )

    if format_id == "ccload":
        parsed = parse_ccload_sites(str(content))
    else:
        parser = _PARSERS.get(format_id)
        if parser is None or not isinstance(content, dict):
            raise UnknownForeignFormatError("Unrecognized backup file format")
        parsed = parser(content)
    return _build_preview(format_id, parsed)


def _build_preview(
    format_id: ForeignSiteFormat,
    parsed: ParsedForeignSites,
) -> ForeignSiteImportPreview:
    return ForeignSiteImportPreview(
        format=format_id,
        sites=[_build_site_preview(item) for item in parsed.sites],
        warnings=parsed.warnings + parsed.skipped,
        payload=SiteBatchImportRequest(sites=parsed.sites) if parsed.sites else None,
    )


def _build_site_preview(item: SiteImportItem) -> ForeignSitePreview:
    protocols: list[ProtocolKind] = []
    for protocol_config in item.protocols:
        if protocol_config.protocol not in protocols:
            protocols.append(protocol_config.protocol)
    return ForeignSitePreview(
        name=item.name,
        enabled=item.enabled,
        tags=list(item.tags),
        base_urls=[str(base_url.url) for base_url in item.base_urls],
        credential_count=len(item.credentials),
        model_count=sum(len(config.models) for config in item.protocols),
        protocols=protocols,
    )
