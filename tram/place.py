"""
Подбор нарядов и путей при вечернем заезде.

Два шага. Сначала каждому наряду подбирается вагон: кто раньше заехал, тот
раньше выйдет (кроме закреплённых вручную). Потом каждому вагону по порядку
заезда подбирается путь. Перебор не полный (держим лучшие частичные планы),
поэтому «не нашли без блокировок» не значит «без них нельзя».

Запуск:  python3 place.py парк8.json учебная_ночь.json
         python3 place.py парк8.json учебная_ночь.json --next Т-07
"""

from __future__ import annotations

import json
import sys
from typing import NamedTuple

from depot import check, data_problems, departure_problems, minutes

NEVER = 10 ** 6     # вагон без наряда утром не выйдет
DAY = 48 * 60       # больше любого времени выхода
WIDTH = 120         # сколько частичных планов держим на каждом шаге
LIVE_WIDTH = 15     # то же для подсказки у ворот: она строит план для каждого пути и должна быть быстрой


def arrival_order(night: dict, first: str | None = None) -> list:
    """Ещё не поставленные вагоны в порядке заезда. first - тот, что подъехал сейчас."""
    parked = {w for row in night.get("parked", {}).values() for w in row}
    rest = sorted((w for w in night["arrivals"] if w not in parked),
                  key=lambda w: (minutes(night["arrivals"][w]), w))
    if first is not None:
        if first not in rest:
            raise KeyError(f"вагон {first} не ждём: его нет в заезде или он уже стоит")
        rest.remove(first)
        rest.insert(0, first)
    return rest


def standing(depot: dict, night: dict) -> list:
    """Уже стоящие вагоны в порядке, в котором они могли заехать.

    Места на путях - это факт, а время по расписанию - только план: вагон мог
    опоздать. Поэтому порядок на каждом пути берётся с самого пути, а расписание
    лишь решает, как перемешать разные пути.
    """
    arrivals = night["arrivals"]
    kinds = {t["id"]: t["kind"] for t in depot["tracks"]}
    chains = [list(row) if kinds[t] == "through" else list(row)[::-1]
              for t, row in night.get("parked", {}).items() if row]

    def when(chain):
        return (minutes(arrivals[chain[0]]) if chain[0] in arrivals else -1), chain[0]

    out = []
    while chains:
        chain = min(chains, key=when)
        out.append(chain.pop(0))
        chains = [c for c in chains if c]
    return out


def assign_runs(night: dict, order: list) -> dict:
    """{наряд: вагон}. order - все вагоны от первого по заезду к последнему.

    Наряд без подходящего вагона в ответ не попадает.
    """
    wagons = {w["id"]: w for w in night["wagons"]}
    runs = {r["id"]: r for r in night["runs"]}
    pinned = dict(night.get("pinned", {}))
    free = [w for w in order if wagons[w]["condition"] == "ok" and w not in pinned.values()]
    todo = sorted((r for r in night["runs"] if r["id"] not in pinned),
                  key=lambda r: (minutes(r["departure"]), r["id"]))
    taken = {}      # вагон -> наряд

    def find(run, seen):
        """Ищет наряду вагон, при нужде пересаживая уже назначенные."""
        fit = [w for w in free if wagons[w]["model"] in run["models"] and w not in seen]
        for wagon in sorted(fit, key=lambda w: w in taken):     # сначала свободные
            if wagon in seen:       # успели посмотреть глубже
                continue
            seen.add(wagon)
            if wagon not in taken or find(runs[taken[wagon]], seen):
                taken[wagon] = run["id"]
                return True
        return False

    for run in todo:
        find(run, set())

    # Внутри одной модели вагоны взаимозаменяемы: ранние наряды отдаём первым
    # по заезду, а без наряда остаются последние - они никого не запрут.
    result = pinned
    for model in {wagons[w]["model"] for w in free}:
        same = [w for w in free if wagons[w]["model"] == model]
        mine = sorted((runs[taken[w]] for w in same if w in taken),
                      key=lambda r: (minutes(r["departure"]), r["id"]))
        result.update({run["id"]: wagon for run, wagon in zip(mine, same)})
    return result


def runs_by_position(depot: dict, night: dict, places: dict) -> dict:
    """{наряд: вагон} при уже известных местах: выход получает тот, кто стоит первым.

    Если первых подходящих несколько, берём тот путь, где следующий за ним
    понадобится раньше. Если подходящих первых нет, наряд достаётся вагону,
    перед которым меньше всего других (это будет видно как блокировка).
    """
    wagons = {w["id"]: w for w in night["wagons"]}
    pinned = night.get("pinned", {})
    runs = sorted(night["runs"], key=lambda r: (minutes(r["departure"]), r["id"]))
    free_exits = {t["id"]: {r["exit"] for r in t["routes"] if not r["through"]} for t in depot["tracks"]}
    present = {t: list(row) for t, row in places.items()}
    pin_time = {w: minutes(r["departure"]) for r in runs for w in [pinned.get(r["id"])] if w}
    result = {}

    def usable(wagon, run, track):
        return (wagons[wagon]["condition"] == "ok" and wagons[wagon]["model"] in run["models"]
                and wagon not in pin_time
                and ("exits" not in run or bool(free_exits[track] & set(run["exits"]))))

    for number, run in enumerate(runs):
        def needed(item):
            """Когда понадобится вагон, который освободится за этим."""
            track, _ = item
            if len(present[track]) < 2:
                return DAY
            behind = present[track][1]
            if behind in pin_time:
                return pin_time[behind]
            return next((minutes(r["departure"]) for r in runs[number + 1:]
                         if r["id"] not in pinned and usable(behind, r, track)), DAY)

        if run["id"] in pinned:
            wagon = pinned[run["id"]]
        else:
            heads = [(t, row[0]) for t, row in present.items() if row and usable(row[0], run, t)]
            if heads:
                wagon = min(heads, key=needed)[1]
            else:
                buried = [(i, w) for t, row in present.items() for i, w in enumerate(row) if usable(w, run, t)]
                if not buried:
                    continue
                wagon = min(buried)[1]
        for row in present.values():
            if wagon in row:
                result[run["id"]] = wagon
                row.remove(wagon)
    return result


class Track(NamedTuple):
    row: tuple = ()     # вагоны, первым - ближайший к выезду
    deps: tuple = ()    # их выходы в минутах; NEVER - без наряда
    stuck: tuple = ()   # заперт ли каждый
    used: float = 0.0   # занятая длина


class State(NamedTuple):
    tracks: tuple
    unplaced: tuple = ()
    blocked: int = 0    # сколько нарядов окажутся запертыми
    risk: int = 0       # сумма по вагонам: сколько нарядов под угрозой, если он не выйдет
    waste: int = 0      # насколько расточительно заняты пути по времени


def _put(state: State, i: int, info: dict, kind: str, wagon: str, dep: int, size: float, gap: float) -> State:
    track = state.tracks[i]
    runs = sum(d != NEVER for d in track.deps)
    own = dep != NEVER
    used = track.used + size + (gap if track.row else 0)
    if kind == "through":       # новый встаёт в хвост
        stuck = own and any(d > dep for d in track.deps)
        new = Track(track.row + (wagon,), track.deps + (dep,), track.stuck + (stuck,), used)
        blocked = state.blocked + stuck
        risk = state.risk + (len(track.row) + 1 if own else 0)
    else:                       # тупик: новый встаёт перед всеми
        now = tuple(s or (d != NEVER and d < dep) for d, s in zip(track.deps, track.stuck))
        new = Track((wagon,) + track.row, (dep,) + track.deps, (False,) + now, used)
        blocked = state.blocked + sum(now) - sum(track.stuck)
        risk = state.risk + runs + own
    tail = max((d for d in track.deps), default=0)
    waste = state.waste + (abs(dep - tail) if own else DAY - tail)
    return State(state.tracks[:i] + (new,) + state.tracks[i + 1:], state.unplaced, blocked, risk, waste)


def _signature(state: State, infos: list) -> tuple:
    """Планы, отличающиеся только перестановкой одинаковых путей, считаем одним."""
    return (state.unplaced,
            tuple(sorted((info, t.deps, t.stuck, t.used) for info, t in zip(infos, state.tracks))))


def _search(start: State, steps: list, depot: dict, infos: list, key, forced: int | None, width: int) -> State:
    beam = [start]
    for number, (wagon, dep, size, exits) in enumerate(steps):
        found = {}
        for state in beam:
            options = []
            for i, track in enumerate(depot["tracks"]):
                if number == 0 and forced is not None and i != forced:
                    continue
                free_exits = infos[i][2]
                if not free_exits or (exits is not None and not set(exits) & set(free_exits)):
                    continue
                need = state.tracks[i].used + size + (depot["gap_m"] if state.tracks[i].row else 0)
                if need <= track["length_m"]:
                    options.append(_put(state, i, infos[i], track["kind"], wagon, dep, size, depot["gap_m"]))
            if not options:
                options = [state._replace(unplaced=state.unplaced + (wagon,))]
            for option in options:
                sign = _signature(option, infos)
                if sign not in found or key(option) < key(found[sign]):
                    found[sign] = option
        beam = sorted(found.values(), key=key)[:width]
    return beam[0]


def _quality(s: State) -> tuple:
    return len(s.unplaced), s.blocked, s.risk


def _by_waste(s: State) -> tuple:
    return len(s.unplaced), s.blocked, s.waste, s.risk


def _place(depot: dict, night: dict, assign: dict, waiting: list, forced: int | None, width: int) -> State:
    """Расставляет ожидаемые вагоны по путям при уже выбранных нарядах."""
    wagons = {w["id"]: w for w in night["wagons"]}
    by_wagon = {w: r for r in night["runs"] for w in [assign.get(r["id"])] if w}

    def dep(w):
        return minutes(by_wagon[w]["departure"]) if w in by_wagon else NEVER

    # В поиске участвуют только пути, с которых можно выехать, не проезжая по другим.
    # Пути с проездом через соседние пока не подбираются.
    infos = [(t["kind"], t["length_m"],
              tuple(sorted(r["exit"] for r in t["routes"] if not r["through"]))) for t in depot["tracks"]]

    state = State(tuple(Track() for _ in depot["tracks"]))
    for i, t in enumerate(depot["tracks"]):
        row = night.get("parked", {}).get(t["id"], [])
        # В сквозной путь заезжают от головы к хвосту, в тупик - наоборот.
        for w in (row if t["kind"] == "through" else reversed(row)):
            state = _put(state, i, infos[i], t["kind"], w, dep(w), wagons[w]["length_m"], depot["gap_m"])

    steps = [(w, dep(w), wagons[w]["length_m"], by_wagon.get(w, {}).get("exits")) for w in waiting]
    return min((_search(state, steps, depot, infos, key, forced, width) for key in (_quality, _by_waste)),
               key=_quality)


def plan(depot: dict, night: dict, first: str | None = None, track: str | None = None,
         width: int = WIDTH) -> dict:
    """План ночи. first - вагон, подъехавший сейчас; track - путь, куда его ставим.

    Уже стоящие вагоны (night["parked"]) не двигаются, но незакреплённые наряды
    между ними могут поменяться.
    Возвращает {"day": день для depot.check, "unplaced": [...], "no_wagon": [...],
    "blocked": число запертых нарядов, "risk": число}.
    """
    sample = {"wagons": night["wagons"], "runs": night["runs"], "places": night.get("parked", {}),
              "assign": night.get("pinned", {})}
    bad = data_problems(depot, sample)
    known = {w["id"] for w in night["wagons"]}
    bad += [{"code": "data", "text": f"В заезде неизвестный вагон {w}"} for w in night["arrivals"] if w not in known]
    if bad:
        raise ValueError("; ".join(p["text"] for p in bad))

    waiting = arrival_order(night, first)
    forced = None
    if track is not None:
        forced = [t["id"] for t in depot["tracks"]].index(track)

    orders = [standing(depot, night) + waiting]
    if any(t["kind"] == "dead_end" for t in depot["tracks"]):
        # В тупике первым выходит заехавший последним: пробуем и обратную раздачу нарядов.
        orders.append(orders[0][::-1])

    # Вставшим за закреплённым вагоном ранний выход не достать, пока тот не уйдёт:
    # пробуем раздать им наряды в последнюю очередь.
    pins = set(night.get("pinned", {}).values())
    buried = set()
    for t in depot["tracks"]:
        row = night.get("parked", {}).get(t["id"], [])
        first_pin = next((i for i, w in enumerate(row) if w in pins), len(row))
        buried.update(row[first_pin + 1:])
    if buried:
        orders.append([w for w in orders[0] if w not in buried] + [w for w in orders[0] if w in buried])

    found = []
    for order in orders:
        assign = assign_runs(night, order)
        best = _place(depot, night, assign, waiting, forced, width)
        found.append((best, assign))
        if best.unplaced:
            # Кому-то не хватило места: раздаём наряды заново только тем, кто встал.
            assign = assign_runs(night, [w for w in order if w not in best.unplaced])
            found.append((_place(depot, night, assign, waiting, forced, width), assign))

    results = []
    for state, assign in found:
        places = {t["id"]: list(s.row) for t, s in zip(depot["tracks"], state.tracks) if s.row}
        placed = {w for row in places.values() for w in row}
        # Два способа раздать наряды: по порядку заезда и по получившимся местам.
        for second, variant in enumerate((assign, runs_by_position(depot, night, places))):
            day = {"meta": dict(night["meta"]), "wagons": night["wagons"], "runs": night["runs"],
                   "places": places, "assign": {r: w for r, w in variant.items() if w in placed},
                   # Для уже стоящих время по расписанию не проверяем: их места - факт.
                   "arrivals": {w: night["arrivals"][w] for w in waiting}}
            blocked = sum(p["code"] == "blocked" for p in departure_problems(depot, day))
            rank = (len(state.unplaced), len(night["runs"]) - len(day["assign"]), blocked, state.risk, second)   # при равенстве - первый
            results.append((rank, day, state))

    rank, day, best = min(results, key=lambda item: item[0])
    if first is not None:
        # Вагон подъехал не по расписанию: времена в проверке заезда не годятся.
        day["arrivals"] = {}
    return {"day": day, "unplaced": list(best.unplaced),
            "no_wagon": [r["id"] for r in night["runs"] if r["id"] not in day["assign"]],
            "blocked": rank[2], "risk": best.risk}


def suggest(depot: dict, night: dict, wagon: str) -> list:
    """Куда поставить подъехавший вагон: пути от лучшего к худшему.

    Для каждого пути заново строится план на остаток ночи.
    """
    options, tried = [], {}
    parked = night.get("parked", {})
    for number, t in enumerate(depot["tracks"]):
        # одинаковые по содержимому и свойствам пути дают одинаковый ответ
        twin = (t["kind"], t["length_m"], json.dumps(t["routes"]), tuple(parked.get(t["id"], [])))
        result = tried.get(twin) or plan(depot, night, first=wagon, track=t["id"], width=LIVE_WIDTH)
        tried[twin] = result
        if wagon in result["unplaced"]:     # на этот путь вагон не встаёт
            continue
        run = next((r for r, w in result["day"]["assign"].items() if w == wagon), None)
        options.append({"track": t["id"], "run": run, "blocked": result["blocked"],
                        "unplaced": len(result["unplaced"]), "risk": result["risk"], "order": number})
    options.sort(key=lambda o: (o["unplaced"], o["blocked"], o["risk"], o["order"]))
    return options


def main(argv: list) -> int:
    if len(argv) not in (2, 4) or (len(argv) == 4 and argv[2] != "--next"):
        print("Нужно: депо.json ночь.json [--next ВАГОН]")
        return 2
    depot, night = (json.load(open(path, encoding="utf-8")) for path in argv[:2])
    print(f"{depot['meta']['name']}. {night['meta']['name']}")
    if not depot["meta"].get("verified_by_depot"):
        print("Схема депо построена по карте и с депо не сверялась.")
    if len(argv) == 4:
        wagon = argv[3]
        options = suggest(depot, night, wagon)
        if not options:
            print(f"Для вагона {wagon} нет пути, где хватает места и есть нужный выезд.")
            return 1
        print(f"Подъехал вагон {wagon}. Куда ставить (лучшие сверху):")
        for o in options[:3]:
            run = f"наряд {o['run']}" if o["run"] else "без наряда"
            print(f"  {o['track']}: {run}; запертых нарядов в плане ночи - {o['blocked']}, "
                  f"без места - {o['unplaced']}")
        return 0

    result = plan(depot, night)
    day = result["day"]
    runs = {r["id"]: r for r in day["runs"]}
    run_of = {w: r for r, w in day["assign"].items()}
    print("Расстановка (первым записан ближайший к выезду):")
    for track, row in day["places"].items():
        cells = [f"{w} {runs[run_of[w]]['departure']}" if w in run_of else f"{w} без наряда" for w in row]
        print(f"  {track}: " + " | ".join(cells))
    if result["unplaced"]:
        print("Не нашлось места:", ", ".join(result["unplaced"]))
    if result["no_wagon"]:
        print("Наряды без вагона:", ", ".join(result["no_wagon"]))
    problems = check(depot, day)
    print("Проверка плана:", "замечаний нет" if not problems else f"замечаний - {len(problems)}")
    for p in problems:
        print(" -", p["text"])
    return 1 if problems or result["unplaced"] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
