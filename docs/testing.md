# 测试与验收

[返回 MARS 首页](../README.md)

## 验证

[自动检查](../.github/workflows/ci.yml) 在拉取请求更新、推送到 `main` 或手动触发时运行。先验证未安装可选依赖的本地记忆，再验证 CoForge 身份、迁移与回滚、空间隔离、撤权和跨客户端交接。Chromium 会检查同版本冲突保留原记录和新版导入。Pi 和 Codex 使用临时目录及本地模拟推理服务。检查不使用生产凭证，不部署服务。WorkBuddy 真机和真实 CoForge 部署需单独验收。

```bash
python3 -m compileall -q ledger connectors tests
python3 tests/storage_smoke.py
python3 tests/knowledge_smoke.py
python3 tests/timeline_smoke.py
python3 tests/background_smoke.py
python3 tests/scoped_smoke.py
python3 tests/private_records_smoke.py
python3 tests/retrieval_fill_smoke.py
python3 tests/scoped_mcp_smoke.py
python3 tests/scoped_http_mcp_smoke.py
python3 tests/coforge_sync_smoke.py
python3 tests/team_workflow_benchmark.py
python3 tests/connectors_smoke.py
python3 tests/scoped_native_smoke.py
node --check web/app.js
```

连接器测试在临时目录使用真实 Pi 和 Codex CLI，双向验证启动上下文、自动提炼、检索与读取来源。推理使用确定性的本机测试端点。浏览器端测试由 `tests/web_smoke.mjs` 执行，需要 Playwright 和 Chromium。可以用 `LEDGER_PLAYWRIGHT` 指定 Playwright 安装目录，用 `LEDGER_CHROMIUM` 指定 Chromium 可执行文件，用 `LEDGER_TEST_HOST` 验证内网监听和浏览器登录。

接口行为参考 [Pi 扩展文档](https://docs.pi.dev/latest/extensions) 和 [Codex Hook 文档](https://learn.chatgpt.com/docs/hooks)。

在虚拟环境中验证 CoForge 集成。测试在本地签发临时密钥，迁移测试使用模拟 Computer，无需安装真实 App。

```bash
python3 -m pip install -r requirements-coforge.txt
python3 tests/coforge_identity_smoke.py
python3 tests/coforge_login_smoke.py
python3 tests/coforge_access_sync_smoke.py
python3 tests/coforge_transfer_smoke.py
```

## 托管数据库

按[隔离验证说明](../deploy/postgres.md#isolated-verification)准备镜像和依赖。`bash deploy/check-postgres.sh mars-hosted:local` 使用临时 PostgreSQL 18 实例，覆盖数据库切换、回退、并发确认和托管读取。
