"""
Страница трамвайного депо: ночной заезд с подсказкой пути.

Учебный локальный сервер, только стандартная библиотека. Состояние ночи
держится в памяти: перезапуск начинает ночь заново.

Запуск:  python3 server.py            # http://127.0.0.1:8102
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from depot import check, if_failed
from place import LIVE_WIDTH, arrival_order, plan, suggest

HERE = Path(__file__).resolve().parent


def load(name: str):
    return json.loads((HERE / name).read_text(encoding="utf-8"))


class Refused(ValueError):
    """Действие, которое сейчас выполнить нельзя. Текст показывается на странице."""


class Night:
    """Одна ночь: кто уже заехал и куда встал."""

    def __init__(self, depot: dict, night: dict):
        self.depot = depot
        self.start = night
        self.reset()

    def reset(self):
        self.night = copy.deepcopy(self.start)
        self.history = []
        self._result = None

    def result(self) -> dict:
        """План на остаток ночи с учётом уже стоящих. Считается один раз на состояние."""
        if self._result is None:
            self._result = plan(self.depot, self.night, width=LIVE_WIDTH)
        return self._result

    def waiting(self) -> list:
        return arrival_order(self.night)

    def _fits(self, track: dict, wagon: str) -> bool:
        size = {w["id"]: w["length_m"] for w in self.night["wagons"]}
        row = self.night["parked"].get(track["id"], []) + [wagon]
        return sum(size[w] for w in row) + self.depot["gap_m"] * (len(row) - 1) <= track["length_m"]

    def _put(self, wagon: str, track_id: str):
        if wagon not in self.waiting():
            raise Refused(f"Вагон {wagon} уже стоит или его нет в заезде")
        track = next((t for t in self.depot["tracks"] if t["id"] == track_id), None)
        if track is None:
            raise Refused(f"Нет пути {track_id}")
        if not self._fits(track, wagon):
            raise Refused(f"На пути {track_id} нет места для вагона {wagon}")
        row = self.night["parked"].setdefault(track_id, [])
        # На сквозном пути новый вагон встаёт в хвост, в тупике - перед всеми.
        row.insert(len(row) if track["kind"] == "through" else 0, wagon)

    def _change(self, action):
        """Выполняет действие целиком или не меняет ничего."""
        before = copy.deepcopy(self.night["parked"])
        try:
            action()
        except Refused:
            self.night["parked"] = before
            raise
        self.history.append(before)
        self._result = None

    def park(self, wagon: str, track_id: str):
        self._change(lambda: self._put(wagon, track_id))

    def park_by_plan(self, count: int):
        """Следующие count вагонов приезжают по расписанию и встают по текущему плану."""
        places = self.result()["day"]["places"]
        slot = {w: t for t, row in places.items() for w in row}
        kinds = {t["id"]: t["kind"] for t in self.depot["tracks"]}
        batch = [w for w in self.waiting() if w in slot][:max(count, 0)]
        if not batch:
            raise Refused("Некого ставить: все вагоны уже на местах")
        if any(kinds[slot[w]] != "through" for w in batch):
            raise Refused("Расстановка пачкой пока работает только со сквозными путями")

        def action():
            for wagon in batch:
                self._put(wagon, slot[wagon])
        self._change(action)

    def undo(self):
        if not self.history:
            raise Refused("Отменять нечего")
        self.night["parked"] = self.history.pop()
        self._result = None

    def hint(self, wagon: str) -> list:
        if wagon not in self.waiting():
            raise Refused(f"Вагон {wagon} уже стоит или его нет в заезде")
        result = suggest(self.depot, self.night, wagon)
        runs = {r["id"]: r for r in self.night["runs"]}
        for option in result:
            option["departure"] = runs[option["run"]]["departure"] if option["run"] else None
        return result

    def failed(self, wagon: str) -> list:
        day = self.result()["day"]
        if not any(wagon in row for row in day["places"].values()):
            raise Refused(f"Вагону {wagon} в плане не нашлось места")
        return [{"wagon": p.get("wagon"), "run": p.get("run"), "text": p["text"]}
                for p in if_failed(self.depot, day, wagon)]

    def view(self) -> dict:
        result = self.result()
        day = result["day"]
        wagons = {w["id"]: w for w in self.night["wagons"]}
        runs = {r["id"]: r for r in self.night["runs"]}
        run_of = {w: r for r, w in day["assign"].items()}
        parked = {w for row in self.night["parked"].values() for w in row}
        problems = check(self.depot, day)
        blocked = {p["wagon"] for p in problems if p["code"] == "blocked"}
        pinned = set(self.night.get("pinned", {}).values())

        def cell(w):
            run = runs.get(run_of.get(w))
            return {"id": w, "model": wagons[w]["model"], "length_m": wagons[w]["length_m"],
                    "ok": wagons[w]["condition"] == "ok", "parked": w in parked, "pinned": w in pinned,
                    "blocked": w in blocked, "run": run["id"] if run else None,
                    "route": run["route"] if run else None, "departure": run["departure"] if run else None}

        return {
            "depot": self.depot["meta"]["name"],
            "night": self.night["meta"]["name"],
            "tracks": [{"id": t["id"], "length_m": t["length_m"], "indoor": t.get("indoor", False),
                        "wagons": [cell(w) for w in day["places"].get(t["id"], [])]}
                       for t in self.depot["tracks"]],
            "gap_m": self.depot["gap_m"],
            "waiting": [{**cell(w), "eta": self.night["arrivals"][w]} for w in self.waiting()],
            "total": len(parked) + len(self.waiting()),
            "parked": len(parked),
            "blocked": result["blocked"],
            "unplaced": result["unplaced"],
            "no_wagon": result["no_wagon"],
            "problems": [p["text"] for p in problems],
            "can_undo": bool(self.history),
        }


PAGES = {"/": ("index.html", "text/html; charset=utf-8"),
         "/map.js": ("map.js", "text/javascript; charset=utf-8"),
         "/geometry": ("геометрия.json", "application/json; charset=utf-8")}
# Файлы дизайн-системы отдаются только по этому списку.
PAGES.update({f"/ds/{name}": (f"ds/{name}", ctype) for name, ctype in (
    ("tokens.css", "text/css; charset=utf-8"), ("bundle.css", "text/css; charset=utf-8"),
    ("bundle.js", "text/javascript; charset=utf-8"), ("logo.svg", "image/svg+xml"), ("mark.svg", "image/svg+xml"),
    ("fonts/Ubuntu-Regular.ttf", "font/ttf"), ("fonts/Ubuntu-Medium.ttf", "font/ttf"),
    ("fonts/Ubuntu-Bold.ttf", "font/ttf"))})


class Handler(BaseHTTPRequestHandler):
    night: Night = None
    lock = threading.Lock()     # одна ночь на всех: действия идут по очереди

    def log_message(self, fmt, *args):
        pass

    def _send(self, status, body: bytes, ctype: str):
        self.send_response(int(status))
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status, payload):
        self._send(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def _local(self) -> bool:
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
        return host in ("127.0.0.1", "localhost")

    def do_GET(self):
        if not self._local():
            return self._json(HTTPStatus.FORBIDDEN, {"error": "только с этого компьютера"})
        if self.path == "/api/state":
            with self.lock:
                return self._json(HTTPStatus.OK, self.night.view())
        page = PAGES.get(self.path)
        if not page:
            return self._json(HTTPStatus.NOT_FOUND, {"error": "нет такого адреса"})
        self._send(HTTPStatus.OK, (HERE / page[0]).read_bytes(), page[1])

    def do_POST(self):
        # Тип JSON чужая страница не отправит без разрешения браузера.
        if not self._local() or self.headers.get("Content-Type") != "application/json":
            return self._json(HTTPStatus.FORBIDDEN, {"error": "запрос отклонён"})
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 <= length <= 10000:
                raise ValueError
            body = json.loads(self.rfile.read(length) or b"{}")
            with self.lock:
                night = self.night
                if self.path == "/api/hint":
                    return self._json(HTTPStatus.OK, {"options": night.hint(str(body["wagon"]))})
                if self.path == "/api/failed":
                    return self._json(HTTPStatus.OK, {"problems": night.failed(str(body["wagon"]))})
                if self.path == "/api/park":
                    night.park(str(body["wagon"]), str(body["track"]))
                elif self.path == "/api/batch":
                    night.park_by_plan(int(body["count"]))
                elif self.path == "/api/undo":
                    night.undo()
                elif self.path == "/api/reset":
                    night.reset()
                else:
                    return self._json(HTTPStatus.NOT_FOUND, {"error": "нет такого адреса"})
                return self._json(HTTPStatus.OK, night.view())
        except Refused as error:
            return self._json(HTTPStatus.CONFLICT, {"error": str(error)})
        except (ValueError, KeyError, TypeError):
            return self._json(HTTPStatus.BAD_REQUEST, {"error": "неверный запрос"})


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Трамвайное депо: учебная страница")
    parser.add_argument("--port", type=int, default=8102)
    args = parser.parse_args(argv)
    Handler.night = Night(load("парк8.json"), load("учебная_ночь.json"))
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"Трамвайное депо: http://127.0.0.1:{args.port}/", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
