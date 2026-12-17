# 个人设备只读接入

本功能默认关闭。经批准的托管实例在 hosted.yaml 之后追加 personal-clients.yaml，设置 `MARS_PERSONAL_CLIENTS=enabled`，并向 Compose 提供必填变量 `MARS_PERSONAL_ACCOUNTS`。其值为 1 至 8 对获准合成身份，格式为 `工作区UUID:用户UUID`，多对用英文逗号分隔。只支持预发域名、签发方和客户端。禁止填现有用户或通配符。未列入的身份不能申请设备或更正，旧设备请求也会重新核对名单。不需要小组只读、图谱、私库试验、模型开关或新增数据库表。个人设备连接和网页更正不增加 App 动作。撤掉该配置会停用签发、读取及网页更正，已有授权仍保存在库内。需要永久停用时请在本人网页按设备撤销，关闭再开启不会自动清理授权。

## 身份和范围

- 沿用 CoForge OIDC 浏览器登录。服务端按签发方、当前工作区、用户和指定个人空间核对所有权。签发及更正均要求当前浏览器带上与会话一致的 X-MARS-Workspace 和 X-MARS-Member。Agent 令牌不能代替用户登录。
- 设备本地生成独立随机凭证。配对码包含空间 ID 和凭证指纹，网页确认时沿用个人空间 clients 接口，以 personal 角色登记。浏览器不会收到设备凭证。配对码本身不能读取记忆，禁止批准他人发来的码。配对码未设自动失效时间，撤销后再人工批准原码会重新授权原设备。设备身份按凭证区分，没有硬件绑定。
- 设备只可 GET /v1/personal/{space}/entries 及该路径下的 /{id}。按 q、limit、offset 搜索，使用原记录 ID 和 version。仅限有 scoped_creates 收据、来源为空的手写记忆。查询前后复核授权及内容变化。撤权返回 403，已撤回记录精确读返回 404。默认关闭时路径返回 404。
- 浏览器创建仍用 request_id 去重。POST /coforge/personal-spaces/{space}/entries/{id} 支持 correct 或 withdraw，携带 expected_version 及 reason，更正另需正文。网页按 Unicode 码点提交原文长度，长文改短时校验原长度及版本。网页提供更正入口，撤回可通过浏览器会话接口测试。历史版本保留，设备无权读取。小组发布副本独立。
- 连接器使用独立的 profile 和凭证文件。撤权针对整个凭证，包括其副本。注册与撤权不改变 CoForge 原生记忆来源或 Pi、Codex 默认配置。实际操作见 [接入步骤](../../docs/spaces.md#用-pi-和-codex-只读自己的云端个人记忆)。

## 隔离验证

在仓库根目录使用项目 CI 依赖。浏览器测试依赖 Chromium、LEDGER_PLAYWRIGHT 模块路径、临时 Pi 与 Codex，模拟身份及模型服务。SQLite 和 PostgreSQL 托管契约共用 personal_devices_smoke.py。PostgreSQL 由项目现有隔离 CI 测试运行。

```bash
set -e
bash deploy/staging/check.sh
bash deploy/build-web.sh
python3 tests/personal_devices_smoke.py
python3 tests/personal_devices_browser.py
```
