"""User-initiated loopback wizard, separate from all web and hosted entry points."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import secrets
import threading
import webbrowser

from .model_setup import SetupError, preview, run
from .protocol import ROOT


class Wizard:
    def __init__(self):
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.state = dict(phase="ready", plan=preview(), revision=0)

    def update(self, **fields):
        with self.lock:
            self.state = {**self.state, **fields}

    def action(self, data):
        with self.lock:
            if not isinstance(data, dict) or data.get("revision") != self.state["revision"]:
                return 409
            source = data.get("action")
            if self.state["phase"] == "running":
                if source != "cancel":
                    return 409
                self.stop.set()
                self.state = {**self.state, "message": "正在取消，等待当前请求结束…"}
                return 200
            if source == "refresh":
                self.state = dict(phase="ready", plan=preview(), revision=self.state["revision"] + 1)
                return 200
            if source not in ("local", "configured") or self.state["phase"] != "ready":
                return 409
            self.stop.clear()
            self.state = {**self.state, "phase": "running", "message": "正在核对配置"}
            threading.Thread(target=self.worker, args=(source, data.get("consent")), daemon=True).start()
            return 200

    def worker(self, source, consent):
        try:
            result = run(self.state["plan"], source, consent, lambda msg: self.update(message=msg), self.stop.is_set)
            with self.lock:
                if self.stop.is_set():
                    raise SetupError("已取消，请重新检测。")
                plan = self.state["plan"]
                if source == "local":
                    plan = {**plan, "missing": [], "size": 0}
                self.state = {**self.state, "plan": plan, "phase": "done", "result": result}
        except SetupError as error:
            self.update(phase="error", message=str(error))
        except Exception:
            self.update(phase="error", message="检查中断。请检查模型服务与磁盘空间后重试。")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def respond(self, code, body=b"", mime="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; "
                            "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.headers.get("Host") != self.server.host:
            return self.respond(403)
        assets = {"/": ("index.html", "text/html"), "/setup.css": ("setup.css", "text/css"),
                  "/setup.js": ("setup.js", "text/javascript")}
        if self.path in assets:
            name, mime = assets[self.path]
            return self.respond(200, (ROOT / "setup" / name).read_bytes(), mime)
        if self.path == "/state" and self.headers.get("X-Setup") == self.server.key:
            return self.respond(200, json.dumps(self.server.wizard.state).encode())
        self.respond(404)

    def do_POST(self):
        if (self.path != "/action" or self.headers.get("Host") != self.server.host
                or self.headers.get("Origin") != "http://" + self.server.host
                or self.headers.get("X-Setup") != self.server.key):
            return self.respond(403)
        try:
            length = int(self.headers.get("Content-Length", "-1"))
            if not 0 < length <= 1024:
                return self.respond(400)
            data = json.loads(self.rfile.read(length))
        except (ValueError, RecursionError):
            return self.respond(400)
        self.respond(self.server.wizard.action(data))


def server():
    wizard = Wizard()
    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    http.wizard = wizard
    http.host = f"127.0.0.1:{http.server_port}"
    http.key = secrets.token_urlsafe()
    return http


def terminal():
    plan = preview()
    if not plan["dependencies"]:
        print("请先运行 python3 -m pip install -r requirements-deep6.txt")
        return 1
    print("仅验证临时样本，不读取现有记忆。直接回车退出。")
    if plan["configured"]:
        print("输入 1 验证当前环境指定的模型服务，可能产生费用。")
    missing = plan["missing"]
    if missing is not None:
        print("本机 Ollama 已安装的模型会复用。")
        for name in missing:
            print(f"{name} 约 {plan['models'][name]} MB")
        print(f"本次下载约 {plan['size']} MB，用户目录所在磁盘可用 {plan['free']} MB。请核对 Ollama 存储卷。")
        print("输入 2 确认下载缺失模型并验证。" if missing else "输入 2 验证本地模型。")
    else:
        print("未连接本机 Ollama，请先启动服务或使用现有模型配置。")
    answer = input("> ").strip()
    if answer == "1" and plan["configured"]:
        source, consent = "configured", []
    elif answer == "2" and missing is not None:
        source, consent = "local", missing
    else:
        print("已退出，未下载模型。")
        return 0
    try:
        result = run(plan, source, consent, print, lambda: False)
    except SetupError as error:
        print(error)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


def launch(headless):
    try:
        if headless:
            return terminal()
        with server() as http:
            url = f"http://{http.host}/#{http.key}"
            print(f"请在本机打开临时安装页面，勿转发此链接。按 Ctrl+C 关闭。\n{url}", flush=True)
            threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()
            http.serve_forever()
    except (KeyboardInterrupt, EOFError):
        print("已退出。")
    return 0
