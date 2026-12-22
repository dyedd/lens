import re
from urllib.parse import urlencode, urlsplit, urlunsplit

from httpx import URL


def canonicalize_base_url(value: str) -> str:
    text = str(value).strip()
    parsed = urlsplit(text)
    path = parsed.path.rstrip("/")

    if path.endswith("/v1beta"):
        path = path[:-7]
    elif path.endswith("/v1"):
        path = path[:-3]

    return _urlunsplit_preserving_empty_components(
        text,
        parsed.scheme,
        parsed.netloc,
        path,
        parsed.query,
        parsed.fragment,
    )


def append_url_path(
    base_url: str,
    *segments: str,
    query_params: dict[str, str] | None = None,
) -> str:
    parsed = urlsplit(base_url)
    path_parts = [parsed.path.rstrip("/")]
    path_parts.extend(segment.strip("/") for segment in segments if segment.strip("/"))
    path = "/".join(part for part in path_parts if part)

    if parsed.path.startswith("/") and not path.startswith("/"):
        path = f"/{path}"
    if not path:
        path = parsed.path

    query = parsed.query
    if query_params:
        encoded_params = urlencode(query_params)
        query = f"{query}&{encoded_params}" if query else encoded_params

    return _urlunsplit_preserving_empty_components(
        base_url,
        parsed.scheme,
        parsed.netloc,
        path,
        query,
        parsed.fragment,
    )


def _urlunsplit_preserving_empty_components(
    source: str,
    scheme: str,
    netloc: str,
    path: str,
    query: str,
    fragment: str,
) -> str:
    rebuilt = urlunsplit((scheme, netloc, path, query, fragment))
    before_fragment, fragment_separator, _ = source.partition("#")
    has_empty_query = "?" in before_fragment and query == ""
    has_empty_fragment = bool(fragment_separator) and fragment == ""

    if has_empty_query:
        if "#" in rebuilt:
            rebuilt = rebuilt.replace("#", "?#", 1)
        else:
            rebuilt += "?"
    if has_empty_fragment and "#" not in rebuilt:
        rebuilt += "#"

    return rebuilt


def _remove_endpoint(parsed_url: URL, endpoint: str) -> URL:
    path = parsed_url.path.rstrip("/")
    if path.endswith(endpoint):
        path = path[: -len(endpoint)] or "/"
    return parsed_url.copy_with(path=path)


def resolve_sub2api_billing_url(base_url: str) -> str:
    parsed_url = URL(canonicalize_base_url(base_url))
    path = parsed_url.path.rstrip("/")
    if path.endswith("/sub2api/billing"):
        return str(parsed_url.copy_with(path=path))
    root_url = _remove_endpoint(parsed_url, "/api/pricing")
    root_path = root_url.path.rstrip("/")
    path_parts = [part for part in root_path.split("/") if part]
    if path_parts and re.fullmatch(r"v\d+", path_parts[-1]):
        return append_url_path(str(root_url), "sub2api", "billing")
    return append_url_path(str(root_url), "v1", "sub2api", "billing")


def resolve_newapi_pricing_url(base_url: str) -> str:
    parsed_url = URL(canonicalize_base_url(base_url))
    path = parsed_url.path.rstrip("/")
    if path.endswith("/api/pricing"):
        return str(parsed_url.copy_with(path=path))
    root_url = _remove_endpoint(parsed_url, "/sub2api/billing")
    root_path = root_url.path.rstrip("/")
    path_parts = [part for part in root_path.split("/") if part]
    if path_parts and re.fullmatch(r"v\d+", path_parts[-1]):
        root_url = root_url.copy_with(path="/" + "/".join(path_parts[:-1]))
    return append_url_path(str(root_url), "api", "pricing")
