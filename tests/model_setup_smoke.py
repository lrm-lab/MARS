"""Loopback provider double and full six-way first-run check on disposable notes."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
import threading
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ledger import model_setup as setup, setup_wizard as wizard, server as app


class Provider(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def answer(self, row):
        self.wfile.write((json.dumps(row) + "\n").encode())

    def do_GET(self):
        assert self.path == "/api/tags"
        self.send_response(200)
        self.end_headers()
        self.answer({"models": [{"name": name} for name in self.server.names]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append((self.path, body))
        self.send_response(200)
        self.end_headers()
        if self.path == "/api/pull":
            name = body["model"]
            assert name in setup.MODELS and body["stream"]
            self.answer(dict(total=100, completed=50))
            if self.server.fail == name:
                self.answer(dict(error="private diagnostic data"))
                return
            self.server.names.add(name)
            self.answer(dict(status="success"))
        elif self.path == "/v1/embeddings":
            values = [] if self.server.fail == "embed" else [1.0, 0.0]
            self.answer(dict(data=[dict(index=i, embedding=values) for i in range(len(body["input"]))]))
        elif self.path == "/v1/chat/completions":
            content = "bad" if self.server.fail == "chat" else json.dumps(list(range(10)))
            self.answer(dict(choices=[dict(message=dict(content=content))]))
        else:
            raise AssertionError(self.path)


@contextmanager
def fixture():
    with ThreadingHTTPServer(("127.0.0.1", 0), Provider) as srv:
        srv.names, srv.calls, srv.fail = set(), [], None
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            with patch.object(setup, "OLLAMA", f"http://127.0.0.1:{srv.server_port}"), patch.dict(os.environ, clear=True):
                yield srv
        finally:
            srv.shutdown()


class TestSetup(TestCase):
    def setUp(self):
        self.srv = self.enterContext(fixture())

    def pulls(self):
        return [body["model"] for path, body in self.srv.calls if path == "/api/pull"]

    def run_check(self, plan):
        return setup.run(plan, "local", plan["missing"], lambda _: None, lambda: False)

    def test_consent_missing_only_and_repeat(self):
        self.srv.names.add(setup.CHAT)
        plan = setup.preview()
        self.assertEqual(plan["size"], 639)
        self.assertFalse(self.srv.calls)
        with self.assertRaises(setup.SetupError):
            setup.run(plan, "local", [], print, lambda: False)
        self.assertFalse(self.srv.calls)
        for expected in (plan, None):
            out = self.run_check(expected or setup.preview())
            self.assertEqual((out["verified"], out["mode"], out["selection"]), (10, "ces", "retained"))
            self.assertEqual(out["counts"]["vector"], 12)
            self.assertEqual(self.pulls(), [setup.EMBED])

    def test_cancel_recheck_and_retry(self):
        plan = setup.preview()
        with self.assertRaises(setup.SetupError):
            setup.run(plan, "local", plan["missing"], print, lambda: True)
        self.assertFalse(self.srv.calls)
        self.srv.fail = setup.CHAT
        with self.assertRaises(setup.SetupError) as failure:
            self.run_check(plan)
        self.assertNotIn("private diagnostic data", str(failure.exception))
        with self.assertRaises(setup.SetupError):
            self.run_check(plan)
        self.srv.fail = None
        self.run_check(setup.preview())
        self.assertEqual(self.pulls(), [setup.EMBED, setup.CHAT, setup.CHAT])

    def test_existing_service_and_failure(self):
        with patch.dict(os.environ, setup.local_settings()):
            plan = setup.preview()
            for failure in ["embed", "chat"]:
                self.srv.fail = failure
                with self.assertRaises(setup.SetupError):
                    setup.run(plan, "configured", [], lambda _: None, lambda: False)
            self.srv.fail = None
            result = setup.run(plan, "configured", [], lambda _: None, lambda: False)
            self.assertNotIn("--ollama", result["command"])
            self.assertFalse(self.pulls())

    def test_terminal_decline_and_missing_dependencies(self):
        with patch("builtins.input", return_value=""):
            self.assertEqual(wizard.terminal(), 0)
        with patch.object(setup, "tokenizer", side_effect=ImportError):
            with self.assertRaises(setup.SetupError):
                self.run_check(setup.preview())
        self.assertFalse(self.srv.calls)

    def test_explicit_launch_keeps_provider_separate(self):
        with TemporaryDirectory() as tmp, patch.dict(os.environ, LEDGER_AUTO_CRYSTAL="0",
                LEDGER_AI_URL="https://unused.invalid", LEDGER_AI_KEY="fixture"):
            argv = ["ledger.server", "--data", tmp, "--port", "0", "--ollama"]
            with patch.object(sys, "argv", argv), patch.object(app, "ThreadingHTTPServer") as server:
                with self.assertRaises(SystemExit) as error:
                    app.main()
                self.assertEqual(error.exception.code, 2)
                self.assertFalse(list(Path(tmp).iterdir()))
                self.srv.names.update(setup.MODELS)
                http = server.return_value.__enter__.return_value
                http.server_port = 14243
                app.main()
                model = http.intelligence.model
                self.assertEqual(model.url, setup.OLLAMA + "/v1")
                self.assertEqual(model.embed_url, model.url)
                self.assertFalse(model.key or model.embed_key)
                self.assertEqual((model.embed_model, model.chat_model), (setup.EMBED, setup.CHAT))
                http.intelligence.indexer.join(3)
                self.assertFalse(self.pulls())

    def test_offline_and_missing_context(self):
        with patch.object(setup, "inventory", return_value=None):
            plan = setup.preview()
            self.assertIsNone(plan["missing"])
            with self.assertRaises(setup.SetupError):
                self.run_check(plan)
        self.assertFalse(self.srv.calls)
        self.srv.names.update(setup.MODELS)
        with patch("ledger.deep.choose", return_value=[0, 1]):
            result = self.run_check(setup.preview())
        self.assertEqual(result["selection"], "insufficient")
        self.assertEqual(result["mode"], "deep6")

    def test_cancel_in_progress_and_double_click(self):
        gate, release = threading.Event(), threading.Event()
        task = wizard.Wizard()
        payload = dict(action="local", revision=0, consent=task.state["plan"]["missing"])
        def hold(name, progress, check):
            gate.set()
            release.wait(4)
            check()
        with patch.object(setup, "pull", side_effect=hold) as pull:
            self.assertEqual(task.action(payload), 200)
            self.assertTrue(gate.wait(3))
            self.assertEqual(task.action(payload), 409)
            self.assertEqual(task.action(dict(action="cancel", revision=0)), 200)
            release.set()
            for _ in range(100):
                if task.state["phase"] != "running":
                    break
                threading.Event().wait(.02)
            self.assertEqual(task.state["phase"], "error")
            self.assertIn("取消", task.state["message"])
            self.assertEqual(pull.call_count, 1)
        self.assertEqual(task.action(dict(action="refresh", revision=0)), 200)
        self.assertEqual(task.action(payload), 409)


if __name__ == "__main__":
    main()
