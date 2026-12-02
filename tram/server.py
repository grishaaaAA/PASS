"""
Страница перестановки трамваев в депо: как стоят вагоны, какие перестановки
сделать ночью и как они выедут утром.

Учебный локальный сервер, только стандартная библиотека. Состояние держится
в памяти: перезапуск начинает заново.

Запуск:  python3 server.py            # http://127.0.0.1:8102
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import shunt

HERE = Path(__file__).resolve().parent


class Refused(ValueError):
    """Действие, которое сейчас выполнить нельзя. Текст показывается на странице."""


def clock(text: str) -> str:
    """'05:03' -> '5:03'."""
    return text[1:] if text.startswith("0") else text


class Session:
    """Одна учебная ночь: порядок заезда, неисправные вагоны и найденный план."""

    def __init__(self):
        self.seed, self.broken = 0, set()
        self.data = json.loads((HERE / "учебная_ночь.json").read_text(encoding="utf-8"))
        self.original = {w["id"] for w in self.data["wagons"] if w["condition"] != "ok"}
        self.solve()

    def solve(self):
        self.depot, self.night, self.rows = shunt.load(seed=self.seed, broken=self.broken)
        self.result = self.night.solve(self.rows)

    def reset(self):
        self.seed, self.broken = 0, set()
        self.solve()

    def shuffle(self):
        self.seed += 1
        self.solve()

    def toggle(self, wagon: str):
        if wagon not in self.night.wagons:
            raise Refused(f"Нет вагона {wagon}")
        if wagon in self.original:
            raise Refused(f"{wagon} неисправен по исходным данным")
        self.broken ^= {wagon}
        self.solve()

    # ---------- ответ странице

    def _rows(self, rows: dict) -> dict:
        return {self.depot.name(c): list(r) for c, r in rows.items() if r}

    def _blocked(self, rows: dict) -> list:
        return [d["wagon"] for d in self.night.morning(rows)["departures"] if d["wagon"] and not d["clean"]]

    def _step_text(self, s: dict) -> dict:
        name = self.depot.name
        source = ("от выезда" if s["from_side"] == "head" else "с конца") + " пути " + name(s["from"])
        target = ("к выезду" if s["to_side"] == "head" else "в конец") + " пути " + name(s["to"])
        how = []
        if s["start"] == -1:
            how.append("трогается задним ходом")
        if s["reversals"]:
            how.append("по дороге меняет направление " + ("1 раз" if s["reversals"] == 1 else f"{s['reversals']} раза"))
        return {"title": f"{s['wagon']}: {source} → {target}", "how": ", ".join(how) or "едет вперёд"}

    def view(self) -> dict:
        d, night, result = self.depot, self.night, self.result
        runs = {r["id"]: r for r in night.runs}
        order = sorted(d.parking, key=lambda c: (d.name(c)[0] != "Ю", d.name(c)[0] != "З", len(d.name(c)), d.name(c)))
        morning = []
        for dep in result["after"]["departures"]:
            run = runs[dep["run"]]
            morning.append({"time": clock(run["departure"]), "route": run["route"], "run": run["id"],
                            "wagon": dep["wagon"], "track": d.name(dep["track"]) if dep["track"] is not None else None,
                            "clean": dep["clean"], "trapped": bool(dep.get("trapped"))})
        steps, rows = [], self.rows
        for n, s in enumerate(result["steps"], 1):
            rows = night.apply(rows, s)
            steps.append({"n": n, "wagon": s["wagon"], **self._step_text(s), "trail": s["trail"],
                          "rows": self._rows(rows), "blocked": self._blocked(rows)})
        after = result["after"]
        return {
            "depot": "Трамвайный парк № 8",
            "tracks": [{"id": d.name(c), "length_m": d.chains[c]["length_m"], "covered": d.chains[c]["covered"]}
                       for c in order],
            "gap_m": shunt.GAP,
            "wagons": {w: {"model": "длинный" if v["length_m"] > 25 else "короткий", "length_m": v["length_m"],
                           "ok": v["condition"] == "ok", "can_toggle": w not in self.original}
                       for w, v in night.wagons.items()},
            "runs": len(night.runs),
            "start": {"rows": self._rows(self.rows), "blocked": self._blocked(self.rows)},
            "steps": steps,
            "morning": morning,
            "summary": {"before": result["before"]["blocked"], "after": after["blocked"],
                        "trapped": sum(1 for x in after["departures"] if not x["clean"] and x.get("trapped")),
                        "missing": after["missing"], "moves": len(steps)},
            "shuffled": self.seed > 0,
        }


def geometry() -> dict:
    """Улицы и здания из геометрия.json, пути и стрелки - из граф.json."""
    geo = json.loads((HERE / "геометрия.json").read_text(encoding="utf-8"))
    depot = shunt.Depot(json.loads((HERE / "граф.json").read_text(encoding="utf-8")))
    geo["tracks"] = {depot.name(c): depot.chains[c]["points"] for c in depot.parking}
    geo["exit_end"] = {depot.name(c): "start" if depot.exit[c] == "a" else "end" for c in depot.parking}
    geo["background"] = [c["points"] for c in depot.chains if not c["parking"]]
    return geo


PAGES = {"/": ("index.html", "text/html; charset=utf-8"),
         "/map.js": ("map.js", "text/javascript; charset=utf-8")}
# Файлы дизайн-системы отдаются только по этому списку.
PAGES.update({f"/ds/{name}": (f"ds/{name}", ctype) for name, ctype in (
    ("tokens.css", "text/css; charset=utf-8"), ("bundle.css", "text/css; charset=utf-8"),
    ("bundle.js", "text/javascript; charset=utf-8"), ("logo.svg", "image/svg+xml"), ("mark.svg", "image/svg+xml"),
    ("fonts/Ubuntu-Regular.ttf", "font/ttf"), ("fonts/Ubuntu-Medium.ttf", "font/ttf"),
    ("fonts/Ubuntu-Bold.ttf", "font/ttf"))})


class Handler(BaseHTTPRequestHandler):
    session: Session = None
    geo: bytes = b""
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
        if self.path == "/api/plan":
            with self.lock:
                return self._json(HTTPStatus.OK, self.session.view())
        if self.path == "/geometry":
            return self._send(HTTPStatus.OK, self.geo, "application/json; charset=utf-8")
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
                session = self.session
                if self.path == "/api/broken":
                    session.toggle(str(body["wagon"]))
                elif self.path == "/api/shuffle":
                    session.shuffle()
                elif self.path == "/api/reset":
                    session.reset()
                else:
                    return self._json(HTTPStatus.NOT_FOUND, {"error": "нет такого адреса"})
                return self._json(HTTPStatus.OK, session.view())
        except Refused as error:
            return self._json(HTTPStatus.CONFLICT, {"error": str(error)})
        except (ValueError, KeyError, TypeError):
            return self._json(HTTPStatus.BAD_REQUEST, {"error": "неверный запрос"})


def setup():
    Handler.session = Session()
    Handler.geo = json.dumps(geometry(), ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Трамвайное депо: учебная страница")
    parser.add_argument("--port", type=int, default=8102)
    args = parser.parse_args(argv)
    setup()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"Трамвайное депо: http://127.0.0.1:{args.port}/", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
