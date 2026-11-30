"""
Трамвайное депо: проверка ночной расстановки и утреннего выпуска.

Расстановку здесь никто не подбирает: модуль только проверяет заданную и
показывает, кто кого запрёт. Формат файлов - в README.md рядом.

Запуск:  python3 depot.py парк8.json учебный_день.json
"""

from __future__ import annotations

import copy
import json
import sys

KINDS = ("through", "dead_end")


def minutes(text: str) -> int:
    """'25:10' -> 1510. Часы после полуночи идут дальше 24, как в основном проекте."""
    hours, mins = text.split(":")
    return int(hours) * 60 + int(mins)


def _problem(code: str, text: str, **extra) -> dict:
    return {"code": code, "text": text, **extra}


def _duplicates(items) -> list:
    seen, twice = set(), []
    for item in items:
        if item in seen and item not in twice:
            twice.append(item)
        seen.add(item)
    return twice


def data_problems(depot: dict, day: dict) -> list:
    """Противоречия в самих данных. Пока они есть, выпуск не проверяется."""
    out = []
    tracks = {t["id"] for t in depot["tracks"]}
    exits = {e["id"] for e in depot["exits"]}
    wagons = {w["id"] for w in day["wagons"]}
    runs = {r["id"] for r in day["runs"]}

    for name, ids in (("путь", [t["id"] for t in depot["tracks"]]),
                      ("вагон", [w["id"] for w in day["wagons"]]),
                      ("наряд", [r["id"] for r in day["runs"]])):
        out += [_problem("data", f"Повторяется {name} {i}") for i in _duplicates(ids)]

    for t in depot["tracks"]:
        if t["kind"] not in KINDS:
            out.append(_problem("data", f"Путь {t['id']}: неизвестный вид «{t['kind']}»"))
        if not t["routes"]:
            out.append(_problem("data", f"Путь {t['id']}: не задано ни одной дороги к выезду"))
        for road in t["routes"]:
            if road["exit"] not in exits:
                out.append(_problem("data", f"Путь {t['id']}: нет выезда {road['exit']}"))
            for other in road["through"]:
                if other not in tracks or other == t["id"]:
                    out.append(_problem("data", f"Путь {t['id']}: неверный проезд через {other}"))

    placed = [w for row in day["places"].values() for w in row]
    out += [_problem("data", f"Нет пути {t}") for t in day["places"] if t not in tracks]
    out += [_problem("data", f"Вагон {w} стоит в двух местах") for w in _duplicates(placed)]
    out += [_problem("data", f"На путях стоит неизвестный вагон {w}") for w in placed if w not in wagons]

    for run_id, wagon in day["assign"].items():
        if run_id not in runs:
            out.append(_problem("data", f"Назначение на неизвестный наряд {run_id}"))
        if wagon not in wagons:
            out.append(_problem("data", f"Наряд {run_id}: неизвестный вагон {wagon}"))
    out += [_problem("data", f"Вагон {w} назначен на несколько нарядов")
            for w in _duplicates(list(day["assign"].values()))]
    return out


def capacity_problems(depot: dict, day: dict) -> list:
    size = {w["id"]: w["length_m"] for w in day["wagons"]}
    out = []
    for t in depot["tracks"]:
        row = day["places"].get(t["id"], [])
        if not row:
            continue
        need = sum(size[w] for w in row) + depot["gap_m"] * (len(row) - 1)
        if need > t["length_m"]:
            out.append(_problem("capacity",
                                f"Путь {t['id']}: вагонам нужно {need:g} м, а длина пути {t['length_m']:g} м",
                                track=t["id"]))
    return out


def arrival_problems(depot: dict, day: dict) -> list:
    """Можно ли получить такую расстановку при таком порядке вечернего заезда.

    На сквозном пути заехавший раньше стоит ближе к выезду, на тупиковом - дальше.
    Вагоны без времени заезда (стояли со вчера) пропускаются, но порядок
    остальных всё равно сверяется между собой.
    """
    arrivals = day.get("arrivals", {})
    out = []
    for t in depot["tracks"]:
        row = [w for w in day["places"].get(t["id"], []) if w in arrivals]
        for front, back in zip(row, row[1:]):
            a, b = minutes(arrivals[front]), minutes(arrivals[back])
            wrong = a > b if t["kind"] == "through" else a < b
            if wrong:
                out.append(_problem(
                    "arrival_order",
                    f"Путь {t['id']}: вагон {front} (заезд {arrivals[front]}) не может стоять ближе к выезду, "
                    f"чем {back} (заезд {arrivals[back]}), без перестановки",
                    track=t["id"], wagons=[front, back]))
    return out


def departure_problems(depot: dict, day: dict) -> list:
    """Проигрывает утренний выпуск по времени и ищет, кто кому мешает.

    Неисправный вагон остаётся на месте и мешает дальше. Запертый исправный
    вагон после сообщения убирается с пути: считаем, что диспетчер решил это
    вручную, иначе одна ошибка повторилась бы во всех следующих строках.
    """
    wagons = {w["id"]: w for w in day["wagons"]}
    tracks = {t["id"]: t for t in depot["tracks"]}
    present = {t: list(day["places"].get(t, [])) for t in tracks}
    where = {w: t for t, row in present.items() for w in row}
    spot = {w: i for row in present.values() for i, w in enumerate(row)}
    departs = {w: r["departure"] for r in day["runs"]
               for w in [day["assign"].get(r["id"])] if w}

    out, left = [], {}
    # При одинаковом времени первым идёт тот, кто стоит ближе к выезду.
    order = sorted(day["runs"], key=lambda r: (minutes(r["departure"]),
                                               spot.get(day["assign"].get(r["id"]), 0)))
    for run in order:
        name = f"Наряд {run['id']} ({run['departure']})"
        wagon = day["assign"].get(run["id"])
        if wagon is None:
            out.append(_problem("unassigned", f"{name}: вагон не назначен", run=run["id"]))
            continue
        if wagon not in where:
            out.append(_problem("no_place", f"{name}: вагон {wagon} не стоит ни на одном пути",
                                run=run["id"], wagon=wagon))
            continue
        if wagons[wagon]["condition"] != "ok":
            out.append(_problem("broken", f"{name}: вагон {wagon} неисправен", run=run["id"], wagon=wagon))
            continue
        if wagons[wagon]["model"] not in run["models"]:
            out.append(_problem("model", f"{name}: модель вагона {wagon} не подходит наряду",
                                run=run["id"], wagon=wagon))

        track = tracks[where[wagon]]
        roads = [r for r in track["routes"] if "exits" not in run or r["exit"] in run["exits"]]
        if not roads:
            out.append(_problem("exit", f"{name}: с пути {track['id']} нет дороги к нужному выезду",
                                run=run["id"], wagon=wagon))
            continue

        ahead = present[track["id"]][:present[track["id"]].index(wagon)]
        road = min(roads, key=lambda r: sum(len(present[t]) for t in r["through"]))
        blockers = ahead + [w for t in road["through"] for w in present[t]]
        if blockers:
            listed = ", ".join(f"{w} ({'выход ' + departs[w] if w in departs else 'без наряда'})"
                               for w in blockers)
            out.append(_problem("blocked", f"{name}: вагон {wagon} на пути {track['id']} заперт: {listed}",
                                run=run["id"], wagon=wagon, blockers=blockers))
        else:
            left.setdefault(road["exit"], []).append(run)
        present[track["id"]].remove(wagon)

    for exit_ in depot["exits"]:
        gone = left.get(exit_["id"], [])
        for first, second in zip(gone, gone[1:]):
            if minutes(second["departure"]) - minutes(first["departure"]) < exit_["min_interval_min"]:
                out.append(_problem(
                    "interval",
                    f"{exit_['name']}: наряды {first['id']} и {second['id']} выходят чаще, "
                    f"чем раз в {exit_['min_interval_min']} мин", runs=[first["id"], second["id"]]))
    return out


def check(depot: dict, day: dict) -> list:
    """Все замечания к расстановке. Пустой список - выпуск проходит без перестановок."""
    bad = data_problems(depot, day)
    if bad:
        return bad
    return capacity_problems(depot, day) + arrival_problems(depot, day) + departure_problems(depot, day)


def if_failed(depot: dict, day: dict, wagon: str) -> list:
    """Какие наряды окажутся под угрозой, если вагон утром окажется неисправен.

    Возвращает только то, что добавила эта неисправность.
    """
    if wagon not in {w["id"] for w in day["wagons"]}:
        raise KeyError(wagon)
    broken = copy.deepcopy(day)
    for w in broken["wagons"]:
        if w["id"] == wagon:
            w["condition"] = "repair"
    before = {(p["code"], p.get("run")) for p in departure_problems(depot, day)}
    return [p for p in departure_problems(depot, broken)
            if p["code"] in ("broken", "blocked") and (p["code"], p.get("run")) not in before]


def main(argv: list) -> int:
    if len(argv) != 2:
        print("Нужно два файла: депо и день")
        return 2
    depot, day = (json.load(open(path, encoding="utf-8")) for path in argv)
    print(f"{depot['meta']['name']}. {day['meta']['name']}")
    if not depot["meta"].get("verified_by_depot"):
        print("Схема депо построена по карте и с депо не сверялась.")
    problems = check(depot, day)
    if not problems:
        print("Замечаний нет: выпуск проходит без перестановок.")
    for p in problems:
        print(" -", p["text"])
    if not any(p["code"] == "data" for p in problems):
        print("Если вагон утром не выйдет, под угрозой нарядов (считая его собственный):")
        risk = {w: len(if_failed(depot, day, w)) for row in day["places"].values() for w in row}
        for wagon, count in sorted(risk.items(), key=lambda kv: (-kv[1], kv[0]))[:5]:
            print(f"   {wagon}: {count}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
