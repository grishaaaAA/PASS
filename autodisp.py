"""
AUTODISP: одна стартовая страница для двух рабочих мест.

    python3 autodisp.py            # http://127.0.0.1:8100

Запускает два сервера и страницу выбора между ними:
- AUTODISP Bus  - рабочее место диспетчера автобусов (naryad/web/dispatcher.py), по умолчанию порт 8101;
- AUTODISP Tram - перестановки трамваев в депо (tram/server.py), по умолчанию порт 8110.
Если порт занят, берётся следующий свободный. Остановить всё - Ctrl+C в окне запуска.

Страница выбора - hub/index.html. Она спрашивает /status, какие рабочие места уже отвечают,
и открывает выбранное на его порту. Только Python 3.9+ без сторонних библиотек.
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import signal
import socket
import subprocess
import sys
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
HUB = HERE / "hub"
DS = HERE / "tram" / "ds"
MEDIA = HERE / "tram" / "media"
HOST = "127.0.0.1"

# Файлы, которые отдаёт страница выбора: только по списку.
FILES = {
    "/": HUB / "index.html",
    "/ds/tokens.css": DS / "tokens.css",
    "/ds/bundle.css": DS / "bundle.css",
    "/ds/logo.svg": DS / "logo.svg",
    "/ds/mark.svg": DS / "mark.svg",
    "/media/koryagin-design.svg": MEDIA / "koryagin-design.svg",
    "/media/safarov-solutions.svg": MEDIA / "safarov-solutions.svg",
}


def busy(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex((HOST, port)) == 0


def free_port(start: int, taken: set) -> int:
    port = start
    while port in taken or busy(port):
        port += 1
    taken.add(port)
    return port


class App:
    """Одно рабочее место: команда запуска, порт и процесс."""

    def __init__(self, key: str, title: str, command: list, cwd: Path, port: int):
        self.key, self.title, self.command, self.cwd, self.port = key, title, command, cwd, port
        self.process = None

    def start(self):
        self.process = subprocess.Popen(self.command + ["--port", str(self.port)], cwd=self.cwd)

    def state(self) -> str:
        if self.process is None or self.process.poll() is not None:
            return "error"
        return "ready" if busy(self.port) else "starting"

    def stop(self):
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()


def handler(apps: list):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def _send(self, status, body: bytes, ctype: str):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path == "/status":
                body = json.dumps({a.key: {"port": a.port, "state": a.state()} for a in apps})
                return self._send(HTTPStatus.OK, body.encode(), "application/json; charset=utf-8")
            file = FILES.get(path)
            if file is None or not file.is_file():
                return self._send(HTTPStatus.NOT_FOUND, "Нет такой страницы".encode(), "text/plain; charset=utf-8")
            ctype = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("image/svg+xml", "application/javascript"):
                ctype += "; charset=utf-8"
            self._send(HTTPStatus.OK, file.read_bytes(), ctype)

    return Handler


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="AUTODISP: выбор между автобусами и трамваями")
    parser.add_argument("--port", type=int, default=8100, help="страница выбора")
    parser.add_argument("--bus-port", type=int, default=8101)
    parser.add_argument("--tram-port", type=int, default=8110)
    parser.add_argument("--no-open", action="store_true", help="не открывать браузер")
    args = parser.parse_args(argv)

    taken = set()
    hub_port = free_port(args.port, taken)
    python = [sys.executable, "-B"]
    apps = [
        App("bus", "AUTODISP Bus", python + ["-m", "naryad.web.dispatcher", "--no-open"], HERE,
            free_port(args.bus_port, taken)),
        App("tram", "AUTODISP Tram", python + ["server.py"], HERE / "tram", free_port(args.tram_port, taken)),
    ]
    for app in apps:
        app.start()

    server = ThreadingHTTPServer((HOST, hub_port), handler(apps))
    url = f"http://{HOST}:{hub_port}/"
    print(f"AUTODISP: {url}", flush=True)
    for app in apps:
        print(f"  {app.title}: http://{HOST}:{app.port}/", flush=True)
    print("Остановить: Ctrl+C", flush=True)

    def stop(*_):
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, stop)
    if not args.no_open:
        threading.Timer(0.8, webbrowser.open, [url]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        for app in apps:
            app.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
