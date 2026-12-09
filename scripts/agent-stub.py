#!/usr/bin/env python3
"""Answers like a configured-less agent API: `{}` for every GET.

The hermetic quality/preflight stacks have no agent API, and the page asks /pub/config for
optional Supabase identity. An empty object means "not configured", which the app already
handles, and avoids a proxy 502 in the browser console.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import override


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"{}"
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    @override
    def log_message(self, format: str, *args: object) -> None:
        pass


ThreadingHTTPServer(("127.0.0.1", 8787), Handler).serve_forever()
