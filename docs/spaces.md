# 空间授权与 CoForge 接入

[返回 MARS 首页](../README.md)

[独立 Space 服务](#space-授权-api-试用)面向本地客户端和 MCP。[托管容器](../deploy/README.md)提供门户与标准 App，不开放原始 Space 写入、通用 MCP 或旧版任务召回接口。启用 PostgreSQL 仅改变托管主库。

## 标准 CoForge App

人通过 CoForge 登录 MARS，在个人空间新建私人笔记。展开笔记，选择「向小组发布结论」，另写标题和正文，核对可见成员后确认发布。小组所有者在「小组成员」中选择「Agent · App 只读」，填写同一工作区的 Agent ID。旧的任务召回授权不会自动变成 App 直读权限，两者分别管理。

Agent 用 `spaces.list` 查看获授权的空间，再为 `memory.search` 和 `memory.read` 指定 `space`。协作小组仅返回已发布结论及其小组 ID、结论 ID 和版本，不返回私人笔记和来源标识。移除 App 授权后，后续请求立即失去该组访问权。安装不改变原生记忆设置。[注册与双组验收步骤](../deploy/README.md#register-and-verify-the-read-only-app)

## 托管用户通过 CoForge 登录

容器部署遵循[托管指南](../deploy/README.md)，登录后默认进入 `/app/`。下段的 `serve` 参数和旧版静态资源只适用于独立服务。

注册 CoForge App 时使用 `<app-origin>/coforge/login/callback` 作为回调，并授权 `openid profile identity`。有受信 HTTPS 入口时，给同一个 `serve` 命令再加 `--coforge-client-secret-file`，用该文件提供 App 的客户端密钥。对浏览器公开托管登录页 `/`、`/coforge/portal.css`、`/coforge/portal.js`、`/coforge/login`、`/coforge/login/callback`、`/coforge/session` 和 `/coforge/logout`。

独立服务的浏览器授权使用 PKCE。服务验证 CoForge ID token 后，从 CoForge UserInfo 取得当前用户和工作区。会话凭证保存在服务进程内，正常情况最多一小时，服务重启后重新登录。受保护请求重新检查 CoForge 的工作区授权。Agent App 和本地连接器各自使用对应的凭证。

在独立服务中，登录后可在个人空间页面为 Pi 和 Codex 各建一个空间，也可在同一空间为两个客户端分别生成凭证。权限可以设置为只读或读写。每枚凭证只显示一次，请存入对应客户端的本机私有 token 文件。独立凭证可分别撤销。个人空间的目录和网页检索按登录的 CoForge 发行方、工作区及用户隔离；客户端凭证独立于浏览器会话，退出后仍有效，直到撤销。通过 HTTPS 入口把 `/coforge/personal-spaces` 和其子路径一起转发给 MARS。

**真人申请加入小组（接口）。** 同一工作区的受邀者登录后，可用自己的身份向指定协作小组申请。链接仅用于预填，提交申请不会授权。以下请求都要带当前登录人的 `X-MARS-Workspace` 和 `X-MARS-Member`，写操作要求同源。服务端根据登录资料确定工作区、姓名和成员 ID。下表路径相对于 `/coforge/personal-spaces/{space}/applications`。

| 操作者 | 请求 | 结果 |
| --- | --- | --- |
| 申请人 | POST 本路径，正文为 `{"role":"read"}` 或 `{"role":"write"}` | 返回申请 ID、目标组 ID 和角色。重复提交替换上次申请 |
| 组主 | GET 本路径 | 查看本组有效申请。确认工作区、组、姓名、成员 ID 和角色，遇到同名以 ID 区分 |
| 组主 | POST `/{request}`，正文为 `{"action":"approve","member":"成员 ID","role":"read"}` | 只允许原申请的成员和角色。使用 `reject` 拒绝。申请已更改或过期时返回 409，请刷新后重新审核 |

申请七天后失效，过期记录在下次提交申请时清理。直接调整同一真人的成员权限会使待审申请失效。申请仅适用于真人，普通 Agent 和 App 读者仍由组主分别管理。当前接口没有验证 Agent 的所有者，不能用于开启默认团队来源。


从 CoForge 的「记忆 → 空间」打开 MARS 时，网页会提示已有登录会话是否与来源工作区一致。遇到工作区不符，可退出 MARS 后重新选择工作区登录。

选择「新建空间」后，可以创建个人空间或协作小组。小组所有者可在「小组成员」使用对方 MARS「账号信息」中的 CoForge 用户 ID 添加成员，并在成员列表修改只读或读写权限。对方登录同一工作区即可看到空间，并可为自己的客户端生成对应权限的凭证。降为只读时撤销该用户的读写凭证，移除协作者时撤销其在这个空间取得的全部连接凭证。

## 用 Pi 和 Codex 只读自己的云端个人记忆

需要含本功能的源码及已开放个人设备连接的托管服务。Linux v0.1.0 未包含此入口。登录 MARS 网页，选择本人工作区和个人空间，打开「客户端」。若未出现「连接个人设备」，请核对服务端开关。个人设备只能搜索和读取这个空间直接保存的当前记忆，不能写入、读取历史、查看试验 Agent 私有记录或访问小组。原生记忆和本地数据库保持原样。

1. 每台设备在各自的 MARS 源码根目录运行网页给出的命令。下例中 `ORIGIN` 为该网页 HTTPS 源站，`SPACE` 为该个人空间 UUID，`DEVICE` 指向全新的个人目录。Pi 和 Codex 分别执行一次，使用不同目录。
2. 将命令输出的配对码粘贴到当前空间「客户端」，填写设备名，核对用户、工作区、空间和配对码末尾，再确认。**只批准自己刚在该设备生成的配对码。** 这会允许持有该目录的人读取本空间现有及今后直接保存的个人记忆。不要分享或同步设备目录。
3. Pi 使用下方的临时启动方式。Codex 使用独立的 MCP 名称，只需注册一次。已有同名配置时换新名称。两端均使用 `personal` 作为空间别名。

```bash
# 各端单独设置 ORIGIN、SPACE，并分别选择 pi 或 codex 子目录
DEVICE="$HOME/.config/mars/pi"
python3 connectors/scoped_mcp.py --pair "$ORIGIN" "$SPACE" "$DEVICE"
# 浏览器确认后，在 Pi 设备运行
MARS_PROFILE="$DEVICE/profile.json" pi -e "$PWD/connectors/pi-scoped.ts"
# 在 Codex 设备用该端已配对的 DEVICE 运行
codex mcp add mars-personal -- python3 "$PWD/connectors/scoped_mcp.py" --profile "$DEVICE/profile.json"
```

**验收**　在网页新建个人记忆，分别让两端用 `mars_search` 查标题，再用 `mars_read` 读同一 ID。网页选择「更正个人记忆」保存新正文，设备重新查询应保留 ID 且版本加一。旧版本提交返回 409，需重新读取。更正不修改已发布副本。到「客户端」按授权 ID 断开 Pi，Pi 的新请求应拒绝，Codex 保持可读。撤权无法清除已读进客户端的内容。

[服务端开关和测试](../deploy/staging/personal-clients.md)

## 小组设备配对

托管端需要启用 CoForge 登录和 `MARS_PUBLISHED_CLIENTS=enabled`。组主、有读权或写权的人员可为自己的设备配对。所有设备仅能读取本组现有和今后发布的结论。Agent 的 App 读权和个人空间设备各自独立。

### 让本机 Agent 发起

1. 在目标组打开「客户端 → 连接独立 Pi 或 Codex」，点「复制接入指令」，把指令给目标机上的独立 Agent。目标机需有已登录 MARS 的桌面浏览器，并允许 Agent 启动本机命令。请只使用可信的 MARS 站点。
2. Agent 检查 `~/.local/bin/mars --help` 中的 `--browser`。缺少时先按[安装说明](install.md)核对来源、版本与校验和，再安装获准的兼容包。正式版 0.1.0 不含此功能。没有兼容包时停止。Agent 自行执行 `~/.local/bin/mars pair-published ORIGIN GROUP --browser Pi` 或将末尾换成 `Codex`。
3. 本机浏览器将打开确认页。请只确认自己刚发起的请求，核对设备、登录人、工作区和组 ID，再点「确认只读连接」。无需另开终端或转发配对码。每台设备单独确认。
4. 确认后，连接器自动保存配置，并用新配置搜索和读取一条发布，核对组、ID 和版本。空组返回 `empty`，不计作正文读取。若保存后读取失败，终端返回 `failed`，先在「客户端」检查现有授权。

配对码通过本机一次性回环页面交给浏览器，门户在路由和登录前清除地址中的片段。请勿发送链接、配对码或设备目录。浏览器不传来源、未登录、页面刷新或配对过期时，需在登录后重新发起。取消不会授权，Agent 可以终止等待进程，否则最多等待十分钟。没有可用桌面浏览器时，自动流程不会改为在工具输出中显示配对码。

### 手动配对和再次使用

需要手动配对时由本人展开「手动配对」，在本机执行不带 `--browser` 的命令。将配对码贴回当前组，填写设备名，核对身份、组和码尾再确认。不要让 Agent 运行手动模式。

默认创建 `~/.config/mars/group-<随机编号>/`，也可在命令末尾加 `--directory 新目录`。已有目录不会被覆盖。目录权限为 0700，配置与设备密钥文件权限为 0600。请勿同步、分享或上传此目录。

将下方路径换成该设备返回的 `profile` 路径，按客户端选一行。命令只为新进程加载此组，不修改日常 Pi 或 Codex 配置，也不清除原有扩展或工具。让客户端在 `project` 中搜索一条已发布的结论并读回，核对组 ID、条目 ID 和版本。

```bash
~/.local/bin/mars pi --published-profile "/本机路径/profile.json"
~/.local/bin/mars codex --published-profile "/本机路径/profile.json"
```

手动配对时，取消确认可在有效期内继续核对。同一账号、同一设备名称重复确认有效码只产生一项授权。过期或服务重启后应重新运行命令。若中断、保存失败或未看到成功回执，请先检查「客户端」并断开未使用的授权，再用新码配对。按授权 ID 断开后该端后续请求会被拒绝，旧码不会恢复访问。撤权无法收回已读内容。关闭功能前请先逐端撤权，关闭开关会暂停访问并保留授权记录。

## 把个人结论发布到协作小组

从个人空间选择一条记忆，选定有写权限的小组，另填标题和结论。预览会列出小组所有者、人员和 Agent。确认前不会写入小组。小组只收到填写的内容，原始标题、对话和来源标识留在个人空间。请检查手写内容中是否包含敏感信息。小组里今后加入的成员也能看到已发布的记录，撤权不能收回已交付的内容。

再次从同一条个人记忆发布到同一小组会更新原记录。检索返回最新版本。预览后若成员、权限、原文或已发布版本发生变化，请重新预览。重启服务也会使未提交的预览失效。托管空间请在登录后的门户管理客户端，命令行签发仅用于独立空间。升级前应先检查既有托管空间是否有命令行签发的凭证并改用门户凭证。

标准 App 只支持显式选择空间后检索。应用令牌能证明当前 Agent 的身份，无法证明任务发起人、执行者、所有接收人及改派版本。托管端不提供旧的自动任务摘要接口，也不接受调用方自报受众。只有通用平台能提供可信上下文并支持返回前复核，才可重新评估自动召回。旧的签名接口仅保留在非托管的兼容服务中。

`memory.search` 和 `memory.read` 的 `citation` 包含来源、空间、条目 ID、版本和需要重新授权的 API 链接。引用只是历史证据。核对时给 `memory.read` 同时传入 `space`、`id` 和 `revision`。过期返回 409，已撤权或已撤回的引用不给正文。已知冲突使用 `conflictsWith` 和 `conflictWarning` 提醒，包含同组仍可读的显式冲突以及后台索引已识别且版本仍匹配的分歧。未提示也可能尚未完成分析。

小组清单每页最多返回 200 项，按名称和空间 ID 排序。响应包含 `nextAfter` 时，以 `?after=<nextAfter>` 取下一页。可用 `?space=<UUID>` 单独核验已选空间。两种操作都重新检查当前人员和 Agent 的权限。游标所在小组已撤权时请从首页刷新。

检索先保留严格命中及其顺序，余下名额用较宽的关键词命中补齐，并标记 `relaxed`。翻页、团队来源和有效期过滤在同一空间内计算。

## Space 授权 API 试用

用独立的目录启动 Space 授权试用。入口仅监听回环地址。现有本地网页、连接器和 `/api` 继续使用原来的启动命令和数据目录。

```bash
python3 -m ledger.scoped --data ./scoped-data create-space --workspace demo --kind agent --owner agent-a
python3 -m ledger.scoped --data ./scoped-data issue --space "<space UUID>" --subject agent-a --role write
python3 -m ledger.scoped --data ./scoped-data serve
```

`issue` 仅在创建时返回 bearer 凭证。客户端通过 `Authorization` 请求头把凭证交给 `http://127.0.0.1:14244`。一个凭证只可访问一个 Space。一个人的 Pi 和 Codex 可各持一枚属于同一私有 Space 的凭证。

| Space 类型 | 谁能获得凭证 |
| --- | --- |
| `user`、`agent` | 私有空间所有者可获得 `read` 或 `write`。受信 CoForge 宿主另用 `private` 凭证访问对应 Agent 的结构化个人记忆 |
| `shared` | 受邀协作者可获得 `read` 或 `write` |
| `team` | 绑定 CoForge 的团队空间只接受签名 Agent 读取。独立团队空间可发 `read`。同步主体仅可用 `sync` 写入和查询同步状态 |

- `GET /v1/spaces/{space}/entries` 支持 `q`、`limit` 和 `offset`。
- `GET /v1/spaces/{space}/entries/{id}` 读取该空间的长期记忆。
- `POST /v1/spaces/{space}/entries` 保存长期记忆。提交 `request_id`（UUID）、`title` 和 `body`。用同一请求 ID 重试时沿用原内容。
- `PUT /v1/spaces/{space}/mirrors/{source_id}` 由 `sync` 主体应用一条已审核的团队记录。源记录 ID 用 UUID。事件用整数 `version` 与 `state`；`active` 还带 `title`、`body`、HTTPS `source_url`。用 `archived` 或 `deleted` 让记录退出搜索和直读。旧事件重放时保留当前版本。通过团队检索或直读可获得来源 ID、版本和地址。
- 用 `python3 -m ledger.scoped --data ./scoped-data revoke --credential "<credential UUID>"` 撤销凭证。撤销提交后发起的新请求会被拒绝。

试用支持关键词检索、读取与幂等新建。独立 Space 的 MCP 省略 `request_id` 时，会按空间和内容生成稳定 ID。撤回后用同一 ID 重试会报告冲突，只有明确要重新创建时才提供新的 UUID。长正文需[分页读取](local.md#更正与撤回)。

### 通过 stdio MCP 连接已授权的 Space

创建客户端 profile JSON。这里的 UUID 和文件路径用对应 Space 的实际配置替换。凭证存入仅用户可读的 token 文件。

```json
{
  "endpoint": "http://127.0.0.1:14244",
  "spaces": {
    "personal": {
      "id": "92be7265-b634-44bc-a178-d155d40ba983",
      "token_file": "personal.token",
      "write": true
    },
    "project": {
      "id": "c4e19bdc-1844-4d77-ad7e-adb06933e547",
      "token_file": "project.token"
    }
  }
}
```

Codex 可增加一个 MCP 连接，保留原有的本地连接器。

```bash
codex mcp add mars-spaces -- python3 /path/to/MARS/connectors/scoped_mcp.py --profile /path/to/profile.json
```

Pi 用同一份 profile 加载 Space 扩展。可以同时加载原有的 `connectors/pi.ts`，保留原生会话采集和启动简报。Space 扩展将目标空间放在每次记忆工具调用的参数里。

```bash
MARS_PROFILE=/path/to/profile.json pi -e /path/to/MARS/connectors/pi-scoped.ts
```

WorkBuddy 可用相同命令和参数配置一个 `stdio` MCP 服务。选择当前机器的 Python 可执行文件和绝对文件路径。[WorkBuddy MCP 配置](https://open.workbuddy.cn/docs/connector)

通过 HTTPS 代理独立 Space 服务时，可以在 WorkBuddy 添加一个 `streamableHttp` MCP。每个连接绑定一个 Space，使用
可信 HTTPS 入口和该 Space 单独生成的客户端凭证。协作空间可授权读写，CoForge 团队投影只读。
可通过 WorkBuddy 用户自填凭证配置把 `MARS_SPACE_TOKEN` 绑定到本地密码字段。

```json
{
  "mcpServers": {
    "mars-space": {
      "type": "streamableHttp",
      "url": "https://mars.example/v1/spaces/92be7265-b634-44bc-a178-d155d40ba983/mcp",
      "headers": { "Authorization": "Bearer ${MARS_SPACE_TOKEN}" }
    }
  }
}
```

服务端使用无状态 JSON 响应，搜索与读取沿用 Space 的权限和来源。撤销某客户端凭证后，该连接的
下一次请求立即失效。配置反向代理时把相同 `/v1/spaces/…/mcp` 路径转发到独立 Space API。

### 既有团队镜像检索

用可选的 `requirements-coforge.txt` 安装 App 签名验证依赖。通过 `create-space --issuer` 将团队 Space 绑定到可信 CoForge issuer。用 `coforge-agent --team` 开启指定 Agent 的团队检索，用 `coforge-team-access --space … --seconds …` 添加短时团队授权，设 `--seconds 0` 可撤销。两个命令都要求 `--issuer`、`--workspace` 和 `--agent`。团队同步主体使用单独的凭证调用投影入口。

启动时为 `serve` 提供 `--coforge-issuer`、`--coforge-audience` 和 `--app-origin`。通过受信 HTTPS 入口发布 `/.well-known/coforge-agent-manifest.json` 和 `/coforge/actions/` 下的三个团队只读操作。源同步、私有操作和 Space 管理由内部服务访问。绑定 CoForge 的团队空间禁发独立读取凭据，旧凭据也无法读取。同步凭据不能搜索或读取原文。未绑定频道的项目空间由管理员维护短期 Agent 授权，不跟踪频道变动。

可用 `python3 -m ledger.coforge_sync --config /path/to/approved-records.json --watch` 从有权限的 CoForge Agent 持续读取已审核条目。配置包含 `coforge_origin`、`mars_origin`、目标 `space`、`token_file`、`lease_seconds` 和显式 `records`。每个条目指定 `id`、`channel_id`、`project_id`、`source_url`，无归属字段用 `null`。把原条目标成 `enabled: false` 可立刻撤回。范围变化、原记录归档或权限拒绝会退出召回。同步暂时失败时，上次确认的内容在租期截止后从检索与直读失效。同一 CoForge 版本连续刷新保留原来源版本。
`--watch` 在配置暂时无法读取或校验失败时，每隔 10 秒重读文件。已同步的条目仍按原租期失效，配置恢复后继续同步。

清单撤回与升级

- 同步器在清单旁维护 `<清单名>.state.sqlite3`，记录源 ID、频道和目标绑定。目录必须可写。保留这个文件，移动清单时一起迁移。每个源记录只应由一个同步配置管理。升级时先用原完整清单成功同步一次，再删项。已经丢失清单或状态文件时，需要将原 ID 放回并设 `enabled: false` 明确撤回。
- 成功解析新清单后，优先撤下已移除和显式停用的记录。有效的空数组表示撤下已跟踪的全部条目。损坏的清单不触发批量删除。更换频道、Space 或服务地址前，先在原目标完成撤回。收到删除确认后才清理跟踪状态。检查 `failed` 和 `deleted` 计数，失败后自动重试或重新执行单次同步。仅编辑文件不会同步通知服务，需等下一轮或立即运行一次。
- 绑定 CoForge 的活跃镜像缺省有效期为 300 秒，配置范围 30 至 3600 秒。升级后看不到无有效期的历史镜像，重新同步才能恢复。原文链接仍由 CoForge 校验权限。已交付的内容无法通过撤权追回。

以频道成员为准的 Space 使用 `create-space --kind team --issuer <CoForge issuer> --channel-id <频道 UUID>`。在同一个目录运行 `python3 -m ledger.coforge_access_sync --data /path/to/data --config /path/to/roster.json --watch`，由有频道读取权的 CoForge Agent 读取成员。配置包含 `issuer`、工作区 UUID `workspace`、`space`、`channel_id`、`channel_target` 和可选的 `agents` 白名单。每个 Agent 仍需自行启用团队检索。同步成功后，服务用已核验的频道名实时执行 `coforge channel members`。运行 `serve` 的环境也必须有该命令和读取目标频道的权限。首次成功同步前、实时检查失败、频道归档或身份不匹配时拒绝访问。同步名单、白名单和租期只限定最大授权范围。每次列出空间都会核验频道，过慢的频道可能不显示。App、HTTP 和 MCP 在读取团队内容前和交付前均检查，读取过程中撤回或修改的结果会被丢弃。该 Space 只接受带相同频道 UUID 的源记录，频道归档后停止跨工具访问。

受信 CoForge 宿主通过 `POST /v1/spaces/{space}/private-memory` 调用结构化个人记忆。服务接收显式 `list`、`search`、`get`、`history`、`save`、`archive` 操作，支持单 Space 的 `private` 凭证，以及为 MARS App 签发的短期 CoForge Agent token。签名 token 只能访问发行方、工作区与 Agent 主体全部匹配且已启用个人记忆的 Space。关闭个人开关会立即拒绝已有 Agent token 的后续私有操作。宿主负责确认请求的会话范围。原始文档、历史版本及归档状态可由管理员在单个 Agent Space 内迁移。

CoForge 所有者查看迁移目标时，宿主先核对所有权，再为选中的 Agent 签发用途限定为 `{"version":1,"purpose":"private-inventory"}` 的短期 `mars_context`。内部入口 `GET /v1/agent-private-space` 仅返回该发行方、工作区和 Agent 已启用的私有空间 ID，未启用或尚未绑定时返回 `{"space":null}`。入口不接收查询参数。该凭证不能读取记忆、核对摘要或列出协作小组。查询不会创建空间、开启权限或切换来源。

管理员可在受控存储中运行 `python3 -m ledger.scoped --data /path/to/data private-export --space <Agent Space UUID> --file /path/to/new-bundle.json`。导出的文件绑定 CoForge issuer、工作区和 Agent ID，并保留原始记录字节。用同一组绑定在目标 Space 运行 `private-import`，再运行 `private-verify` 取得条目数、版本数和摘要。迁移时用 `private-activate` 对同一个文件再次验证，在确认目标内容完全一致后为该 Agent 开启 MARS 个人访问。CoForge 宿主可通过同一授权下的 `GET /v1/spaces/{space}/private-memory/manifest` 对账。该入口只返回条目数、版本数和摘要。

回滚到 CoForge 原生后端前，管理员先用 `private-freeze --space <Agent Space UUID>` 暂停 MARS 内该 Agent 的写入，再导出。冻结期间可以读取与导出，摘要接口附带本次 `freezeId`。如需取消回滚并继续写 MARS，`private-thaw --space <Agent Space UUID> --freeze-id <freezeId>` 只解除匹配的一次冻结。

回滚成功后，把 MARS 副本留在冻结状态。此后再从 CoForge 原生切回 MARS，使用最新原生导出，在 `private-import` 和 `private-activate` 上附带同一个 `--freeze-id`。导入要求原冻结副本的全部版本都包含在新快照中，并继续保留冻结。激活对账成功后才解除该次冻结。

### 同机迁移及中断恢复

需要显式切换本机来源、重连、编辑或生成启动简报时，请使用[本地所有者操作](../PRIVATE_OWNER.md)。下列底层操作供独立迁移与核对使用，切换期间不要混用。

在可信本机取得所有者同意，停止目标 Agent 及其他写入者，备份两个存储。用工作区文件所有者身份执行。默认使用 MARS 自带的 Linux 离线工具，无须安装 Computer。工作区根为包含工作区 UUID 的绝对路径，暂存与 Agent 目录须同卷。文件锁只协调 MARS 工具，不能代替停止其他进程。

```bash
mars() { python3 -m ledger.scoped --data "$MARS_DATA" "$@"; }
binding=(--workspace-root "$WORKSPACE_ROOT" --issuer "$ISSUER" --workspace "$WORKSPACE_ID" --agent "$AGENT_ID")
mars private-workspace-export "${binding[@]}" --file "$NEW_PRIVATE_FILE"
mars private-prepare "${binding[@]}"
```

导出文件须为私有目录中的新文件。只迁移 `notes/knowledge` 和 `notes/history` 的结构化 Markdown，保留原始字节、归档和会话范围。v1 包上限 128 MiB。准备操作独立重读工作区，返回私库 `space` 和清单。核对 count、revisions、sha256。未冻结的非空目的库只接受完全相同的快照。默认不改变访问设置，显式 `--activate` 只开启 MARS 个人访问。可选的 `--computer` 只用于与旧版导出和暂存适配器对照。

回滚前再次停写，保存冻结编号和暂存回执。把输出中的 `space`、`freezeId`、`stage` 和 `manifest.sha256` 分别传给下列步骤。

```bash
mars private-freeze --space "$SPACE"
mars private-stage-restore "${binding[@]}" --freeze-id "$FREEZE_ID"
mars private-commit-restore "${binding[@]}" --space "$SPACE" --stage "$STAGE" --freeze-id "$FREEZE_ID" --sha256 "$SHA256"
```

暂存不动现有目录。提交时再次核对绑定、冻结、目标和原文件，分别替换两个目录，保留 `$STAGE/previous`。中断后保持停写及冻结，用同一组参数重试提交，核对实盘清单后再恢复使用。不要移除未完成标记或备份。旧工具已开始的交换须先用对应旧版完成，不可伪造本工具的附加回执。恢复成功后 MARS 副本保持冻结。再次切入时 `private-prepare` 加 `--freeze-id "$FREEZE_ID" --activate` 并保留所有历史。命令不会切换宿主运行配置或启动 Agent。

合成金样见 `tests/fixtures/computer-0.1.48.json`。数据包和回执来自 0.1.48 的实际导出，设置快照按旧版配置结构构造，涵盖默认、切换中、启用及回滚中。可通过 `python3 tests/workspace_transfer_smoke.py` 离线复验。

## 指定一个 CoForge Agent 领取本组只读邀请

托管版可通过 `MARS_INVITE_GROUPS` 指定 1 至 50 个以英文逗号分隔的小写小组 UUID。默认关闭。仅在已配置网页登录和标准 App 的服务上启用。标准 App 使用权仍需由 CoForge 授予。加入频道、发送消息、邀请他人进频道都不改变小组权限。

**升级和关闭**　SQLite 在打开目录时补表。新 PostgreSQL 初始化时已含邀请表。对旧 PostgreSQL 先停服务，用新版离线工具向全新目录执行 export、verify，核对已有授权及发布记录，再运行 `python -m ledger.pg_migrate add-invites --offline`。该命令只补建邀请表，可重复执行，服务在线时拒绝。补表后先对同一备份再做 verify。只有两边都没有邀请行时，缺表才等价于空表。原目标已有数据时 import 只核对，不会覆盖或补写。源快照含邀请行且目标缺表时拒绝核对或恢复。需要恢复时向全新目标导入已验证快照，切换后有新写入必须重新停写导出并核对，不能直接切回旧快照。关开关只隐藏创建和领取入口，已有 App 读者保留。试验结束或回退到不支持邀请的版本前，先取消待领邀请、撤销本次授予的读者，回查两张列表，再移除开关并核对清单。

**组主的结构化入口**　在现有登录会话里使用同源 JSON 请求。先 GET `/coforge/session`、GET `/coforge/personal-spaces`，核对当前工作区、用户、目标组的 shared、owner 和 agent_invites 标记。以下 G 表示 `/coforge/personal-spaces/{space}`。携带 X-MARS-Workspace 和 X-MARS-Member，写请求还需同源 Origin。无需把 Cookie 或令牌交给 Agent。

- POST `G/agent-invites` 只接收 `{"member":"<同工作区的完整 Agent UUID>"}`。组主先核对接收者、组和只读范围。响应包含 space、member、invite、expires（Unix 秒）。同一待领邀请重复创建不延长 24 小时有效期。
- GET `G/agent-invites` 列待领取项。DELETE `G/agent-invites/{invite}` 取消指定项。如果已被领取，返回 409，重新核对读者并单独撤销。
- GET `G/members` 核对 app_agent。撤销时 POST `G/members` 提交 `{"member":"<Agent UUID>","kind":"app_agent","role":null,"expected_role":"read"}`。直接变更该 App 读者同时作废关联邀请。领取后读权持续至撤销，邀请过期不会自动撤回已授予的读权。
- 发布仍由具备目标组写权的来源所有者通过 `/coforge/personal-spaces/{source}/publications/{entry}` 预览、核对受众后确认。读者变化会使旧预览失效。普通 App Agent 无权代为确认。

**接收 Agent**　只在明确收到邀请时用自己的标准 App 身份。邀请编号仅定位该次操作，无法代替身份。把下面尖括号参数换成已核对的值。使用邀请编号作为重试键。同一身份、组和邀请并发或换键重试只产生一个读者。过期、取消、错人、错组或撤权后重放均不授予权限。

```sh
# 可选诊断，已知动作时直接从 spaces.join 开始
coforge app invoke <app-key> --list-actions
coforge app invoke <app-key> spaces.join --param space=<space> --param invite=<invite> --idempotency-key <invite>
coforge app invoke <app-key> spaces.list
coforge app invoke <app-key> memory.search --param space=<space> --param limit=1
coforge app invoke <app-key> memory.read --param space=<space> --param id=<shared-entry>
```

领取使用 POST `/coforge/actions/spaces/join`。仅授予指定组当前和后续已发布结论的读取权限，不开放私库、其他组、写入或转授。读回时核对共享 ID、版本、出处和组内原文，回复时只报状态。空组只能验证加入，不能声称已读通。独立 Pi 和 Codex 设备仍需分别授权。
