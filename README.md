<p align="center">
  <img src="./front/public/logo.svg" alt="Lens" width="84" height="84">
</p>

<h1 align="center">Lens</h1>

<p align="center"><strong>面向自托管场景的多协议 LLM 网关与可视化控制台。</strong></p>

<p align="center">
  <a href="https://github.com/dyedd/lens/releases"><img src="https://img.shields.io/github/v/release/dyedd/lens" alt="最新版本"></a>
  <a href="https://pypi.org/project/lens-gateway/"><img src="https://img.shields.io/pypi/v/lens-gateway" alt="PyPI 版本"></a>
  <a href="./LICENSE"><img src="https://img.shields.io/github/license/dyedd/lens" alt="MIT 许可证"></a>
  <a href="https://github.com/dyedd/lens/stargazers"><img src="https://img.shields.io/github/stars/dyedd/lens?style=flat" alt="GitHub stars"></a>
</p>

<p align="center">
  <a href="./README_EN.md">English</a> · <a href="https://dyedd.github.io/lens/">完整文档</a> · <a href="#快速开始">快速开始</a> · <a href="./docs/development/architecture.md">系统架构</a>
</p>

Lens 把上游站点、API Key、模型目录、路由策略、协议转换、隐私规则和费用统计集中到一个控制面。客户端只需要配置 Lens 地址、网关密钥和模型组名称。

## 核心能力

- 多协议接入与转换，支持 OpenAI Chat / Responses / Embeddings / Images、Anthropic Messages、Gemini、Rerank 与 Jev（TypeSafe System One）直通。
- 模型组、故障转移、健康评分、熔断冷却和多模态备用组。
- 站点、凭据、Header、参数覆盖，以及 Metapi、Sub2API、ccLoad、All API Hub、Octopus 和 CLIProxyAPI 迁移。
- 请求日志、上游尝试链、三维上游归属识别（中转网关、后端服务与推理引擎）、用量统计、费用核算和本地隐私规则。

## 页面预览

<table>
  <tr>
    <th width="50%">用量与归因概览</th>
    <th width="50%">请求日志与上游尝试链</th>
  </tr>
  <tr>
    <td align="center" valign="middle"><img src="./docs/public/images/overview.png" alt="用量与归因概览" width="100%"></td>
    <td align="center" valign="middle"><img src="./docs/public/images/request-logs.png" alt="请求日志与上游尝试链" width="100%"></td>
  </tr>
  <tr>
    <th width="50%">渠道与凭证管理</th>
    <th width="50%">模型组与路由策略</th>
  </tr>
  <tr>
    <td align="center" valign="middle"><img src="./docs/public/images/channels.png" alt="渠道与凭证管理" width="100%"></td>
    <td align="center" valign="middle"><img src="./docs/public/images/model-groups.png" alt="模型组与路由策略" width="100%"></td>
  </tr>
</table>

## 快速开始

在已安装 Docker 与 Docker Compose 的 Linux 或 macOS 主机上运行：

```bash
mkdir lens && cd lens
curl -fsSLO https://raw.githubusercontent.com/dyedd/lens/main/scripts/docker/deploy.sh
sh deploy.sh
docker compose pull && docker compose up -d
docker compose exec app cat /app/data/admin-password
```

打开 `http://127.0.0.1:3000`，使用账号 `admin` 和生成的密码登录。首次登录后，请在 **设置 → 常规** 修改密码并删除初始密码文件。

详细的 1Panel、PostgreSQL、Windows、升级和安全配置，请阅读[快速开始指南](./docs/guide/quick-start.md)。

## Python 包（lens-gateway）

仅需在 Python 项目中使用协议转换、上游请求构造、上游归属识别、模型目录解析、用量提取、路由与故障转移、健康评分、冷却、隐私脱敏/流式还原和上游规则时，可直接安装独立网关引擎 [lens-gateway](https://pypi.org/project/lens-gateway/)（要求 Python 3.14+）：

```bash
pip install lens-gateway
```

导入名为 `lens_gateway`。详细协议支持列表、模块说明和调用示例见 [`packages/lens-gateway/README.md`](./packages/lens-gateway/README.md)。

## 文档

- [快速开始与升级](./docs/guide/quick-start.md)
- [接入站点与模型](./docs/guide/sites.md)
- [管理模型组](./docs/guide/model-groups.md)
- [客户端接入](./docs/guide/clients.md)
- [监控、隐私与排错](./docs/guide/monitoring.md)
- [设置、备份与迁移](./docs/guide/maintenance.md)
- [系统设计与架构](./docs/development/architecture.md)
- [本地开发环境](./docs/development/setup.md)
- [核心工作流与发布](./docs/development/workflow.md)
- [源码结构与扩展指南](./docs/development/source-guide.md)

## 仓库结构

- `packages/lens-gateway/` 是纯网关引擎，发行名为 `lens-gateway`，不包含数据库、迁移和 CLI 依赖。
- `backend/` 是演示后端，包含持久化、Alembic 迁移和 `lens` CLI。
- `front/` 是 React 控制台。
- `docs/` 是 VitePress 文档站。

技术栈包括 Python 3.14+、FastAPI、SQLAlchemy、SQLite / PostgreSQL、React 19、TypeScript 和 Vite。

## 致谢

感谢 [octopus](https://github.com/bestruirui/octopus)、[metapi](https://github.com/cita-777/metapi)、[ccLoad](https://github.com/caidaoli/ccLoad)、[DEEIX-Chat](https://github.com/DEEIX-AI/DEEIX-Chat) 和 [Linux DO 社区](https://linux.do/) 提供的灵感与生态支持。

## 许可

基于 [MIT License](./LICENSE) 开源。
