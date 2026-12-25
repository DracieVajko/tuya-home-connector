#!/usr/bin/env python3
"""Streamable HTTP MCP adapter for Tuya Home.

Reuses the exact same dispatch and tool logic as variants/mcp/tuya_mcp.py; only
framing, HTTP sessions and the bearer-token gate are new. Python standard
library only, like the stdio server.

TLS is not implemented here. Put a user-operated HTTPS tunnel or reverse proxy
in front of it; see integrations/claude-web/README.md.
"""
import argparse
import hashlib
import hmac
import http.server
import json
import os
import secrets
import socket
import socketserver
import sys
import threading
import time
from http import HTTPStatus
from urllib.parse import urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
MCP_DIR = os.path.join(os.path.dirname(HERE), "mcp")


def _load_tuya_mcp():
    """Import the sibling MCP variant by path, without mutating sys.path."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("tuya_mcp", os.path.join(MCP_DIR, "tuya_mcp.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


tuya_mcp = _load_tuya_mcp()
SERVER_NAME = "tuya-http"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8787
DEFAULT_PATH = "/mcp"
DEFAULT_BODY_LIMIT = 1024 * 1024
DEFAULT_TIMEOUT = 120
SESSION_TTL = 3600
MAX_SESSIONS = 1000
MIN_TOKEN_LENGTH = 24


def is_loopback(host):
    return host.lower() in ("127.0.0.1", "::1", "localhost")


def split_list(value):
    if not value:
        return []
    return [item.strip() for item in value.replace("\n", ",").split(",") if item.strip()]


def normalise_path(value):
    path = (value or DEFAULT_PATH).strip()
    if not path.startswith("/") or "?" in path or "#" in path:
        raise ValueError("HTTP path must start with / and contain no query or fragment")
    if len(path) > 1:
        path = path.rstrip("/")
    return path


def read_token(token_file, token_value):
    if token_file:
        with open(token_file, "r", encoding="utf-8") as handle:
            token = handle.read().strip()
    else:
        token = (token_value or "").strip()
    if not token:
        return None
    if len(token) < MIN_TOKEN_LENGTH:
        raise ValueError("the HTTP bearer token must be at least %d characters" % MIN_TOKEN_LENGTH)
    return token


def resolve_config(argv):
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--host")
    parser.add_argument("--port", type=int)
    parser.add_argument("--path")
    parser.add_argument("--token-file")
    parser.add_argument("--allow-origin", action="append", default=[])
    parser.add_argument("--public-host", action="append", default=[])
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--generate-token", action="store_true")
    parser.add_argument("--version", action="store_true")
    parser.add_argument("--help", "-h", action="store_true")
    args = parser.parse_args(argv)

    if args.help or args.version or args.generate_token:
        return args, None

    env = os.environ
    host = args.host or env.get("TUYA_HTTP_HOST") or DEFAULT_HOST
    port = args.port if args.port is not None else int(env.get("TUYA_HTTP_PORT") or DEFAULT_PORT)
    if port < 0 or port > 65535:
        raise ValueError("HTTP port must be an integer from 0 to 65535")

    path = normalise_path(args.path or env.get("TUYA_HTTP_PATH") or DEFAULT_PATH)
    token = read_token(args.token_file or env.get("TUYA_HTTP_TOKEN_FILE"), env.get("TUYA_HTTP_TOKEN"))
    require_auth = (env.get("TUYA_HTTP_REQUIRE_AUTH") or "").lower() in ("1", "true", "yes", "on") or bool(token)

    if not is_loopback(host) and not token:
        raise ValueError(
            "Refusing to bind the HTTP MCP server to a non-loopback address without a bearer token. "
            "Set TUYA_HTTP_TOKEN_FILE (preferred) or TUYA_HTTP_TOKEN, or bind 127.0.0.1 and use a tunnel."
        )
    if require_auth and not token:
        raise ValueError(
            "TUYA_HTTP_REQUIRE_AUTH is set but no token was provided. Set TUYA_HTTP_TOKEN_FILE or TUYA_HTTP_TOKEN."
        )

    allowed_origins = split_list(env.get("TUYA_HTTP_ALLOWED_ORIGINS")) + (args.allow_origin or [])
    public_hosts = split_list(env.get("TUYA_HTTP_PUBLIC_HOST")) + (args.public_host or [])

    config = {
        "host": host,
        "port": port,
        "path": path,
        "token": token,
        "max_concurrent": int(env.get("TUYA_HTTP_MAX_CONCURRENT") or 8),
        "body_limit": int(env.get("TUYA_HTTP_BODY_LIMIT") or DEFAULT_BODY_LIMIT),
        "require_auth": require_auth,
        "allowed_origins": allowed_origins,
        "public_hosts": public_hosts,
    }
    return args, config


def hostname_of(host_header):
    if not host_header:
        return ""
    value = host_header.strip()
    if value.startswith("["):
        end = value.find("]")
        return value[1:end].lower() if end != -1 else ""
    return value.split(":")[0].lower()


def build_allowed_hosts(config):
    allowed = {"127.0.0.1", "localhost", "::1", socket.gethostname().lower()}
    if config["host"] and config["host"] not in ("0.0.0.0", "::"):
        allowed.add(config["host"].lower())
    for host in config["public_hosts"]:
        allowed.add(host.lower())
    return allowed


def origin_allowed(origin, allowed_origins):
    if origin is None:
        return True
    if not isinstance(origin, str) or origin == "":
        return False
    normalized = origin.rstrip("/").lower()
    return any(candidate.rstrip("/").lower() == normalized for candidate in allowed_origins)


_EXPECTED_DIGESTS = {}


def bearer_matches(header, token):
    if not token or not isinstance(header, str):
        return False
    import re
    match = re.match(r"Bearer\s+(.+)", header.strip(), re.IGNORECASE)
    if not match:
        return False
    presented = match.group(1).strip()
    expected = token.strip()
    left = hashlib.sha256(presented.encode()).digest()
    right = _EXPECTED_DIGESTS.get(expected)
    if right is None:
        right = hashlib.sha256(expected.encode()).digest()
        _EXPECTED_DIGESTS[expected] = right
    return hmac.compare_digest(left, right)


class SessionStore:
    def __init__(self):
        self._sessions = {}
        self._lock = threading.Lock()

    def create(self):
        sid = secrets.token_hex(32)
        now = time.time()
        with self._lock:
            # Clients rarely close a session; without this the table only grows.
            for old in [key for key, seen in self._sessions.items() if now - seen > SESSION_TTL]:
                del self._sessions[old]
            while len(self._sessions) >= MAX_SESSIONS:
                del self._sessions[min(self._sessions, key=self._sessions.get)]
            self._sessions[sid] = now
        return sid

    def touch(self, sid):
        with self._lock:
            if sid not in self._sessions:
                return False
            if time.time() - self._sessions[sid] > SESSION_TTL:
                del self._sessions[sid]
                return False
            self._sessions[sid] = time.time()
            return True

    def delete(self, sid):
        with self._lock:
            self._sessions.pop(sid, None)

    def delete_if_known(self, sid):
        """Delete a known session; True when it existed. Expiry does not matter here."""
        with self._lock:
            return self._sessions.pop(sid, None) is not None

    def count(self):
        with self._lock:
            return len(self._sessions)


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    # Keep-alive connections hold a thread each; without a timeout an idle
    # client leaks one thread (and its stack) per connection forever.
    timeout = 30
    server_version = "tuya-http"

    def do_OPTIONS(self):
        if not self._host_ok():
            return
        if not self._origin_ok():
            return
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Access-Control-Allow-Methods", "POST, GET, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type, Mcp-Session-Id, MCP-Protocol-Version")
        self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def do_GET(self):
        if not self._host_ok():
            return
        if not self._origin_ok():
            return
        parsed = urlparse(self.path)
        if parsed.path == "/healthz":
            self._json(200, {
                "ok": True,
                "name": "tuya-http",
                "version": tuya_mcp.SERVER_VERSION,
                "auth": bool(self.server.config["token"]),
                "sessions": self.server.sessions.count(),
            })
            return
        if parsed.path != self.server.config["path"]:
            self._json(404, {"error": "not found"})
            return
        if not self._auth_ok():
            return
        self._json(405, {"error": "method not allowed"}, {"Allow": "POST, DELETE, OPTIONS"})

    def do_DELETE(self):
        if not self._host_ok():
            return
        if not self._origin_ok():
            return
        parsed = urlparse(self.path)
        if parsed.path != self.server.config["path"]:
            self._json(404, {"error": "not found"})
            return
        if not self._auth_ok():
            return
        sid = self.headers.get("Mcp-Session-Id")
        if not isinstance(sid, str) or not self.server.sessions.delete_if_known(sid):
            self._json(404, {"error": "unknown session"})
            return
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def do_POST(self):
        if not self._host_ok():
            return
        if not self._origin_ok():
            return
        parsed = urlparse(self.path)
        if parsed.path != self.server.config["path"]:
            self._json(404, {"error": "not found"})
            return
        if not self._auth_ok():
            return

        if not self.server.slots.acquire(blocking=False):
            self._json(429, {"error": "too many concurrent requests"}, {"Retry-After": "1"})
            return

        try:
            self._handle_post()
        finally:
            self.server.slots.release()

    def _handle_post(self):
        config = self.server.config
        # content length
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length > config.get("body_limit", DEFAULT_BODY_LIMIT):
            self._json(413, {"error": "request body too large"})
            return

        if length > 0:
            raw_bytes = self.rfile.read(length)
        else:
            raw_bytes = b""
        if len(raw_bytes) > config.get("body_limit", DEFAULT_BODY_LIMIT):
            self._json(413, {"error": "request body too large"})
            return

        protocol_header = self.headers.get("MCP-Protocol-Version")
        if protocol_header and protocol_header not in tuya_mcp.PROTOCOL_VERSIONS:
            self._json(400, {"error": "unsupported MCP protocol version: %s" % protocol_header})
            return

        try:
            raw = raw_bytes.decode("utf-8")
        except UnicodeDecodeError:
            self._json(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
            return

        if raw.strip() == "":
            message = None
        else:
            try:
                message = json.loads(raw)
            except json.JSONDecodeError:
                self._json(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
                return

        if not isinstance(message, dict):
            self._json(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request: expected one JSON-RPC object"}})
            return
        if message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
            self._json(400, {"jsonrpc": "2.0", "id": message.get("id"), "error": {"code": -32600, "message": "Invalid Request: jsonrpc 2.0 and method are required"}})
            return

        # MCP marks a notification by leaving "id" out; id:null is still a request.
        is_notification = "id" not in message

        if is_notification:
            try:
                tuya_mcp.dispatch_request(message)
            except Exception as err:  # a notification has no reply to carry the error
                sys.stderr.write("notification failed: %s\n" % err)
            self._empty(202)
            return

        is_initialize = message.get("method") == "initialize"
        sid = self.headers.get("Mcp-Session-Id")

        if is_initialize:
            sid = self.server.sessions.create()
        else:
            if not isinstance(sid, str) or not sid:
                self._json(400, {"jsonrpc": "2.0", "id": message.get("id"), "error": {"code": -32000, "message": "Mcp-Session-Id header is required"}})
                return
            if not self.server.sessions.touch(sid):
                self._json(404, {"jsonrpc": "2.0", "id": message.get("id"), "error": {"code": -32001, "message": "Unknown or expired session"}})
                return

        try:
            response_message = tuya_mcp.dispatch_request(message)
        except Exception as err:  # answer with a JSON-RPC error instead of dropping the connection
            sys.stderr.write("dispatch failed: %s\n" % err)
            response_message = {
                "jsonrpc": "2.0", "id": message.get("id"),
                "error": {"code": -32603, "message": "internal error"},
            }
        headers = {"Mcp-Session-Id": sid} if is_initialize else {}
        self._json(200, response_message, headers)

    def end_headers(self):
        # A browser client only sees the answer when its origin is named. The
        # value is echoed after the exact-match allowlist, never a wildcard.
        origin = self.headers.get("Origin") if getattr(self, "headers", None) else None
        if origin and origin_allowed(origin, self.server.config["allowed_origins"]):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Expose-Headers", "Mcp-Session-Id")
            self.send_header("Vary", "Origin")
        super().end_headers()

    def _host_ok(self):
        host = hostname_of(self.headers.get("Host"))
        if not host or host not in self.server.allowed_hosts:
            self._json(403, {"error": "invalid host"})
            return False
        return True

    def _origin_ok(self):
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        if not origin_allowed(origin, self.server.config["allowed_origins"]):
            self._json(403, {"error": "origin not allowed"})
            return False
        return True

    def _auth_ok(self):
        token = self.server.config["token"]
        if not token:
            return True
        if not bearer_matches(self.headers.get("Authorization"), token):
            self._json(401, {"error": "unauthorized"}, {"WWW-Authenticate": 'Bearer realm="tuya-mcp"'})
            return False
        return True

    def _json(self, status, body, extra_headers=None):
        extra_headers = extra_headers or {}
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if status >= 400:
            # An early rejection happens before the request body is read. Keeping
            # the connection alive would leave those bytes in the socket and the
            # next request on it would be parsed from the middle of this body.
            self.send_header("Connection", "close")
            self.close_connection = True
        for key, value in extra_headers.items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)

    def _empty(self, status, extra_headers=None):
        extra_headers = extra_headers or {}
        self.send_response(status)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for key, value in extra_headers.items():
            self.send_header(key, value)
        self.end_headers()

    def log_message(self, format, *args):
        # repr-escaped: a request line must not write control characters to a terminal.
        line = (format % args).encode("unicode_escape").decode("ascii")
        sys.stderr.write("[tuya-http] %s - %s\n" % (self.address_string(), line))


class ThreadingServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class AppServer(ThreadingServer):
    def __init__(self, config):
        self.config = config
        self.allowed_hosts = build_allowed_hosts(config)
        self.sessions = SessionStore()
        # A semaphore, not a counter: check-then-increment on an int races
        # between handler threads and lets more requests in than the limit.
        self.slots = threading.BoundedSemaphore(config.get("max_concurrent", 8))
        super().__init__((config["host"], config["port"]), Handler)


def main(argv):
    args, config = resolve_config(argv)

    if args.help:
        print(USAGE)
        return 0
    if args.version:
        print("%s %s" % (tuya_mcp.SERVER_NAME, tuya_mcp.SERVER_VERSION))
        return 0
    if args.generate_token:
        print(secrets.token_urlsafe(32))
        return 0

    if args.check:
        print(json.dumps({
            "ok": True,
            "bind": "%s:%d" % (config["host"], config["port"]),
            "path": config["path"],
            "authentication": "bearer" if config["token"] else "none (loopback only)",
            "allowedOrigins": config["allowed_origins"],
            "publicHosts": config["public_hosts"],
        }, indent=2))
        return 0

    # ensure Tuya key present
    if not tuya_mcp.API_KEY:
        sys.stderr.write("TUYA_API_KEY is required. Set it in the environment.\n")
        return 1

    server = AppServer(config)
    host, port = server.server_address[0], server.server_address[1]
    sys.stderr.write("[tuya-http] listening on http://%s:%d%s\n" % (host, port, config["path"]))
    sys.stderr.write("[tuya-http] authentication: %s\n" % ("bearer token required" if config["token"] else "none (loopback only)"))
    sys.stderr.write("[tuya-http] TLS is provided by the tunnel or reverse proxy in front of this process.\n")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


USAGE = """Tuya Home — Streamable HTTP MCP server

Usage: python variants/http/tuya_http.py [options]

Options:
  --host <address>        Bind address (default 127.0.0.1)
  --port <number>         Port (default 8787)
  --path <path>           MCP endpoint path (default /mcp)
  --token-file <path>     File containing the bearer token (preferred)
  --allow-origin <url>    Allow this Origin (repeatable)
  --public-host <name>    Allow this Host when behind an HTTPS tunnel (repeatable)
  --check                 Validate configuration and exit
  --generate-token        Print a new random bearer token and exit
  --version               Print the version
  --help                  Show this help

Environment:
  TUYA_HTTP_HOST, TUYA_HTTP_PORT, TUYA_HTTP_PATH
  TUYA_HTTP_TOKEN_FILE (preferred), TUYA_HTTP_TOKEN
  TUYA_HTTP_REQUIRE_AUTH=1
  TUYA_HTTP_ALLOWED_ORIGINS=https://claude.ai,https://claude.com
  TUYA_HTTP_PUBLIC_HOST=tuya.example.com
  TUYA_HTTP_MAX_CONCURRENT=8 (concurrent POST limit)
  TUYA_HTTP_BODY_LIMIT=1048576 (max request body bytes)

Tuya credentials use the same TUYA_API_KEY / TUYA_REGION variables as the
stdio server. A non-loopback bind requires a bearer token.
"""


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
