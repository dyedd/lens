from typing import Literal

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
