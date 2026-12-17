"""Loopback-only demo HTTP API and UTCP discovery manual.

Run: DEMO_API_KEY=example python api.py --port 8765
In-memory state belongs to this server process and is reset on restart.
"""
from __future__ import annotations

import argparse
import hmac
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit

_ITEMS = {"A-100": {"item_id": "A-100", "status": "pending", "reason": None}}
_LOCK = threading.Lock()


def manual(port: int) -> dict:
    """Build the UTCP 1.x manual; credentials are references, never values."""
    base = f"http://127.0.0.1:{port}"
    string = {"type": "string"}
    def tool(name, description, props, path, method, authenticated=False):
        template = {"call_template_type": "http", "url": base + path,
                    "http_method": method, "content_type": "application/json"}
        if authenticated:
            template["auth"] = {"auth_type": "api_key", "api_key": "${DEMO_API_KEY}",
                                "var_name": "X-API-Key", "location": "header"}
        return {"name": name, "description": description, "tags": ["demo"],
                "inputs": {"type": "object", "properties": props, "required": list(props)},
                "outputs": {"type": "object", "properties": {}},
                "tool_call_template": template}
    return {"manual_version": "1.0.0", "utcp_version": "1.0.0", "tools": [
        tool("read_item", "Read an item", {"item_id": string}, "/items/{item_id}", "GET"),
        tool("approve_item", "Approve an item with a reason", {"item_id": string, "body": {"type": "object", "properties": {"reason": string}, "required": ["reason"]}},
             "/items/{item_id}/approve", "POST", True),
        tool("probe", "Simulate ok, auth, or timeout", {"body": {"type": "object", "properties": {"mode": string}, "required": ["mode"]}}, "/probe", "POST"),
    ]}


class Handler(BaseHTTPRequestHandler):
    # Request headers, bodies and URL are deliberately never logged.
    def log_message(self, *_args):
        pass

    def respond(self, status: int, body: dict):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass  # Expected if the client timed out.

    def error(self, status: int, category: str, message: str):
        self.respond(status, {"error": {"category": category, "message": message}})

    def body(self):
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if size <= 0 or size > 65536:
                raise ValueError
            value = json.loads(self.rfile.read(size))
            if not isinstance(value, dict):
                raise ValueError
            return value
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
            self.error(400, "invalid_parameters", "Expected a JSON object (maximum 65536 bytes)")
            return None

    def item_id(self, path: str, approve=False):
        parts = path.split("/")
        if (len(parts) == (4 if approve else 3) and parts[1] == "items"
                and (not approve or parts[3] == "approve")):
            item_id = unquote(parts[2])
            if item_id and "/" not in item_id:
                return item_id
        return None

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/utcp":
            self.respond(200, manual(self.server.server_address[1]))
            return
        item_id = self.item_id(path)
        if item_id is None:
            self.error(404, "not_found", "Endpoint not found")
            return
        with _LOCK:
            item = _ITEMS.get(item_id)
            result = dict(item) if item is not None else None
        if result is None:
            self.error(404, "not_found", "Item not found")
        else:
            self.respond(200, {"item": result})

    def do_POST(self):
        path = urlsplit(self.path).path
        if path == "/probe":
            body = self.body()
            if body is None:
                return
            mode = body.get("mode")
            if mode == "ok":
                self.respond(200, {"mode": "ok", "status": "ok"})
            elif mode == "auth":
                self.error(401, "authentication", "Simulated authentication failure")
            elif mode == "timeout":
                time.sleep(2.0)
                self.error(504, "timeout", "Simulated timeout")
            else:
                self.error(400, "invalid_parameters", "mode must be ok, auth, or timeout")
            return
        item_id = self.item_id(path, approve=True)
        if item_id is None:
            self.error(404, "not_found", "Endpoint not found")
            return
        expected = os.environ.get("DEMO_API_KEY", "")
        supplied = self.headers.get("X-API-Key", "")
        if not expected or not hmac.compare_digest(expected.encode(), supplied.encode()):
            self.error(401, "authentication", "Authentication failed")
            return
        body = self.body()
        if body is None:
            return
        reason = body.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            self.error(400, "invalid_parameters", "reason must be a non-empty string")
            return
        with _LOCK:
            item = _ITEMS.get(item_id)
            if item is not None:
                item.update(status="approved", reason=reason)
                result = dict(item)
            else:
                result = None
        if result is None:
            self.error(404, "not_found", "Item not found")
        else:
            self.respond(200, {"item": result})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    server.daemon_threads = True
    print(f"Demo API listening on http://127.0.0.1:{server.server_address[1]}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
