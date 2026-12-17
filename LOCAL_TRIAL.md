# Pi 和 Codex 本机安装与验收

在目标 Linux 主机执行。Pi 和 Codex 使用两个不同的私有空间，再各自获准访问一个共同的项目空间。两端都可以主动写入项目，私有内容不会因此自动共享。这轮测试用真实客户端、真实 MARS 存储和本机模拟模型，所有示例内容都是合成数据。

## 单机验收

需要 Git、Bash、tar、Python 3.12、Node.js 22.19 以上（CI 用 24）和 npm。使用普通用户，在已有的 MARS 仓库根目录或任意空目录执行下方整段 Bash。若本机没有固定提交，命令会临时克隆 [MARS](https://github.com/lrm-lab/MARS)，需要仓库读取权限。

```bash
(
  set -euo pipefail
  umask 077
  rev=1382658edd0f900ff559b5c5fc83f67f280b96a1
  hostname
  python3 --version
  node --version
  npm --version
  trial="$(mktemp -d)"
  trap 'rm -r -- "$trial"' EXIT
  mkdir "$trial/src" "$trial/home"
  repo="$PWD"
  if ! git cat-file -e "$rev^{commit}" 2>/dev/null; then
    repo="$trial/repo"
    git clone --no-checkout https://github.com/lrm-lab/MARS.git "$repo"
  fi
  git -C "$repo" rev-parse --verify "$rev^{commit}"
  git -C "$repo" archive "$rev" | tar -x -C "$trial/src"
  npm install --prefix "$trial/clients" --ignore-scripts --no-audit --no-fund \
    @earendil-works/pi-coding-agent@0.84.3 @openai/codex@0.177.3
  cd "$trial/src"
  env -i HOME="$trial/home" TMPDIR="$trial" LANG=C.UTF-8 \
    PATH="$trial/clients/node_modules/.bin:$PATH" bash --noprofile --norc <<'CHECK'
set -euo pipefail
command -v pi codex
pi --version | grep -Fw 0.84.3
codex --version | grep -Fw 0.177.3
python3 tests/scoped_native_smoke.py </dev/null
python3 tests/scoped_smoke.py -v </dev/null
echo 'MARS local trial PASS'
CHECK
)
```

上述命令导出固定版本，保留当前工作树。npm 下载客户端，测试时从临时目录加载 Pi 扩展和 Codex MCP 连接器。脚本用回环地址和临时端口启动服务，创建独立客户端配置，不需要模型密钥。无需运行 `codex mcp add`、注册 hooks 或修改默认记忆来源。每次复跑都从空库开始。

## 如何判断结果

同时检查整段命令的退出码为 0、客户端输出含 `Installed Pi and Codex verified`、接口测试为 `OK`，最后显示 `MARS local trial PASS`。失败时记录首个失败命令和脱敏错误，未执行的项写「未测」。不要回传凭证或完整配置。

| 验收项 | 脚本实际检查的证据 |
| --- | --- |
| 私库分离 | Pi 只写入 Amber note，Codex 只写入 Cerulean note。两端分别读回，项目空间仍为空。另用接口测试检查跨库搜索为空、跨库直读被拒绝。 |
| 主动共享 | 在同一个项目空间，Pi 写入后 Codex 读取，再由 Codex 写入、Pi 读取。两端用不同授权。 |
| 发布与更新 | 私有收件箱中的记录在发布前对组员不可见。发布后从 Monday 更新为 Friday，同一结论的版本从 1 变为 2。 |
| 撤权 | 单端授权撤销后，该端接口返回 403，另一端仍返回 200。移除成员后，该成员的原授权返回 401。 |

回报模板为「主机 / 固定提交 / Python、Node、Pi、Codex 版本 / 两条测试命令的结果与退出码 / 四项结论 / 未测范围」。逐项依据见[客户端测试](https://github.com/lrm-lab/MARS/blob/1382658edd0f900ff559b5c5fc83f67f280b96a1/tests/scoped_native_smoke.py)和[接口测试](https://github.com/lrm-lab/MARS/blob/1382658edd0f900ff559b5c5fc83f67f280b96a1/tests/scoped_smoke.py)。模型回复由脚本模拟，尚未验证真实模型主动选工具、跨机联网或线上登录。

## 复跑与排查

- 如 npm 无法下载，优先使用可用的包镜像。若本机已安装上述版本，可省略 npm 安装行，把 `PATH` 行中的 `$trial/clients/node_modules/.bin` 改为两个真实客户端所在的绝对目录，用冒号分隔。先在临时 HOME 下核对两条版本输出。部分 Pi 包装脚本依赖原 HOME，可在切换前定位原 `$HOME/.npm-global/bin/pi`，勿复制登录配置。
- 若本机禁止回环端口或临时目录禁止执行，改用允许本机回环和执行程序的测试环境。不要把监听地址改为公网地址。
- 如果已经准备好隔离客户端，也可以在上述固定提交的干净根目录按顺序单独执行两个 Python 命令。不要用 `python -O` 或启用 `PYTHONOPTIMIZE`，否则验收断言会被跳过。

## 长期接入

本轮完成后临时库、扩展和连接配置都会清理。要保留记忆，另选持久目录，按 [Space 授权 API](docs/spaces.md#space-授权-api-试用)建两个不同所有者的 `agent` 空间和一个 `shared` 空间。分别给 Pi 和 Codex 签发自己的私库授权和项目授权，按 [客户端配置](docs/spaces.md#通过-stdio-mcp-连接已授权的-space)写两份 profile，各自的 `tool` 指向不同私库，`project` 指向相同项目。两端不要共用凭证。若需隔离有任意文件访问能力的客户端，分别使用不同的系统账户或隔离环境。

跨机验收另行配置服务端和两个客户端的授权。在单机测试中，两个客户端使用同一台机器的回环地址，无法由此推断第二台机器已可用。
