"""Interactive frontend for LocalOwner. No listener, network bridge or host control."""
import argparse
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys

from . import workspace_transfer as workspace
from .private_owner import LocalOwner, owned
from .private_records import PrivateWriteFrozen, RevisionConflict
from .private_startup import legacy_ready
from .scoped import uuid_argument


LABELS = {"native": "CoForge 原生", "mars": "MARS 私库", "switching": "迁入待核对",
          "preparing": "迁回准备未完成", "rollback": "迁回待核对或恢复中"}
ACTIONS = {
    "stop": "确认已备份、已停止宿主写入、队列已排空且不会自动重启",
    "started": "确认已核对来源并手动启动，清除本机停写确认",
    "switch": "暂存到 MARS 私库，保留原生文件",
    "restore": "冻结私库，准备迁回原生，暂不交换目录",
    "confirm": "核对后继续当前步骤",
    "cancel": "取消当前切换，保持停写",
}


def profile(path):
    if not path.is_absolute() or path.resolve(strict=True) != path:
        raise PermissionError("请使用配置文件的绝对路径。")
    owned(path.parent)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise PermissionError("请使用仅本机所有者可读写的配置。")
    cfg = json.loads(workspace.read(path, 65536))
    if (not isinstance(cfg, dict) or set(cfg) != {"version", "binding", "installation", "data", "workspaceRoot", "legacy"}
            or type(cfg["version"]) is not int or cfg["version"] != 1
            or not isinstance(cfg["binding"], dict) or set(cfg["binding"]) != {"issuer", "workspace", "agent"}):
        raise ValueError("配置格式无效。")
    if not legacy_ready(cfg["legacy"]):
        raise PermissionError("请在原宿主核对并完成旧版切换。")
    uuid_argument(cfg["installation"], "installation")
    for key in ("data", "workspaceRoot"):
        directory = Path(cfg[key])
        if not directory.is_absolute() or directory.resolve(strict=True) != directory:
            raise PermissionError("请核对数据及工作区目录。")
    return cfg


class Console:
    def __init__(self, path):
        self.path = path
        self.cfg = cfg = profile(path)
        self.owner = LocalOwner(Path(cfg["data"]), Path(cfg["workspaceRoot"]), cfg["binding"])

    def check(self):
        if self.cfg != profile(self.path):
            raise RevisionConflict("配置已变更")

    def available(self, state):
        mode = state["backend"]
        if mode not in LABELS or state.get("installation", self.cfg["installation"]) != self.cfg["installation"]:
            raise PermissionError("请使用原安装的配置。")
        if mode in ("native", "mars"):
            return ["switch" if mode == "native" else "restore", "started"] if state.get("stop") else ["stop"]
        if not state.get("stop"):
            raise RevisionConflict("缺少停写确认")
        if mode == "rollback":
            stage = state["stage"]
            if not workspace.STAGE.fullmatch(stage):
                raise RevisionConflict("暂存目录不匹配")
            incoming = self.owner.agent / stage / "notes"
            if (self.owner.agent / workspace.PENDING).exists() or not all(
                    workspace.directory(incoming / key) for key in workspace.NAMES):
                return ["confirm"]
        return ["confirm", "cancel"]

    def describe(self):
        self.check()
        state = self.owner.run({"action": "status"})
        actions = self.available(state)
        binding = self.owner.binding
        print("\n工作区", binding["workspace"], "· Agent", binding["agent"])
        print("本机选择", LABELS[state["backend"]], "· 配置版本", state["revision"])
        print("私有记忆 · 宿主生效来源未知（缺在线回执）")
        print("团队记忆 · 已选来源和生效来源需在宿主独立核对。本操作保持原选择。")
        if state.get("stop"):
            if state["backend"] in ("switching", "preparing", "rollback"):
                print("暂停使用 · 保持停写")
            elif state["revision"] > state["stop"]["epoch"]:
                print("等待重启 · 若启动失败，请保留备份并核对宿主后重试。")
        print("安装", self.cfg["installation"], "· 私库", state.get("space", "准备后确定"))
        if state.get("stop"):
            print("已记录本机停写确认，批次", state["stop"]["epoch"], "· 实际进程状态需在宿主核实")
        else:
            print("尚无停写确认。请先核对宿主，工具不会自动启停。")
        if state.get("manifest"):
            receipt = state["manifest"]
            print("上次快照", receipt["count"], "条 ·", receipt["revisions"], "个版本 · SHA-256", receipt["sha256"])
        if state.get("backup"):
            print("上次迁回备份（相对 Agent 目录）", state["backup"])
        if state["backend"] == "rollback":
            print("确认后将恢复原生记忆目录，原文件备份至", state["stage"] + "/previous")
            if "cancel" not in actions:
                print("目录交换已开始或暂存不完整。请保持停写，仅可继续核验恢复。")
        if state["backend"] == "switching":
            print("请核对私库和快照。确认后本机选择将改为 MARS，宿主仍需另行接入。")
        return state, actions

    def apply(self, state, action):
        self.check()
        if action not in self.available(state):
            raise RevisionConflict("步骤已变化")
        args = {key: state[key] for key in ("revision", "installation", "space", "stage", "freezeId") if key in state}
        if stop := state.get("stop"):
            args.update(stopId=stop["id"], restartEpoch=stop["epoch"])
        if action == "stop":
            args.update(confirmedStopped=True, reason="manual")
        elif action == "started":
            args.update(confirmedStarted=True)
        elif action == "switch":
            args.update(installation=self.cfg["installation"])
        return self.owner.run({"action": action, **args})

    def interact(self):
        print("MARS · Agent 私有记忆（独占 Linux 账户）")
        print("仅修改本机选择。不会启用 CoForge Agent 自动接入，也不会修改小组授权。")
        while True:
            state, actions = self.describe()
            for key in actions:
                print(f"  {key}  {ACTIONS[key]}")
            action = input("选择操作，回车重新核对，q 退出 > ").strip()
            if action == "q":
                return
            if action not in actions:
                continue
            code = f"{action} {state['revision']}"
            if action in ("switch", "restore", "confirm"):
                print("切换完成后需要重启此 CoForge Agent", self.cfg["binding"]["agent"])
                print("请在宿主核对接入和实际来源。本工具不会重启进程。")
            print(ACTIONS[action])
            if input(f"确认请完整输入 {code}，其他输入放弃本步 > ").strip() != code:
                continue
            self.apply(state, action)


def main():
    parser = argparse.ArgumentParser(description="MARS 本机所有者控制台。每个 Agent 单独配置，参见 PRIVATE_OWNER.md。")
    parser.add_argument("profile", type=Path, help="已核实的本机配置文件绝对路径，权限 0600")
    args = parser.parse_args()
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        parser.exit(1, "请在本机所有者交互终端运行。\n")
    try:
        Console(args.profile).interact()
    except (EOFError, KeyboardInterrupt):
        parser.exit(1, "操作中断。保持原停写状态，再次打开同一配置核对进度。\n")
    except (RevisionConflict, PrivateWriteFrozen):
        parser.exit(1, "状态、快照或停写批次已变化。保持停写，使用原配置重新核对。\n")
    except PermissionError:
        parser.exit(1, "无法验证本机所有者、安装或旧版状态。请核对目录及原宿主设置。\n")
    except (OSError, sqlite3.DatabaseError, KeyError, ValueError, TypeError):
        parser.exit(1, "本机配置或存储不可用。保持原停写状态，检查配置并重新打开。\n")


if __name__ == "__main__":
    main()
