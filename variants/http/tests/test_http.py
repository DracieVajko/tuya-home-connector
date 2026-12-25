#!/usr/bin/env python3
"""Checks for the HTTP adapter: the gate in front of the shared MCP dispatch.

No Tuya key and no internet: python3 variants/http/tests/test_http.py
"""
import http.client
import json
import os
import sys
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import tuya_http  # noqa: E402

TOKEN = "t" * 32
ORIGIN = "https://claude.ai"


class HttpAdapter(unittest.TestCase):
    def setUp(self):
        self.server = tuya_http.AppServer({
            "host": "127.0.0.1", "port": 0, "path": "/mcp", "token": TOKEN, "require_auth": True,
            "allowed_origins": [ORIGIN], "public_hosts": [], "max_concurrent": 4, "body_limit": 2000,
        })
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def post(self, method, headers=None, token=TOKEN, pad=0):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=10)
        self.addCleanup(connection.close)
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": {"pad": "x" * pad}})
        connection.request("POST", "/mcp", body, dict({"Authorization": "Bearer " + token}, **(headers or {})))
        response = connection.getresponse()
        return response, json.loads(response.read())

    def test_token_host_and_origin_are_enforced(self):
        self.assertEqual(self.post("initialize", token="wrong")[0].status, 401)
        self.assertEqual(self.post("initialize", {"Host": "evil.example"})[0].status, 403)
        refused = self.post("initialize", {"Origin": "https://evil.example"})[0]
        self.assertEqual(refused.status, 403)
        self.assertIsNone(refused.getheader("Access-Control-Allow-Origin"))

    def test_an_allowed_browser_origin_can_read_the_answer_and_the_session(self):
        response, _ = self.post("initialize", {"Origin": ORIGIN})
        self.assertEqual(response.status, 200)
        self.assertEqual(response.getheader("Access-Control-Allow-Origin"), ORIGIN)
        self.assertEqual(response.getheader("Access-Control-Expose-Headers"), "Mcp-Session-Id")
        session = response.getheader("Mcp-Session-Id")
        _, listing = self.post("tools/list", {"Origin": ORIGIN, "Mcp-Session-Id": session})
        self.assertEqual(len(listing["result"]["tools"]), 9)
        self.assertEqual(self.post("tools/list", {"Mcp-Session-Id": "unknown"})[0].status, 404)

    def test_limits(self):
        self.assertEqual(self.post("initialize", pad=3000)[0].status, 413)
        store = tuya_http.SessionStore()
        for _ in range(tuya_http.MAX_SESSIONS + 5):
            store.create()
        self.assertEqual(store.count(), tuya_http.MAX_SESSIONS)


if __name__ == "__main__":
    unittest.main()
