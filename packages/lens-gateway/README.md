# lens-gateway

[English](#english) · [简体中文](#简体中文)

---

## English

Standalone gateway engine for [Lens](https://github.com/dyedd/lens), providing LLM protocol conversion, upstream request building, upstream attribution (gateway, provider, and engine detection), model catalog parsing, usage extraction, model-group routing and failover, health scoring, cooldown policies, privacy masking/restoration (including streaming), and upstream rules. It supports bidirectional conversion across OpenAI Chat Completions, OpenAI Responses, Anthropic Messages, and Gemini (including streaming), as well as same-protocol routing for OpenAI Embeddings, OpenAI Images, Rerank, and Jev (TypeSafe System One).

This package requires Python 3.14+. If you want to use the full web application, visit the [Lens repository on GitHub](https://github.com/dyedd/lens).

### Installation

```bash
pip install lens-gateway
```

Import name: `lens_gateway`.

### Supported Protocols

| Protocol | `ProtocolKind` | Typical Endpoints | Cross-Protocol Conversion |
| :--- | :--- | :--- | :--- |
| OpenAI Chat Completions | `openai_chat` | `/v1/chat/completions` | Bidirectional with chat protocols (sync & SSE stream) |
| OpenAI Responses | `openai_responses` | `/v1/responses` | Bidirectional with chat protocols (sync & SSE stream) |
| Anthropic Messages | `anthropic` | `/v1/messages` | Bidirectional with chat protocols (sync & SSE stream) |
| Gemini | `gemini` | `generateContent` / `streamGenerateContent` | Bidirectional with chat protocols (sync & SSE stream) |
| OpenAI Embeddings | `openai_embedding` | `/v1/embeddings` | Same-protocol only (passthrough) |
| OpenAI Images | `openai_image` | `/v1/images/generations`, `/v1/images/edits` | Same-protocol only (passthrough) |
| Rerank | `rerank` | `/v1/rerank` | Same-protocol only (passthrough) |
| Jev (TypeSafe System One) | `jev` | `/v1/systemone` | Same-protocol only (passthrough) |

The four chat protocols (`openai_chat`, `openai_responses`, `anthropic`, `gemini`) convert between each other in both directions for requests, responses, and streaming responses. Non-chat protocols route only when client and upstream share the same protocol.

### Main Modules

- `lens_gateway.converters`: Request, response, and SSE stream conversion between chat protocols, provider compatibility transforms (`request_compat` for DeepSeek, GLM, and reasoning intent), pure SSE/NDJSON payload parsing and output detection (`stream_payloads`), tool-call stream repair, and foreign reasoning block stripping.
- `lens_gateway.router`: `GatewayRouter`, round-robin and failover routing, health scoring, and cooldown tracking.
- `lens_gateway.core`: Upstream request construction (`upstream_request`), upstream gateway/provider/engine attribution (`upstream_attribution`), model catalog parsing (`model_catalog`), usage extraction (`usage`), protocol reachability and inference, model name parsing, context windows, built-in privacy scanners/rules/content traversal/context/stream restorer, upstream rewrite rules, error handling, and URL utilities.
- `lens_gateway.models`: Pydantic models and enums for protocols, channels, health snapshots, model groups, privacy rules, sites, and upstream rules.

### Quick Example

```python
from lens_gateway.converters import convert_request
from lens_gateway.models.protocols import ProtocolKind

converted = convert_request(
    ProtocolKind.OPENAI_CHAT,
    ProtocolKind.ANTHROPIC,
    {"model": "claude-sonnet-4-5", "messages": [{"role": "user", "content": "Hello"}]},
    target_model="claude-sonnet-4-5",
)
```

### Build & Links

Build the wheel or sdist from the repository root with `uv build --package lens-gateway`.

See the [Lens repository](https://github.com/dyedd/lens) and [documentation](https://dyedd.github.io/lens/) for setup, architecture, and the full self-hosted gateway.

---

## 简体中文

[Lens](https://github.com/dyedd/lens) 的独立网关引擎，提供 LLM 协议转换、上游请求构造、上游归属识别（中转网关、后端服务与推理引擎）、模型目录解析、用量提取、模型组路由与故障转移、健康评分、熔断冷却、隐私脱敏与流式还原以及上游规则能力。整体支持 OpenAI Chat Completions、OpenAI Responses、Anthropic Messages 和 Gemini 之间的双向转换（含流式），以及 OpenAI Embeddings、OpenAI Images、Rerank 和 Jev（TypeSafe System One）的同协议路由。

本包要求 Python 3.14+。如需使用完整的网站与控制台，请前往 [Lens 的 GitHub 仓库](https://github.com/dyedd/lens)。

### 安装

```bash
pip install lens-gateway
```

导入名：`lens_gateway`。

### 支持的协议

| 协议 | `ProtocolKind` | 常见接口 | 跨协议转换 |
| :--- | :--- | :--- | :--- |
| OpenAI Chat Completions | `openai_chat` | `/v1/chat/completions` | 支持与其余对话协议双向转换（同步与 SSE 流式） |
| OpenAI Responses | `openai_responses` | `/v1/responses` | 支持与其余对话协议双向转换（同步与 SSE 流式） |
| Anthropic Messages | `anthropic` | `/v1/messages` | 支持与其余对话协议双向转换（同步与 SSE 流式） |
| Gemini | `gemini` | `generateContent` / `streamGenerateContent` | 支持与其余对话协议双向转换（同步与 SSE 流式） |
| OpenAI Embeddings | `openai_embedding` | `/v1/embeddings` | 仅同协议路由（透传） |
| OpenAI Images | `openai_image` | `/v1/images/generations`、`/v1/images/edits` | 仅同协议路由（透传） |
| Rerank | `rerank` | `/v1/rerank` | 仅同协议路由（透传） |
| Jev（TypeSafe System One） | `jev` | `/v1/systemone` | 仅同协议路由（透传） |

上述四个对话协议（`openai_chat`、`openai_responses`、`anthropic`、`gemini`）支持在请求、响应和流式输出上互相转换。非对话协议仅在客户端与上游协议相同时路由。

### 主要模块

- `lens_gateway.converters`：对话协议间的请求、响应与 SSE 流式转换，厂商兼容变换（`request_compat`，覆盖 DeepSeek、GLM 与推理意图），纯 SSE/NDJSON 解析与输出判定（`stream_payloads`），工具调用流修复，以及跨模型推理块清理。
- `lens_gateway.router`：`GatewayRouter`、轮询（`round_robin`）与故障转移（`failover`）路由、健康评分与冷却状态追踪。
- `lens_gateway.core`：上游请求构造（`upstream_request`）、上游网关/服务/引擎归属识别（`upstream_attribution`）、模型目录解析（`model_catalog`）、用量提取（`usage`）、协议可达性判断与推断、模型名解析、上下文窗口、内置隐私扫描器/规则/内容遍历/上下文/流式还原、上游重写规则、错误处理与 URL 工具。
- `lens_gateway.models`：协议、渠道、健康快照、模型组、隐私规则、站点与上游规则的 Pydantic 模型和枚举定义。

### 使用示例

```python
from lens_gateway.converters import convert_request
from lens_gateway.models.protocols import ProtocolKind

converted = convert_request(
    ProtocolKind.OPENAI_CHAT,
    ProtocolKind.ANTHROPIC,
    {"model": "claude-sonnet-4-5", "messages": [{"role": "user", "content": "Hello"}]},
    target_model="claude-sonnet-4-5",
)
```

### 构建与相关链接

在仓库根目录执行 `uv build --package lens-gateway` 可构建 wheel 和源码包。

完整部署、系统架构和自托管控制台说明见 [Lens 仓库](https://github.com/dyedd/lens) 与[在线文档](https://dyedd.github.io/lens/)。
