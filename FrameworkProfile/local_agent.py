"""Local HTTP agent so the browser can trigger SSH setup without manual Terminal commands."""

from __future__ import annotations

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from FrameworkProfile.client_ssh_setup import LOCAL_AGENT_PORT, run_client_ssh_setup

_AGENT_THREAD: threading.Thread | None = None
_AGENT_STARTED = False


def _port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


class _LocalAgentHandler(BaseHTTPRequestHandler):
    """POST /genai-qe/client-setup runs setup_client_ssh logic automatically."""

    def log_message(self, format, *args):
        return

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS, GET")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self):
        if self.path.rstrip("/") == "/genai-qe/health":
            body = json.dumps({"ok": True, "service": "genai-qe-local-agent"}).encode("utf-8")
            self.send_response(200)
            self._cors()
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()

    def do_POST(self):
        if self.path.rstrip("/") != "/genai-qe/client-setup":
            self.send_response(404)
            self.end_headers()
            return

        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length) if length else b"{}"
        try:
            data = json.loads(raw.decode("utf-8") or "{}")
        except json.JSONDecodeError:
            data = {}

        try:
            result = run_client_ssh_setup(
                server_base=data.get("serverUrl", ""),
                project_name=data.get("project_name", ""),
                framework_path=data.get("localRepoPath", ""),
                ssh_host=data.get("sshHost", ""),
                ssh_user=data.get("sshUser", ""),
            )
            payload = {"ok": True, **result}
            status = 200
        except Exception as exc:
            payload = {"ok": False, "error": str(exc)}
            status = 500

        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self._cors()
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def ensure_local_agent_running(port: int | None = None) -> bool:
    """Start the local agent in a daemon thread if not already listening."""
    global _AGENT_THREAD, _AGENT_STARTED
    port = port or LOCAL_AGENT_PORT
    if _port_open("127.0.0.1", port):
        return True
    if _AGENT_STARTED and _AGENT_THREAD and _AGENT_THREAD.is_alive():
        return _port_open("127.0.0.1", port)

    def _serve():
        server = HTTPServer(("127.0.0.1", port), _LocalAgentHandler)
        server.serve_forever()

    _AGENT_THREAD = threading.Thread(target=_serve, name="genai-qe-local-agent", daemon=True)
    _AGENT_THREAD.start()
    _AGENT_STARTED = True
    return _port_open("127.0.0.1", port)
