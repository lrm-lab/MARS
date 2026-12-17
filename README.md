# MARS

**Memory Across Runs and Systems**

![MARS 将不同 harness 中的 Agent 和不同运行会话连接到同一个记忆库](assets/mars-cover.png)

**让一个 Agent 的经验，成为整个团队的起点。**　[▶ 观看 58 秒演示](assets/mars-coforge-v5.mp4?raw=true)

## 自己安装 MARS

**Linux x86-64 候选版 0.1.0**。需要 Python 3.10+（SQLite 支持 FTS5 和 trigram）、Bash、GNU coreutils 和 curl。网页已打包，基础记忆和关键词搜索无需 Git、Node、pip 或模型服务。Pi 和 Codex 只在使用对应连接器时需要另装，已测 Pi 0.84.3 和 Codex 0.177.3。

**发布状态**　[GitHub Release](https://github.com/lrm-lab/MARS/releases/tag/v0.1.0) 发布后，复制下面一行，校验通过后会在前台启动。候选评审期间请用下方的离线命令，发布前下载链接会返回 404。

```bash
(set -eu; d=$(mktemp -d); trap 'rm -rf -- "$d"' EXIT; cd "$d"; v=0.1.0; f=mars-$v-linux.pyz; u=https://github.com/lrm-lab/MARS/releases/download/v$v; for p in "$f" "$f.sha256"; do curl -fsSL --proto '=https' "$u/$p" -o "$p"; done; sha256sum -c "$f.sha256"; python3 -I "$f" --start)
```

**离线安装**　从同一次 [MARS CI](https://github.com/lrm-lab/MARS/actions/workflows/ci.yml) 下载并解压 `mars-linux-<提交号>`，或从 Release 下载同版的两个文件，在两者所在目录执行。

```bash
(f=mars-0.1.0-linux.pyz; sha256sum -c "$f.sha256" && python3 -I "$f" --start)
```

保持终端打开，访问 [本机工作台](http://127.0.0.1:14243/app/local.html) 或[经典页](http://127.0.0.1:14243/)，新建一条记忆后用标题搜索。按 Ctrl+C 停止，下次运行 `~/.local/bin/mars serve`。端口冲突时可加 `--port 14245`。默认沿用 `~/.local/share/memory-ledger/`，旧库用其他目录时，启动前在服务和对应客户端终端都执行 `export LEDGER_DATA="/绝对路径"`。

**接入客户端**　在另一个终端按需运行 `~/.local/bin/mars pi` 或 `~/.local/bin/mars codex`。前者为本次 Pi 加载扩展，后者为本次 Codex 加载名为 `mars_local` 的 MCP。两者默认连接同一个人的本机库，保留已有设置，按客户端提示审批工具调用。Pi 会读取启动简报，默认不自动保存对话。仅在愿意同步该会话时运行 `LEDGER_CAPTURE=1 ~/.local/bin/mars pi`。需要隔离的库应分别启动服务，指定不同目录、端口并让每个客户端使用各自的目录。独立私库加授权共享空间见[长期接入](LOCAL_TRIAL.md#长期接入)。

可选的 `~/.local/bin/mars codex-hooks install` 会向当前 `CODEX_HOME`（默认 `~/.codex`）合并四个 hooks，影响该配置下今后启动的 Codex。重启后用 `/hooks` 检查命令再信任。启用后会注入简报、提示查找历史并自动采集会话。撤销用 `~/.local/bin/mars codex-hooks remove`，仅移除本安装器生成且未改动的条目。已通过源码接入的客户端请避免重复加载。

**升级与卸载**　先停服务和客户端，备份整个数据目录。用新版发布页给出的固定版本命令安装，再重启客户端。重复安装同一版本会核对已有文件。运行 `~/.local/bin/mars --version` 查看版本，搜索一条旧记忆确认升级成功。卸载前若启用过 hooks，先在对应配置下撤销。用 `readlink ~/.local/bin/mars` 确认指向 `~/.local/opt/mars/<版本>/mars` 后，删除该软链接和程序版本目录即可。保留记忆目录和客户端配置。

## 交给 Agent 安装并验收

发布后给 Agent 这一行命令，下载并校验同一版本，只安装并报告版本号。评审期间可用上面的离线命令，去掉 `--start`。

```bash
(set -eu; d=$(mktemp -d); trap 'rm -rf -- "$d"' EXIT; cd "$d"; v=0.1.0; f=mars-$v-linux.pyz; u=https://github.com/lrm-lab/MARS/releases/download/v$v; for p in "$f" "$f.sha256"; do curl -fsSL --proto '=https' "$u/$p" -o "$p"; done; sha256sum -c "$f.sha256"; python3 -I "$f"; "$HOME/.local/bin/mars" --version)
```

> 请先核对版本，在临时数据目录和隔离的 Pi、Codex 配置下运行 `~/.local/bin/mars serve --port 0`。用合成数据打开网页，在客户端保存一条测试记忆，再在新会话中搜索并读回。报告版本、网址、数据目录及实测结果，保留我的日常配置，未经同意不要启用 hooks 或自动采集。

### 源码开发入口

```bash
git clone https://github.com/lrm-lab/MARS.git
cd MARS
python3 -m ledger.server
```

源码直接启动提供[经典页](http://127.0.0.1:14243/)。新版工作台先用 Node 24 执行 `bash deploy/build-web.sh`。详见[发版与复验](release/README.md)及[接入 Agents](#接入-agents)。

### 临时安装并验收

把下面这段发给测试机上的 Agent 即可。第一轮只用一台 Linux 机器，无需第二台服务器或 CoForge 登录。

> 请在本机读取 https://github.com/lrm-lab/MARS/blob/main/LOCAL_TRIAL.md ，按「单机验收」在临时目录安装并执行。先验 Pi 和 Codex 各自的私有记忆，再验共享空间双向读写、发布与撤权。只用模拟模型和合成数据，保留我的日常配置。回报主机、提交、版本、退出码和逐项证据。遇到失败说明卡在哪一步。

[单机验收与复跑命令](LOCAL_TRIAL.md)使用真实 Pi 和 Codex 客户端。测试结束后临时库和连接配置自动清理。要继续使用，请看[长期接入](LOCAL_TRIAL.md#长期接入)。

## CoForge × MARS 统一记忆架构

![CoForge × MARS 记忆生命周期。Pi 和 Codex 保存会话，用户或 Agent 可写入长期记忆，也可启用模型提炼。图中列出个人记忆的增查改删、版本管理、知识整理、团队发布与本地检索。](assets/mars-architecture.png)

[可编辑架构图（SVG）](assets/mars-architecture.svg) · [小组任务召回与算法详图](assets/mars-task-recall.svg) · [存储实现](ledger/store.py) · [六路各自找什么](#六路各自找什么) · [CES](#ces-如何补齐证据)

### 什么时候保存

**先存对话。** 接入连接器并开启采集后，[Pi](connectors/pi.ts) 在一轮结束时增量同步，切换、压缩或关闭会话前补存。[Codex](connectors/codex_hook.py) 在 `Stop` 和 `SessionEnd` 时更新同一条会话。MARS 按来源和会话 ID 去重，把用户和助手的文字写入 SQLite 并建立全文索引。首份快照只有用户提问、还没有助手回答时，暂不入库。

**再决定哪些结论值得长期保存。** 可以在网页直接新建、从一条消息提炼后保存，或让 Agent 调用 `ledger_remember`。这些记忆可以关联原文。也可以配置对话模型并开启[自动提炼](#自动提炼长期记忆)。默认关闭。开启后，后台会处理已有和新增的会话，核对模型给出的引句是否出现在原文，连同来源和进度一起保存。新会话启动时，连接器读取简报、置顶记忆和当前项目的近期决策。

### 改期后，哪些记录会变

下面用同一次评审会说明各项操作的影响。接口来自[本地服务](ledger/server.py)，小组任务使用独立的只读接口。

| 操作 | 本地接口 | 结果 |
| --- | --- | --- |
| 增 | `POST /api/entries` | 把「周三 10:00，301 会议室」保存为决定，附上原消息的链接。 |
| 查 | `GET /api/search`、`GET /api/entries/{id}` | 在当前空间查「评审会」，打开条目，沿来源链接核对上下文。 |
| 改 | `PATCH /api/entries/{id}` | 把同一条记忆改为「周四 15:00，302 会议室」。旧内容留在版本记录中，全文索引同步更新。 |
| 采用旧版 | `GET /api/entries/{id}/versions` | 在「查看版本」中选「采用这个版本的内容」，核对后重新保存。 |
| 删长期记忆 | `DELETE /api/entries/{id}` | 删除该条记忆、对应的全文索引和历史版本。来源会话仍可保留。 |
| 删原始会话 | 同一删除接口，使用会话 ID | 删除会话和消息，阻止连接器再次导入该会话。已提炼的独立记忆仍在，原文链接断开。 |

**整理与复用。** [知识图谱](#实体关系分歧和专题)把同一属性的不同取值并排列出，便于核对来源。至少三个独立来源指向同一主题时，后台可生成[待审核专题](#后台记忆与专题审核)。来源有变化时，已确认的专题会提示更新。需要保留副本时，可在「连接与备份」导出 JSON。

**小组发布与召回。** 成员 A 预览接收人并[确认发布](#把个人结论发布到协作小组)，项目交付组只收到手填的标题和结论。改删个人记忆不会自动改删小组那份。要同步改期，向同一小组再次发布同一条记忆，小组条目的版本号递增。[日程助手和通知助手](#评审会改期示例)各自用任务标题查询。MARS 在检索前和返回前核验委托人、助手和全部受众的权限，任一校验失败都不返回正文。通过后每次最多返回 5 条，附带版本号。

**本地检索。** 小组任务使用[全文检索和授权校验](ledger/task_recall.py)。本地可启用[互补深搜](#互补深搜实验)。托管版支持[按小组开启六路检索、CES 和后台整理](deploy/README.md#enable-hosted-group-search)，仅处理已发布结论。

## 六路检索与互补证据选择

**同样取十条记忆，六路融合比向量加 BM25 多答对 17 题。** 在 GroupAssistBench 中文子集的 180 道题中，正确率从 25.6% 提高到 35.0%。这是直接检索的离线对照。互补证据选择（Complementary Evidence Selection，CES）在模型初选后才生效，单独评测见下文。

[本地使用方法](#互补深搜实验) · [六路排序实现](ledger/fusion.py) · [CES 实现](ledger/evidence_pack.py) · [离线实验说明](experiments/README.md)

### 六路各自找什么

假设你问「星河评审会改期后，几点开始？在哪间会议室？」群里有两条连续消息。

> 小林：星河评审会改到周四下午三点。
>
> 小周：就在 302。

第一句有会议名称和时间，第二句连「会议室」都没写。六路检索用六种办法在可见记录中找线索，各自排出一份候选名单。

| 检索信号 | 权重 | 怎么找 | 这次能找到什么 |
| --- | ---: | --- | --- |
| 向量 | 40 | 把问题和文本片段转成向量，按语义相似度排序 | 「碰头时间挪到周四」换了说法，也可能匹配「评审会改期」 |
| BM25 关键词 | 25 | 用 SQLite FTS5 查原词，先严格匹配，结果不足时放宽 | 用「星河评审会」查含有这几个字的通知 |
| 实体 | 12 | 从记录中挑出名词和英文词，检查问题是否提到它们。少见的词权重更高，不自动合并别名 | 如果很多项目都在开评审会，「星河」能帮忙区分项目 |
| 主题社区 | 6 | 把在同一条记录里出现的名词连起来，共现越多，连接越强。用 Louvain 把联系紧密的词分组 | 如果「会议室」和「投影仪」分在同一组，也能找到「投影仪已经调好」 |
| 标签 | 7 | 自动为每条记录挑最多四个有区分度的词，再与问题分词匹配。动词和形容词也能入选 | 「时间冲突，申请改期」没提项目名，仍可凭「改期」命中 |
| 关系图 | 10 | 把消息当作节点，沿共同名词、同一发言人或相邻对话找相关消息 | 从小林的通知找到小周的「就在 302」 |

**关系图怎么找到 302？** 主题社区连的是词，关系图连的是消息。关系图先按问题词的匹配程度选出最多 10 条起点消息，再从每个起点只走一步。

- **共同名词**。两条消息都提到「星河」，可以从评审会通知找到同一项目的验收记录。出现过于频繁的名词会被过滤。
- **同一发言人**。如果小林隔了几轮又补充「房间已订好」，仍能沿发言人这条线索找到它。
- **相邻对话**。从小林的通知往前、往后各看最多三轮，距离越近，贡献越大。小周紧接着回复，哪怕没有重复问题里的词，也能进入关系图的候选名单。

后两种连接需要完整的发言人、频道和发送时间信息，且只在同一来源、项目和频道内建立。普通文档不会因为入库时间相近就被当作连续对话。关系图只提供线索，最终是否采用「302」还要结合上下文判断。

**怎么试？** 在本地[配置互补深搜](#互补深搜实验)后，打开「搜索」，选择「互补深搜（实验）」，输入同一个问题即可。六路会一起运行，无需手动建图。用 API 对照时，传 `mode=deep6` 看六路深搜，传 `mode=ces` 再启用互补证据选择。

### 六路如何合并排名

每一路最多返回 30 条记录。同一条消息可以同时出现在多份名单里。对记录 $d$，用加权倒数排名融合（RRF）将各路贡献相加，按总分降序排列。权重见上表。

$$
R(d)=\sum_{\ell\in L(d)}\frac{w_\ell}{12+\operatorname{rank}_\ell(d)}
$$

$L(d)$ 是返回该记录的检索路径集合，$w_\ell$ 是对应权重，名次从 0 开始。假如一条消息只在向量路径排第一、在 BM25 排第三，融合分数就是 $40/12+25/14\approx5.12$。没有命中的路径贡献为零。

### CES 如何补齐证据

假设已经选中「周四下午三点」，再选「周四 15:00 开会」仍然缺少地点。CES 会比较新消息能补充多少问题词和邻近对话。例如「定在 302 会议室」还命中了问题里的「会议室」。

模型从最多 60 条候选中初选十条，记为 $M$。保留前八条作为集合 $S$，连续两次选出能让整组分数增加最多的记录。每次加入一条后重新计算。

**先计算整组得分。** 每条消息有自己的相关分 $r_j$。整组消息共享两项归一化覆盖分，$Q(S)$ 衡量覆盖了哪些问题词，$T(S)$ 衡量覆盖了哪些邻近对话。

$$
F(S)=\sum_{j\in S}r_j+0.55\,Q(S)+0.45\,T(S)
$$

**再计算加入一条消息后的分数变化。** 对尚未入选的候选 $i$，令 $S'=S\cup\{i\}$。固定候选池、模型初选和归一化分母，把新总分减去原总分。

$$
\begin{aligned}
\Delta F(i\mid S)&=F(S')-F(S)\\
&=r_i+0.55\,[Q(S')-Q(S)]+0.45\,[T(S')-T(S)]\\
&=r_i+0.55\,\Delta Q+0.45\,\Delta T
\end{aligned}
$$

原有消息的相关分在相减时抵消，只留下新消息的相关分 $r_i$。重复信息仍可能有相关分，但已经覆盖的问题词不会再贡献一次。

- **相关性** $r_i=0.45p_i+0.24\,\mathbf{1}[i\in M]$。其中 $p_i=12/(12+i)$，$i$ 是从 0 开始的融合名次。排名靠前、已被模型选中的消息有优势。
- **问题词覆盖** $\Delta Q$ 表示新增命中的问题词。若候选池有 $n$ 条消息，其中 $d_w$ 条含有词 $w$，该词权重为 $\log((n+1)/d_w)$。如果已经命中「评审会」，再出现该词不会增加覆盖分。首次命中问题中的「会议室」可以加分。
- **对话覆盖** $\Delta T$ 衡量新记录能补充多少邻近上下文。消息 $i$ 对同一对话前后三轮内的消息 $j$ 贡献 $p_j/(1+|t_i-t_j|)$，其中 $t$ 是对话轮次。两条消息相隔几轮决定邻近程度，会议本身是几点开始不影响这个距离。

对问题词覆盖 $Q(S)$ 和对话覆盖 $T(S)$，分别按词或轮次只取已选消息中的最大贡献，再求和并除以该项单条候选的最大总贡献。分母为零时取 1。重复内容的新增覆盖会递减，这就是次模目标的直观含义。例如，某条记录在融合排序中排第一（$i=0$），未被模型初选，则 $r_i=0.45$。假设 $\Delta Q=0.60$、$\Delta T=0$，这条记录的新增得分为 $0.45+0.55\times0.60=0.78$。这些数值仅用于演示计算。

<details>
<summary>展开覆盖公式、两次选择和保守替换条件</summary>

设 $C$ 是固定候选池，$W_i$ 为消息 $i$ 的词集，$U$ 为问题词集。只对候选池中出现过的问题词求和。令 $a_{ij}$ 表示两条记录属于同一已知对话且相距不超过三轮时取 1，其他情况取 0。

$$
q_{iw}=\mathbf{1}[w\in W_i\cap U]\log\frac{n+1}{d_w},
\qquad h_{ij}=a_{ij}\frac{p_j}{1+|t_i-t_j|}
$$

$$
Q(S)=\frac{\sum_w\max_{i\in S}q_{iw}}{Z_q},
\qquad T(S)=\frac{\sum_{j\in C}\max_{i\in S}h_{ij}}{Z_t}
$$

$Z_q=\max_{i\in C}\sum_w q_{iw}$，$Z_t=\max_{i\in C}\sum_{j\in C}h_{ij}$。分母为零时用 1。对同一个问题词，第二次命中不再得分。对同一轮对话，新记录只有比原来覆盖得更好才能多得分。

从前八条出发，连续两次按下式选择，每选一条就更新 $S$。同分优先选融合名次靠前的记录。

$$
i^*=\arg\max_{i\in C\setminus S}\Delta F(i\mid S),\qquad S\leftarrow S\cup\{i^*\}
$$

令 $P$ 为两次选择后的十条记录，$V(S)=U\cap\bigcup_{i\in S}W_i$。保守模式要求 $M\setminus P$ 只包含一条记录 $d$，并且 $V(M)\subsetneq V(P)$，同时至少存在一条保留的记录 $j\in M\cap P$ 满足 $a_{dj}=1$。模型未选满十条时不会进入这两次选择。

</details>

**保守规则** 只接受恰好换一条的方案。原来覆盖的问题词必须全部保留并新增至少一个，换出的消息还须在留下的消息中有同一对话前后三轮以内的邻居。条件不足时保留初选。这个步骤无需额外调用模型，词项覆盖也不能保证事实正确。

## 从个人记忆到团队交接

MARS 是一个基于 SQLite 的本地统一记忆库。Agent 保存的对话、决策、偏好和流程可以在后续会话里找回，也可以由同一工作空间里的其他 Agent 继续使用。每条带来源的长期记忆都能点回原始对话。

- **跨会话**。同一个 Agent 新开会话时，可以读取启动简报和近期项目决策。
- **跨 Agent、跨 harness**。Pi 和 Codex 已有原生连接器，共用同一套搜索、读取和写入工具。其他 harness 可以通过采集 API 或 stdio MCP 接入。
- **统一记忆**。浏览器和 Agent 访问同一个工作空间，可以查原文、核对新旧决策的分歧，并把多条带来源的记忆综合为专题。

[▶ 观看《MARS × CoForge · 一次确认，团队同步》](assets/mars-coforge-v5.mp4?raw=true) · 58 秒 · 1080p · [MP4 文件](assets/mars-coforge-v5.mp4)（9.5 MB）

客户评审会改期后，成员 A 分享时间和地点，成员 B 接手准备日程和通知。片中业务数据为模拟数据，两个助手生成的都是草稿。

| 视频时间 | 看点 | 技术说明 |
| --- | --- | --- |
| 00:04 | 六路如何合并候选 | [检索信号、权重和融合公式](#六路如何合并排名) |
| 00:10 | 同样取十条，为什么多答对 17 题 | [三组离线对照](#离线实验与对照) |
| 00:16 | 已有时间后，怎样优先补齐会议室 | [CES 示例与 00:21 的公式推导](#ces-如何补齐证据) |
| 00:30 | 在 Pi 写入，在 Codex 找回 | [跨客户端读写和团队交接](#评审会改期示例) |
| 00:35 | 选定共享范围，两位助手按任务读取 | [小组授权和只读召回](#把个人结论发布到协作小组) |
| 00:50 | 如何验证下一次交接是否更可靠 | [元进化的验证思路](#如何检验复盘方法) |

### 评审会改期示例

| 步骤 | 评审会示例 | 数据范围 |
| --- | --- | --- |
| 跨客户端接续 | 成员 A 通过 [Pi](#pi) 扩展写入会议变更，在 [Codex](#codex) 通过 MCP 查找、读取 | 两个客户端连接同一获授权的个人空间 |
| 发布结论 | 成员 A 预览接收人，确认将「周四 15:00，302 会议室」发布到项目交付组 | 小组收到填写的标题和结论。原始私聊继续留在个人空间 |
| 选取来源 | 小组所有者分别授权成员 B、日程助手和通知助手。两个助手的团队记忆来源均选该小组 | 成员身份和 Agent 身份分别核验 |
| 按任务读取 | 成员 B 提交「客户评审会改期安排」。日程助手拟日程，通知助手拟文案 | MARS 在读取前后检查权限。执行助手、委托人、当前受众都必须有权访问，任务召回只读 |

**验证范围。** 本地测试使用模拟模型，确认 Pi 写入的记忆可由 Codex 读取。另一次测试使用两个模拟 Agent 身份，按相同任务标题从同一小组读到同一条记录。视频用真实页面组件演示草稿，没有操作日历或发出通知。旧版小组任务召回走独立授权接口，标准托管 App 只支持显式检索。以上实验采用本地对话语料。托管小组结论没有对话轮次，CES 只使用问题词覆盖度，不能套用下列实验分数。

### 如何检验复盘方法

今天你纠正了一个 Agent，明天换另一个接手，它也能从共享记忆里查到哪条决定变了、为什么变、依据在哪里。MARS 正在探索「元进化」——让 Agent 从每次协作中改进复盘方法，再用全新的任务检验，团队是否越来越擅长从经验中学习。

元进化仍是研究方向。评审会的结论是「周四 15:00，302 会议室」，可迁移的做法是「会前核对最新时间和地点」。用未参与复盘的改期任务分别测试原方法和新方法，固定模型与可见记录。统计每组任务中遗漏时间或地点的比例，另查是否仍引用过期安排。下文离线实验衡量检索与问答，尚未验证这种复盘策略。

## 离线实验与对照

采用腾讯 [GroupAssistBench 固定版本](https://huggingface.co/datasets/tencent/GroupAssistBench/tree/a2f96cdc11087b4f8c18a2ebb2cab76f3ab77e4e/dataset) 的中文 L1 authored 子集，44 个群，D1、D2、D3 各 60 题。每题只看本群提问前的历史。向量使用 `text-embedding-3-large`。DeepSeek-V4-Flash 分两次调用作答和盲判，判分时隐藏方案名。同源模型和单次生成可能带来偏差。以下区间均按群配对重抽样 5,000 次，未校正多组比较。

**实验一 · 直接取前十条。** 各方案使用同一回答提示词。两路对照保留向量和 BM25 的权重，六路再加入另外四路。命中表示至少找到一条参考消息，找齐要求覆盖所有参考轮次。

| 检索方案 | 答对 / 180 | 正确率 | 命中题数 | 找齐题数 |
| --- | ---: | ---: | ---: | ---: |
| 纯 BM25 | 39 | 21.7% | 66 | 27 |
| 向量 + BM25 | 46 | 25.6% | 85 | 31 |
| MARS 原基础模式，取十条 | 52 | 28.9% | 77 | 31 |
| 纯向量 | 53 | 29.4% | 79 | 30 |
| **MARS 六路融合** | **63** | **35.0%** | **102** | **38** |

与两路相比，六路改对 18 题、改错 1 题，净增 17 题，正确率提高 **9.4 个百分点**，95% 区间为 +5.2 至 +14.1 个百分点。相比纯向量，六路多答对 10 题，差异区间为 0.0 至 +11.2 个百分点。相比取十条的原基础模式，六路多答对 11 题，区间为 +0.6 至 +11.5 个百分点。

<details>
<summary>逐路消融：去掉哪一路，答对数变化最大？</summary>

| 移除的投票 | 答对 / 180 | 相对完整六路的题数变化 | 找齐题数 |
| --- | ---: | ---: | ---: |
| 向量 | 46 | −17 | 31 |
| BM25 | 54 | −9 | 39 |
| 实体 | 64 | +1 | 39 |
| 主题社区 | 63 | 0 | 39 |
| 标签 | 64 | +1 | 38 |
| 关系图 | 51 | −12 | 32 |

每次只去掉一路投票，保留共享特征。移除向量、关系图或 BM25 时下降较大，移除实体或标签反而多答对 1 题。不同路径会命中同一条记录，不能把各路变化直接相加。

</details>

**实验二 · 固定每题候选条数，再交给模型深搜。** 两组都经过模型挑选和按需核对，区别在于提供给模型的候选内容与顺序。

| 检索方案 | 答对 / 180 | 正确率 | 命中题数 | 找齐题数 |
| --- | ---: | ---: | ---: | ---: |
| 原深搜 | 65 | 36.1% | 127 | 51 |
| 六路候选 + 原深搜 | 76 | 42.2% | 130 | 52 |

25 题改对、14 题改错，净增 11 题，但最终引用找齐只增加 1 题。正确率差异的 95% 区间为 −1.1 至 +12.5 个百分点，当前证据不足以确定提升能否稳定复现。

**实验三 · 固定六路候选和模型初选，比较 CES。** 本轮重新生成基线答案，得分从上轮的 76 变为 72。只在同轮内比较。改动题数指初选证据集合发生变化的题数。

| 选择策略 | 答对 / 180 | 相对本轮基线改对 / 改错 | 改动题数 | 最终引用找齐题数 |
| --- | ---: | ---: | ---: | ---: |
| 六路深搜，保留模型初选 | 72 | — | 0 | 51 |
| 仅问题词覆盖 | 71 | 9 / 10 | 139 | 51 |
| 仅对话覆盖 | 71 | 12 / 13 | 147 | 49 |
| CES 联合覆盖 | 74 | 12 / 10 | 158 | 50 |
| CES 保守替换，事后回放 | 74 | 3 / 1 | 28 | 50 |

两种 CES 策略都答对 74 题。保守规则让改动题数从 158 减至 28，**减少 82.3%**，同时避免了 9 次改错、放弃了 9 次改对。该比例只衡量改动题数。规则在看过首轮覆盖结果后制定，按选中的证据回放已保存的回答。相对同轮基线，正确率差异的 95% 区间为 −1.1 至 +3.3 个百分点，仍需新样本验证。

离线实验使用完整历史。[本地实验模式](ledger/six.py) 从最近 512 条可见记录和原两路候选中提取特征，只有可识别对话的记录参与邻近覆盖。基础模式仍为默认。以上数字不能代表线上效果、跨群授权或 CoForge 任务召回表现。

### 论文草稿和复核方法

| 预印本草稿 · Preprint drafts | 阅读 | 源码 |
| --- | --- | --- |
| 对话记忆何时需要换证据？ | [中文 PDF](papers/ces/ces-zh.pdf) | [中文 LaTeX](papers/ces/ces-zh.tex) |
| When Should We Replace Evidence in Conversational Memory? | [English PDF](papers/ces/ces-en.pdf) | [English LaTeX](papers/ces/ces-en.tex) |

两版均为预印本草稿，尚未提交 arXiv。[实验一和二的群级统计](experiments/results/retrieval.csv) 与 [实验三的群级统计](papers/ces/groups.csv) 只包含匿名汇总。前两组表中，直接排序与消融的 `wins`、`losses` 以 `two` 为基线，深搜以 `deep` 为基线。[实验三的复核说明](papers/ces/README.md) 包含等量随机对照。

在仓库根目录运行以下命令。前两条仅依赖 Python 标准库，复算已有判分和置信区间，不会重新调用模型。最后两条安装实验依赖并运行算法测试。

```bash
python3 experiments/results/verify.py
python3 papers/ces/verify.py
python3 -m pip install -r requirements-deep6.txt
python3 -m unittest experiments.test_chat_fusion experiments.test_evidence_pack
```

## 运行

需要 Python 3.10 或更新版本，并且 Python 自带的 SQLite 支持 FTS5 与 trigram 分词。网页使用原生 HTML、CSS 和 JavaScript。基础服务使用 Python 标准库，互补深搜另有可选依赖。

启动命令见[自己安装 MARS](#自己安装-mars)。

默认监听本机，浏览器打开 [MARS](http://127.0.0.1:14243/)。内网部署时，用 `--host` 传入服务器自己的 IPv4 地址，其他设备从该地址访问 14243 端口。内网访问默认使用用户名 `ledger` 和数据目录中的 `web-access-token` 登录。使用 `--no-browser-login` 时，能够连到该服务的设备可以直接读写网页里的记忆。

数据库和凭证默认保存在 `~/.local/share/memory-ledger/`。连接器使用单独的 `access-token`，并从数据目录的 `endpoint` 文件发现服务地址。独立测试可用 `--data` 更换服务数据目录，连接器使用对应的 `LEDGER_DATA`。

### 按需查看本机文件引用

一条长期记忆可以关联多份资料。例如把「评审改到周五」关联到会议纪要第 2 行和测试报告第 8 页。搜索返回记忆，打开详情才列出来源，点击「查看片段」再核对版本并读取选定范围。默认关闭，限可信单用户的本机独立服务。CoForge 托管 App、团队发布和 `MARS_PRIVATE_STARTUP` 私库不会借此读到本机文件。

**先用合成资料试用。** 在仓库根目录执行下列命令。需要 POSIX 主机，运行期间让这个终端保持打开。在另一个终端启动 Pi 或 Codex 时，给连接器传同一个 `LEDGER_DATA` 目录。

```bash
demo="$(mktemp -d)"
printf '演示议程\n评审改到周五，等待集成测试。\n其他议题\n' > "$demo/纪要.md"
printf '阶段,日期\n验收,周五\n' > "$demo/计划.csv"
printf '%s\n' '{"default":["纪要.md","计划.csv"]}' > "$demo/sources.json"
echo "LEDGER_DATA=$demo/data"
python3 -m ledger.server --port 0 --data "$demo/data" --source-manifest "$demo/sources.json"
```

1. 打开终端输出的本机网址，在默认空间新建长期记忆，写下「评审改到周五」。在详情的「关联资料」中点「关联文件」，选择纪要，把起始行和结束行都设成 2。预览，确认关联。再关联计划第 2 行。
2. 重新打开记忆，点选一个来源。只返回该范围的文字。关掉服务或删除清单中的路径即可停止后续读取。要永久移除这条链接，在详情中点「解除关联」。重新加入相同文件会恢复仍存在且版本匹配的引用。
3. 如果原文件变化、记忆标题、正文或事件时间变化，旧引用暂停提供内容。核对后先解除旧关联，再预览并关联新版本。移动到另一个空间或删除记录会删除关联。本机引用不随常规 JSON 备份导入导出。

**文件清单。** JSON 对象的键为本机空间 ID，值是相对清单所在目录的文件路径数组，每个空间最多 512 项。只列出可以交给这个本机服务的可信文件。不能用绝对路径、上级路径或符号链接。每个文件最多 16 MiB。服务只允许回环地址。运行在同一主机上的其他程序也可能访问本机网页，勿用于共享主机、端口转发或远程代理。空间只用来组织该用户的数据。所有能访问该独立库的客户端都可以读已关联的片段。需要按用户或 Agent 分权时不要启用。

| 资料 | 可选范围 |
| --- | --- |
| UTF-8 Markdown、TXT、CSV | 从 1 开始的文本行，最多 80 行。CSV 按物理行计 |
| 有文字层的 PDF | 一页，不支持 OCR 或加密文件 |
| XLSX | 指定工作表、最多 80 行的 A 至 Z 列。返回公式文本，不计算公式 |

PDF 和 XLSX 需给服务使用的 Python 环境安装 `python3 -m pip install -r requirements-sources.txt`。限制读取进程的资源，大型或损坏的文档可能无法解析。每次核对整个文件的 SHA-256。单段最多 65,536 个字符，每次返回不超过 4,000 个字符。渐进式加载限制传入上下文的内容，服务仍需在本机读取文件核对指纹。

**Pi 和 Codex。** 调用 `ledger_search` 后，使用 `ledger_read(id)` 取得 `file_references`，再用 `ledger_read(id, reference_id)` 读取所需片段。续读传入上一页的 `next_offset` 作为 `offset`。只有 `available` 带正文。引用状态可区分未核对、已变更、缺失、撤权和读取失败。客户端无需提供本机路径。引用表只存定位信息和版本指纹。模型、客户端会话或已开启的对话采集可能保留用户或工具已引用的内容，解除关联无法撤回这些副本。

### 首次设置模型

如需向量和六路检索，在仓库根目录、同一 Python 环境中运行以下命令。普通启动不会下载模型。

```bash
python3 -m pip install -r requirements-deep6.txt
python3 -m ledger setup-models
```

引导仅监听本机临时端口。没有桌面的内网服务器可运行 `python3 -m ledger setup-models --terminal`。退出用 Ctrl+C。它不修改系统配置、现有记忆、Agent 绑定或团队权限。

- **使用本机模型**。先[安装并启动 Ollama](https://ollama.com/download)。引导会[检查本机清单](https://docs.ollama.com/api/tags)，列出缺少的 [Qwen3 Embedding 0.6B](https://ollama.com/library/qwen3-embedding:0.6b) 和 [Qwen2.5 3B](https://ollama.com/library/qwen2.5:3b)，确认后才[下载](https://docs.ollama.com/api/pull)。两者合计约 2.54 GB，实际以仓库版本为准。请核对 Ollama 所在卷的可用空间。取消时等待当前请求或进度更新，已下载文件保留。断网后重新检测，已安装的模型会跳过。离线环境可先在 Ollama 导入同名模型。
- **使用已有内网或云端服务**。按[模型配置](#语义检索和知识问答)设置环境变量，再选择验证已有服务。此路径不下载模型。验证会向指定服务发送合成样本，可能计费。只在允许该服务处理实际记忆时才启动正式服务。
- **核对结果**。临时库写入 12 条样本，实际生成向量、查询、排序并核对 10 条原文。各路计数可能为零。没有向量命中或只运行了基础检索时不会报六路通过。CES 单列选择状态。测试反映当前连接和流程，不衡量模型质量，也不会切换 Pi、Codex 或 CoForge Agent 的来源。

验证后按页面给出的命令启动。使用本机组合时运行 `python3 -m ledger.server --ollama`，它只用上述两个本机模型，不复用远端模型密钥。使用已有服务时在同一环境中运行 `python3 -m ledger.server`。在网页搜索中选择六路或互补深搜。运行时的模型故障仍可能导致某次检索降级。

## 接入 Agents

### Pi

将路径交给 Pi 的扩展加载器。下列命令只运行 MARS 扩展，适合第一次验证。

```bash
pi --no-extensions -e "$PWD/connectors/pi.ts"
```

要与已有的 Pi 扩展一起加载，去掉 `--no-extensions`。长期使用可以把扩展文件链接到当前 Pi 的扩展目录。沿用两套带自动保存的插件时，两边会各自保存对话。

打开新 Pi 会话时读取启动简报、置顶记忆和当前项目的近期决策。回合结束时同步当前分支里用户和助手的文字，也会在切换、压缩或关闭前补同步。连续回合使用服务端确认过的增量，检查点冲突时重试完整快照。Pi 提供 `ledger_search`、`ledger_read`、`ledger_remember`、`ledger_revise`、`ledger_working_memory` 和 `ledger_synthesize` 工具。

### Codex

在这个目录执行安装器。它向目标 Codex 配置目录的 `hooks.json` 合并本项目的四个 hook，并打印注册 MCP 的命令。

```bash
python3 -m ledger codex-hooks
codex mcp add memory-ledger -- python3 "$PWD/connectors/codex_mcp.py"
```

使用 `python3 -m ledger codex-hooks --home /path/to/codex-home` 可以生成隔离配置。重启 Codex，在 `/hooks` 审核 MARS 的命令。记忆库运行时，`SessionStart` 注入简报，`UserPromptSubmit` 根据续接语句提示去查历史，`Stop` 和 `SessionEnd` 更新同一个会话记录。MCP 和 Pi 使用相同的工具名：`ledger_search`、`ledger_read`、`ledger_remember`、`ledger_revise`、`ledger_working_memory` 和 `ledger_synthesize`。原先的 MCP 短名仍可调用。

Codex 的 `[mcp_servers.memory-ledger]` 支持 `default_tools_approval_mode = "writes"`，允许搜索和读取直通，并保留对显式写记忆工具的审核。Hooks 有独立的信任设置。配置项见 [Codex 配置参考](https://learn.chatgpt.com/docs/config-file/config-reference)。

Codex 内置 Memories 由 Codex 自己配置。若切换工作空间，启动客户端时设置 `LEDGER_SPACE` 为网页显示的 Space ID。临时隐私会话可以在启动客户端时设置 `LEDGER_CAPTURE=0` 来停用本项目的自动采集。

### 已有会话

命令行默认只预览最近的会话，添加 `--apply` 才写库。可传一个或多个 JSONL 路径，`--limit 0` 表示处理选定范围内的全部文件。

```bash
python3 -m ledger import-history pi --limit 20
python3 -m ledger import-history codex --limit 20 --apply
```

网页的「连接与备份」也接受一个 Pi 或 Codex JSONL 文件，先预览再导入。会话以来源和原生会话 ID 去重，文件修改时间用于判断版本。命令行导入与实时采集共用一套索引。删除会话后，该会话的标记会阻止运行中的连接器重新导入。不同编辑器的会话格式由各自适配器解析。

### 更正、撤回和查旧版本（主干源码）

问“周报现在周几交”时，默认查询当前记忆。问“原来周一交，后来怎么改了”时，指定历史检索。已经安装的旧发行包需要升级到含此改动的版本，服务与连接器需配套更新。

| 用途 | Pi 和 Codex 本机工具 | 参数示例 |
|---|---|---|
| 读当前版 | `ledger_read` | `{"id":"记忆ID"}`，取返回的 `version` |
| 更正 | `ledger_revise` | `{"id":"记忆ID","expected_version":1,"action":"correct","title":"周报时间","body":"周五交","reason":"评审会改期"}` |
| 用旧文字查找 | `ledger_search` | `{"query":"周一","include_history":true}` |
| 按版回读 | `ledger_read` | `{"id":"命中ID","version":1}` |
| 撤回 | `ledger_revise` | `{"id":"记忆ID","expected_version":2,"action":"withdraw","reason":"停止收集周报"}` |

- 只在用户明确更正或撤回时写入。更正要提交完整新正文，旧标题含过时信息时也要更新标题。可附同一空间的新 `origin` 和 `origin_message`。未给新依据时，旧引用留在旧版。版号冲突时先重读并核对，不能盲重试。客户端可能要求批准写入。
- 本机 HTTP 对应 `POST /api/entries/{id}/revise?space=default`、`GET /api/search?q=周一&include_history=1` 和 `GET /api/entries/{id}?version=1`。历史模式只搜索记忆标题和正文，按完整词、中文相邻字对、当前状态和时间排序。显式审计在授权空间内扫描，不把历史送入向量模型。结果给出命中版本、最新版本和撤回状态。记录时间表示入库时间，不等同于事实发生时间。
- 撤回保留历史，不自动恢复前版。旧对话、独立笔记、手写简报或旧专题里可能仍有原话。删除与撤回不同，删除会连同版本记录一起移除。单独绑定的 Agent 私库要在已有 `runtime.tools` 基础上开启 `runtime.revisions`，版本为内容摘要，使用搜索返回的 ID 和对应版本。历史权限不包含原始消息或会话备份权限。
- 独立 Space 的工具名为 `mars_search`（关键词参数 `q`）、`mars_read`、`mars_revise`。可写个人或 Agent 空间支持对本空间写入的记忆修订。小组写入端对已发布结论只能生成提议，返回的 `proposal` 不会自动送达或生效。将其交给原发布者，核对组、共享 ID 和版号，在新版网页从原个人记录进入“向小组发布结论”，选择目标组后点“查看发布历史与撤回”。原发布者可查最近 100 个旧版本，选择更正或撤回，填写原因并预览确认。也可由原发布者通过原发布接口提交提议，再带确认值提交。受众或版号变化需重新核对。只读客户端和标准 App 不能据此读取旧正文或私有出处。普通小组笔记与上游团队镜像不走这个更正入口。

## 日常使用

- 「对话记录」按来源筛选，打开后可以翻页读原文，或从整条会话、某条消息提炼出长期记忆。
- 「长期记忆」支持分类、标签、置顶、编辑和恢复历史内容。记忆可附实体、别名、实体关系和属性值。来源关系、手工关联和实体边都可在「知识图谱」中查看。
- 「专题」从至少三条独立记忆综合出带编号引用的长期参考。点击编号可打开记忆，再回查原会话。来源内容或分歧判断变化时，专题会标记相关来源待更新，重新综合会保留历史版本。
- 「资料库」支持手写内容与 Markdown、文本、CSV、JSON 等文本资料。顶部搜索覆盖当前 Space 的记忆、对话原文和资料。
- 「启动简报」按 Space 管理。连接器在启动时读取简报、置顶记忆，以及当前项目最近的决策、偏好、流程和对话标题。项目按采集时的工作目录匹配。
- 「连接与备份」可以导出 JSON、合并到现有库或恢复到新库。导出包含 Space、会话、消息、记忆版本、资料、关联和删除标记。凭证和可重建的检索索引由服务单独管理。

### 记忆时间线（个人版）

在「知识图谱 → 记忆时间线」筛选事项、项目或值。选择一项，先看当前结论或待核对的备选，再展开变更经过、证据摘录和原始消息。打开单条长期记忆，也能查看其中各项事实的演变。

例如，分别保存「客户评审会的时间是周三。」「客户评审会的时间改为周四。」。在「核对分歧」选择采用较新记忆，预览结果后保存。再收到周四的确认时，时间线保留两条依据。后来如果明确改回周三，新通知仍要核对。点「修正判断」可改判或撤销，撤销把这项判断恢复为待核对。其他判断仍然有效。

- 同一空间内按项目、实体、属性、适用范围区分事实。两场会共用一条记录时，各自判断。每周例会等同名事项可用「实体与关系」中的范围区分场次。
- **按发生时间**回看截至某天发生的变化，会计入后来补录的材料和当前判断。新建或编辑记忆时可填写作出决定的时间，界面用本地时区。未填时依次采用原消息时间、录入时间，并显示依据。
- **按录入时间**回看截至某天已保存的材料和当时有时间戳的判断。只使用当前可见且此后未编辑的记录。旧库缺少时间戳的判断不向过去推算，已删除的记忆和改写前的正文不会在回看中复原。
- 图谱随时间线筛选显示最多 80 条匹配记忆及其演进关系。搜索保留可追溯的历史命中，标注历史值。问答会收到各项事实的状态和后续证据。启动简报会排除已被替代的值。判断仅覆盖识别出的结构化事实，原文保留供查证。

个人版接口支持在写记忆时传入带时区的 `event_time`。例如 `2026-12-06T09:00:00+08:00`。查询用 `GET /api/timeline?space=default&axis=event&until=2026-12-06T23:59:59Z`。视角可选 `event` 或 `recorded`，可传 `q`、`entry` 和 `offset`，每页 12 项。分歧接口 `PATCH /api/conflicts/{id}` 接受 `preview: true` 预览影响。提交时带上预览返回的 `revision`，证据或判断变化后需刷新。

### 语义检索和知识问答

默认使用 SQLite 关键词索引。完整关键词匹配为空时，搜索会尝试匹配独立词和中文片段。若要开启语义检索、带来源的问答或网页中的提炼草稿，可以为服务进程配一个兼容 OpenAI JSON 接口的推理端点。只配置嵌入模型即可使用语义检索，只配置对话模型也可以基于关键词结果问答。可以选择本地推理服务，也可以显式选择自己的远程服务。

```bash
export LEDGER_AI_URL=http://127.0.0.1:11434/v1
export LEDGER_EMBED_MODEL=你的嵌入模型名
export LEDGER_CHAT_MODEL=你的对话模型名
python3 -m ledger.server
```

需要鉴权的接口从服务进程读取 `LEDGER_AI_KEY`。语义索引在后台对文本分段，覆盖完整消息和资料正文，更新时复用已有片段的向量。Pi 和 Codex 的 `ledger_search` 会合并语义与关键词结果，可以用 `source` 或 `collection` 缩小范围。命中对话片段时，可将结果中的 `id`、`message_id` 和 `text_offset` 传给 `ledger_read`，也可以在网页打开对应消息。配置远程模型时，用于索引、问答或提炼的文本会发送到该端点。

模型名包含 `Qwen3-Embedding` 时，查询会带上该模型建议的检索指令格式。可以用 `LEDGER_EMBED_QUERY_PREFIX` 为兼容端点指定自己的查询前缀，或用空字符串关闭前缀。正文索引保持原文分段。格式见 [Qwen3 Embedding 示例](https://github.com/QwenLM/Qwen3-Embedding/blob/main/README.md)。

### 自动提炼长期记忆

配置 `LEDGER_CHAT_MODEL` 后，在服务进程设置 `LEDGER_AUTO_DISTILL=1` 并重启。后台会扫描已采集或导入的对话，为有原文证据的决策、偏好、事实、流程和经验生成独立记忆。每条记忆链接到支持它的消息。服务会核对模型提供的引文，保存成功的记忆和进度一起提交。服务重启后，会从已处理的位置继续，模型故障时会重试。启用时，已有库也会进入处理范围。

首次试用可使用独立 `LEDGER_DATA`，用 Pi 保存一条实际决定，再用同一 Space 的 Codex 搜索并打开来源消息，或反过来验证。后台提炼要求模型响应，关键词搜索和手动保存可离线工作。

### 实体关系、分歧和专题

在任一长期记忆里打开「实体与关系」，可登记实体别名、关系和有范围的属性。正文也支持可直接识别的格式，例如 `Redis | TTL = 10 分钟` 和 `订单服务 -> 使用 -> Redis`。常见的中英文单句属性表述也可参与比对。实体或别名命中后，检索会沿着一跳关系找到相关记忆和专题，并展示命中路径。

「知识图谱」会列出同一 Space 和适用范围内对同一实体属性给出不同值的证据。可以确认较新或较早的记录、标记适用于不同情况，也可以留待核对。两个来源都可以回查。标签能形成实体，三个独立来源共享同一实体时会建议综合专题。也可以在「专题」手选来源，或让 Agent 调用 `ledger_synthesize`。

配置 `LEDGER_CHAT_MODEL` 后，可以在记忆详情点击「分析知识」，也可设置 `LEDGER_AUTO_KNOWLEDGE=1` 让后台分析记忆并核对原文引文。配置聊天模型时，专题正文由模型综合并校验引用编号。没有模型时，专题依据已提取的属性、关系和分歧生成可回查的结构化内容。

### 后台记忆与专题审核

- **L0 原始记录。** Pi、Codex 或其他接入工具采集会话，来源消息保留稳定定位。
- **L1 阶段摘要。** 自动提炼会为会话阶段生成摘要和原文链接。后台根据当前记忆刷新项目简报，新会话可自动收到同一项目的简报。网页的「启动简报」还可查看当前空间或指定项目的摘要。
- **L2 结构化记忆。** 后台从会话提取持久决定、事实、偏好和流程，分析实体、属性与关系。检索可沿关系走最多三跳并显示知识演进。分歧并排显示，接受某个现行值后，旧值仍保留在原文和演进链中。
- **L3 长期专题。** 同一空间下同一主题有至少三条独立来源时，后台生成带逐条出处的待审核专题。同一会话中的重复证据只计一次。可以确认、编辑、忽略或恢复审核。已审核的正文保留原版本，新增、修改或删除证据时提示重新综合。忽略的专题从普通搜索中隐藏。

保存、修改和删除记忆或更新知识图谱后会自动安排扫描。服务也会定期复扫已有空间。任务进度保存在 SQLite，模型请求失败会重试。设置 `LEDGER_AUTO_CRYSTAL=0` 可关闭自动专题与背景扫描，手动综合仍可用。

「知识图谱」中的「后台审核」提供反复出现的流程、规则草稿、跨项目关联、记忆分类和重复项建议。采纳时保留证据链接。合并重复记忆会从搜索中收起重复项，并保留原记录。

聊天模型用于自动提炼、知识分析、专题综合和知识问答。要分开配置嵌入服务，可设置 `LEDGER_EMBED_URL`、`LEDGER_EMBED_KEY` 与 `LEDGER_EMBED_MODEL`。聊天模型需要支持 `/chat/completions`，语义检索需要另有支持 `/embeddings` 的模型。未配置嵌入时，关键词和图关系检索仍然可用。

## 接入更多工具

Pi 和 Codex 走同一个采集 API。以后给 Raft、Multica、CoForge 或其他工具写适配器时，只需把宿主会话转换成下面的格式。宿主对话格式或 hook 变化的处理集中在 `ledger/adapters.py` 和 `connectors/`。

向 `POST /api/capture` 发送 JSON。连接器从自己的数据目录读取 `access-token` 文件，放在 `Authorization: Bearer …` 请求头。完整快照的 `revision` 要随消息内容变更递增。没有原生自增版本时可用会话文件的微秒级修改时间。重试时沿用相同版本与消息 ID。相同版本的原样重试返回 `unchanged` 和原检查点。相同版本的消息有变化时返回 `revision conflict`，保留已保存的快照。连续追加可发送新增消息，并把上次确认的 `revision`、`count`、`checkpoint` 分别作为 `base_revision`、`base_count`、`base_checkpoint`。服务返回 `checkpoint mismatch` 时重试完整快照。新增来源使用不同的 `source` 标识。可向 `POST /api/connectors/{source}` 发送空对象记录连接状态。

```json
{
  "source": "another-agent",
  "native_id": "native-thread-123",
  "space": "default",
  "project": "/home/me/project",
  "revision": 1,
  "messages": [
    {"id": "u1", "role": "user", "text": "保存什么？", "time": ""},
    {"id": "a1", "role": "assistant", "text": "保存持久的项目决策。", "time": ""}
  ]
}
```

搜索用 `GET /api/search?space=default&q=数据库`，读原文用 `GET /api/entries/{id}`，获取启动简报用 `GET /api/context?space=default`，写长期记忆用 `POST /api/entries`。同机器连入的任何支持 stdio MCP 的客户端也可以直接运行 `python3 connectors/codex_mcp.py`，MCP 工具与 Codex 共用。

首版提供本地单用户核心流程。移动客户端、托管云、团队权限、第三方原生连接器和专用二进制文档解析属于后续工作。

### Space 授权 API 试用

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

试用支持关键词检索、读取与幂等新建。自然语句严格匹配为空时，使用同一 Space 的候选词检索。

#### 标准 CoForge App

人通过 CoForge 登录 MARS，在个人空间新建私人笔记。展开笔记，选择「向小组发布结论」，另写标题和正文，核对可见成员后确认发布。小组所有者在「小组成员」中选择「Agent · App 只读」，填写同一工作区的 Agent ID。旧的任务召回授权不会自动变成 App 直读权限，两者分别管理。

Agent 用 `spaces.list` 查看获授权的空间，再为 `memory.search` 和 `memory.read` 指定 `space`。协作小组仅返回已发布结论及其小组 ID、结论 ID 和版本，不返回私人笔记和来源标识。移除 App 授权后，后续请求立即失去该组访问权。安装不改变原生记忆设置。[注册与双组验收步骤](deploy/README.md#register-and-verify-the-read-only-app)

#### 既有团队镜像检索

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

#### 同机迁移及中断恢复

需要显式切换本机来源、重连、编辑或生成启动简报时，请使用[本地所有者操作](PRIVATE_OWNER.md)。下列底层操作供独立迁移与核对使用，切换期间不要混用。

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

#### 托管用户通过 CoForge 登录

注册 CoForge App 时使用 `<app-origin>/coforge/login/callback` 作为回调，并授权 `openid profile identity`。有受信 HTTPS 入口时，给同一个 `serve` 命令再加 `--coforge-client-secret-file`，用该文件提供 App 的客户端密钥。对浏览器公开托管登录页 `/`、`/coforge/portal.css`、`/coforge/portal.js`、`/coforge/login`、`/coforge/login/callback`、`/coforge/session` 和 `/coforge/logout`。

浏览器授权使用 PKCE。服务验证 CoForge ID token 后，从 CoForge UserInfo 取得当前用户和工作区。会话凭证保存在服务进程内，正常情况最多一小时，服务重启后重新登录。受保护请求重新检查 CoForge 的工作区授权。Agent App 和本地连接器各自使用对应的凭证。

登录后可在个人空间页面为 Pi 和 Codex 各建一个空间，也可在同一空间为两个客户端分别生成凭证。权限可以设置为只读或读写。每枚凭证只显示一次，请存入对应客户端的本机私有 token 文件。独立凭证可分别撤销。个人空间的目录和网页检索按登录的 CoForge 发行方、工作区及用户隔离；客户端凭证独立于浏览器会话，退出后仍有效，直到撤销。通过 HTTPS 入口把 `/coforge/personal-spaces` 和其子路径一起转发给 MARS。

**真人申请加入小组（接口）。** 同一工作区的受邀者登录后，可用自己的身份向指定协作小组申请。链接仅用于预填，提交申请不会授权。以下请求都要带当前登录人的 `X-MARS-Workspace` 和 `X-MARS-Member`，写操作要求同源。服务端根据登录资料确定工作区、姓名和成员 ID。下表路径相对于 `/coforge/personal-spaces/{space}/applications`。

| 操作者 | 请求 | 结果 |
| --- | --- | --- |
| 申请人 | POST 本路径，正文为 `{"role":"read"}` 或 `{"role":"write"}` | 返回申请 ID、目标组 ID 和角色。重复提交替换上次申请 |
| 组主 | GET 本路径 | 查看本组有效申请。确认工作区、组、姓名、成员 ID 和角色，遇到同名以 ID 区分 |
| 组主 | POST `/{request}`，正文为 `{"action":"approve","member":"成员 ID","role":"read"}` | 只允许原申请的成员和角色。使用 `reject` 拒绝。申请已更改或过期时返回 409，请刷新后重新审核 |

申请七天后失效，过期记录在下次提交申请时清理。直接调整同一真人的成员权限会使待审申请失效。申请仅适用于真人，普通 Agent 和 App 读者仍由组主分别管理。当前接口没有验证 Agent 的所有者，不能用于开启默认团队来源。


从 CoForge 的「记忆 → 空间」打开 MARS 时，网页会提示已有登录会话是否与来源工作区一致。遇到工作区不符，可退出 MARS 后重新选择工作区登录。

选择「新建空间」后，可以创建个人空间或协作小组。小组所有者可在「小组成员」使用对方 MARS「账号信息」中的 CoForge 用户 ID 添加成员，并在成员列表修改只读或读写权限。对方登录同一工作区即可看到空间，并可为自己的客户端生成对应权限的凭证。降为只读时撤销该用户的读写凭证，移除协作者时撤销其在这个空间取得的全部连接凭证。

#### 用 Pi 和 Codex 只读自己的云端个人记忆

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

[服务端开关和测试](deploy/staging/personal-clients.md)

#### 把个人结论发布到协作小组

从个人空间选择一条记忆，选定有写权限的小组，另填标题和结论。预览会列出小组所有者、人员和 Agent。确认前不会写入小组。小组只收到填写的内容，原始标题、对话和来源标识留在个人空间。请检查手写内容中是否包含敏感信息。小组里今后加入的成员也能看到已发布的记录，撤权不能收回已交付的内容。

再次从同一条个人记忆发布到同一小组会更新原记录。检索返回最新版本。预览后若成员、权限、原文或已发布版本发生变化，请重新预览。重启服务也会使未提交的预览失效。托管空间请在登录后的门户管理客户端，命令行签发仅用于独立空间。升级前应先检查既有托管空间是否有命令行签发的凭证并改用门户凭证。

标准 App 只支持显式选择空间后检索。应用令牌能证明当前 Agent 的身份，无法证明任务发起人、执行者、所有接收人及改派版本。托管端不提供旧的自动任务摘要接口，也不接受调用方自报受众。只有通用平台能提供可信上下文并支持返回前复核，才可重新评估自动召回。旧的签名接口仅保留在非托管的兼容服务中。

`memory.search` 和 `memory.read` 的 `citation` 包含来源、空间、条目 ID、版本和需要重新授权的 API 链接。引用只是历史证据。核对时给 `memory.read` 同时传入 `space`、`id` 和 `revision`。过期返回 409，已撤权或已撤回的引用不给正文。已知冲突使用 `conflictsWith` 和 `conflictWarning` 提醒，包含同组仍可读的显式冲突以及后台索引已识别且版本仍匹配的分歧。未提示也可能尚未完成分析。

小组清单每页最多返回 200 项，按名称和空间 ID 排序。响应包含 `nextAfter` 时，以 `?after=<nextAfter>` 取下一页。可用 `?space=<UUID>` 单独核验已选空间。两种操作都重新检查当前人员和 Agent 的权限。游标所在小组已撤权时请从首页刷新。

检索先保留严格命中及其顺序，余下名额用较宽的关键词命中补齐，并标记 `relaxed`。翻页、团队来源和有效期过滤在同一空间内计算。

#### 通过 stdio MCP 连接已授权的 Space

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

托管版也可以在 WorkBuddy 添加一个 `streamableHttp` MCP。每个连接绑定一个 Space，使用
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
下一次请求立即失效。配置反向代理时把相同 `/v1/spaces/…/mcp` 路径转发到托管 Space API。

## 验证

[自动检查](.github/workflows/ci.yml) 在拉取请求更新、推送到 `main` 或手动触发时运行。先验证未安装可选依赖的本地记忆，再验证 CoForge 身份、迁移与回滚、空间隔离、撤权和跨客户端交接。Chromium 会检查同版本冲突保留原记录和新版导入。Pi 和 Codex 使用临时目录及本地模拟推理服务。检查不使用生产凭证，不部署服务。WorkBuddy 真机和真实 CoForge 部署需单独验收。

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

### 本地搜索与知识问答模式

在本地网页的「搜索」或「知识问答」选择模式。默认使用基础模式。深搜会把当前空间内的候选片段、标题、标签和问题发送给已配置的问答模型。只在允许模型处理这些资料时开启。没有配置问答模型时，网页会禁用深搜。

| 入口 | 基础模式 | 深搜模式 |
| --- | --- | --- |
| `GET /api/search` | `mode=basic` 沿用 `hybrid` | `mode=deep` 比较关键词与向量各自前 30 条，去重后整组挑选最多 10 条 |
| `POST /api/ask` | 省略 `mode` 或传 `basic`，按原流程选 8 条 | 在 JSON 里传 `"mode":"deep"`，对日期、职责或原话问题做额外核对，保留与最终答复对应的来源 |

- 没有向量配置时可以只用关键词选材。模型重排失败或没有合法编号时回到基础检索，并用 `fallback` 说明原因。问答仍需可用的模型。问答加入冲突双方的来源后，引用列表可以超过初选条数。
- 对追问后续任务间隔的问题，可在一条消息对应一条记忆时提供三个标签，例如 `actor:u42`、`channel:g7`、`sent:2026-03-02T14:00:00+08:00`。检索确认完工消息后，按同空间、同来源、同项目、同一发言人的后续 90 天查找开工线索。只使用可信导入流程给出的稳定标识和带时区时间。缺少这些信息时只做整组挑选。标签不授予任何权限，也不验证消息的真实性。
- 此版本面向单用户本地服务，不改变共享空间、托管 CoForge 入口或 MCP 接口。跨群材料必须已获准放在同一个本地空间里，不提供跨空间查询。

#### 互补深搜（实验）

在启动本地服务的 Python 环境中运行 `python3 -m pip install -r requirements-deep6.txt`，重启后在「搜索」或「知识问答」选择「互补深搜（实验）」。需要配置问答模型。原有基础与深搜模式仍可选择，基础模式保持默认。

| 使用方式 | 调用 |
| --- | --- |
| 本地搜索 | `GET /api/search?q=上线审批&mode=ces` |
| 本地问答 | `POST /api/ask`，请求体示例为 `{"question":"谁批准了上线？","mode":"ces"}` |
| 纯六路对照 | 两个接口传 `deep6` 以跳过互补替换，沿用原六路深搜 |

选材分两步。模型先挑十条，算法固定前八条，以问题词和邻近对话的新增覆盖量重选末两条。只有提案恰好替换一条、保留全部已命中问题词并补充新词、被换掉的消息在原选中仍有前后三轮以内的同对话邻居时才接受。这个步骤无需再调用模型。无法确认对话关系的普通文档仍可参与六路排名，不会凭入库顺序互相充当邻居。

`selection` 描述初选阶段。`replaced` 表示替换一条，`retained` 表示保留原选，`no_context` 表示末两条缺少事件信息，`insufficient` 表示候选池无需重排或模型未选满。后续追问补查和冲突核对仍可能改变最终引用。

- 从当前空间按来源和类型筛选，取最近更新的 512 条可见记录，再加入原两路候选。每条取最多 850 字参与本地分词。依据向量、关键词、名词实体、名词共现社区、自动标签和关系图的排名投票，权重依次为 40、25、12、6、7、10。每路最多 30 条，第一个位置贡献权重除以 12，之后分母逐次加一。社区使用 Louvain，标签取高逆文档频率词。
- 关系图通过共享名词扩展。仅有上述完整事件标签的记忆才会按同一来源、项目和频道连接同一发言人及前后三条记录。普通文档不会按入库顺序推断对话。候选数等于原两路去重数，上限 60 条。新增信号可以引入原两路以外的片段。后续沿用原深搜的模型挑选、按需补查、冲突引用和版本校验。
- 成功时 `signal_counts` 显示各路投票条数，未命中的路为零。没有问答模型、两路起始候选均为空或重排失败时沿用原基础回退。缺少六路组件时使用原深搜，返回 `mode=deep` 和 `six_unavailable=true`。检查实际返回的 `mode`。图和分词在本地按请求构建，首轮需要加载分词词典。
- 运行 `python3 tests/complement_smoke.py`、`python3 tests/six_smoke.py` 和 `python3 tests/basic_deep_smoke.py` 检查三种模式。配置 Playwright 和 Chromium 后可运行 `node tests/deep_web.mjs` 测试两个窗口宽度下的实际 HTTP 路径，问答模型使用本地测试服务。
