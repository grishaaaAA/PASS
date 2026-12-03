"""
Перестановка трамваев в депо: какие вагоны, откуда и куда перегнать ночью,
чтобы утром каждый выход забрал первый вагон на своём пути и уехал вперёд.

Модель (допущения помечены в README):
- граф путей - граф.json (build_graph.py): участки между стрелками; стоянки и соединения;
- на стрелке можно проехать с участка на участок, только если путь не ломается
  круче TURN_LIMIT градусов; иначе нужно остановиться и поехать в обратную сторону;
- задний ход разрешён; менять направление можно на свободном соединении,
  куда вагон помещается целиком (по стоянкам с вагонами проезжать нельзя);
- все вагоны стоят кабиной к выезду своего пути; перестановка это сохраняет;
- неисправный вагон сам не двигается;
- вагоны за маршрутами не закреплены: выход берёт любой исправный вагон своей модели;
- время не считается: цена плана - число перестановок.

Запуск:  python3 shunt.py            # учебная ночь: до и после, список перестановок
"""

from __future__ import annotations

import heapq
import json
import math
import random
from bisect import bisect_right
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
TURN_LIMIT = 55         # градусов
SWITCH_CLEAR = 10       # м: столько занимают стрелки на концах стоянки
GAP = 1.5               # м между вагонами (приказ № 875н, п. 196)
REVERSE_ROOM = 5        # м запаса, чтобы встать за стрелкой и поменять направление
BIG = 10 ** 6
MAX_DIG = 5             # больше вагонов за раз не перегоняем ради одного выхода


def other(end: str) -> str:
    return "b" if end == "a" else "a"


class Depot:
    """Граф путей и маршруты манёвров между концами стоянок."""

    def __init__(self, graph: dict):
        self.chains = graph["chains"]
        self.gates = set(graph["gates"])
        self.at = defaultdict(list)
        for i, c in enumerate(self.chains):
            self.at[c["a"]].append((i, "a"))
            self.at[c["b"]].append((i, "b"))
        self.parking = [i for i, c in enumerate(self.chains) if c["parking"]]
        self.index = {self.chains[i]["name"]: i for i in self.parking}
        self._heading = {}
        self._routes = {}
        size = 40       # самый длинный вагон с запасом: выезд должен годиться для любого
        self.exit, self.clean = {}, {}
        for ci in self.parking:
            costs = {e: self.routes(ci, e, 1, size)["gate"] for e in "ab"}
            good = [e for e in "ab" if costs[e] and costs[e][0] == 0]
            flow = self.chains[ci]["flow"]
            if good:
                end = "b" if flow == "AB" and "b" in good else "a" if flow == "BA" and "a" in good else good[0]
            else:
                end = min("ab", key=lambda e: costs[e][0] if costs[e] else BIG)
            self.exit[ci], self.clean[ci] = end, bool(good)

    def name(self, ci: int) -> str:
        return self.chains[ci]["name"]

    def capacity(self, ci: int) -> float:
        return self.chains[ci]["length_m"] - 2 * SWITCH_CLEAR

    def leave(self, ci: int, end: str):
        """Направление, в котором уезжают с узла на конце end внутрь участка."""
        key = (ci, end)
        if key not in self._heading:
            pts = self.chains[ci]["points"]
            pts = pts if end == "a" else pts[::-1]
            far = next((p for p in pts[1:] if math.dist(p, pts[0]) >= 10), pts[-1])
            dx, dy = far[0] - pts[0][0], far[1] - pts[0][1]
            n = math.hypot(dx, dy) or 1
            self._heading[key] = (dx / n, dy / n)
        return self._heading[key]

    def smooth(self, ci: int, ei: str, cj: int, ej: str) -> bool:
        """Можно ли, выехав с участка ci через конец ei, продолжить на участок cj через конец ej."""
        ax, ay = self.leave(ci, ei)
        bx, by = self.leave(cj, ej)
        cos = max(-1.0, min(1.0, -ax * bx - ay * by))
        return math.degrees(math.acos(cos)) <= TURN_LIMIT

    def routes(self, ci: int, end: str, mode: int, size: float) -> dict:
        """Все манёвры вагона длиной size, который уезжает со стоянки ci через конец end.

        mode: 1 - едет кабиной вперёд, -1 - задним ходом.
        Возвращает {"to": {(стоянка, конец, режим при въезде): (смен направления, метры, след)},
                    "gate": (смен направления, метры, след) или None - выезд на линию кабиной вперёд}.
        Ехать можно только по соединениям: стоянки могут быть заняты.
        """
        key = (ci, end, mode, size)
        if key in self._routes:
            return self._routes[key]
        start = (ci, end, mode)
        best = {start: (0, 0.0)}
        back = {start: None}
        heap = [(0, 0.0, start)]
        found, gate = {}, None
        while heap:
            rev, meters, state = heapq.heappop(heap)
            if best[state] < (rev, meters):
                continue
            c, e, md = state
            node = self.chains[c][e]
            if node in self.gates and md == 1 and gate is None:
                gate = (rev, meters, state)
            for cj, ej in self.at[node]:
                if (cj, ej) == (c, e) or not self.smooth(c, e, cj, ej):
                    continue
                if self.chains[cj]["parking"]:
                    found.setdefault((cj, ej, md), (rev, meters, state))
                    continue
                self._relax(heap, best, back, (cj, other(ej), md),
                            (rev, meters + self.chains[cj]["length_m"]), (state, cj, ej))
            # Поменять направление: встать на этом соединении целиком и поехать обратно.
            if not self.chains[c]["parking"] and self.chains[c]["length_m"] >= size + REVERSE_ROOM:
                self._relax(heap, best, back, (c, other(e), -md),
                            (rev + 1, meters + self.chains[c]["length_m"]), (state, c, e))
        result = {"to": found, "gate": gate, "back": back}
        self._routes[key] = result
        return result

    @staticmethod
    def _relax(heap, best, back, state, cost, via):
        if state not in best or cost < best[state]:
            best[state] = cost
            back[state] = via
            heapq.heappush(heap, (cost[0], cost[1], state))

    def trail(self, table: dict, state) -> list:
        """Ломаные участков, по которым прошёл манёвр, по порядку."""
        lines = []
        while table["back"].get(state):
            state, chain, entered = table["back"][state]
            pts = self.chains[chain]["points"]
            lines.append(pts if entered == "a" else pts[::-1])
        return lines[::-1]


class Night:
    """Вагоны, выходы и поиск перестановок."""

    def __init__(self, depot: Depot, wagons: list, runs: list):
        self.depot = depot
        self.wagons = {w["id"]: w for w in wagons}
        self.runs = sorted(runs, key=lambda r: (r["departure"], r["id"]))
        self.need = defaultdict(list)               # модель -> номера выходов по порядку
        for k, run in enumerate(self.runs):
            for model in run["models"]:
                self.need[model].append(k)

    # ---------- проверка утра

    def ok(self, w: str) -> bool:
        return self.wagons[w]["condition"] == "ok"

    def next_need(self, w, k: int) -> int:
        """Когда понадобится вагон этой модели после выхода k (для выбора, кого отпустить)."""
        if w is None:
            return BIG - 1
        if not self.ok(w):
            return BIG
        runs = self.need[self.wagons[w]["model"]]
        i = bisect_right(runs, k)
        return runs[i] if i < len(runs) else BIG

    def morning(self, rows: dict) -> dict:
        """Проигрывает утро: выходы по порядку, каждый берёт первый подходящий вагон спереди пути.

        rows - {стоянка: [вагоны, первым - ближайший к выезду]}.
        Если чистого выезда нет, выход всё равно получает вагон (с манёвром) - и
        это считается запертым выходом. Если исправных вагонов нужной модели не осталось
        вовсе, выход считается оставшимся без вагона: перестановки тут не помогут.
        Вагон, зажатый между неисправными, помечается: ему нужна буксировка соседей.
        """
        rows = {c: list(r) for c, r in rows.items() if r}
        clean = self.depot.clean
        result, blocked, first_fail, missing = [], 0, None, 0
        for k, run in enumerate(self.runs):
            models = run["models"]
            heads = [c for c, r in rows.items()
                     if clean[c] and self.ok(r[0]) and self.wagons[r[0]]["model"] in models]
            if heads:
                c = min(heads, key=lambda c: (self.next_need(rows[c][1] if len(rows[c]) > 1 else None, k),
                                              self.depot.name(c)))
                result.append({"run": run["id"], "k": k, "wagon": rows[c].pop(0), "track": c, "clean": True})
            else:
                options = [(min(i, len(r) - 1 - i), c, w) for c, r in rows.items() for i, w in enumerate(r)
                           if self.ok(w) and self.wagons[w]["model"] in models]
                if not options:
                    missing += 1
                    result.append({"run": run["id"], "k": k, "wagon": None, "track": None, "clean": False})
                    continue
                blocked += 1
                first_fail = k if first_fail is None else first_fail
                _, c, w = min(options, key=lambda o: (o[0], self.depot.name(o[1]), o[2]))
                i = rows[c].index(w)
                trapped = any(not self.ok(x) for x in rows[c][:i]) and any(not self.ok(x) for x in rows[c][i + 1:])
                rows[c].remove(w)
                result.append({"run": run["id"], "k": k, "wagon": w, "track": c, "clean": False, "trapped": trapped})
            rows = {c: r for c, r in rows.items() if r}
        rank = {d["wagon"]: d["k"] for d in result if d["wagon"]}
        fails = [d["k"] for d in result if d["wagon"] and not d["clean"]]
        return {"blocked": blocked, "missing": missing, "first_fail": first_fail, "fails": fails,
                "departures": result, "rank": rank}

    # ---------- перестановки

    def size(self, w: str) -> float:
        return self.wagons[w]["length_m"]

    def room(self, rows: dict, ci: int, w: str) -> bool:
        row = rows.get(ci, [])
        used = sum(self.size(x) for x in row) + GAP * len(row)
        return used + self.size(w) <= self.depot.capacity(ci)

    def move(self, rows: dict, w: str, target: int, side: str):
        """Перегнать вагон w с края его стоянки в голову (head) или хвост (tail) стоянки target.

        Вагоны стоят кабиной к выезду: из головы уезжают вперёд, из хвоста - задним ходом;
        в голову заезжают задним ходом, в хвост - вперёд. Возвращает описание манёвра или None.
        """
        d = self.depot
        source = next(c for c, r in rows.items() if w in r)
        row = rows[source]
        if source == target or not self.ok(w) or not self.room(rows, target, w):
            return None
        options = []
        if row[0] == w:
            options.append(("head", d.exit[source], 1))
        if row[-1] == w:
            options.append(("tail", other(d.exit[source]), -1))
        enter = (d.exit[target], -1) if side == "head" else (other(d.exit[target]), 1)
        best = None
        for from_side, end, mode in options:
            table = d.routes(source, end, mode, self.size(w))
            hit = table["to"].get((target, enter[0], enter[1]))
            if hit and (best is None or hit[:2] < best[0][:2]):
                best = (hit, table, from_side, mode)
        if best is None:
            return None
        (rev, meters, state), table, from_side, mode = best
        return {"wagon": w, "from": source, "from_side": from_side, "to": target, "to_side": side,
                "start": mode, "reversals": rev, "meters": round(meters),
                "trail": d.trail(table, state)}

    @staticmethod
    def apply(rows: dict, step: dict) -> dict:
        rows = {c: list(r) for c, r in rows.items()}
        rows[step["from"]].remove(step["wagon"])
        target = rows.setdefault(step["to"], [])
        if step["to_side"] == "head":
            target.insert(0, step["wagon"])
        else:
            target.append(step["wagon"])
        return {c: r for c, r in rows.items() if r}

    def place(self, rows: dict, w: str, when: int, avoid: set):
        """Куда лучше всего убрать вагон, который понадобится к выходу номер when (BIG - не нужен)."""
        d = self.depot
        rank = self._rank
        choices = []
        for ci in d.parking:
            if ci in avoid:
                continue
            row = rows.get(ci, [])
            ranks = [rank.get(x, BIG) if self.ok(x) else BIG for x in row]
            for side in ("head", "tail"):
                fits = not row or (min(ranks) >= when if side == "head" else max(ranks) <= when)
                if when < BIG and not d.clean[ci]:
                    fits = False        # оттуда утром вперёд не выехать
                step = self.move(rows, w, ci, side)
                if step is None:
                    continue
                gap = 0 if not row else abs((ranks[0] if side == "head" else ranks[-1]) - when)
                choices.append(((not fits, bool(row) and not fits, step["reversals"], min(gap, BIG), d.name(ci)), step))
        return min(choices, key=lambda c: c[0])[1] if choices else None

    def fixes(self, rows: dict, check: dict) -> list:
        """Наборы перестановок для первого запертого выхода, который вообще можно освободить.

        Выход, чей вагон зажат неисправными, пропускаем: без буксировки его не освободить,
        а следующие выходы от этого не должны страдать.
        """
        for k in check["fails"]:
            out = self._fixes_for(rows, check, k)
            if out:
                return out
        return []

    def _fixes_for(self, rows: dict, check: dict, k: int) -> list:
        models = self.runs[k]["models"]
        self._rank = dict(check["rank"])
        candidates = []
        for c, row in rows.items():
            for i, w in enumerate(row):
                if self.ok(w) and self.wagons[w]["model"] in models and check["rank"].get(w, BIG) >= k:
                    candidates.append((min(i, len(row) - 1 - i), c, i, w))
        candidates.sort(key=lambda x: (x[0], self.depot.name(x[1]), x[3]))
        out = []
        for _, c, i, w in candidates[:6]:
            row = rows[c]
            # 1) убрать тех, кто стоит перед ним, - он останется и выйдет первым
            front = row[:i]
            if front and len(front) <= MAX_DIG and all(self.ok(x) for x in front) and self.depot.clean[c]:
                out.append(self._dig(rows, front, {c}, then=None))
            # 2) убрать тех, кто за ним, и перегнать его самого туда, откуда он выйдет вовремя
            back = row[i + 1:][::-1]
            if len(back) < MAX_DIG and all(self.ok(x) for x in back):
                out.append(self._dig(rows, back, {c}, then=(w, k)))
        return [seq for seq in out if seq]

    def _dig(self, rows: dict, movers: list, avoid: set, then):
        steps = []
        for x in movers:
            step = self.place(rows, x, self._rank.get(x, BIG), avoid)
            if step is None:
                return None
            steps.append(step)
            rows = self.apply(rows, step)
        if then:
            w, k = then
            self._rank[w] = k
            step = self.place(rows, w, k, avoid)
            if step is None:
                return None
            steps.append(step)
        return steps

    def signature(self, rows: dict) -> tuple:
        """Расстановки, где вагоны одной модели просто поменялись местами, для утра одинаковы."""
        return tuple(sorted((c, tuple((self.wagons[w]["model"], self.ok(w)) for w in r)) for c, r in rows.items()))

    def solve(self, rows: dict, width: int = 4, rounds: int = 60) -> dict:
        """Ищет короткий список перестановок, после которого утром никто не заперт."""
        rows = {c: list(r) for c, r in rows.items() if r}
        start = self.morning(rows)
        beam = [(start["blocked"], [], rows, start)]
        best = beam[0]
        stale = 0
        for _ in range(rounds):
            found = {}
            for blocked, steps, current, check in beam:
                options = [[]] if blocked == 0 else self.fixes(current, check)
                for seq in options:
                    nxt = current
                    for step in seq:
                        nxt = self.apply(nxt, step)
                    result = check if not seq else self.morning(nxt)
                    item = (result["blocked"], steps + seq, nxt, result)
                    sign = self.signature(nxt)
                    if sign not in found or (item[0], len(item[1])) < (found[sign][0], len(found[sign][1])):
                        found[sign] = item
            if not found:
                break
            beam = sorted(found.values(), key=lambda x: (x[0], len(x[1])))[:width]
            if (beam[0][0], len(beam[0][1])) < (best[0], len(best[1])):
                best, stale = beam[0], 0
            else:
                stale += 1
            if best[0] == 0 or stale >= 4:
                break
        return {"before": start, "steps": best[1], "rows": best[2], "after": best[3]}


# ---------- учебная ночь

def arrival_rows(depot: Depot, night: Night, order: list) -> dict:
    """Как обычно ставят без расчёта: по мере заезда, путь за путём, каждый новый - в хвост."""
    rows = {}
    tracks = [depot.index[n] for n in sorted(depot.index) if n[0] in "ЮЗ"]
    t = 0
    for w in order:
        while t < len(tracks) and not night.room(rows, tracks[t], w):
            t += 1
        if t == len(tracks):
            raise ValueError("вагоны не поместились на основные пути")
        rows.setdefault(tracks[t], []).append(w)
    return rows


def arrival_schedule(arrivals: dict, seed: int = 0):
    """Назначить время каждому вагону в порядке, который использует расстановка."""
    slots = sorted(arrivals.items(), key=lambda item: (item[1], item[0]))
    wagons = [wagon for wagon, _ in slots]
    if seed:
        random.Random(seed).shuffle(wagons)
    return [(wagon, time) for wagon, (_, time) in zip(wagons, slots)]


def load(seed: int = 0, broken=()):
    graph = json.loads((HERE / "граф.json").read_text(encoding="utf-8"))
    data = json.loads((HERE / "учебная_ночь.json").read_text(encoding="utf-8"))
    for w in data["wagons"]:
        if w["id"] in broken:
            w["condition"] = "repair"
    depot = Depot(graph)
    night = Night(depot, data["wagons"], data["runs"])
    order = [wagon for wagon, _ in arrival_schedule(data["arrivals"], seed)]
    return depot, night, arrival_rows(depot, night, order)


def main() -> None:
    depot, night, rows = load()
    result = night.solve(rows)
    print(f"Если не переставлять, утром заперто выходов: {result['before']['blocked']} из {len(night.runs)}")
    print(f"Перестановок: {len(result['steps'])}; после них заперто: {result['after']['blocked']}")
    for n, s in enumerate(result["steps"], 1):
        print(f"{n:2}. {s['wagon']}: {'спереди' if s['from_side'] == 'head' else 'сзади'} пути {depot.name(s['from'])}"
              f" -> {'в голову' if s['to_side'] == 'head' else 'в хвост'} пути {depot.name(s['to'])},"
              f" смен направления {s['reversals']}")


if __name__ == "__main__":
    main()
