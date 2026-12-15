"""First-run model checks. Never connect to an existing ledger or change its settings."""
from http.client import HTTPException
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from urllib.request import build_opener, ProxyHandler, Request

from .coforge_login import NoRedirect
from .fusion import WEIGHTS
from .intelligence import Intelligence, ModelClient
from .six import tokenizer
from .store import Store

OLLAMA = "http://127.0.0.1:11434"
EMBED = "qwen3-embedding:0.6b"
CHAT = "qwen2.5:3b"
# Approximate decimal MB, not a guarantee of available space in a separate service volume.
MODELS = {EMBED: 639, CHAT: 1900}
TRANSPORT_ERRORS = (HTTPException, OSError, ValueError, TypeError, KeyError, AttributeError)


def local_settings():
    return {"LEDGER_AI_URL": OLLAMA + "/v1", "LEDGER_EMBED_MODEL": EMBED, "LEDGER_CHAT_MODEL": CHAT}


def request(path, payload=None):
    opener = build_opener(ProxyHandler({}), NoRedirect())
    body = None if payload is None else json.dumps(payload).encode()
    req = Request(OLLAMA + path, data=body, headers={"Content-Type": "application/json"})
    return opener.open(req, timeout=2 if body is None else 90)


def inventory():
    try:
        with request("/api/tags") as response:
            rows = json.load(response)["models"]
            if not isinstance(rows, list):
                return None
            names = {row["name"] for row in rows}
            return [name for name in MODELS if name not in names]
    except TRANSPORT_ERRORS:
        return None


def preview():
    try:
        tokenizer()
        deps = True
    except (ImportError, OSError):
        deps = False
    missing = inventory()
    size = sum(MODELS[name] for name in missing or [])
    return dict(missing=missing, models=MODELS, size=size, dependencies=deps,
                free=shutil.disk_usage(Path.home()).free // 1_000_000,
                configured=all(ModelClient().configured().values()))


class SetupError(Exception):
    pass


def pull(name, progress, check):
    with request("/api/pull", {"model": name, "stream": True}) as response:
        for line in response:
            check()
            if not line.strip():
                continue
            status = json.loads(line)
            if "error" in status:
                break
            if status.get("status") == "success":
                return
            total = status.get("total")
            if isinstance(total, int) and total > 0:
                percent = min(100, max(0, int(status.get("completed", 0)) * 100 // total))
                progress(f"正在下载 {name} · 当前文件 {percent}%")
            else:
                progress(f"正在准备或校验 {name}")
    raise SetupError(f"{name} 未下载完成。请检查网络和 Ollama 磁盘空间，重新检测后重试。")


def probe(model, progress, check):
    """Index and retrieve synthetic notes only. A declared model name is not a passing check."""
    with TemporaryDirectory(prefix="mars-check-") as tmp:
        store = Store(Path(tmp) / "check.db")
        engine = Intelligence(store, model, start_workers=False, auto_distill=False)
        progress("正在为 12 条临时样本生成向量")
        originals = {}
        for i in range(12):
            body = f"北辰项目 北京 会议 计划 编号 {i}，周四复核第 {i} 项。"
            note = store.save(dict(title=f"北辰项目 · 会议 {i}", body=body,
                                   tags=["actor:demo", "channel:sample", f"sent:2026-01-01T12:{i:02d}:00Z"]))
            originals[note["id"]] = body
        for _ in range(2):
            check()
            if engine.index_pending() != 6:
                raise SetupError("向量索引不完整。请检查向量模型后重试。")
        check()
        progress("正在检查六路检索、互补选择和原文")
        found, _ = engine.deep_search("default", "memories", "北辰项目 北京 会议 计划", "", mode="ces")
        counts = found.get("signal_counts", {})
        if found["mode"] != "ces" or set(counts) != set(WEIGHTS) or not counts["vector"]:
            reason = found.get("fallback") or ("缺少六路依赖" if found.get("six_unavailable") else "无向量命中")
            raise SetupError(f"六路未通过。实际模式 {found['mode']}，原因 {reason}。请检查模型和依赖。")
        hits = found["items"]
        if len({hit["id"] for hit in hits}) != 10 or any(
            hit["id"] not in originals or store.get(hit["id"])["body"] != originals[hit["id"]] for hit in hits
        ):
            raise SetupError("原文核对失败，请重新检测。")
        check()
        selection = found.get("selection", "not_run")
        mode = "ces" if selection in ("retained", "replaced") else "deep6"
        return dict(mode=mode, counts=counts, selection=selection, verified=len(hits))


def run(plan, source, consent, progress, cancelled):
    def check():
        if cancelled():
            raise SetupError("已取消。已下载的文件由 Ollama 保留，可重新检测。")

    if not plan["dependencies"]:
        raise SetupError("请先运行 python3 -m pip install -r requirements-deep6.txt")
    check()
    if source == "local":
        missing = inventory()
        if missing is None:
            raise SetupError("无法连接本机 Ollama。请安装并启动后重新检测。")
        if missing != plan["missing"] or consent != missing:
            raise SetupError("模型清单有变化，请重新检测并确认。")
        for name in missing:
            check()
            progress(f"正在连接模型仓库 · {name}")
            try:
                pull(name, progress, check)
            except TRANSPORT_ERRORS:
                raise SetupError(f"{name} 下载中断。请检查 Ollama 和网络，重新检测后重试。") from None
        check()
        if missing and inventory() != []:
            raise SetupError("未找到下载后的模型，请重新检测。")
        model = ModelClient(local_settings())
    elif source == "configured" and plan["configured"] and consent == []:
        model = ModelClient(dict(os.environ))
    else:
        raise SetupError("没有可验证的模型配置。")
    try:
        result = probe(model, progress, check)
    except TRANSPORT_ERRORS:
        raise SetupError("模型实测失败。请检查向量和对话模型是否可用，暂不能确认六路。") from None
    result["command"] = "python3 -m ledger.server" + (" --ollama" if source == "local" else "")
    return result
