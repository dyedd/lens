from __future__ import annotations

import csv
import io
import json
import re
from urllib.parse import quote

from lens_gateway.models.protocols import ChannelProxyMode, ProtocolKind

from lens_backend.models.site_import import (
    SiteImportBaseUrlInput,
    SiteImportCredentialInput,
    SiteImportItem,
    SiteImportModelInput,
    SiteImportProtocolInput,
)
from lens_backend.service.admin.foreign_site_import.parsed import (
    ParsedForeignSites,
    as_rows,
)

_URL_PROTOCOLS: dict[str, ProtocolKind] = {
    "anthropic": ProtocolKind.ANTHROPIC,
    "openai": ProtocolKind.OPENAI_CHAT,
    "codex": ProtocolKind.OPENAI_RESPONSES,
    "gemini": ProtocolKind.GEMINI,
}
_DEFAULT_PROTOCOLS: tuple[ProtocolKind, ...] = (
    ProtocolKind.OPENAI_CHAT,
    ProtocolKind.ANTHROPIC,
)
_MODEL_SEPARATORS = re.compile(r"[,;|\n\t]+")
_TRUE_VALUES = {"true", "1", "yes", "y", "on", "enabled", "启用"}
_PLATFORM_PROTOCOLS: dict[str, ProtocolKind] = {
    "anthropic": ProtocolKind.ANTHROPIC,
    "openai": ProtocolKind.OPENAI_CHAT,
    "gemini": ProtocolKind.GEMINI,
    "kimi": ProtocolKind.OPENAI_CHAT,
    "zhipu": ProtocolKind.OPENAI_CHAT,
    "deepseek": ProtocolKind.OPENAI_CHAT,
    "grok": ProtocolKind.OPENAI_CHAT,
    "antigravity": ProtocolKind.GEMINI,
}
_API_PROTOCOL_OVERRIDES: dict[str, ProtocolKind] = {
    "chat_completions": ProtocolKind.OPENAI_CHAT,
    "anthropic": ProtocolKind.ANTHROPIC,
    "responses": ProtocolKind.OPENAI_RESPONSES,
}
_PLATFORM_DEFAULT_BASE_URLS: dict[str, str] = {
    "anthropic": "https://api.anthropic.com",
    "openai": "https://api.openai.com",
    "gemini": "https://generativelanguage.googleapis.com",
    "kimi": "https://api.moonshot.cn",
    "zhipu": "https://open.bigmodel.cn",
    "deepseek": "https://api.deepseek.com",
    "grok": "https://api.x.ai",
}


def parse_ccload_sites(text: str) -> ParsedForeignSites:
    """Convert a ccLoad channel CSV export into Lens sites."""
    parsed = ParsedForeignSites()
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        parsed.warn("CSV file has no header row")
        return parsed
    reader.fieldnames = [name.strip().lower() for name in reader.fieldnames]

    warned_about_redirects = False
    for line_number, row in enumerate(reader, start=2):
        name = (row.get("name") or "").strip()
        if not name:
            parsed.skip(f"row {line_number}", "missing name")
            continue
        if (row.get("auth_type") or "api_key").strip() not in ("", "api_key"):
            parsed.skip(name, "OAuth channels are not importable")
            continue

        urls = _parse_urls(row.get("urls"))
        if not urls:
            parsed.skip(name, "no usable base URLs")
            continue
        api_keys = [
            key.strip() for key in (row.get("api_key") or "").split(",") if key.strip()
        ]
        if not api_keys:
            parsed.skip(name, "no API keys")
            continue
        model_names = list(
            dict.fromkeys(
                name.strip()
                for name in _MODEL_SEPARATORS.split(row.get("models") or "")
                if name.strip()
            )
        )
        if row.get("model_redirects") and not warned_about_redirects:
            warned_about_redirects = True
            parsed.warn("ccLoad model redirects are not migrated")
        protocols = _declared_protocols(urls)

        try:
            parsed.sites.append(
                _build_site(name, row, urls, api_keys, model_names, protocols)
            )
        except ValueError as exc:
            parsed.skip(name, f"invalid row data ({exc})")
    return parsed


def _parse_urls(raw: object) -> list[dict[str, object]]:
    try:
        urls = json.loads(raw) if isinstance(raw, str) else None
    except json.JSONDecodeError:
        return []
    if not isinstance(urls, list):
        return []
    return [
        url
        for url in urls
        if isinstance(url, dict) and str(url.get("url") or "").strip()
    ]


def _build_site(
    name: str,
    row: dict[str, str],
    urls: list[dict[str, object]],
    api_keys: list[str],
    model_names: list[str],
    protocols: list[ProtocolKind],
) -> SiteImportItem:
    base_urls = [
        SiteImportBaseUrlInput(ref=f"u{index}", url=str(url["url"]).strip())
        for index, url in enumerate(urls)
    ]
    credentials = [
        SiteImportCredentialInput(
            ref=f"c{index}",
            name=f"Key {index + 1}",
            api_key=key,
            base_url_refs=[url.ref for url in base_urls],
        )
        for index, key in enumerate(api_keys)
    ]
    protocol_configs = [
        SiteImportProtocolInput(
            protocol=protocol,
            base_url_ref=_first_url_ref_for(urls, protocol),
            credential_refs=[credential.ref for credential in credentials],
            models=[
                SiteImportModelInput(
                    model_name=model_name, credential_ref=credentials[0].ref
                )
                for model_name in model_names
            ],
        )
        for protocol in protocols
    ]
    return SiteImportItem(
        name=name,
        enabled=_parse_bool(row.get("enabled"), default=True),
        base_urls=base_urls,
        credentials=credentials,
        protocols=protocol_configs,
    )


def _declared_protocols(urls: list[dict[str, object]]) -> list[ProtocolKind]:
    declared: list[ProtocolKind] = []
    for url in urls:
        for entry in url.get("protocols") or []:
            protocol = _URL_PROTOCOLS.get(str(entry).strip().lower())
            if protocol and protocol not in declared:
                declared.append(protocol)
    return declared or list(_DEFAULT_PROTOCOLS)


def _first_url_ref_for(urls: list[dict[str, object]], protocol: ProtocolKind) -> str:
    for index, url in enumerate(urls):
        declared = {
            _URL_PROTOCOLS.get(str(entry).strip().lower())
            for entry in url.get("protocols") or []
        }
        if protocol in declared:
            return f"u{index}"
    return "u0"


def _parse_bool(value: object, default: bool) -> bool:
    if value is None or not str(value).strip():
        return default
    return str(value).strip().lower() in _TRUE_VALUES


def parse_sub2api_sites(payload: dict[str, object]) -> ParsedForeignSites:
    """Convert a sub2api data export (accounts + proxies) into Lens sites."""
    parsed = ParsedForeignSites()
    proxies = _build_proxy_urls(payload.get("proxies"))

    for account in as_rows(payload.get("accounts")):
        name = str(account.get("name") or "").strip()
        if not name:
            parsed.skip("unnamed account", "missing name")
            continue

        platform = str(account.get("platform") or "").strip().lower()
        account_type = str(account.get("type") or "").strip().lower()
        credentials = account.get("credentials")
        if not isinstance(credentials, dict):
            credentials = {}

        if account_type == "oauth":
            parsed.skip(name, "OAuth session credentials cannot be imported")
            continue
        api_key = _extract_api_key(account_type, credentials)
        if not api_key:
            parsed.skip(name, f"missing API key ({account_type or 'unknown'} account)")
            continue

        base_url = _credential_text(credentials.get("base_url")) or (
            _PLATFORM_DEFAULT_BASE_URLS.get(platform, "")
        )
        if not base_url:
            parsed.skip(name, f"no base URL for platform {platform or 'unknown'}")
            continue

        protocol = _API_PROTOCOL_OVERRIDES.get(
            _credential_text(credentials.get("api_protocol")),
        ) or _PLATFORM_PROTOCOLS.get(platform, ProtocolKind.OPENAI_CHAT)
        try:
            parsed.sites.append(
                SiteImportItem(
                    name=name,
                    enabled=True,
                    tags=[platform] if platform else [],
                    base_urls=[_base_url_input(base_url)],
                    credentials=[
                        SiteImportCredentialInput(
                            ref="c0",
                            name="API key",
                            api_key=api_key,
                            base_url_refs=["u0"],
                        )
                    ],
                    channel_proxy=proxies.get(
                        _credential_text(account.get("proxy_key")), ""
                    ),
                    proxy_mode=(
                        ChannelProxyMode.CUSTOM
                        if proxies.get(_credential_text(account.get("proxy_key")), "")
                        else ChannelProxyMode.INHERIT
                    ),
                    protocols=[_protocol_config(protocol)],
                )
            )
        except ValueError as exc:
            parsed.skip(name, f"invalid account data ({exc})")
    return parsed


def _credential_text(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _extract_api_key(account_type: str, credentials: dict[str, object]) -> str:
    if account_type == "setup-token":
        return _credential_text(
            credentials.get("token") or credentials.get("access_token")
        )
    return _credential_text(credentials.get("api_key"))


def _base_url_input(url: str) -> SiteImportBaseUrlInput:
    return SiteImportBaseUrlInput(ref="u0", url=url)


def _protocol_config(protocol: ProtocolKind) -> SiteImportProtocolInput:
    return SiteImportProtocolInput(
        protocol=protocol,
        base_url_ref="u0",
        credential_refs=["c0"],
    )


def _build_proxy_urls(proxies: object) -> dict[str, str]:
    urls: dict[str, str] = {}
    for proxy in as_rows(proxies):
        host = _credential_text(proxy.get("host"))
        port = proxy.get("port")
        scheme = _credential_text(proxy.get("protocol")) or "http"
        if not host or not isinstance(port, int):
            continue
        authority = f"{host}:{port}"
        username = _credential_text(proxy.get("username"))
        password = _credential_text(proxy.get("password"))
        if username:
            authority = (
                f"{quote(username, safe='')}:{quote(password, safe='')}@{authority}"
            )
        urls[_credential_text(proxy.get("proxy_key"))] = f"{scheme}://{authority}"
    return urls
