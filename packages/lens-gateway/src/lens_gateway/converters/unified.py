"""Represent protocol-neutral chat requests, responses, and usage."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from lens_gateway.models.protocols import ProtocolKind


class MessageRole(str, Enum):
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"


class ToolChoiceMode(str, Enum):
    AUTO = "auto"
    REQUIRED = "required"
    NONE = "none"
    FUNCTION = "function"


class ToolKind(str, Enum):
    """How the model is expected to produce a call for a declared tool.

    ``FUNCTION`` takes a JSON object validated against ``parameters``.
    ``CUSTOM`` takes free-form text (a grammar or an unconstrained string),
    which only the Responses protocol models natively; other targets render it
    as a single-string function argument.
    """

    FUNCTION = "function"
    CUSTOM = "custom"


class ServerToolKind(str, Enum):
    WEB_SEARCH = "web_search"
    FILE_SEARCH = "file_search"
    CODE_INTERPRETER = "code_interpreter"
    IMAGE_GENERATION = "image_generation"
    COMPUTER_USE = "computer_use"
    MCP = "mcp"
    TOOL_SEARCH = "tool_search"
    LOCAL_SHELL = "local_shell"
    SHELL = "shell"
    OTHER = "other"


class ReasoningKind(str, Enum):
    NONE = "none"
    SIGNATURE = "signature"
    REDACTED = "redacted"
    ENCRYPTED = "encrypted"
    THOUGHT_SIGNATURE = "thought_signature"


@dataclass(slots=True)
class Citation:
    url: str = ""
    title: str = ""
    start_index: int | None = None
    end_index: int | None = None
    raw: dict[str, object] | None = None


@dataclass(slots=True)
class Refusal:
    text: str = ""


@dataclass(slots=True)
class TextPart:
    text: str
    cache_control: dict[str, object] | None = None
    citations: list[Citation] = field(default_factory=list)


@dataclass(slots=True)
class ImagePart:
    """Inline image data or a URL reference; exactly one source is set."""

    media_type: str = ""
    data: str = ""
    url: str = ""
    detail: str = ""
    cache_control: dict[str, object] | None = None


@dataclass(slots=True)
class FilePart:
    """Inline file data, a URL reference, or an upstream file id."""

    media_type: str = ""
    data: str = ""
    url: str = ""
    file_id: str = ""
    filename: str = ""
    cache_control: dict[str, object] | None = None


@dataclass(slots=True)
class AudioPart:
    media_type: str = ""
    data: str = ""
    url: str = ""
    format: str = ""


@dataclass(slots=True)
class ReasoningPart:
    """Model reasoning text, provider-opaque state, or both.

    ``opaque`` holds the source protocol's own replay state: the Anthropic
    thinking signature, or the tokenized Responses reasoning item. ``origin``
    is the protocol that produced it; builders replay it only when their own
    protocol matches and the model family is compatible, and otherwise fall
    back to ``text``. ``item_id`` and ``summary`` keep the Responses reasoning
    item's identity and summary parts so a reasoning-aware client sees the
    same structure it sent.
    """

    text: str = ""
    opaque: str = ""
    origin: ProtocolKind = ProtocolKind.OPENAI_CHAT
    kind: ReasoningKind = ReasoningKind.NONE
    item_id: str = ""
    summary: tuple[str, ...] = ()
    # Byte-level form for same-protocol replay: the source item exactly as the
    # provider wrote it. Only the protocol named by ``origin`` may re-emit it.
    sealed: dict[str, object] | None = None


@dataclass(slots=True)
class ToolCallPart:
    call_id: str
    name: str
    arguments: str = ""
    origin: ProtocolKind | None = None
    opaque: str = ""
    kind: ToolKind = ToolKind.FUNCTION
    namespace: str = ""
    cache_control: dict[str, object] | None = None


@dataclass(slots=True)
class ToolResultPart:
    """A tool's output.

    ``content`` is the flattened text form used by every protocol. ``parts``
    carries the structured form (text plus images or files) that Anthropic and
    Responses accept but flat protocols cannot, so a builder can either emit
    it natively or degrade it through ``capabilities``.
    """

    call_id: str
    content: str = ""
    is_error: bool = False
    parts: list[ContentPart] = field(default_factory=list)
    cache_control: dict[str, object] | None = None


@dataclass(slots=True)
class ServerToolPart:
    """A provider-executed tool call and, when the provider returned it, its result.

    Responses models this as a single ``web_search_call`` item; Anthropic models
    it as a ``server_tool_use`` block paired with a ``*_tool_result`` block. Both
    collapse into this part, and ``raw`` keeps the source item so a builder can
    replay it byte for byte when the target protocol is the one that produced it.
    """

    kind: ServerToolKind = ServerToolKind.OTHER
    name: str = ""
    call_id: str = ""
    status: str = ""
    arguments: str = ""
    output: list[ContentPart] = field(default_factory=list)
    origin: ProtocolKind = ProtocolKind.OPENAI_CHAT
    raw: dict[str, object] | None = None


type ContentPart = (
    TextPart
    | ImagePart
    | FilePart
    | AudioPart
    | ReasoningPart
    | ToolCallPart
    | ToolResultPart
    | ServerToolPart
    | Refusal
)


@dataclass(slots=True)
class Message:
    role: MessageRole
    parts: list[ContentPart] = field(default_factory=list)
    plain_text_content: bool = False
    cache_control: dict[str, object] | None = None


@dataclass(slots=True)
class ToolDefinition:
    name: str
    description: str = ""
    parameters: dict[str, object] | None = None
    strict: bool | None = None
    kind: ToolKind = ToolKind.FUNCTION
    format: dict[str, object] | None = None
    namespace: str = ""
    cache_control: dict[str, object] | None = None


@dataclass(slots=True)
class ServerToolDefinition:
    kind: ServerToolKind = ServerToolKind.OTHER
    name: str = ""
    options: dict[str, object] = field(default_factory=dict)


@dataclass(slots=True)
class ToolChoice:
    mode: ToolChoiceMode = ToolChoiceMode.AUTO
    name: str = ""
    allow_parallel: bool | None = None
    allowed_names: tuple[str, ...] = ()
    namespace: str = ""
    kind: ToolKind = ToolKind.FUNCTION


@dataclass(slots=True)
class ReasoningIntent:
    enabled: bool | None = None
    effort: str | None = None
    budget_tokens: int | None = None
    summarized: bool = False
    summary: str | None = None


@dataclass(slots=True)
class ResponseFormat:
    kind: str = ""
    schema: dict[str, object] | None = None
    name: str = ""
    strict: bool | None = None


@dataclass(slots=True)
class GenerationConfig:
    max_output_tokens: int | None = None
    temperature: float | None = None
    top_p: float | None = None
    top_k: int | None = None
    stop: tuple[str, ...] = ()
    seed: int | None = None
    presence_penalty: float | None = None
    frequency_penalty: float | None = None
    logit_bias: dict[str, float] | None = None
    # Multi-choice decoding; only Chat and Gemini can express more than one.
    n: int | None = None
    logprobs: bool | None = None
    top_logprobs: int | None = None
    verbosity: str | None = None
    modalities: tuple[str, ...] = ()


@dataclass(slots=True)
class Continuation:
    """Server-side conversation state the client asked to reuse.

    Only the protocol that issued the identifier can honour it, so builders for
    other targets must drop it (and the caller must resend full history).
    """

    previous_response_id: str = ""
    conversation_id: str = ""
    store: bool | None = None
    prompt_cache_key: str = ""
    prompt_cache_retention: str = ""
    safety_identifier: str = ""
    service_tier: str = ""


@dataclass(slots=True)
class UnifiedRequest:
    """A chat request in protocol-neutral form.

    ``passthrough`` carries request fields the source protocol and the target
    protocol share verbatim (``stream_options``, ``metadata``, prompt-cache
    hints); builders copy them in and let explicitly mapped fields win.
    ``replay_reasoning`` asks builders to send prior-turn reasoning text back
    upstream (DeepSeek and Kimi require it alongside tool calls);
    ``include_usage`` asks for usage reporting on upstream streams that make
    it optional.
    """

    model: str = ""
    stream: bool = False
    replay_reasoning: bool = False
    include_usage: bool = False
    passthrough: dict[str, object] = field(default_factory=dict)
    # Protocol the client spoke. Some target protocols treat clients
    # differently (an Anthropic client's history cannot reference a Responses
    # response id, so Responses upstreams need ``store: false``).
    origin: ProtocolKind = ProtocolKind.OPENAI_CHAT
    system: list[ContentPart] = field(default_factory=list)
    messages: list[Message] = field(default_factory=list)
    tools: list[ToolDefinition] = field(default_factory=list)
    server_tools: list[ServerToolDefinition] = field(default_factory=list)
    tool_choice: ToolChoice | None = None
    reasoning: ReasoningIntent | None = None
    response_format: ResponseFormat | None = None
    generation: GenerationConfig = field(default_factory=GenerationConfig)
    continuation: Continuation = field(default_factory=Continuation)
    user_id: str = ""


class FinishReason(str, Enum):
    END_TURN = "end_turn"
    MAX_TOKENS = "max_tokens"
    TOOL_USE = "tool_use"
    CONTENT_FILTER = "content_filter"
    STOP_SEQUENCE = "stop_sequence"
    OTHER = "other"


class ResponseStatus(str, Enum):
    COMPLETED = "completed"
    INCOMPLETE = "incomplete"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(slots=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0
    cache_creation_input_tokens: int = 0
    reasoning_tokens: int = 0
    audio_input_tokens: int = 0
    audio_output_tokens: int = 0
    accepted_prediction_tokens: int = 0
    rejected_prediction_tokens: int = 0
    # Provider-executed searches billed alongside tokens.
    web_search_requests: int = 0


@dataclass(slots=True)
class UnifiedResponse:
    id: str = ""
    model: str = ""
    parts: list[ContentPart] = field(default_factory=list)
    finish: FinishReason = FinishReason.END_TURN
    usage: Usage = field(default_factory=Usage)
    status: ResponseStatus = ResponseStatus.COMPLETED
    incomplete_reason: str = ""
