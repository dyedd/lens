from __future__ import annotations

from lens_gateway.models.protocols import ChannelProxyMode, ProtocolKind
from lens_gateway.models.upstream_rules import HeaderRule

from lens_backend.models.site_import import (
    SiteImportBaseUrlInput,
    SiteImportCredentialInput,
    SiteImportItem,
    SiteImportModelInput,
    SiteImportProtocolInput,
)
from lens_backend.service.admin.foreign_site_import.parsed import ParsedForeignSites

_API_TYPE_PROTOCOLS: dict[str, ProtocolKind] = {
    "anthropic": ProtocolKind.ANTHROPIC,
    "google": ProtocolKind.GEMINI,
}
_PROVIDER_PROTOCOLS: dict[str, ProtocolKind] = {
    "openai-compatibility": ProtocolKind.OPENAI_CHAT,
    "claude-api-key": ProtocolKind.ANTHROPIC,
    "gemini-api-key": ProtocolKind.GEMINI,
    "codex-api-key": ProtocolKind.OPENAI_RESPONSES,
    "xai-api-key": ProtocolKind.OPENAI_RESPONSES,
    "vertex-api-key": ProtocolKind.GEMINI,
}

# Anthropic and Gemini keys may omit base-url and fall back to the vendor endpoint.
_PROVIDER_DEFAULT_BASE_URLS = {
    ProtocolKind.ANTHROPIC: "https://api.anthropic.com",
    ProtocolKind.GEMINI: "https://generativelanguage.googleapis.com",
}


def parse_all_api_hub_sites(payload: dict[str, object]) -> ParsedForeignSites:
    """Convert an all-api-hub backup (API credential profiles) into Lens sites."""
    parsed = ParsedForeignSites()
    tag_names = _collect_tag_names(payload.get("tagStore"))
    profiles = _profile_rows(payload.get("apiCredentialProfiles"))

    for profile in profiles:
        name = str(profile.get("name") or "").strip()
        if not name:
            parsed.skip("unnamed credential profile", "missing name")
            continue
        base_url = str(profile.get("baseUrl") or "").strip()
        if not base_url:
            parsed.skip(name, "missing base URL")
            continue
        api_key = str(profile.get("apiKey") or "").strip()
        if not api_key:
            parsed.skip(name, "missing API key")
            continue

        api_type = str(profile.get("apiType") or "").strip().lower()
        protocol = _API_TYPE_PROTOCOLS.get(api_type, ProtocolKind.OPENAI_CHAT)
        try:
            parsed.sites.append(
                SiteImportItem(
                    name=name,
                    enabled=True,
                    tags=_profile_tags(profile.get("tagIds"), tag_names),
                    base_urls=[SiteImportBaseUrlInput(ref="u0", url=base_url)],
                    credentials=[
                        SiteImportCredentialInput(
                            ref="c0",
                            name="API key",
                            api_key=api_key,
                            base_url_refs=["u0"],
                        )
                    ],
                    protocols=[
                        SiteImportProtocolInput(
                            protocol=protocol,
                            base_url_ref="u0",
                            credential_refs=["c0"],
                        )
                    ],
                )
            )
        except ValueError as exc:
            parsed.skip(name, f"invalid profile data ({exc})")

    dashboard_accounts = _dashboard_account_count(payload.get("accounts"))
    if dashboard_accounts:
        parsed.warn(
            f"{dashboard_accounts} dashboard site accounts skipped "
            "(browser session credentials, no model API keys)"
        )
    return parsed


def _profile_rows(section: object) -> list[dict[str, object]]:
    if not isinstance(section, dict) or not isinstance(section.get("profiles"), list):
        return []
    return [row for row in section["profiles"] if isinstance(row, dict)]


def _collect_tag_names(tag_store: object) -> dict[str, str]:
    if not isinstance(tag_store, dict) or not isinstance(
        tag_store.get("tagsById"), dict
    ):
        return {}
    names: dict[str, str] = {}
    for tag_id, tag in tag_store["tagsById"].items():
        if isinstance(tag, dict) and str(tag.get("name") or "").strip():
            names[str(tag_id)] = str(tag["name"]).strip()
    return names


def _profile_tags(tag_ids: object, tag_names: dict[str, str]) -> list[str]:
    if not isinstance(tag_ids, list):
        return []
    tags: list[str] = []
    for tag_id in tag_ids:
        name = tag_names.get(str(tag_id))
        if name and name not in tags:
            tags.append(name)
    return tags


def _dashboard_account_count(accounts_section: object) -> int:
    if isinstance(accounts_section, dict):
        accounts = accounts_section.get("accounts")
    else:
        accounts = accounts_section
    if not isinstance(accounts, list):
        return 0
    return sum(isinstance(account, dict) for account in accounts)


def parse_cli_proxy_api_sites(payload: dict[str, object]) -> ParsedForeignSites:
    parsed = ParsedForeignSites()
    for section, protocol in _PROVIDER_PROTOCOLS.items():
        rows = payload.get(section)
        if not isinstance(rows, list):
            continue
        for index, row in enumerate(rows):
            if isinstance(row, dict):
                _append_provider_site(parsed, section, index, row, protocol)
    return parsed


def _append_provider_site(
    parsed: ParsedForeignSites,
    section: str,
    index: int,
    row: dict[str, object],
    protocol: ProtocolKind,
) -> None:
    name = _provider_name(section, index, row)
    api_keys = _provider_api_keys(row)
    if not api_keys:
        parsed.skip(name, "missing api-key")
        return

    base_url = str(row.get("base-url") or "").strip() or (
        _PROVIDER_DEFAULT_BASE_URLS.get(protocol, "")
    )
    if not base_url:
        parsed.skip(name, "missing base-url")
        return

    headers = _provider_headers(row.get("headers"))
    proxy_url = _proxy_url(row) or _proxy_url(api_keys[0])
    models = _provider_models(row)
    key_count = len(api_keys)

    try:
        parsed.sites.append(
            SiteImportItem(
                name=name,
                enabled=not row.get("disabled", False),
                headers=headers,
                proxy_mode=(
                    ChannelProxyMode.CUSTOM if proxy_url else ChannelProxyMode.INHERIT
                ),
                channel_proxy=proxy_url,
                base_urls=[SiteImportBaseUrlInput(ref="u0", url=base_url)],
                credentials=[
                    SiteImportCredentialInput(
                        ref=f"c{key_index}",
                        name=f"Key {key_index + 1}",
                        api_key=api_keys[key_index]["api-key"],
                        base_url_refs=["u0"],
                    )
                    for key_index in range(key_count)
                ],
                protocols=[
                    SiteImportProtocolInput(
                        protocol=protocol,
                        base_url_ref="u0",
                        credential_refs=[
                            f"c{key_index}" for key_index in range(key_count)
                        ],
                        models=models,
                    )
                ],
            )
        )
    except ValueError as exc:
        parsed.skip(name, f"invalid provider data ({exc})")


def _provider_api_keys(row: dict[str, object]) -> list[dict[str, object]]:
    """Key rows per section: openai-compatibility nests them in api-key-entries."""
    raw_entries = row.get("api-key-entries")
    if not isinstance(raw_entries, list):
        single = str(row.get("api-key") or "").strip()
        return [{"api-key": single}] if single else []
    return [entry for entry in raw_entries if isinstance(entry, dict)]


def _provider_name(section: str, index: int, row: dict[str, object]) -> str:
    if section == "openai-compatibility":
        return str(row.get("name") or "").strip() or f"openai-compatibility {index + 1}"
    return f"{section.removesuffix('-api-key')} {index + 1}"


def _provider_headers(raw: object) -> list[HeaderRule]:
    if not isinstance(raw, dict):
        return []
    headers: list[HeaderRule] = []
    for key, value in raw.items():
        name = str(key).strip()
        value_text = str(value or "")
        if not name or value_text.startswith("$") or not value_text:
            continue
        headers.append(HeaderRule(name=name, action="override", value=value_text))
    return headers


def _proxy_url(row: dict[str, object]) -> str:
    proxy_url = str(row.get("proxy-url") or "").strip()
    if not proxy_url or proxy_url in {"direct", "none"}:
        return ""
    return proxy_url


def _provider_models(row: dict[str, object]) -> list[SiteImportModelInput]:
    models: list[SiteImportModelInput] = []
    for raw_model in row.get("models") or []:
        if not isinstance(raw_model, dict):
            continue
        model_name = str(raw_model.get("name") or "").strip()
        if model_name:
            models.append(
                SiteImportModelInput(model_name=model_name, credential_ref="c0")
            )
    return models
