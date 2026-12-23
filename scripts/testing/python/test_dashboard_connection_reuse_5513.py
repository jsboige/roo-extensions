#!/usr/bin/env python3
"""A dashboard pass should reuse its TCP connection (#5513)."""
import importlib.util
import json
from pathlib import Path
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import MagicMock, patch


class DashboardConnectionReuse(unittest.TestCase):
    def test_three_dashboard_calls_use_one_connection(self):
        self._exercise(close_after_first=False)

    def test_stale_connection_reconnects_on_initialize(self):
        self._exercise(close_after_first=True)

    def test_proxy_is_delegated_to_urllib(self):
        import urllib.request
        script = Path(__file__).resolve().parents[2] / "diagnostic" / "detect-approval-stalls.py"
        spec = importlib.util.spec_from_file_location("stalls_proxy_5513", script)
        detector = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(detector)
        request = urllib.request.Request("https://example.test:8443/path", data=b"{}")
        response = MagicMock()
        response.__enter__.return_value = response
        with patch.object(detector.urllib.request, "getproxies", return_value={"https": "http://proxy"}), \
             patch.object(detector.urllib.request, "proxy_bypass", return_value=False) as bypass, \
             patch.object(detector.urllib.request, "urlopen", return_value=response) as urlopen:
            with detector._dashboard_open(request, timeout=3) as actual:
                self.assertIs(actual, response)
        bypass.assert_called_once_with("example.test:8443")
        urlopen.assert_called_once_with(request, timeout=3)

    def test_failed_write_is_not_replayed(self):
        import urllib.request
        script = Path(__file__).resolve().parents[2] / "diagnostic" / "detect-approval-stalls.py"
        spec = importlib.util.spec_from_file_location("stalls_no_retry_5513", script)
        detector = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(detector)
        connection = MagicMock()
        connection.request.side_effect = ConnectionResetError("closed")
        detector._dashboard_connections.connections = {("http", "example.test", None): connection}
        request = urllib.request.Request("http://example.test/", data=b"{}", method="POST")
        with patch.object(detector.urllib.request, "getproxies", return_value={}):
            with self.assertRaises(ConnectionResetError):
                with detector._dashboard_open(request, timeout=1, retry_stale=False):
                    self.fail("must not produce a response")
        connection.request.assert_called_once()
        connection.close.assert_called_once()

    def test_post_redirect_matches_urllib_without_replaying_post(self):
        import urllib.request
        script = Path(__file__).resolve().parents[2] / "diagnostic" / "detect-approval-stalls.py"
        spec = importlib.util.spec_from_file_location("stalls_redirect_5513", script)
        detector = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(detector)
        methods = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                methods.append("POST")
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(302)
                self.send_header("Location", "/target")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_GET(self):
                methods.append("GET")
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"ok")

            def log_message(self, *_):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            request = urllib.request.Request(f"http://127.0.0.1:{server.server_port}/start",
                                             data=b"{}", method="POST")
            with detector._dashboard_open(request, timeout=3) as response:
                self.assertEqual(response.read(), b"ok")
            self.assertEqual(methods, ["POST", "GET"])
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def _exercise(self, close_after_first):
        script = Path(__file__).resolve().parents[2] / "diagnostic" / "detect-approval-stalls.py"
        spec = importlib.util.spec_from_file_location("stalls_5513", script)
        detector = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(detector)
        connections = []
        calls = []

        class Server(ThreadingHTTPServer):
            def get_request(self):
                sock, address = super().get_request()
                connections.append(address)
                return sock, address

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                result = {"jsonrpc": "2.0", "id": body.get("id"), "result": {}}
                payload = json.dumps(result).encode()
                self.send_response(200)
                self.send_header("mcp-session-id", "session")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                if body.get("method") == "tools/call":
                    calls.append(body)
                    if close_after_first and len(calls) == 1:
                        self.close_connection = True

            def log_message(self, *_):
                pass

        server = Server(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            for _ in range(3):
                self.assertEqual(detector.call_dashboard_tool(
                    {"action": "list"}, f"http://127.0.0.1:{server.server_port}",
                    "test-token", timeout=3), {})
            self.assertEqual(len(connections), 2 if close_after_first else 1)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


if __name__ == "__main__":
    unittest.main()
