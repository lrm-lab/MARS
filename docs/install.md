# 安装与升级

[返回 MARS 首页](../README.md)

## 自己安装 MARS

**Linux x86-64 正式版 0.1.0**。需要 Python 3.10+（SQLite 支持 FTS5 和 trigram）、Bash、GNU coreutils 和 curl。网页已打包，基础记忆和关键词搜索无需 Git、Node、pip 或模型服务。Pi 和 Codex 只在使用对应连接器时需要另装，已测 Pi 0.84.3 和 Codex 0.177.3。

**下载安装**　[GitHub Release](https://github.com/lrm-lab/MARS/releases/tag/v0.1.0) 已提供安装包和校验文件。以下命令校验通过后会在前台启动。

```bash
(set -eu; d=$(mktemp -d); trap 'rm -rf -- "$d"' EXIT; cd "$d"; v=0.1.0; f=mars-$v-linux.pyz; u=https://github.com/lrm-lab/MARS/releases/download/v$v; for p in "$f" "$f.sha256"; do curl -fsSL --proto '=https' "$u/$p" -o "$p"; done; sha256sum -c "$f.sha256"; python3 -I "$f" --start)
```

**离线安装**　从同一次 [MARS CI](https://github.com/lrm-lab/MARS/actions/workflows/ci.yml) 下载并解压 `mars-linux-<提交号>`，或从 Release 下载同版的两个文件，在两者所在目录执行。

```bash
(f=mars-0.1.0-linux.pyz; sha256sum -c "$f.sha256" && python3 -I "$f" --start)
```

保持终端打开，访问 [本机工作台](http://127.0.0.1:14243/app/local.html) 或[经典页](http://127.0.0.1:14243/)，新建一条记忆后用标题搜索。按 Ctrl+C 停止，下次运行 `~/.local/bin/mars serve`。端口冲突时可加 `--port 14245`。默认沿用 `~/.local/share/memory-ledger/`，旧库用其他目录时，启动前在服务和对应客户端终端都执行 `export LEDGER_DATA="/绝对路径"`。

**接入客户端**　在另一个终端按需运行 `~/.local/bin/mars pi` 或 `~/.local/bin/mars codex`。前者为本次 Pi 加载扩展，后者为本次 Codex 加载名为 `mars_local` 的 MCP。两者默认连接同一个人的本机库，保留已有设置，按客户端提示审批工具调用。Pi 会读取启动简报，默认不自动保存对话。仅在愿意同步该会话时运行 `LEDGER_CAPTURE=1 ~/.local/bin/mars pi`。需要隔离的库应分别启动服务，指定不同目录、端口并让每个客户端使用各自的目录。独立私库加授权共享空间见[长期接入](../LOCAL_TRIAL.md#长期接入)。

**连接托管协作小组**　先运行 `~/.local/bin/mars --help`。正式版 0.1.0 没有 `pair-published`。Agent 自行配对还需帮助中列出 `--browser`。有兼容版本且小组「客户端」显示配对入口时，可按[小组设备配对](spaces.md#小组设备配对)自动保存只读配置。旧版连接器仍可选「旧版连接器 · 手动配置」。请勿将设备目录或配对码发给 Agent。

可选的 `~/.local/bin/mars codex-hooks install` 会向当前 `CODEX_HOME`（默认 `~/.codex`）合并四个 hooks，影响该配置下今后启动的 Codex。重启后用 `/hooks` 检查命令再信任。启用后会注入简报、提示查找历史并自动采集会话。撤销用 `~/.local/bin/mars codex-hooks remove`，仅移除本安装器生成且未改动的条目。即使没有 MCP 工具，已信任的钩子也可能注入简报并上传会话。

**同机已有 Codex 配置时**　默认安装不注册常驻 MCP。启动前可在 Codex 的 `/mcp` 和 `/hooks` 分别检查服务和钩子。若已有 `memory-ledger` 或 `memory_ledger`，再用 `mars codex` 可能同时加载两套工具。关掉本次进程会结束 `mars_local`，不会移除旧服务。`codex-hooks remove` 也不会删除它或清除旧会话。

**同机运行托管 Agent 时**　不要共用个人的客户端目录。每个 Agent 启动前，宿主要分别指定独立配置、会话目录和获准访问的私库。仅改变工作目录无法隔离用户级工具和钩子。参见[私库启动约定](../PRIVATE_OWNER.md#codex-专用启动参数)。

**升级与卸载**　先停服务和客户端，备份整个数据目录。用新版发布页给出的固定版本命令安装，再重启客户端。重复安装同一版本会核对已有文件。运行 `~/.local/bin/mars --version` 查看版本，搜索一条旧记忆确认升级成功。卸载前若启用过 hooks，先在对应配置下撤销。用 `readlink ~/.local/bin/mars` 确认指向 `~/.local/opt/mars/<版本>/mars` 后，删除该软链接和程序版本目录即可。保留记忆目录和客户端配置。

## 在 Pi 和 Codex 中使用托管个人记忆

此功能需要支持 `mars connections` 的候选安装包和配套的托管服务。正式版 0.1.0 不含此入口。先在自己的 Linux 账号下运行 `~/.local/bin/mars --help`。以下命令假设 `~/.local/bin` 在 PATH 中。

1. 从管理员处核对 MARS 服务地址。已配置 `MARS_CLOUD_ORIGIN` 时，直接运行 `mars connect Pi` 或 `mars connect Codex`。未配置时，在命令后加一次可信的 HTTPS 服务地址，例如 `mars connect Pi https://mars.example.org`。示例地址需替换。两个客户端分别连接。
2. 浏览器打开后用 CoForge 登录，核对账号、工作区、默认个人空间、客户端名称和终端上显示的十位设备编号。不符就取消，回到正确账号后重新连接。首次登录前终端不知道你打算用哪个账号。
3. 默认选项为「确认只读连接」。仅在需要新建、更正或撤回个人记录时勾选「允许写入个人记忆」，再点「确认读写连接」。没有勾选框时，此次只允许读。原只读连接保持原权限。MARS 不会自动将聊天存入个人空间或发布到团队。
4. 回到终端，检查回执中的 `space`、`role`、`connection` 和 `readback`。空库显示 `empty`，有数据时显示首条回读的记录编号和版本。写权限对应 `personal-write`，只读对应 `personal`。中断或回读失败时，先在网页的「客户端」核对并撤销未使用的授权。
5. 复制终端给出的启动命令。以后用 `mars connections` 离线查看本机保存的编号、客户端、权限、服务地址和空间。运行 `mars pi --connection 0123456789` 或 `mars codex --connection abcdef0123`，把示例编号换成对应客户端的实际编号。只有本次启动使用选中的连接。省略连接参数仍走原启动方式。已撤销的编号可能仍在本地列表里，启动时会联网校验，失败即停止。
6. 需要停用某一端时，在网页「客户端」中按名称和编号撤销该连接。另一个客户端和原有只读连接独立管理。

若浏览器未自动打开，可给连接命令追加 `--manual`，在同一台电脑打开一次性地址。仍无法使用时，手动后备为 `mars pair-write 服务地址 空间ID 全新目录`，本人在网页确认配对码，再用 `mars pi --personal-write-profile 文件路径` 或对应 Codex 命令启动。手动目录及旧版配置继续按文件选用。不要转发一次性链接、配对码、令牌或设备目录。

### 断开连接后，客户端还保留什么？

断开会阻止这项授权下的后续读取，已读内容可能仍在客户端的会话历史中。处理敏感内容时，建议新开会话，避免续接含旧正文的对话。新开会话不会清除旧记录。

以下结果限于 MARS `a223662` 的个人读写配置、Pi 0.84.3 和 Codex CLI 0.177.3。测试使用隔离目录和本地脚本模型，其他版本、插件或宿主的行为可能不同。

- **会话记录**　默认续接时，两端都把先前读取的正文带入了模型请求，即使再次读取已被拒绝。新会话未带入测试正文。Pi 的 `--no-session` 和 Codex 的 `exec --ephemeral` 对照中，未发现会话文件留存测试正文。
- **原生记忆和本机库**　这次在客户端原生记忆目录、Codex 记忆库和 MARS 本机库中均未检出测试标记。会话文件由客户端另行管理。
- **终端输出**　即使使用 `--ephemeral`，Codex 的标准错误输出仍包含用户输入。分享终端记录前请检查并遮盖敏感内容。

## 交给 Agent 安装并验收

给 Agent 这一行命令，下载并校验同一版本，只安装并报告版本号。也可用上面的离线命令，去掉 `--start`。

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

源码直接启动提供[经典页](http://127.0.0.1:14243/)。新版工作台先用 Node 24 执行 `bash deploy/build-web.sh`。详见[发版与复验](../release/README.md)及[接入 Agents](local.md#接入-agents)。

### 临时安装并验收

把下面这段发给测试机上的 Agent 即可。第一轮只用一台 Linux 机器，无需第二台服务器或 CoForge 登录。

> 请在本机读取 https://github.com/lrm-lab/MARS/blob/main/LOCAL_TRIAL.md ，按「单机验收」在临时目录安装并执行。先验 Pi 和 Codex 各自的私有记忆，再验共享空间双向读写、发布与撤权。只用模拟模型和合成数据，保留我的日常配置。回报主机、提交、版本、退出码和逐项证据。遇到失败说明卡在哪一步。

[单机验收与复跑命令](../LOCAL_TRIAL.md)使用真实 Pi 和 Codex 客户端。测试结束后临时库和连接配置自动清理。要继续使用，请看[长期接入](../LOCAL_TRIAL.md#长期接入)。
