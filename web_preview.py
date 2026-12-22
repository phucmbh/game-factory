"""Mini static HTTP server cho bản build Web (HTML5) của Godot 4.
Bắt buộc gắn COOP/COEP để SharedArrayBuffer hoạt động trên trình duyệt.
"""
import os
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

APP = Path(os.environ.get("GF_APP", Path(__file__).resolve().parent))
WEB_DIR = Path(os.environ.get("GF_WEB_DIR", str(APP / "data/web-preview")))
HOST = os.environ.get("GF_WEB_HOST", "127.0.0.1")
PORT = int(os.environ.get("GF_WEB_PORT", "8085"))


class GodotWebHandler(SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Cross-Origin-Embedder-Policy", "require-corp")
        self.send_header("Cache-Control", "no-store")
        super().end_headers()


def main():
    WEB_DIR.mkdir(parents=True, exist_ok=True)
    handler = partial(GodotWebHandler, directory=str(WEB_DIR))
    server = ThreadingHTTPServer((HOST, PORT), handler)
    print(f"Serving {WEB_DIR} on http://{HOST}:{PORT}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
