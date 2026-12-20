# 本地所有者的私库操作

只在可信 Linux 本机使用。一个操作系统账户对应一个所有者。工作区根、工作区、agents、目标 Agent 目录及数据目录须归该账户所有，组和其他用户不可写。数据目录须事先建好。不要把这个命令放进 Web 服务、共享执行账户或 Agent 可自行调用的工具中。它不会签发线上权限、改变宿主配置或启停进程。

```bash
owner() {
  python3 -m ledger.private_owner --data "$MARS_DATA" --workspace-root "$WORKSPACE_ROOT" \
    --issuer "$ISSUER" --workspace "$WORKSPACE_ID" --agent "$AGENT_ID"
}
echo '{"action":"status"}' | owner
```

每次从标准输入读取一个 JSON 对象。状态保存在目标 Agent 的 `.mars-personal.json`，与两个记忆目录分离。不得手动编辑状态或在切换中更换数据目录。操作失败、丢失响应或换终端后先用 status 读取当前状态。所有修改和读取都携带最新配置 revision。首次为 0。记忆修订是另一个字段，放在 command 内。

## 切入和恢复

1. 完成编辑并在宿主停止目标 Agent，核实写入已停。此时才提交 `{"action":"stop","revision":0,"reason":"manual","confirmedStopped":true}`。配置停机可用 configuration。回执是本地操作者的明确确认，不能替代远程宿主证明。
2. 后续切换操作带上当前 revision、stopId 和 restartEpoch，后两者来自 stop.id 和 stop.epoch。执行 switch 时附上本机安装的标识 installation（UUID）。核对返回的 space 和 manifest。
3. switching 暂停私有操作。执行 confirm 再核对原始记录和副本，或 cancel 放弃。两者都要附上当前 installation 和 space。手动停止始终保留。自行在宿主完成启动后，用 started 和 confirmedStarted 为 true 记录完成，旧停止回执随即失效。
4. 重新安装后，确认已经停止，执行 reconnect，提供原 installation、space 和 newInstallation（UUID）。只可重连原绑定。未配置保持 native。已选私库不可用时不回写原生文件。
5. 回滚前先停写，提交 restore，带停止回执、installation、space 和 revision。若状态是 preparing，附上当前 freezeId 用 confirm 重试暂存或 cancel 取消。rollback 还要附上 stage。核对暂存、版本和冻结后才 confirm。目录交换前可 cancel，交换中断后只能用原回执继续。完成后保留 backup 和冻结，操作员核实后恢复原生来源。

## 编辑与简报

在 mars 状态提交 memory 或 brief 时带当前 revision 和 installation，无需停止回执。示例中的安装 ID 和版本须替换。

```json
{"action":"memory","revision":3,"installation":"44444444-4444-4444-8444-444444444444","command":{"operation":"list","offset":0}}
```

command 支持 list、search、get、history、save 和 archive。分页用返回的 nextOffset。新增用 revision 为 new，编辑和归档用对应记录的 revision。编辑会话记录时提交原 conversationId。读取全部会话需要在所有者的 list、get 或 history 中明确设置 allConversations。

```json
{"action":"brief","revision":3,"installation":"44444444-4444-4444-8444-444444444444","conversations":[],"budget":4096}
```

冷启动及恢复时由本机调用方提供真实会话集合，来源不明确传空数组。仅有一个会话时可包含该会话的有效条目，其他情况只给全局记忆。偏好优先，按 key 去重。text 是字节预算内的历史参考，incomplete 表示需另查完整记录。不会自动向宿主注入文本。

在仓库根运行 `python3 tests/private_owner_smoke.py` 可复验本地所有者、恢复、并发和会话行为。

## 让本机 Pi 和 Codex 在启动和恢复时读简报

只适用于独占的 Linux 账户，客户端的模型会收到允许的简报。先确认项目、模型和历史保存位置允许接收这些内容。无论来源如何，已进入客户端旧会话的消息不会因停用连接器而撤回。切换用户、项目或授权范围请另开会话。

1. 旧宿主仍负责正在进行的切换。核对该 Agent 在旧 Web 的 `system.mars-memory-provider` 设置和版本。若为 switching 或 rollback，先在旧宿主按原流程完成或取消。若为 mars，先使用旧系统核对后恢复到 native。已开始目录交换时需由旧版完成。未知、缺失或未核实的状态请停在这里。Computer 的导出文件不包含 Web 设置。
2. 在宿主手动停止写入者，确认旧进程退出、队列排空且没有自动重启，保留备份，按前文完成 stop、switch、confirm。恢复宿主服务后用 started 确认，再启动客户端。迁移不会自动停启宿主。旧系统的暂停锁在旧进程内生效，独立本机命令不能持有它。
3. 在工作区外建一个只有所有者可访问的目录，使用 0600 权限保存下面的配置。示例值全部替换为实际值。revision、installation 和 space 取自 started 之后的 status。legacy 填入已核实、停写后保留的旧设置快照（revision 和 config）。仅从未使用旧版的新建环境可填字符串 "fresh"。快照是操作者提供的过渡凭据，连接器不会在线查询旧 Web。
4. 仅对指定客户端进程设置环境变量 `MARS_PRIVATE_STARTUP` 为该文件的绝对路径。Codex 使用下方专用启动参数。Pi 通过 `pi --no-extensions -e /absolute/path/to/MARS/connectors/pi.ts` 加载。Pi 默认使用 python3，可用 MARS_PYTHON 指向安装好依赖的绝对解释器路径。启动目录必须等于 project 的真实绝对路径。

```json
{
  "version": 1,
  "legacy": {"revision": 4, "config": {"version": 1, "teamRecall": false, "personal": {"state": "native"}}},
  "workspaceRoot": "/path/to/workspaces",
  "data": "/path/to/mars-data",
  "project": "/path/to/project",
  "binding": {
    "issuer": "https://example.test/oidc",
    "workspace": "11111111-1111-4111-8111-111111111111",
    "agent": "22222222-2222-4222-8222-222222222222"
  },
  "revision": 4,
  "installation": "44444444-4444-4444-8444-444444444444",
  "space": "55555555-5555-4555-8555-555555555555",
  "budget": 4096,
  "sessions": {"pi": {}, "codex": {}}
}
```

sessions 按客户端、客户端原生会话 ID 映射到经所有者核实的 CoForge 会话 UUID 数组。只有恰好一个不同 UUID 时才增加该会话条目。没有映射的新会话、多会话只读全局记忆。budget 限制记录 JSON 的 UTF-8 字节数。不要用提示词、工作目录或上次选择猜测会话。Pi 每轮、Codex 每次 SessionStart 都重新核对选择。每次停启或重连后更新配置版本再使用。

未设置环境变量时保留原生 context 和采集。设置该变量后，默认仅注入私库简报，暂停或停写时停止注入。可按下面的步骤独立启用私库工具和采集。切回原生时应卸载此 Agent 的专用钩子和 MCP 启动项并清除变量，然后重新启动。

复验使用 `python3 tests/private_startup_smoke.py` 和 `python3 tests/private_clients.py`。后者使用 CI 固定的 Pi、Codex、本地模拟模型和一次性目录。若有归档的 CoForge 02a9cea76 和 Computer 0.1.48，可用 `bun tests/legacy_pause.ts /absolute/path/to/packages/daemon /absolute/path/to/computer-0.1.48` 验证旧写入队列、暂停期间导出和暂存、拒写及恢复。

## 本机交互控制台

在 Agent 所在的独占 Linux 主机上，所有者可以用 `python3 -m ledger.owner_console --help` 查看入口。工具只操作本机选择，不能让远程 CoForge Agent 自动改用 MARS。它不安装 App、不改团队来源、不控制进程，也不读取网页登录信息。工作区管理员身份本身不能证明私库所有权。共享电脑账户或无法核实所有者时请停下。

每个 Agent 单独保存一个配置。文件放在 Agent 目录外、本人独占的目录，权限设为 0600。示例仅供从未启用旧版的新环境使用。已有环境请将 legacy 换成上文说明的已核实原生状态快照。旧版切换尚未结束时，先在原宿主完成或取消。目录和安装标识必须来自本机已核实的绑定。示例中的路径和标识均为占位值。

```json
{
  "version": 1,
  "legacy": "fresh",
  "workspaceRoot": "/absolute/path/to/workspaces",
  "data": "/absolute/path/to/mars-data",
  "binding": {
    "issuer": "https://example.org/oidc",
    "workspace": "11111111-1111-4111-8111-111111111111",
    "agent": "22222222-2222-4222-8222-222222222222"
  },
  "installation": "33333333-3333-4333-8333-333333333333"
}
```

在 MARS 仓库目录运行 `python3 -m ledger.owner_console /absolute/path/to/owner.json`。核对本机工作区、Agent、安装和来源后按提示操作。输入 q 退出，回车刷新。每步都要再次输入操作名和当前配置版本。退出不会自动取消切换。

- 迁入前另存原库备份，手动停写并排空队列，再选 stop、switch。核对副本的目标空间、记录数、版本数与摘要，再选 confirm 或 cancel。保留原生文件。取消不删除已暂存的私库副本。
- 迁回时重新停写，选 stop、restore。检查私库快照与备份位置。确认后会交换结构化记忆目录。成功后检查原生文件和备份。目录交换开始后保持停写，用同一配置继续 confirm，不能取消。
- 出现中断或版本变化时，先使用同一配置重新查看进度。准备失败时可继续或取消。仅当切换结束且已手动启动时使用 started 清除停写确认。不要在进程仍在写入时使用旧回执。
- 控制台读取的是本机状态。停写确认由本机所有者提供，不代表已获得宿主在线回执。Pi 和 Codex 启动配置另行核验。本工具不提供私库数据给共享 App。

运行 `python3 tests/owner_console_smoke.py` 可在临时目录验证确认、取消、旧版本拒绝、中断继续和迁回。

私有和团队来源独立。两者默认均为原生，只有明确选择才能切换。确认前控制台标明需要重启的 Agent。停写时保持暂停，选择保存后仍需手动重启。启动失败时核对宿主后重试，请勿用 started 代替真实启动。控制台不读取团队配置，也没有在线生效回执。

`ledger.agent_owner` 是待宿主对接的服务端策略。可信适配器每次操作获取目标 Agent 的实时 UserInfo，核对发行方、工作区、主体和 owner_sub。目录、首次登录快照及工作区角色不能代替实时核验。迁移还需独立核实目标、当前版本、操作确认、宿主停写及原流程的批次和快照。只接受可信适配器返回的回执，禁止从网页请求构造。已选与生效分别报告。运行状态、失败、待重启和暂停由宿主报告，缺少或过期时生效来源未知。当前没有接入线上身份、回执或进程控制，合成回归见 `tests/agent_owner_smoke.py`。

## 在已绑定的私库中提炼重点和回看原文

这是本机候选。标准小组 App 不提供这个入口。每个 Agent 在工作区外使用独立的配置目录、会话目录和进程环境。不要修改个人的全局 Codex 配置或技能。即使所有者相同，也要逐个核对 issuer、workspace、agent、installation、space 和配置版本。安装本项目不会自动迁移记忆、切换团队来源或给小组发布对话。

在该 Agent 的启动配置中按需添加下列可选字段。无 runtime 时保持简报模式。不要将会话根设为共用的父目录。

```json
{
  "runtime": {
    "tools": true,
    "capture": true,
    "sourceSessions": {},
    "backupSessions": {},
    "sessionsRoot": {
      "codex": "/absolute/agent-a/codex/sessions",
      "pi": "/absolute/agent-a/pi/sessions"
    },
    "model": {
      "LEDGER_AI_URL": "http://127.0.0.1:8000/v1",
      "LEDGER_CHAT_MODEL": "configured-chat",
      "LEDGER_EMBED_MODEL": "configured-embedding"
    }
  }
}
```

### Codex 专用启动参数

本节适用于本仓库的本地私库接入。平台在选定 Agent 并核准启用后才生成启动参数。不要把个人账户的 `config.toml`、`hooks.json`、数据目录、环境变量或现存进程直接交给 Agent。即使不启用 MARS，也要在加载用户配置前指定独立的客户端目录，防止原有工具和钩子自动出现。

1. 宿主准备该 Agent 专用、由所有者控制的目录和前文的私库配置。配置中的 `data` 使用独立的私库目录。若启用采集，`runtime.sessionsRoot.codex` 须指向该目录下的 `sessions`（即 `CODEX_HOME/sessions`）。不要把用户的其他自定义目录当作空目录。
2. 在装有私库依赖的 Python 环境中调用 `ledger.private_codex.private_codex(profile, client_home)`，传入配置文件和专用 Codex 目录的绝对路径。函数返回 `env`、`mcp_servers`、`hooks` 三项，不写文件。它拒绝默认个人目录和已有配置或钩子的目录。宿主把返回的环境加入干净的启动环境，将服务表用于本进程，把钩子放在专用 hooks.json 的 `hooks` 键下。不要与个人设置合并。模型、工作目录、客户端信任、原生记忆及会话续接由宿主另行控制。见 `tests/private_isolation.py`。
3. SessionStart 使用专用钩子，只有 `runtime.capture` 为真才添加 Stop。只有 `runtime.tools` 为真才提供 `mars_private`，其中包含显式写工具，不能用作只读授权。缺少私库选择时专用钩子静默跳过，专用 MCP 退出。环境变量只用于选择配置，读取和写入仍通过现有私库校验。工具声明本身不证明可访问数据。
4. 仅在同一授权范围内复用专用配置和历史。停用或撤权时宿主停止原进程和注入，重新核权后再恢复。重建时在新目录生成，旧文件由宿主管理。不得因失败改用个人默认配置。已有会话正文可能保留。同一系统用户仍可能访问其他文件，跨信任域需宿主另行隔离文件系统、凭据、项目配置和网络。
5. 本分支在指定 `MARS_PRIVATE_STARTUP` 的进程中拒绝个人 `mars pi`、`mars codex` 和 `mars codex-hooks`。Pi 请用上文的显式扩展路径和独立 `PI_CODING_AGENT_DIR`。专用配置仅限可信本地所有者，不能代替托管 App 对平台身份与空间授权的检查。

### 自动采集和历史

- 只有显式配置 `runtime.capture: true` 才提炼，`LEDGER_CAPTURE=0` 可停用。首次更新到这个研究分支前，请确认原有配置是否已启用。每轮结束时，本机读取当前分支的用户与助手文本，只对最近一条用户输入运行中英文短句规则。可识别部分偏好、明确决定、强调和纠正。用户只说「不对」时记录待澄清。单独追加「这很重要」只关联同一范围内上一轮已见、内容未变的单一陈述。每轮最多六条，每条最多 240 字符。同一句内和下一轮的强调使用同一套筛选，不再回退到整条未过滤的输入。
- 只有能按支持的句式完整解析的陈述才自动入库。当前覆盖部分文档语言、格式、单位、受众、行程和发布决定等中英文表达。优先识别并列对象和取值，例如“中文和英文”。剩余文本只在可辨认为另一条独立要求、适用限定或独立描述时处理。遇到未知尾句默认跳过，不把整句当成重点。相邻的适用条件和例外可附在同一条要求上。例如「以后周报用中文，但海外客户仍用英文，今天午饭吃橙子」只保留前两部分。已识别的临时信息在入库前排除。可以跨过已判明的临时从句连接适用条件。只在限定对象和要求都可辨认时附加例外。具备独立对象的新要求分条写入。判断不清时跳过，原文仍以获准回看的消息为准。规则可能漏掉隐含决定、项目编号和未识别的表达，也可能误留未识别的杂项。提炼过程不调用模型，不做语义去重或冲突裁决。
- 文档语言偏好可以隔轮更正或撤回。例如依次说「以后周报用中文」「以后邮件用日语」「更正：以后周报改为法文」，新会话的简报和查询会保留邮件要求，周报只剩法文。再说「撤回上一条周报语言偏好」或「撤回周报用法文的要求」会归档法文规则。撤回后可以另起一句说明独立的新要求。
- 仅处理支持的明确中文句式。采集游标必须与上一轮对应，且同一所有者、客户端、会话和作用域下只有一条匹配对象的有效自动记录。目标必须仍在同一会话文件的当前分支中，原消息和自动版本均未变。多条冲突、用户手改、旧值不符或缺少来源时不自动归档。明确的新指令仍可能单独入库。归档与新记录一起提交，可按旧修订号回看。已授权的历史、备份、已发布副本和旧会话上下文不随之删除。
- 升级不会清理已有残留。在已授权原文的项目目录中，所有者可按单个会话运行 `python3 -m ledger.private_capture /absolute/startup.json codex SESSION_ID --review /absolute/session.jsonl`（Pi 使用 `pi`）。这要求 `sourceSessions` 单独授权。只列出疑似仍生效的旧记录键和修订号，不输出正文或写回记忆。仅比较当前分支中可核对的自动来源与后续明确指令，无法判定当时是否开启采集，结果须人工核对。
- 本次不会批量重提炼或修复历史记录。旧版已保存的结构化误存记录仍可读，仍可能进入简报、索引、召回和模型请求。更新代码不会清理旧版本或已有备份。若已有误存，先停用受影响私库的读取与模型调用，由所有者单独核对旧记录、历史、索引和副本，本候选不自动改写或删除它们。
- 重点以结构化记录进入私库，含提炼类型、录入时间及原文定位。原消息时间表示发言时间，未推断事件发生时间。相同回合的重复钩子不会恢复已归档的条目。会话游标只保留校验摘要。授权的结构化记忆可用于启动简报和六路检索，并与其他结构化笔记一样参与所有者明确发起的迁回。定位表、备份和旧版 `private_turns` 不参与迁回。候选保留旧表，在本查询路径中不把它作为候选，不执行删除。
- tools 启用 ledger_search、ledger_read、ledger_remember 和 ledger_working_memory。来源 ID 与本私库和原文版本关联。会话映射明确时可查该会话及全局条目，多会话歧义时拒绝工具读取。未提供会话 ID 的 MCP 只读全局范围，配置了会话映射时拒绝无会话写入。应用层绑定不替代操作系统间的用户隔离。
- 可省略 model 使用基础关键词搜索。六路需安装 requirements-deep6.txt 并配置可接收私有数据的向量与对话模型。只使用当前配置的模型。查询会重新索引当前可见的正文，相关内容会发送给配置的模型。索引与向量缓存只在本次请求的内存数据库中存在，每批最多 24 个片段。1,200 条单片段的本地模拟测试用了 50 次批量请求和 1 次查询向量请求。仍需全量重建，内存和时间开销随正文量与向量维度增加。模型请求共用 28 秒预算，为 Pi 的 45 秒外层超时预留时间，耗尽时返回 basic 和 deadline。这个预算限制模型请求，无法保证任意规模或网络条件下的总耗时。
- 查询回传 mode、signal_counts、selection 和 fallback。六路中某路可以没有匹配。证据不足时只报 deep6，有足够上下文且执行互补选择后才报 ces。模型不可用或依赖缺失时按原因降为 basic。停写、配置变更或召回期间内容变更时丢弃旧结果，不自动改查普通库。
- python3 tests/private_recall_smoke.py 验证绑定、模型降级、六路和 CES。python3 tests/private_isolation.py 在同一个临时 HOME 运行两个独立配置和一个个人 Codex，验证冷启动、恢复、技能、采集、检索、原文、恢复原生及旧配置失效。实际使用真实 CLI 和模拟模型，未连接真实 CoForge daemon。真实宿主还需独立确认绑定、停写排空、重启与当前来源。


### 分别控制原文回看与本机备份

默认两个列表都为空。这两项只由本地所有者修改启动配置，工具参数不能授予权限。比如只允许回看 Pi 会话 A，并只备份 Codex 会话 B，在 runtime 中将两个空对象换为以下值。会话 ID 须从该 Agent 的实际会话中取得，不能用通配符。

```json
{
  "sourceSessions": {"pi": ["<session-A>"]},
  "backupSessions": {"codex": ["<session-B>"]}
}
```

**回看。** 默认的 `ledger_read` 只读命中记录。在私库工具中用该条记录的 id 和 `original: true` 可请求当前可见的来源消息。只有 Agent 绑定、会话范围、客户端授权、项目、原路径、会话和消息内容均匹配，才返回 `available` 及这一整条用户消息。消息可能含未提炼内容，会进入请求者的会话及其模型上下文。未授权返回 `denied`，原文件移走或已删除返回 `missing`，源消息修改或不在当前分支返回 `changed`，缺少有效定位返回 `unavailable`。绑定失效或查询期间配置改变会拒绝整次操作。授权依据是本地所有者配置与文件可读性，不是远程平台的授权结果。

**备份。** 选中会话并开启采集后，下一次完成回合会备份该会话当前分支全部可解析的用户和助手文字，含开启前的轮次。备份不含附件、工具输出和其他分支。后续完成回合会替换这份快照。移除备份授权会停止更新与读取，不主动清除已落盘数据。源权限和备份权限独立。源已删除时不会用备份冒充原文。备份不进入简报、搜索、向量请求和小组发布。

在已绑定的 project 目录，使用装有此候选包的 Python 环境执行以下命令。也可将仓库根目录放入 PYTHONPATH。命令会将指定备份的全文写到标准输出，请避免共享终端和自动记录输出的环境。

```sh
python3 -m ledger.private_capture /absolute/agent-a/startup.json codex '<session-B>'
```

用 `python3 tests/private_capture_smoke.py -v` 在临时目录验证双会话隔离、旧库、新增与归档、回看、撤权和模型请求。仅本地合成场景，不安装客户端插件或连接真实 CoForge 服务。
