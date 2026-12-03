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
import math
import re
import sys
import threading
from copy import copy
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import arrangement
import optimal
import shunt

HERE = Path(__file__).resolve().parent


def num(wagon: str) -> str:
    """Бортовой номер без «Т-»: в парке вагон называют по номеру."""
    return wagon[2:] if wagon.startswith("Т-") else wagon


class Refused(ValueError):
    """Действие, которое сейчас выполнить нельзя. Текст показывается на странице."""


def clock(text: str) -> str:
    """'05:03' -> '5:03'."""
    return text[1:] if text.startswith("0") else text


START = 2   # учебная ночь № 2: есть что переставлять


class Session:
    """Одна учебная ночь: порядок заезда, неисправные вагоны и найденный план."""

    def __init__(self):
        self.seed, self.broken = START, set()
        self.edited = None
        self.data = json.loads((HERE / "учебная_ночь.json").read_text(encoding="utf-8"))
        self.original = {w["id"] for w in self.data["wagons"] if w["condition"] != "ok"}
        self.solve()

    def solve(self, rows=None, keep=None):
        """keep - закреплённые выходы {вагон: номер выхода}: пересчитать только перестановки."""
        if self.edited is None:
            depot, night, generated = shunt.load(seed=self.seed, broken=self.broken)
            rows = generated if rows is None else rows
        else:
            depot, night = self.depot, self.edited_night()
        result = optimal.solve_fixed(night, rows, keep) if keep else None
        if result is None:      # с прежними выходами утро не собрать - выходы раздаются заново
            result = optimal.solve(night, rows)
        self.depot, self.night, self.rows, self.result = depot, night, rows, result

    def reset(self):
        self.seed, self.broken = START, set()
        self.edited = None
        self.solve()

    def shuffle(self):
        self.seed += 1
        self.edited = None
        self.solve()

    def edited_night(self):
        wagons, _ = self.edited
        return shunt.Night(self.depot, [
            {**wagon, "condition": "repair" if wagon["id"] in self.broken else "ok"} for wagon in wagons
        ], self.data["runs"])

    def accept_edits(self, entries):
        fleet = {w["id"]: w for w in self.data["wagons"]}
        models = {"длинный" if w["length_m"] > 25 else "короткий": w for w in fleet.values()}
        tracks = {self.depot.name(track) for track in self.depot.parking}
        if not isinstance(entries, list) or len(entries) != len(fleet):
            raise Refused("В таблице должен быть указан весь парк вагонов.")
        times, wagons, broken = {}, [], set()
        for entry in entries:
            wagon, time, model, ok, track = (entry[key] for key in ("wagon", "time", "model", "ok", "track"))
            if wagon not in fleet or wagon in times or model not in models or track not in tracks or type(ok) is not bool:
                raise Refused("Проверьте номера вагонов, типы, состояние и пути.")
            if not isinstance(time, str) or not re.fullmatch(r"(?:[0-3]\d|4[0-7]):[0-5]\d", time):
                raise Refused(f"У вагона {num(wagon)} неверное время заезда.")
            profile = models[model]
            wagons.append({**fleet[wagon], "model": profile["model"], "length_m": profile["length_m"]})
            times[wagon] = time
            if not ok:
                broken.add(wagon)
        rows = {}
        for entry in sorted(entries, key=lambda e: (e["time"], e["wagon"])):
            rows.setdefault(entry["track"], []).append(entry["wagon"])
        self.seed += 1
        self.edited, self.broken = (wagons, times), broken
        self.night = self.edited_night()
        text = "\n".join(f"{track}: {', '.join(wagon_ids)}" for track, wagon_ids in rows.items())
        self.solve(self.parse(text))

    def toggle(self, wagon: str):
        if wagon not in self.night.wagons:
            raise Refused(f"Нет вагона {wagon}")
        if self.edited is None and wagon in self.original:
            raise Refused(f"{wagon} неисправен по исходным данным")
        self.broken ^= {wagon}
        self.solve(self.rows)

    def parse(self, text: str):
        """Разобрать ввод диспетчера. Ошибки - словами, с номером строки."""
        d, night = self.depot, self.night
        names = {d.name(c).lower(): c for c in d.parking}
        names.update({d.name(c).replace("З", "Зд").lower(): c for c in d.parking if d.name(c)[0] == "З"})
        rows, seen, errors = {}, {}, []
        for n, line in enumerate(str(text).splitlines(), 1):
            line = line.strip()
            if not line:
                continue
            if ":" not in line:
                errors.append(f"строка {n}: нужно «путь: вагоны», например «Ю1: 35, 12»")
                continue
            head, tail = line.split(":", 1)
            c = names.get(head.strip().lower().replace(" ", ""))
            if c is None:
                errors.append(f"строка {n}: нет пути «{head.strip()}»")
                continue
            if c in rows:
                errors.append(f"{head.strip()}: путь указан дважды")
                continue
            row = []
            for raw in tail.replace(";", ",").split(","):
                w = raw.strip().upper().replace(" ", "")
                if not w:
                    continue
                w = w.replace("T-", "Т-")   # латинская T
                if w[0].isdigit():          # «35» = «Т-35», «5» = «Т-05»
                    w = next((x for x in ("Т-" + w, "Т-" + w.zfill(2)) if x in night.wagons), "Т-" + w)
                if w not in night.wagons:
                    errors.append(f"{head.strip()}: нет вагона {num(raw.strip().replace('T-', 'Т-'))}")
                elif w in seen:
                    errors.append(f"{head.strip()}: {num(w)} уже стоит на {seen[w]}")
                else:
                    seen[w] = head.strip()
                    row.append(w)
            rows[c] = row
            used = sum(night.size(w) for w in row) + shunt.GAP * max(len(row) - 1, 0)
            if used > d.capacity(c):
                errors.append(f"{head.strip()}: не помещается, {used:.0f}/{d.capacity(c):.0f} м")
        missing = sorted(set(night.wagons) - set(seen), key=lambda w: int(w.split("-")[1]))
        if missing:
            errors.append("не указаны на путях: " + ", ".join(num(w) for w in missing[:12]) + (" и ещё " + str(len(missing) - 12) if len(missing) > 12 else ""))
        if errors:
            raise Refused("; ".join(errors[:6]))
        return {c: r for c, r in rows.items() if r}

    def arrange(self, text: str):
        """Диспетчер переставил вагоны руками: выходы остаются прежними, пересчитываются перестановки."""
        rows = self.parse(text)
        keep = {d["wagon"]: d["k"] for d in self.result["departures"] if d["wagon"]}
        self.solve(rows, keep)

    def upload(self, name: str, payload: str):
        """Расстановка из файла: CSV, Excel, JSON или текст."""
        try:
            text = arrangement.to_text(name, payload)
        except arrangement.BadFile as error:
            raise Refused(f"Файл {name}: {error}")
        try:
            self.arrange(text)
        except Refused as error:
            raise Refused(f"Файл {name}: {error}")

    # ---------- ответ странице

    def _rows(self, rows: dict) -> dict:
        return {self.depot.name(c): list(r) for c, r in rows.items() if r}

    def _blocked(self, rows: dict) -> list:
        """Вагоны, которым при такой расстановке мешает выехать вагон с более поздним выходом или без выхода.

        Выходы - из найденного плана: тот же расчёт, что и перестановки."""
        when = {d["wagon"]: d["k"] for d in self.result["departures"] if d["wagon"]}
        late = len(self.night.runs)
        out = []
        for row in rows.values():
            for i, w in enumerate(row):
                if w in when and any(when.get(x, late) > when[w] for x in row[:i]):
                    out.append(w)
        return sorted(out, key=when.get)

    def _step_text(self, s: dict) -> dict:
        name = self.depot.name
        source = ("от выезда" if s["from_side"] == "head" else "с конца") + " пути " + name(s["from"])
        target = ("к выезду" if s["to_side"] == "head" else "в конец") + " пути " + name(s["to"])
        how = []
        if s["start"] == -1:
            how.append("трогается задним ходом")
        if s["reversals"]:
            how.append("по дороге меняет направление " + ("1 раз" if s["reversals"] == 1 else f"{s['reversals']} раза"))
        return {"title": f"{s['wagon']}: {source} → {target}", "how": ", ".join(how) or "едет вперёд",
                "from": name(s["from"]), "from_side": s["from_side"], "to": name(s["to"]), "to_side": s["to_side"]}

    def view(self) -> dict:
        d, night, result = self.depot, self.night, self.result
        runs = {r["id"]: r for r in night.runs}
        order = sorted(d.parking, key=lambda c: (d.name(c)[0] != "Ю", d.name(c)[0] != "З", len(d.name(c)), d.name(c)))
        morning = []
        trapped = set(result["trapped"])
        for dep in result["departures"]:
            run = runs[dep["run"]]
            route = None
            if dep["clean"]:
                track = dep["track"]
                table = d.routes(track, d.exit[track], 1, night.size(dep["wagon"]))
                route = [turn(line) for line in d.trail(table, table["gate"][2])]
            morning.append({"time": clock(run["departure"]), "route": run["route"], "run": run["id"],
                            "wagon": dep["wagon"], "track": d.name(dep["track"]) if dep["track"] is not None else None,
                            "clean": dep["clean"], "trapped": dep["wagon"] in trapped or bool(dep.get("trapped")),
                            "trail": route})
        steps, rows = [], self.rows
        for n, s in enumerate(result["steps"], 1):
            rows = night.apply(rows, s)
            steps.append({"n": n, "wagon": s["wagon"], **self._step_text(s), "trail": [turn(line) for line in s["trail"]],
                          "rows": self._rows(rows), "blocked": self._blocked(rows)})
        start = self._blocked(self.rows)
        missing = sum(1 for m in morning if not m["wagon"])
        return {
            "depot": "Трамвайный парк № 8",
            "tracks": [{"id": d.name(c), "length_m": d.chains[c]["length_m"], "covered": d.chains[c]["covered"],
                        "capacity_m": round(d.capacity(c), 1)}
                       for c in order],
            "gap_m": shunt.GAP,
            "arrivals": [{"wagon": wagon, "time": time}
                         for wagon, time in (shunt.arrival_schedule(self.data["arrivals"], self.seed)
                                             if self.edited is None else shunt.arrival_schedule(self.edited[1]))],
            "wagons": {w: {"model": "длинный" if v["length_m"] > 25 else "короткий", "length_m": v["length_m"],
                           "ok": v["condition"] == "ok", "can_toggle": self.edited is not None or w not in self.original}
                       for w, v in night.wagons.items()},
            "runs": len(night.runs),
            "start": {"rows": self._rows(self.rows), "blocked": start, "missing": missing},
            "steps": steps,
            "morning": morning,
            "summary": {"before": len(start), "after": sum(1 for m in morning if m["wagon"] and not m["clean"]),
                        "trapped": sum(1 for m in morning if m["wagon"] and not m["clean"] and m["trapped"]),
                        "missing": missing, "moves": len(steps),
                        # Точность плана: меньше lower перестановок нельзя; optimal - минимум доказан.
                        "lower": result["lower"], "optimal": result["optimal"], "complete": result["complete"],
                        "seconds": result["seconds"], "method": result["method"]},
            "shuffled": self.seed > 0,
        }


TILT = 28          # градусов: на сколько повернуть депо, чтобы стоянки легли горизонтально
STRETCH = 2.4      # во сколько раз раздвинуть пути по вертикали: на схеме номера должны читаться


def turn(points: list) -> list:
    """Точки карты -> точки схемы: поворот и растяжка по вертикали. Пути и манёвры - одинаково."""
    a = math.radians(TILT)
    return [[round(x * math.cos(a) + y * math.sin(a), 1), round((-x * math.sin(a) + y * math.cos(a)) * STRETCH, 1)]
            for x, y in points]


def geometry() -> dict:
    """Схема путей: та же разметка, что на карте, повёрнутая и раздвинутая; без улиц и зданий."""
    depot = shunt.Depot(json.loads((HERE / "граф.json").read_text(encoding="utf-8")))

    tracks = {depot.name(c): turn(depot.chains[c]["points"]) for c in depot.parking}
    background = [turn(c["points"]) for c in depot.chains if not c["parking"]]
    gate_nodes = [p for c in depot.chains for n, p in ((c["a"], c["points"][0]), (c["b"], c["points"][-1]))
                  if n in depot.gates]
    gate = turn([[sum(p[0] for p in gate_nodes) / len(gate_nodes), sum(p[1] for p in gate_nodes) / len(gate_nodes)]])[0]
    every = [p for line in list(tracks.values()) + background for p in line]
    xs, ys = [p[0] for p in every], [p[1] for p in every]
    return {
        "tracks": tracks,
        "exit_end": {depot.name(c): "start" if depot.exit[c] == "a" else "end" for c in depot.parking},
        "background": background,
        "gate": gate,
        "bounds": {"x": min(xs) - 15, "y": min(ys) - 15, "w": max(xs) - min(xs) + 30, "h": max(ys) - min(ys) + 30},
        "source": "разметка путей OpenStreetMap (© участники OpenStreetMap, ODbL), повёрнута и раздвинута по вертикали в "
                  f"{STRETCH:g} раза",
    }


PAGES = {"/": ("index.html", "text/html; charset=utf-8"),
         "/map.js": ("map.js", "text/javascript; charset=utf-8"),
         "/media/koryagin-design.svg": ("media/koryagin-design.svg", "image/svg+xml"),
         "/media/safarov-solutions.svg": ("media/safarov-solutions.svg", "image/svg+xml")}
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
            limit = 3_000_000 if self.path == "/api/upload" else 10_000
            if not 0 <= length <= limit:
                raise ValueError
            body = json.loads(self.rfile.read(length) or b"{}")
            with self.lock:
                session = self.session
                if self.path == "/api/broken":
                    session.toggle(str(body["wagon"]))
                elif self.path == "/api/arrange":
                    session.arrange(str(body["text"]))
                elif self.path == "/api/upload":
                    session.upload(str(body["name"])[:200], str(body["data"]))
                elif self.path == "/api/shuffle/preview":
                    preview = copy(session)
                    preview.shuffle()
                    return self._json(HTTPStatus.OK, {
                        "plan": preview.view(), "source": [session.seed, sorted(session.broken)], "editable": True,
                    })
                elif self.path == "/api/shuffle":
                    if "source" in body and body["source"] != [session.seed, sorted(session.broken)]:
                        raise Refused("Данные изменились. Откройте расчёт и сгенерируйте их снова.")
                    if "entries" in body:
                        session = copy(session)
                        session.accept_edits(body["entries"])
                        type(self).session = session
                    else:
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
