"""One-use local browser handoff. Neither the model nor browser argv receives a pairing code."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import secrets
import subprocess
import sys
import time


def launch(origin, client, code, *, connect=False, manual=False):
    path = "/" + secrets.token_urlsafe(32)
    fragment = f"connect={code}" if connect else f"device={client}&code={code}"
    destination = json.dumps(f"{origin}/app/#{fragment}").replace("<", r"\u003c")

    class Handoff(BaseHTTPRequestHandler):
        timeout = 3

        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path != path or self.headers.get("Host") != address:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "origin")
            self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(f"<script>location.replace({destination})</script>".encode())
            self.server.delivered = True

    with HTTPServer(("127.0.0.1", 0), Handoff) as server:
        address = f"127.0.0.1:{server.server_port}"
        server.delivered = False
        server.timeout = 0.25
        url = "http://" + address + path

        def hand_open():
            # One-use local page, never a service credential or a pairing code.
            print("请在本机浏览器中打开 / Open on this computer:", url, file=sys.stderr, flush=True)
            until = time.monotonic() + 120
            while not server.delivered:
                if time.monotonic() >= until:
                    raise OSError("Local handoff expired")
                server.handle_request()

        if manual:
            return hand_open()
        # Suppress launcher output too. Only the local, short-lived URL is passed to it.
        with subprocess.Popen([sys.executable, "-I", "-c",
                               "import sys,webbrowser; sys.exit(not webbrowser.open_new_tab(sys.argv[1]))",
                               "http://" + address + path], stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as launcher:
            try:
                until = time.monotonic() + 30
                while not server.delivered:
                    if launcher.poll() not in (None, 0) or time.monotonic() >= until:
                        if connect:
                            return hand_open()
                        raise OSError("Unable to launch a local browser")
                    server.handle_request()
            finally:
                if launcher.poll() is None:
                    try:
                        launcher.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        launcher.kill()
