# 单人私信委托的本地 HTTP 候选

默认关闭。原有 catalog.dm_receiver 测试桩只允许回环监听。托管候选另用限时配置，复用网页登录的 App 认证。以下为本地复验说明，尚未部署。

## 托管候选

仅供另行获准的合成单人私信窗口。以预发 hosted.yaml 和 personal-clients.yaml 为前提，单独的 delegated-dm.yaml 才会设置 MARS_DELEGATED_DM=enabled 并挂载只读文件 /run/secrets/mars_delegated_dm。不得与旧 private-trial.yaml 混用。只选专用合成账号和空白个人空间，批准范围包含该空间现有直接记录的读写和撤回。设备白名单另有独立影响，必须同时核实授权。

文件只接受一个 JSON 对象。workspace、agent、owner、conversation、space 均为小写规范 UUID，分别对应工作区、Agent、用户、单人私信和已有个人空间。expires_at 为 Unix 秒整数，最远 24 小时。签发源、App 和站点固定为预发配置。owner 必须是登录用户 sub，匹配委托 act.sub 以及 MARS_PERSONAL_ACCOUNTS 中的工作区和用户。每次访问另查浏览器个人空间归属。禁止从请求正文、普通 Agent 凭据或团队授权推断发言人。绑定不放入仓库或回执。

窗口内公开清单附加 personal.search、personal.read、personal.remember、personal.revise 四个动作。清单不含绑定，能看到动作不代表有访问权。coforge app invoke <app-key> --list-actions 可重新读取。到期清单恢复基础动作，旧委托调用拒绝。移除覆盖配置并重建服务后私库路径返回 404。配置只在启动加载，编辑文件不会即时撤权。提前终止应撤销平台授权并核验状态，按批准流程停用覆盖配置。已配对设备独立撤销。此候选不提供自助绑定界面。

用 python3 -B tests/hosted_dm_smoke.py -v 验证托管启动、清单、失效、归属和事务回滚。测试仅监听回环，使用合成身份和临时库。

## 复跑

在仓库根目录使用 requirements-coforge.txt。测试创建独立临时库、签名密钥、模拟网页登录和仅本机监听的状态桩。回执含合成正文和随机 ID，在本地测试之外不要开启输出。

```bash
MARS_DM_EVENTS=1 python3 -B tests/delegated_dm_smoke.py > dm.jsonl
```

SQLite 与 PostgreSQL 使用同一组断言。后者由 tests/postgres_hosted.py 在隔离数据库运行。Pi、Codex 标签表示独立配对的个人设备 HTTP 身份。测试不调用真实客户端、模型或用户私库。

## 接口

仅本地组装时设置 catalog.dm_receiver 为 LocalReceiver(bindings, port)。服务端预先批准的绑定把 (签发方、工作区、Agent、用户、私信 ID) 映射到一个已有个人空间。另需启用对应 personal_accounts 并验证空间当前归属。请求不能指定目标账号或空间。该绑定代表本次合成验收授予的读写权限。

| 方法 | 路径 | 输入和范围 |
| --- | --- | --- |
| GET | /coforge/actions/personal/entries | q、limit、offset，当前可见记录 |
| GET | /coforge/actions/personal/entries/{id} | 当前正文，不支持历史 |
| POST | /coforge/actions/personal/entries | title、body 和 Idempotency-Key 请求头，同一绑定下重试沿用 ID |
| POST | /coforge/actions/personal/entries/{id} | action 为 correct 或 withdraw，沿用 expected_version、reason 和全文更正规则 |

复用原 ES256 验签，限定 act.sub、单人 dm、human_message、v1 和非空 jti、context_id。线程、群聊、任务、普通 Agent 身份均不能走此路径。本机桩仅接收 POST /api/oidc/agent-token/status 的 jti 与 context_id。每次查读先核状态，取数后再核并比对快照。写入在事务提交前复核，复核拒绝或异常触发回滚。拒绝返回 403，状态服务异常返回 503。跨账号 ID 在本人范围内不可见，返回 404。

新增记录使用独立来源 coforge-dm，网页显示创建来源，更正保留原来源并在版本记录注明更正客户端。个人设备只读有创建回执的当前直接记录及委托记录，排除试验来源。不会复制私信对话、自动发布或修改既有小组副本。

## 对齐 Wave 4 的状态接口

本地接收端可选用 LocalReceiver(bindings, login=login)。login 必须是与当前 catalog 共用同一验签器的 BrowserLogin。仅向其 HTTPS 签发源的固定 /api/oidc/agent-token/status 路径发送 App Basic 认证与 jti、context_id。不得与本机桩端口同时指定。调用不跟随重定向。401、重定向或网络错误返回 503。单次套接字超时仍为 1 秒。Web 对上下文的有效性作答，令牌时效和签名由接收端独立核对。

测试使用合成身份和替代传输。真实运行时发现、签发和调用待验证。请勿把真实 App 认证材料传给本机模拟服务。

## 联合验收仍待办

真实环境的签发与混合来源回落、状态请求的服务认证、用户授权和撤销绑定入口、实际工具发现与投递、跨进程撤权传播均需联合核实。签名和状态检查之间、末次检查与响应或提交之间不具备分布式原子性。当前事务内有一次本地状态请求，接入实际服务前还需验证锁等待、超时和并发预算。

## PostgreSQL 写事务复核

写入前的归属检查使用短连接。提交前的复核复用当前空间事务，将 search_path 临时切换到目录，核对归属后切回原空间。失败时回滚整个写事务，不在持有空间锁时从池里再借一个连接。SQLite 的目录与记录是两个文件，沿用独立读取。

tests/postgres_hosted.py 覆盖单连接池创建、重试和更正，双连接池两个独立空间同步写入，写入间隙目录归属变更，以及单连接下活动状态拒绝和 HTTP 超时后的回滚与恢复。状态桩仍有一次事务内等待。
