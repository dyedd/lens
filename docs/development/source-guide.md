# 源码结构与扩展指南

本页按包与模块映射 Lens 的源码结构，说明核心文件职责与关键数据结构，并给出常见二次开发场景的“扩展配方”。

---

## 仓库顶层结构

```text
lens/
├── VERSION.txt                    # 统一 Release 版本源
├── packages/
│   └── lens-gateway/               # 纯网关引擎 Python 包（面向 PyPI 发布，发行名 lens-gateway）
│       ├── pyproject.toml
│       ├── README.md
│       └── src/lens_gateway/
│           ├── __init__.py          # 读取 VERSION.txt 暴露 __version__
│           ├── core/                # 核心领域纯函数（无 IO）
│           ├── models/              # 共享纯数据模型与校验
│           ├── converters/          # Unified IR 与协议 Spoke
│           ├── router/              # 路由器与健康/冷却状态机
│           └── VERSION.txt          # PyPI 包版本源
├── backend/                        # 仓库内 demo 后端（发行名 lens-backend，不发布）
│   ├── pyproject.toml
│   ├── src/lens_backend/
│   │   ├── __init__.py              # 读取 VERSION.txt 暴露 __version__
│   │   ├── VERSION.txt              # 应用/demo 版本（由根目录 Release 版本同步）
│   │   ├── core/                    # 配置、认证、数据库、时区与 User-Agent 辅助
│   │   ├── models/                  # 管理端、日志、备份、设置与导入契约
│   │   ├── persistence/             # ORM、仓储与站点/备份/任务存储
│   │   ├── alembic.ini
│   │   ├── alembic/                 # Alembic 环境与 versions/（随 lens-backend wheel 作为 package data）
│   │   ├── migrations.py            # Alembic 入口（upgrade/downgrade/revision/current/history/stamp/check）
│   │   ├── api/                     # FastAPI 装配、路由表与静态资源托管
│   │   ├── service/                 # 请求编排、管理服务、流式处理与后台任务
│   │   ├── upstream_request.py      # 上游请求构造
│   │   ├── cronjob_runner.py        # 后台计划任务运行器
│   │   ├── cli.py                   # lens CLI 入口
│   │   └── main.py                  # ASGI 应用导出
│   └── tests/                      # API、路由、迁移与仓库守卫测试
├── front/                          # React 19 + TypeScript 控制台（构建至 front/dist，不发布）
│   ├── src/
│   └── package.json
├── docs/                           # VitePress 文档站（独立构建，不入应用镜像）
├── scripts/
│   ├── bump_version.py             # 递增根目录 VERSION.txt 中的统一 Release 版本，并同步应用与文档版本；传入 --package-changed 时同步 lens_gateway/VERSION.txt
│   └── docker/                     # deploy.sh 与容器 entrypoint
├── .github/workflows/              # CI、镜像构建、自动发版、Pages 发布工作流
├── pyproject.toml                  # uv workspace 根配置、dev 依赖组与 ruff / pytest 配置
├── Dockerfile                      # 多阶段构建：先编 front，再以 --no-editable 方式安装 lens-gateway 与 lens-backend wheel
├── docker-compose.yml              # 标准 Docker Compose 部署编排
└── docker-compose-1panel.yml       # 1Panel 专用网络与卷路径编排
```

`packages/lens-gateway/` 是纯网关引擎，仅依赖 `httpx`、`pydantic`、`regex`，不依赖 FastAPI、Starlette、`lens_backend` 或数据库/迁移组件，也不包含前端产物；数据库与 Alembic 迁移等后端组件位于 `backend/`；`backend/` 与 `front/` 不发布到 PyPI，只随 Docker 镜像交付。

---

## 核心包源码逐模块解析（`packages/lens-gateway/src/lens_gateway/`）

### 1. 核心纯领域逻辑（`core/`）

这一层尽量保持“无 IO、纯函数”，便于测试与复用：

| 模块 | 职责说明 |
| --- | --- |
| `errors.py` | 领域异常层级（`RoutingError`、`ModelDiscoveryError`、`RequestCancelledError` 等） |
| `model_name_parser.py` | 解析 `model(effort)` / `model(budget)` 推理后缀，以及从各协议请求体提取思考强度 |
| `model_protocols.py` / `protocol_reachability.py` | 上游协议预选规则与探测候选排序；`CHAT_PROTOCOLS` 互通矩阵与 `can_reach_protocol` |
| `model_group_matching.py` / `model_group_status.py` | 模型组“包含 + 正则 + `or`/`and`”匹配与成员 `READY`/`INVALID` 状态求值 |
| `upstream_rules.py` | `RuleContext`、`RuleLayer`、`apply_param_rules`（点分路径 set/delete）与 `apply_header_rules`（正则条件 + 保护认证头） |
| `cooldown_rules.py` / `privacy_rules.py` / `privacy_builtin_scanners.py` | 自定义熔断检测规则编译；本地正则/词汇隐私扫描、超时保护与脱敏占位符生成 |
| `model_prices.py` / `context_windows.py` | 解析 LiteLLM 价格与上下文元数据；识别上下文超限报错文本 |
| `urls.py` | Base URL 规范化与路径拼接；Sub2API/NewAPI 计费地址解析 |
| `model_names.py` / `runtime_channel_ids.py` | 模型名完整匹配与正则编译；运行时渠道 ID `"{protocol_config_id}_{protocol}"` 的组装与拆解 |

### 2. 数据模型与校验（`models/`）

| 模块 | 职责说明 |
| --- | --- |
| `protocols.py` | `ProtocolKind`、`ChannelProxyMode`、路由策略、请求日志与计划任务状态等共享枚举 |
| `sites.py` | 站点、地址、凭证、协议配置与模型输入模型，以及兼容旧凭证作用域的解析逻辑 |
| `channels.py` | 运行时 `ChannelConfig`、渠道模型同步响应与端点探测请求/结果模型 |
| `model_groups.py` | 模型组成员、匹配规则、归组报告、候选与待分配模型、多模态回退组等模型 |
| `upstream_rules.py` | 请求头与参数覆盖规则的匹配条件、校验与配置模型 |
| `health.py` | 健康摘要、渠道/模型健康状态与路由器快照模型 |
| `model_prices.py` / `privacy.py` / `site_model_test.py` / `validation.py` | 模型价格项与管理请求模型、隐私规则配置与预览请求/响应模型、站点模型测试请求/结果契约，以及校验基类 `StrictBaseModel` |

管理端、日志、备份、设置与站点导入等契约位于 demo 后端 `backend/src/lens_backend/models/`。

### 3. 协议转换器（`converters/`）

| 文件 | 职责说明 |
| --- | --- |
| [`__init__.py`](https://github.com/dyedd/lens/blob/main/packages/lens-gateway/src/lens_gateway/converters/__init__.py) | `Spoke` Composition Root：注册 4 个对话协议的请求/响应/流式 parse 与 build 函数及 `convert_request` / `convert_response` / `convert_stream_iterator` |
| `unified.py` / `unified_stream.py` | 协议无关中间表示：`UnifiedRequest`（含 `Message`、`ContentPart`、`ToolDefinition`、`ReasoningIntent`、`Continuation`）、`UnifiedResponse`、`StreamEvent`（`BlockStart`/`BlockDelta`/`BlockStop` 等） |
| `spoke_chat.py` / `spoke_chat_stream.py` / `chat_response.py` / `chat_stream.py` | OpenAI Chat Completions 解析与构建（含 SSE / NDJSON 流与工具调用流修复） |
| `spoke_responses.py` / `spoke_responses_stream.py` / `responses_common.py` | OpenAI Responses API 解析与构建（含 `additional_tools` 提升、自定义工具、服务端工具） |
| `spoke_anthropic.py` / `spoke_anthropic_stream.py` | Anthropic Messages 解析与构建（含 `thinking`/`redacted_thinking`、`cache_control` 断点透传） |
| `spoke_gemini.py` | Gemini `generateContent` / `streamGenerateContent` 解析与构建（含 `thinkingConfig`、`thoughtSignature`） |
| `capabilities.py` / `signatures.py` | 无法直译内容块的按轮降级（`ContentDrops`）、Prompt Cache 断点预算与自定义/命名空间工具包装还原；加密推理签名生命周期管理 |
| `repair.py` / `sse.py` / `validation.py` | 流式响应修复、SSE 解析与协议载荷校验辅助 |

### 4. 路由器与熔断器（`router/`）

| 文件 | 职责说明 |
| --- | --- |
| `gateway.py` | `GatewayRouter` 对外门面（加锁协调 `HealthTracker` 与 `RoutePlanner`，提供 `select`、`claim_target`、`record_*`、`snapshot`） |
| `routing.py` | `RoutePlanner`：上下文过滤、原生协议优先、端点优先级分组、故障亲和（`affinity`）、SWRR 平滑加权轮询 |
| `targets.py` | `RouteTarget`、`TargetKey` 构造与成员展平；`RetryAction`（`RETRY_KEY` / `RETRY_CHANNEL` / `TERMINAL`）、`FailurePolicy` 与 `next_candidate` 分层候选检索 |
| `cooldown.py` | `CooldownLedger` 状态机、指数退避、单探测租约（`claim_probe` / `release_probe`）与 `Retry-After` 解析 |
| `health.py` / `health_scores.py` | 组合冷却账本与滑动窗口成功率（`HealthScores`）；实现多 Key 限流自动升级为模型冷却（`_escalate_throttled_model`） |

---

## 仓库内 demo 后端（`backend/src/lens_backend/`）

### 1. 入口、CLI 与 HTTP 装配

| 文件 | 核心职责 |
| --- | --- |
| [`cli.py`](https://github.com/dyedd/lens/blob/main/backend/src/lens_backend/cli.py) | CLI 入口 `lens`：`setup`、`dev`（并行拉起 Uvicorn 与 Vite 代理）、`serve`、`migrate`、`seed-admin`、`db *`（含 `db check`）；`setup` 与 `dev` 需要源码 checkout 中的 `front/package.json` |
| [`main.py`](https://github.com/dyedd/lens/blob/main/backend/src/lens_backend/main.py) | ASGI 应用导出对象，供容器 Uvicorn 启动 |
| [`api/app.py`](https://github.com/dyedd/lens/blob/main/backend/src/lens_backend/api/app.py) | `create_app()`：装配 `lifespan`、`dynamic_cors_middleware`、`GZipMiddleware`、全局异常处理与路由表；支持传入 `ui_static_dir` |
| [`api/route_table.py`](https://github.com/dyedd/lens/blob/main/backend/src/lens_backend/api/route_table.py) | 唯一路由注册中心：区分 `/api/public/*`、`/api/admin/*` 与推理入口 `/v1/*`、`/v1beta/*` |
| [`api/ui_static.py`](https://github.com/dyedd/lens/blob/main/backend/src/lens_backend/api/ui_static.py) | SPA 静态资源托管与前端路由 history fallback；未传 `--ui-static-dir` 时从当前目录向上查找 `front/dist` |
| [`cronjob_runner.py`](https://github.com/dyedd/lens/blob/main/backend/src/lens_backend/cronjob_runner.py) | 后台计划任务轮询、数据库租约抢占、手动触发与退出清理 |
| [`upstream_request.py`](https://github.com/dyedd/lens/blob/main/backend/src/lens_backend/upstream_request.py) | `UpstreamRequest` 构造：按协议拼接上游路径、认证头、转发头与 Header 规则 |

### 2. 后端基础与管理契约（`core/`、`models/`）

| 路径 | 职责说明 |
| --- | --- |
| `core/config.py` | 基于 `pydantic-settings` 读取 `LENS_*` 环境变量 |
| `core/db.py` | 声明式基类 `Base`、异步 SQLAlchemy Engine/Session 工厂与数据库 URL 转换 |
| `core/auth.py` | JWT 签发与解码、管理员密码哈希与校验 |
| `core/time_zone.py` | 时区名校验与加载、UTC 时间格式化 |
| `core/user_agents.py` | 特殊客户端的 User-Agent 常量 |
| `models/auth.py` / `models/gateway_keys.py` | 管理员登录、资料与密码契约（含错误响应）；网关 API 密钥创建、更新与展示模型 |
| `models/settings.py` | 可编辑设置键值、`RuntimeSettings`、冷却检测规则配置、站点品牌/应用信息/版本检测模型 |
| `models/request_logs.py` / `models/overview.py` | 请求日志输入、筛选、分页与详情契约；概览汇总、趋势与多维归因模型 |
| `models/backups.py` / `models/cronjobs.py` | 全量备份导出导入与统计数据快照模型；计划任务项、更新与运行结果模型 |
| `models/site_import.py` | `ForeignSiteFormat`、外部平台导入预览与站点批量导入模型 |

### 3. 持久化与数据库迁移（`persistence/`、`alembic/`、`migrations.py`）

| 路径 | 职责说明 |
| --- | --- |
| `persistence/entities.py` / `persistence/stats_entities.py` | 全部 SQLAlchemy ORM 表模型（站点相关 6 表、模型组相关 3 表、同步记录、设置、网关密钥、请求日志、价格、计划任务）与统计归档表 |
| `persistence/channel_store/` | 站点读写、`flatten_site` 展开、级联清理与批量导入；`store.py :: sync_upstream_models()` 核对并刷新上游模型 |
| `persistence/site_loader.py` | 加载站点关系行并组装 `SiteConfig`，统一原先分散的站点加载逻辑 |
| `persistence/backup_store/` | 全量配置与日志 JSON 序列化、导入事务覆盖 |
| `persistence/cronjob_store/` | 计划任务调度计算与数据库租约抢占 |
| `persistence/repositories/` | 各领域仓储；`group_reconcile.py` 负责自动归组，`request_log/__init__.py` 定义聚合门面 `RequestLogRepository`（拆分为读写/概览/多维归因/统计归档子模块），并由 `repositories/__init__.py` 重导出 |
| `persistence/group_rule_codec.py` | 模型组规则、回退组、关联规则 ID 与价格字段的 JSON 编解码 |
| `persistence/editable_settings.py` / `persistence/settings_keys.py` | 可编辑设置键常量、类型解析、默认值与范围校验 |
| `alembic.ini` / `alembic/` | 打包进 `lens-backend` wheel 的 Alembic 配置、环境脚本与历史迁移（`versions/`）；新增表结构需在此新增修订；`env.py` 为 3 个旧迁移提供 `app.core.*` 临时别名 |
| [`migrations.py`](https://github.com/dyedd/lens/blob/main/backend/src/lens_backend/migrations.py) | Alembic 迁移入口：`upgrade`、`downgrade`、`create_revision`、`current`、`history`、`stamp` 与 `check` |

### 4. 网关服务与编排（`service/`）

| 路径 | 职责说明 |
| --- | --- |
| `app_state.py` / `app_context.py` | 进程单例 `AppState`（持有引擎、所有仓储、`GatewayRouter`、HTTP 连接池、`CronjobRunner`、`active_requests`）、`apply_router_settings()` 与 FastAPI `lifespan`；`app_context.py` 通过 `ContextVar` 绑定当前应用状态 |
| `auth.py` | 管理员 JWT 登录限流保护（滑动窗口 + 并发信号量）与网关密钥校验 |
| `proxy_routes.py` | 各协议 FastAPI Handler（含 multipart 图像编辑解析、Anthropic system 消息提升、`/v1/models` 与 `/v1beta/models` 目录构造） |
| `proxy/proxy_flow.py` | 请求总编排：预算创建、隐私准备、权限校验、两层路由解析、重试循环、全冷却等待、终态收口 |
| `proxy/routing_plan.py` | `RequestRoutes.plans()` 解析执行组、别名组、复合路由项与多模态回退组并生成 `RoutingPlan`；`apply_reasoning_intent` 注入推理强度 |
| `proxy/proxy_attempt.py` / `proxy/proxy_upstream.py` | 单次尝试状态 `_AttemptRun`；请求构建、参数/兼容补丁、`prepare_upstream_request`、`execute_upstream_request`、SSE 嗅探、流包装与错误分类映射 |
| `request_body.py` | 厂商特定请求体兼容补丁（如 DeepSeek 推理内容/工具调用补丁、GLM `output_config`/`thinking` 转换）、上下文 Token 估算与多模态内容识别 |
| `request_support.py` | 请求计时、网关超时作用域与 `RequestCancellation` 取消跟踪 |
| `upstream_support.py` | 供应商归因、上游 Header 透传白名单、HTTP/传输错误格式化、User-Agent 处理与按代理复用的 HTTP 客户端解析 |
| `privacy_context.py` / `privacy_content.py` | 请求级规则隐私脱敏与响应还原；协议内容边界与流式文本字段变换 |
| `streaming/` | `transport.py` 提供 `FinalizingStreamingResponse`；`capture.py` 负责流式内容/用量/错误捕获与解析数据结构；`restore.py` 负责非流式还原 Anthropic SSE；`privacy.py` 负责流式分片后隐私还原；`logging.py` 负责后台流结束落库 |
| `request_logger.py` / `runtime_types.py` / `payload_serialization.py` | 请求日志上下文、`RequestDeadline` 与路由计划等运行时类型、日志 JSON 序列化 |
| `error_responses.py` / `http_handlers.py` | 协议错误响应构造、动态 CORS 与全局异常处理 |
| `tasks/` | 模型目录发现（`model_discovery.py`）、上游协议实测探测（`model_protocol_detection.py`）、渠道模型同步与模型组归组（`model_sync.py`）、端点延迟探测（`endpoint_probe.py`）、站点模型测试（`site_model_probe.py` / `site_model_output.py`）、凭据倍率同步（`credential_rate_tasks.py`）、LiteLLM 同步（`litellm_sync_tasks.py`）、版本检测（`version_check.py`） |
| `admin/` 与 `admin/foreign_site_import/` | 控制台 CRUD 服务（`sites.py`、`settings.py`、`overview.py`、`model_groups.py`、`model_prices.py`、`request_logs.py`、`backups.py`）及 6 种外部平台备份识别与解析器（`parsed.py` 负责格式识别与公共解析结构，`all_api_hub.py`、`ccload.py`、`metapi.py`、`octopus.py` 分别解析对应平台，`preview.py` 负责解析器注册与预览构建） |

---

## 前端源码结构（`front/src/`）

控制台基于 **React 19 + TypeScript + TanStack Query + React Router + Tailwind CSS v4 + shadcn/ui**：

| 目录 / 文件 | 职责说明 |
| --- | --- |
| `AppProviders.tsx` / `main.tsx` | 挂载 Theme、I18n（中英双语）、QueryClient、AuthGuard 与路由 |
| `components/shell/` | `DashboardShell`、侧边栏导航与 `dashboardRoutes.ts`（定义 10 个主视图路径） |
| `components/screens/` | 主业务页面：`OverviewScreen`、`ModelHealthScreen`、`RequestsScreen`、`ChannelsScreen`、`GroupsScreen`、`ModelPricesScreen`、`CronjobsScreen`、`BackupsScreen`（直接组合导出、导入与外部渠道导入卡片）、`SettingsScreen`、`ApiKeysScreen`、`LoginScreen`，以及按页面拆分的 `overview/`、`requests/`、`channels/`、`groups/`、`health/`、`cronjobs/` 子目录 |
| `components/settings/` | 各设置标签页组件与草稿校验逻辑（`settingsDraft.ts`、`PrivacySettingsSection.tsx`、`CircuitBreakerSettingsSection.tsx`、`GatewayGeneralSettings.tsx`、`GatewaySettingsSection.tsx`、`upstreamConfig.ts`、`gateway-api-key-manager/`、`config-transfer/` 等）；`upstreamConfig.ts` 承载请求头与参数覆盖的配置转换逻辑 |
| `components/ruleEditors/` | 请求头规则、参数覆盖规则与规则列表的复用编辑组件 |
| `components/model-test/` | 单个与批量模型测试弹窗及会话逻辑 |
| `lib/api/` | 强类型前端 API 客户端封装（`client.ts`、`sites.ts`、`groups.ts`、`requests.ts`、`settings.ts`、`backups.ts`、`foreignImports.ts` 等） |
| `lib/` | 共享工具与上下文（`I18nContext.tsx`、`ThemeContext.tsx`、`foreignSiteFormats.ts`、`upstreamRules.ts`、`errorFormatting.ts` 等） |

---

## 常见扩展配方（How-To）

### 1. 接入一个新的对话协议 Spoke

1. 在 `packages/lens-gateway/src/lens_gateway/models/protocols.py` 的 `ProtocolKind` 枚举中增加新协议。
2. 在 `packages/lens-gateway/src/lens_gateway/core/protocol_reachability.py` 将其加入 `CHAT_PROTOCOLS`（即自动获得与已有所有对话协议双向转换的能力）。
3. 在 `packages/lens-gateway/src/lens_gateway/converters/` 新增 `spoke_<name>.py`，实现请求、响应与流式的 parse/build 函数，并在 `converters/__init__.py` 的 `_spokes()` 中注册。
4. 在 `backend/src/lens_backend/service/proxy_routes.py` 与 `backend/src/lens_backend/api/route_table.py` 添加入口路由；在 `backend/src/lens_backend/upstream_request.py` 补充上游路径与认证头构造；在 `backend/tests/` 添加请求与转换测试。

非对话协议（如 `rerank`、`jev`）不要加入 `CHAT_PROTOCOLS`，需单独补齐客户端入口、上游路径与认证、usage 解析、模型目录、协议探测与站点模型测试；`jev` 可作为直通协议的完整示例。

### 2. 新增一种外部平台渠道导入器

1. 在 `backend/src/lens_backend/models/site_import.py` 的 `ForeignSiteFormat` 中加入格式标识。
2. 在 `backend/src/lens_backend/service/admin/foreign_site_import/parsed.py` 的 `detect_foreign_format` 中添加格式特征识别函数。
3. 新建 `backend/src/lens_backend/service/admin/foreign_site_import/<platform>.py`，将外部备份解析为 `ParsedForeignSites`（输出标准 `SiteImportItem` 列表）；结构化 JSON/YAML 解析器在 `preview.py` 的 `_PARSERS` 注册，CSV 等特殊文本格式在 `build_foreign_site_import_preview` 中接入对应分支。
4. 在前端 `front/src/lib/foreignSiteFormats.ts` 的 `FOREIGN_SITE_FORMAT_LABELS` 补充展示名称（`front/src/components/settings/config-transfer/ForeignImportCard.tsx` 通过 `foreignSiteFormatLabel` 渲染格式徽标），并添加后端解析测试。

### 3. 新增一个可持久化的网关设置项

1. 在 `backend/src/lens_backend/persistence/settings_keys.py` 定义常量键，并在 `backend/src/lens_backend/persistence/editable_settings.py` 与 `backend/src/lens_backend/models/settings.py`（`RuntimeSettings`）注册类型与默认值校验。
2. 若影响路由行为，在 `backend/src/lens_backend/service/app_state.py` 的 `AppState.apply_router_settings()` 同步下发到 `GatewayRouter`；若涉及备份导入导出，核对 `backend/src/lens_backend/persistence/backup_store/` 的处理。
3. 在前端 `front/src/lib/api/settings.ts`、`front/src/components/settings/settingsDraft.ts` 与对应设置表单组件（如 `GatewayGeneralSettings.tsx` 或 `GatewaySettingsSection.tsx`）中添加 UI 控件，同步更新 [配置参考](../reference/configuration)。
