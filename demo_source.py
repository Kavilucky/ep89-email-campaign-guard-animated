#!/usr/bin/env python3
"""Учебный сайт: /sale открыт всем, /private видит только вошедший автор."""
from http.server import BaseHTTPRequestHandler, HTTPServer


class Demo(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def page(self, status, text, location=None):
        raw = text.encode("utf-8")
        self.send_response(status)
        if location:
            self.send_header("Location", location)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        author = "session=author" in self.headers.get("Cookie", "")
        if self.path == "/sale":
            self.page(200, "<h1>Акция (пример)</h1>")
        elif self.path == "/private":
            self.page(200, "<h1>Черновик акции</h1>") if author else self.page(403, "<h1>Нужен вход</h1>")
        elif self.path == "/members":
            self.page(302, "", "/login")
        elif self.path == "/login":
            self.page(200, '<form><input type="password" name="p"></form>')
        else:
            self.page(404, "нет страницы")


if __name__ == "__main__":
    HTTPServer(("0.0.0.0", 8090), Demo).serve_forever()
