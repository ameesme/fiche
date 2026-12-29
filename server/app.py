import json
import os
import re
import signal
import sys
import threading
import time
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, parse_qsl, unquote, urlsplit

from server import archive

WEB = Path(__file__).resolve().parents[1] / "web"
HOSTS = set(os.environ.get("HOSTS", "localhost,127.0.0.1").split(","))
INGRESS = os.environ.get("INGRESS")
TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css", ".js": "text/javascript", ".svg": "image/svg+xml"}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def reply(self, body, type="application/json", code=200):
        body = body if isinstance(body, bytes) else (body if isinstance(body, str) else json.dumps(body)).encode()
        self.send_response(code)
        self.send_header("Content-Type", type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'self'")
        self.end_headers()
        self.wfile.write(body)

    def allowed(self):
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
        if self.client_address[0] == INGRESS if INGRESS else host in HOSTS:
            return True
        self.close_connection = True
        self.reply({"error": "only reachable through Home Assistant" if INGRESS else f"host {host} is not in HOSTS"}, code=403)
        return False

    def body(self):
        if self.headers.get("Transfer-Encoding", "").lower() != "chunked":
            yield from self.take(int(self.headers.get("Content-Length") or 0))
            return
        while size := int(self.rfile.readline().split(b";")[0], 16):
            yield from self.take(size)
            self.rfile.readline()

    def take(self, left):
        while left:
            chunk = self.rfile.read(min(left, 1 << 20))
            if not chunk:
                raise ConnectionResetError("upload stopped halfway")
            yield chunk
            left -= len(chunk)

    def do_GET(self):
        if not self.allowed():
            return
        url = urlsplit(self.path)
        params = {key: values if key in archive.FACETS else values[-1] for key, values in parse_qs(url.query).items()}
        try:
            with closing(archive.connect()) as db:
                self.route(url.path, params, db)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as error:
            self.close_connection = True
            self.reply({"error": f"{type(error).__name__}: {error}"}, code=500)
            raise

    def route(self, path, params, db):
        picture = re.fullmatch(r"/api/image/(\d+)", path)
        single = re.fullmatch(r"/api/conversation/(\d+)", path)
        message = re.fullmatch(r"/api/message/(\d+)", path)
        if path == "/api/meta":
            self.reply(archive.meta(db))
        elif path == "/api/search":
            self.reply(archive.search(db, params))
        elif picture:
            found = archive.image(db, int(picture[1]))
            if found:
                self.reply(found[1], found[0])
            else:
                self.reply({"error": "image not found"}, code=404)
        elif message:
            found = archive.text(db, int(message[1]))
            self.reply(found or {"error": "This message is not in the index."}, code=200 if found else 404)
        elif single:
            c = archive.conversation(db, int(single[1]), params.get("q", ""), bool(params.get("all")))
            if not c:
                self.reply({"error": "This conversation is not in the index. If an import is running, try again in a minute."}, code=404)
            else:
                self.reply(c)
        else:
            file = (WEB / (path.lstrip("/") or "index.html")).resolve()
            if file.is_relative_to(WEB) and file.is_file():
                self.reply(file.read_bytes(), TYPES.get(file.suffix, "application/octet-stream"))
            else:
                self.reply({"error": "not found"}, code=404)

    def do_POST(self):
        self.close_connection = True
        if not self.allowed():
            return
        if self.headers.get("X-Fiche") != "1":
            return self.reply({"error": "missing X-Fiche header"}, code=403)
        url = urlsplit(self.path)
        if url.path == "/api/import":
            name = Path(unquote(dict(parse_qsl(url.query)).get("name", ""))).name
            if not name.lower().endswith(archive.SUFFIXES):
                return self.reply({"error": "expected a .zip, .json, .jsonl or .jsonl.zst file"}, code=400)
            folder = archive.DATA / "exports" / "uploads" / str(time.time_ns())
            partial, chunks = folder / f"{name}.part", self.body()
            try:
                folder.mkdir(parents=True, exist_ok=True)
                with partial.open("wb") as file:
                    for chunk in chunks:
                        file.write(chunk)
                partial.rename(folder / name)
            except (OSError, ValueError) as error:
                partial.unlink(missing_ok=True)
                if isinstance(error, (ConnectionError, ValueError)):
                    return
                # the browser only reads the answer once everything is sent
                for chunk in chunks:
                    pass
                return self.reply({"error": f"could not save {name}: {error.strerror}"}, code=507)
        elif url.path == "/api/scan":
            archive.wanted.set()
        else:
            return self.reply({"error": "not found"}, code=404)
        self.reply({"ok": True})


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit())
    archive.setup()
    archive.wanted.set()
    threading.Thread(target=archive.work, daemon=True).start()
    address = (os.environ.get("BIND", "127.0.0.1"), int(os.environ.get("PORT", 4747)))
    print(f"fiche on http://localhost:{address[1]}", flush=True)
    ThreadingHTTPServer(address, Handler).serve_forever()
