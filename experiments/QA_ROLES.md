# 预发十题四角色运行说明

仅限受控预发合成空间。未获得专用身份、独立进程和部署证明时停止。禁止指向现役账号、个人模型目录、真人浏览器或已有小组。

## 三类依赖

1. **安装和绑定**。在同版 #181 服务与 #182 执行端安装本目录。需要 Python 3.11+、Node、Pi 0.87.1、Playwright、Chromium 和受托管 CoForge CLI。按服务的 QA 配置一次性绑定专用工作区、独立命名空间、四个不同主体、批次数、时限和回收期限。给三个 Agent 绑定指定 App，给 A、B 各自提供纯测试模型目录。个人用户只在事后按权限打开结果。
2. **待接代码**。仓库已实现四角色内部命令。仍需把平台选定的正式运行接口接到四个固定 launcher，提供复查登录步骤和部署证明。没有这些适配时，不能只填四个 ID 开跑。
3. **平台提供**。需要在指定测试 Agent 内执行固定程序的隔离能力、可验证的实时部署版本与角色就绪状态、专用测试用户的已授权普通登录浏览器。CLI 0.1.50 对应 cd70bd577 的 agent bridge 负责唤醒，未核到能直接启动指定受限回合并返回逐步事件的接口。外部 Agent 的 App 列表不证明签发权限。不得通过切换当前 Agent 身份代替。

## 最少部署步骤

1. 平台配置以上角色。每个 launcher 只收一条 stdin JSON，只出一条 stdout JSON，不接收任意命令。调度端只提供系统 PATH，工作目录为 /。由平台在所属角色的独立环境内执行下列固定命令，分别使用 writer、reader、observer、reviewer 的绑定文件。不得把角色的工作目录、进程、登录信息或验收报告目录共享给其他角色。

```sh
exec python3 /deploy/MARS/experiments/qa_role.py --binding /run/mars-test/writer.json
```

2. 部署方只读挂载绑定 JSON 和实时部署 JSON，不用符号链接，不允许组或其他用户写入。二者均含 environment=staging、workspace、app、origin（HTTPS 源）、commit（实际服务 40 位 Git 提交）、expires（Unix 秒，覆盖回收期）。不放凭据。下列字段由部署方独立提供，不能复制请求值作证明。

|文件|附加字段|
|---|---|
|实时部署|synthetic_only=true，roles 和 ready 分别为四个角色名到 UUID 和授权就绪布尔值的映射，provider 为模型渠道，models 为 writer、reader 到模型名的映射。ready 必须来自实际绑定检查，不能仅以清单可见代替。|
|每个角色绑定|web_build、image_digest、role、identity、enabled=true、dedicated_test_role=true、deployment（实时部署 JSON 绝对路径）。|
|写、读绑定|各自的 provider、model、model_home。后者为专用绝对路径，只装获准模型，不含个人记忆、扩展或其他角色配置。|
|观察绑定|playwright 为 Node 模块绝对路径，chromium 为浏览器可执行文件绝对路径。|
|复查绑定|与观察角色一样提供 playwright、chromium。test_browser 仅指向部署方受控的专用登录模块。|

调度配置及角色绑定各自固定期望的 web_build（9 至 40 位小写十六进制）和 image_digest（sha256 加冒号与 64 位小写十六进制）。调度配置还须指定 workspace 和 deployment。部署方另在 deployment 中提供实测 web_build、health_status 数值 200、运行中的 MARS image_digest 和 revision（40 位提交，与 commit 一致），以及 authorized（角色名到明确授权布尔值）。与 ready 分别核验。expires 是整数 Unix 秒。部署方负责校验镜像与 revision 的对应关系、实际授权和证明来源，不能用静态配置自证。四个启动器均回传含角色映射摘要 roles_sha256 的版本回执，按角色名排序后使用 Python json.dumps 默认格式编码并计算 SHA-256。实时文件须独立只读挂载，在四角色预检及每题开始前保持同一份有效证据。证据变更须重新预检。调度器只接受固定启动器回执，无法自行验证平台签发。

部署模块导出异步 loginDedicatedReviewer(page, origin)，在传入的临时页面上完成专用合成用户的正常登录，不返回浏览器、身份声明或登录资料。登录阶段限 10 秒。qa_reviewer.cjs 创建独立 Chromium 和空上下文，根据 /coforge/session 实际 user.sub 与 workspace_id 判定登录，再访问指定结果页面，退出时请求 /coforge/logout、关闭上下文和进程。失败不复用。人工查看者仍用本人原入口，自动浏览器不使用人工账号。旧 openDedicatedReviewer 接口不再作为登录证明。退出未确认时须复核测试服务登录状态。

CLI 0.1.50 的 proc start 为当前 Agent 建后台进程，并清除临时启动授权。agent bridge 只交付唤醒线索。未确认能从调度端 PATH 环境直接进入三个指定的受管身份。仍需平台固定执行入口，将 stdin 交到各自 daemon-managed 环境并传回 stdout、退出码与超时结果。各自须通过服务端 whoami 和 App 校验，不能用消息回贴替代。缺少入口或登录时只报未验。旧批次恢复在新证据核验之前执行，保持原配置及有效绑定，qa.close 和 qa.status 不要求新开批证明。若无法完成旧页面或撤权复核，保留未确认状态。

3. 按 [MARS_TEN.md](MARS_TEN.md) 写调度侧 roles.json，指定上述 launcher 绝对路径，目录须全新。预留关窗时间。获批后运行第一条，恢复用第二条，仅关窗用第三条。

```sh
python3 experiments/mars_ten.py staging --run /private/mars/round01 --config /approved/roles.json
python3 experiments/mars_ten.py staging --run /private/mars/round01 --config /approved/roles.json --resume
python3 experiments/mars_ten.py staging --run /private/mars/round01 --config /approved/roles.json --resume --close-only
```

## 输入输出和失败处理

公共字段及回执见 MARS_TEN.md。请求中的 identity、commit 只用于比对。三个 Agent 每次核服务端确认的 whoami、工作区、App 动作和服务地址。复查角色由提供器核本人。模型使用新 Pi 进程，禁用会话、内置工具和自动加载。它只返回正文和请求字段，宿主负责 App 分发与固定参数，按 Pi 调用编号核对工具结果和文字顺序。

|角色|允许的输入与输出|
|---|---|
|writer|控制端按批次开关和查状态。模型仅 mars_publish，在既定批次内新增标题正文、更正并注明理由或撤回。幂等键和版本来自调度端。输出真实调用结果和文字。|
|reader|只收独立问题和空间。仅 mars_search(q)、mars_read(id)，输出命中、原文和文字。控制端可在同一测试范围核旧版与撤权。|
|observer|按批次请求 qa.page 的 JSON 和 HTML。HTML 走官方 app token --exec 子进程，短期授权只用于精确页面，无重定向。返回刷新后的 DOM 行。|
|reviewer|仅普通登录结果 URL。返回身份、刷新后只读行或拒绝。|

新运行按复查、观察、读、写依次预检。未就绪退出 2，summary.json 标明对应角色和 not_run。存在未结批次时先恢复。模型停用后，只要绑定仍有效且服务保留 qa.close、qa.status，可继续请求关闭和查状态。若关窗后无法再实测拒绝，仍报 3，不将动作消失算作拒绝证据。

## 预检后的授权变化

每个回合、动作和页面请求重新读取部署证明。即使预检通过，当前角色仍须同时满足 ready 和 authorized 均为布尔值 true。整项缺失、缺角色、显式撤权或类型错误均在执行前停止。仅原写端的 qa.close 与 qa.status 可以在缺少该授权时继续恢复。有效绑定、未过期的部署证明、服务端确认的受管身份、工作区和对应动作校验仍然必需。

关闭并读到零授权后，若无法验证旧写入、读取、观察或复查页面，保留对应 not_run 和关窗报告，不生成 closed.json。调度器报告 cleanup_unverified，退出 3。待核验条件恢复后使用原配置执行 --resume --close-only。

## 离线复验

在只允许回环的独立测试环境中，使用空 HOME 并预装上述工具，确保 Node 可解析 playwright，禁止挂载个人数据。第二条仅用合成登录表单核浏览器生命周期。第三条使用仓库测试服务、合成签名与脚本推理，不验证平台调度、正式签发或真实模型。

```sh
(cd experiments && python3 -m unittest -v test_qa_role test_mars_ten)
MARS_TEST_LOOPBACK=1 node experiments/test_qa_reviewer.cjs
PYTHONPATH="$PWD:$PWD/tests:$PWD/experiments" MARS_TEST_LOOPBACK=1 python3 experiments/qa_loopback.py
```
