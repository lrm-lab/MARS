# MARS · 跨 Agent 的统一记忆

**Memory Across Runs and Systems**　[58 秒演示](assets/mars-coforge-v5.mp4?raw=true) · [安装](docs/install.md) · [接入 CoForge](docs/spaces.md#标准-coforge-app) · [检索原理与实验](docs/retrieval.md)

在 Pi 里确认的项目决定，换到 Codex 还能查到。团队要用这条决定时，可以在 CoForge 上把结论发布给指定小组，让获授权的 Agent 读取最新版本、核对出处。

MARS 让不同会话和工具复用同一份记忆。**同一个人可以共用记忆库，不同成员通过授权空间协作。** 个人对话留在原库，本机库和托管空间之间没有自动同步。

## 选择接入方式

| 你想做什么 | 怎么接入 | 数据存在哪里 |
| --- | --- | --- |
| 换 Agent 继续上次的工作 | [Pi 扩展和 Codex MCP](docs/local.md#接入-agents) 连接同一个本机服务 | 本机 SQLite，支持 FTS5 全文检索 |
| 不同 Agent 各有私库，另共享项目资料 | [独立 Space 服务](docs/spaces.md#space-授权-api-试用) 为每个客户端分配空间和凭证 | SQLite 目录库，每个空间独立存储 |
| 在 CoForge 里让团队复用结论 | [托管门户与标准 App](deploy/README.md) 分别授权成员和 Agent | 默认 SQLite，可选 PostgreSQL 18 |

## 快速体验

需要 Git 和 Python 3.10+，Python 自带的 SQLite 需支持 FTS5 和 trigram。基础检索无需模型。

```bash
git clone https://github.com/lrm-lab/MARS.git
cd MARS
python3 -m ledger.server
```

打开[本机经典页](http://127.0.0.1:14243/)，新建一条“客户评审会”的记忆，正文写“周四 15:00，302 会议室”。搜索“评审会”并打开原文。按 Ctrl+C 停止，数据默认保存在 `~/.local/share/memory-ledger/`。

想用打包好的工作台，可以下载 [Linux x86-64 v0.1.0](https://github.com/lrm-lab/MARS/releases/tag/v0.1.0)，按[安装说明](docs/install.md)校验后启动。主分支的新功能需要配套的服务和连接器。

## 统一记忆架构

![Pi 与 Codex 可共用本机 SQLite。CoForge 门户通过预览和确认发布小组结论，授权 Agent 显式检索。托管主库可选 SQLite 或 PostgreSQL。](assets/mars-architecture.png)

[查看矢量图](assets/mars-architecture.svg) · [记忆生命周期与交接示例](docs/handoff.md) · [本机存储](ledger/store.py) · [托管入口](deploy/hosted.py) · [PostgreSQL 实现](ledger/postgres.py)

### 一次改期，两个 Agent 如何接手

1. **个人接续**　在 Pi 中把新时间保存为长期记忆。Codex 连接同一库后，在新会话里搜索“评审会”，读回最新安排和可用的来源。
2. **小组发布**　在托管门户个人空间记录决定，选择项目组，另写要分享的标题和结论，预览受众并确认。小组得到独立版本。只改个人记录，已发布的时间不会跟着变。
3. **团队复用**　组主分别授予日程助手和通知助手 App 只读权限。它们用 `spaces.list` 选空间，`memory.search` 找结论，`memory.read` 带版本复核。再次改期后，旧版本引用返回 409，助手应重新检索。

标准 App 默认提供上述三项只读操作。预发布环境还可单独试用[小组图谱](deploy/staging/graph.md)和[专用 Agent 的私有记忆工具](deploy/staging/private-trial.md)。

### 托管版如何选择数据库

仅在 `MARS_MODE=hosted` 下显式设置 `MARS_STORAGE=postgres` 才启用 PostgreSQL。目录、授权和各空间记录都由 PostgreSQL 保存。按小组开启模型检索后，SQLite 还会保存可重建的已发布结论索引。

已有托管库需先停写、备份、离线导入并核验。切换后如有新写入，回退前须反向导出并验证新副本。详见[迁移与回滚](deploy/postgres.md)。启用 PostgreSQL 不会迁移本机个人库。

## 继续阅读

| 主题 | 文档 |
| --- | --- |
| 安装与验收 | [Linux 安装和卸载](docs/install.md) · [单机双客户端验收](LOCAL_TRIAL.md) · [构建发行包](release/README.md) |
| 个人使用 | [模型与文件引用](docs/local.md) · [更正、撤回和历史版本](docs/local.md#更正与撤回) · [Agent 私库管理](PRIVATE_OWNER.md) |
| 个人设备 | [Pi、Codex 配对与单端撤销](docs/spaces.md#用-pi-和-codex-只读自己的云端个人记忆) · 托管试验默认关闭 |
| 协作与开发 | [Space API 和 MCP](docs/spaces.md) · [发布与引用](docs/spaces.md#把个人结论发布到协作小组) · [测试说明](docs/testing.md) |
| 运维与试验 | [托管部署](deploy/README.md) · [预发布环境](deploy/staging/README.md) · [PostgreSQL 验证](deploy/postgres.md#isolated-verification) |
| 检索与评测 | [六路检索与互补证据选择（CES）](docs/retrieval.md) · [实验复现](experiments/README.md) · [论文草稿](papers/ces/README.md) |
