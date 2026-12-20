import re
from collections.abc import Mapping

_DIRECT_HOSTS = {
    "api.openai.com": "OpenAI",
    "api.anthropic.com": "Anthropic",
    "generativelanguage.googleapis.com": "Google AI Studio",
    "api.deepseek.com": "DeepSeek",
    "api.siliconflow.cn": "SiliconFlow",
}


def provider_name(value: object) -> str | None:
    if isinstance(value, str):
        name = value.strip()
        if 0 < len(name) <= 120 and name.isprintable():
            return name
    return None


def response_provider(payload: object) -> str | None:
    if not isinstance(payload, dict):
        return None
    for envelope in (payload, payload.get("response"), payload.get("message")):
        if isinstance(envelope, dict):
            name = provider_name(envelope.get("provider"))
            if name:
                return name
    return None


def endpoint_provider(headers: Mapping[str, str], host: str) -> str | None:
    for key in ("x-openrouter-provider", "x-litellm-provider"):
        name = provider_name(headers.get(key))
        if name:
            return name
    if (
        "x-amzn-bedrock-service-tier" in headers
        or "x-amzn-bedrock-performanceconfig-latency" in headers
    ):
        return "AWS Bedrock"
    if re.fullmatch(
        r"bedrock-(?:runtime|mantle)\.[a-z0-9-]+\.(?:amazonaws\.com(?:\.cn)?|api\.aws)",
        host,
    ):
        return "AWS Bedrock"
    if host.partition(".")[0] == "vllm":
        return "vLLM"
    return _DIRECT_HOSTS.get(host)
