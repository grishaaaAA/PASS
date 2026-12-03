"""
Минимальное число перестановок: точный поиск с доказательством.

Идея. Вагон снимают с пути только с краёв. Поэтому вагоны, которые за ночь
ни разу не трогали, стоят на каждом пути сплошным куском, а остальные
переставлены хотя бы по разу. Значит:

1. Нижняя граница. Найти, какой наибольший набор вагонов можно оставить на
   месте (по куску на каждом пути) так, чтобы утро прошло чисто, если все
   остальные вагоны расставить идеально. Число остальных - минимум
   перестановок: меньше нельзя ни при каком плане. Ищем перебором с
   отсечениями (ветви и границы), перебор полный - граница доказана.
2. План. Каждый оставшийся вагон переставляем ровно один раз: на свободные
   пути или в начало/конец других путей, в порядке выезда. Если это удалось,
   план равен нижней границе и, значит, оптимален.

«Утро прошло чисто» - каждый выход по порядку времени забирает вагон своей
модели, стоящий первым у выезда; вагоны, которым утром не ехать, стоят за
теми, кто едет. Проверка - распределение выходов по путям по «ближайшему
сроку», а если оно не нашло - точный перебор; тест сверяет его с простым перебором.

Запуск:  python3 optimal.py
"""

from __future__ import annotations

import time
from collections import Counter

from shunt import BIG, load

INF = BIG


# ---------- проверка утра: можно ли раздать выходы кускам путей

def latest_slots(runs: list, chain: list):
    """Самые поздние выходы, которые может взять каждый вагон цепочки (с конца)."""
    out = [0] * len(chain)
    s = len(runs) - 1
    for j in range(len(chain) - 1, -1, -1):
        while s >= 0 and chain[j] not in runs[s]:
            s -= 1
        if s < 0:
            return None
        out[j] = s
        s -= 1
    return out


def edf(runs: list, chains: list):
    """Раздать выходы цепочкам (модели вагонов от выезда) с сохранением порядка в каждой.

    runs - список множеств допустимых моделей по порядку выходов.
    Выход, не взятый цепочками, достаётся вагонам, переставленным заранее.
    Возвращает для каждой цепочки номера её выходов или None, если нельзя.
    """
    limits = []
    for chain in chains:
        lim = latest_slots(runs, chain)
        if lim is None:
            return None
        limits.append(lim)
    pos = [0] * len(chains)
    slots = [[] for _ in chains]
    for k, models in enumerate(runs):
        best = None
        for c, chain in enumerate(chains):
            j = pos[c]
            if j == len(chain):
                continue
            if limits[c][j] < k:
                return None
            if chain[j] in models and (best is None or limits[c][j] < limits[best][pos[best]]):
                best = c
        if best is not None:
            slots[best].append(k)
            pos[best] += 1
    if any(pos[c] < len(chain) for c, chain in enumerate(chains)):
        return None
    return slots


def earliest_slots(runs: list, chain: list):
    """Самые ранние выходы для каждого вагона цепочки, если бы других цепочек не было."""
    out, s = [], 0
    for m in chain:
        while s < len(runs) and m not in runs[s]:
            s += 1
        if s == len(runs):
            return None
        out.append(s)
        s += 1
    return out


class Unknown(Exception):
    """Точная проверка не уложилась в бюджет: ответ неизвестен, доказательства не будет."""


def embed(runs: list, chains: list, budget: int = 50000, deadline: float = None):
    """Точная проверка: раздать выходы цепочкам с сохранением порядка в каждой.

    Сначала быстрое правило «ближайший срок»; если оно не справилось, полный
    перебор по выходам с запоминанием пройденных состояний. Перебор отсекает
    состояния, где какой-то вагон уже опоздал к своему самому позднему выходу.
    Отсечения: вагон опоздал к своему самому позднему выходу; для какой-то
    модели выходов до срока меньше, чем вагонов с этим сроком.
    Возвращает номера выходов для каждой цепочки или None - нельзя.
    Если перебор превысил budget состояний - исключение Unknown.
    """
    fast = edf(runs, chains)
    if fast is not None:
        return fast
    early, late = [], []
    for chain in chains:
        e, l = earliest_slots(runs, chain), latest_slots(runs, chain)
        if e is None or l is None:
            return None
        early.append(e)
        late.append(l)
    n = len(chains)
    models = {m for chain in chains for m in chain}
    upto = {}                       # модель -> сколько её выходов в первых t+1 выходах
    for m in models:
        acc, row = 0, []
        for r in runs:
            acc += m in r
            row.append(acc)
        upto[m] = row
    seen = set()
    picked = []

    def enough(k, pos):
        for m in models:
            limits = sorted(late[c][j] for c in range(n) for j in range(pos[c], len(chains[c]))
                            if chains[c][j] == m)
            before = upto[m][k - 1] if k else 0
            for i, t in enumerate(limits):
                if upto[m][t] - before < i + 1:
                    return False
        return True

    def go(k, pos):
        if all(pos[c] == len(chains[c]) for c in range(n)):
            return True
        if k == len(runs) or (k, pos) in seen:
            return False
        for c in range(n):
            j = pos[c]
            if j < len(chains[c]) and late[c][j] < k:
                return False
        if len(seen) >= budget or (deadline and len(seen) % 1000 == 999 and time.monotonic() > deadline):
            raise Unknown
        seen.add((k, pos))
        if not enough(k, pos):
            return False
        heads = [c for c in range(n) if pos[c] < len(chains[c]) and chains[c][pos[c]] in runs[k]
                 and early[c][pos[c]] <= k]
        heads.sort(key=lambda c: late[c][pos[c]])
        for c in heads:
            picked.append((c, k))
            if go(k + 1, pos[:c] + (pos[c] + 1,) + pos[c + 1:]):
                return True
            picked.pop()
        return go(k + 1, pos)

    if not go(0, tuple(0 for _ in chains)):
        return None
    slots = [[] for _ in chains]
    for c, k in picked:
        slots[c].append(k)
    return slots


def brute_embed(runs: list, chains: list) -> bool:
    """Совсем простой перебор без отсечений - только для проверки embed в тестах."""
    seen = set()

    def go(k, pos):
        if all(p == len(c) for p, c in zip(pos, chains)):
            return True
        if k == len(runs) or (k, pos) in seen:
            return False
        seen.add((k, pos))
        if go(k + 1, pos):
            return True
        for c, chain in enumerate(chains):
            j = pos[c]
            if j < len(chain) and chain[j] in runs[k]:
                if go(k + 1, pos[:c] + (j + 1,) + pos[c + 1:]):
                    return True
        return False

    return go(0, tuple(0 for _ in chains))


# ---------- поиск

class Optimal:
    def __init__(self, night, rows: dict):
        self.night = night
        self.depot = night.depot
        self.rows = {c: list(r) for c, r in rows.items() if r}
        self.runs = [set(r["models"]) for r in night.runs]
        self.model = {w: v["model"] for w, v in night.wagons.items()}
        ok = night.ok

        # Зажатые между неисправными: без буксировки они не выедут и не переставятся.
        self.trapped = set()
        for row in self.rows.values():
            bad = [i for i, w in enumerate(row) if not ok(w)]
            if len(bad) >= 2:
                self.trapped |= {w for w in row[bad[0] + 1:bad[-1]] if ok(w)}
        self.fixed = {w for row in self.rows.values() for w in row if not ok(w)} | self.trapped
        free = Counter(self.model[w] for row in self.rows.values() for w in row
                       if ok(w) and w not in self.trapped)
        need = Counter(next(iter(r)) for r in self.runs if len(r) == 1)
        # Сколько вагонов каждой модели может остаться в резерве (без выхода).
        self.surplus = {m: free[m] - min(free[m], need[m]) for m in set(free) | set(need)}
        self.missing = sum(max(0, need[m] - free[m]) for m in need)
        self.movable = sum(free.values())

    def options(self, row: list) -> list:
        """Какие куски этого пути можно оставить на месте.

        Кусок row[l:r]; первые d вагонов куска утром выезжают, остальные - нет
        (резерв, неисправные, зажатые). Неисправные и зажатые не двигаются,
        поэтому кусок обязан их содержать.
        """
        ok, n = self.night.ok, len(row)
        stuck = [i for i, w in enumerate(row) if w in self.fixed]
        out = []
        for l in range(n + 1):
            for r in range(l, n + 1):
                if stuck and not (l <= stuck[0] and r > stuck[-1]):
                    continue
                if not stuck and l == r and l != 0:
                    continue        # пустой кусок - один вариант
                block = row[l:r]
                first_bad = next((i for i, w in enumerate(block) if w in self.fixed), len(block))
                for d in range(first_bad, -1, -1):
                    chain = [self.model[w] for w in block[:d]]
                    keep = Counter(self.model[w] for w in block[d:] if ok(w) and w not in self.trapped)
                    if any(keep[m] > self.surplus.get(m, 0) for m in keep):
                        continue
                    if earliest_slots(self.runs, chain) is None:     # одна цепочка - жадно и точно
                        continue
                    stay = sum(1 for w in block if w not in self.fixed)
                    out.append({"stay": stay, "l": l, "r": r, "d": d, "chain": chain, "keep": keep})
        out.sort(key=lambda o: (-o["stay"], -o["d"], o["l"]))
        return out

    def search(self, incumbent: int, limit: float):
        """Ветви и границы: наибольшее число вагонов, которые можно не трогать."""
        tracks = sorted(self.rows, key=lambda c: -len(self.rows[c]))
        opts = [self.options(self.rows[c]) for c in tracks]
        if any(not o for o in opts):
            return None, True, 0
        best_each = [o[0]["stay"] for o in opts]
        rest = [sum(best_each[i:]) for i in range(len(best_each) + 1)]
        best = {"stay": incumbent, "pick": None}
        deadline = time.monotonic() + limit
        nodes = 0
        finished = True

        def go(i, chains, keep, stay, pick):
            nonlocal nodes, finished
            nodes += 1
            if nodes % 512 == 0 and time.monotonic() > deadline:
                finished = False
                return
            if not finished or stay + rest[i] <= best["stay"]:
                return
            if i == len(tracks):
                best["stay"], best["pick"] = stay, list(pick)
                return
            for o in opts[i]:
                if stay + o["stay"] + rest[i + 1] <= best["stay"]:
                    break           # дальше варианты только меньше
                total = keep + o["keep"]
                if any(total[m] > self.surplus.get(m, 0) for m in o["keep"]):
                    continue
                trial = chains + [o["chain"]] if o["chain"] else chains
                if o["chain"]:
                    try:
                        if embed(self.runs, trial, deadline=deadline) is None:
                            continue
                    except Unknown:
                        self.unsure = True      # ветку отбросили, не доказав - минимум не гарантирован
                        continue
                pick.append(o)
                go(i + 1, trial, total, stay + o["stay"], pick)
                pick.pop()
                if not finished:
                    return

        self.unsure = False
        go(0, [], Counter(), 0, [])
        finished = finished and not self.unsure
        upper = best["stay"] if finished else min(rest[0], self.movable)
        return ({c: o for c, o in zip(tracks, best["pick"])} if best["pick"] else None), finished, upper

    # ---------- план по найденному набору

    def build(self, pick: dict, fixed: dict = None):
        """Переставить каждый «лишний» вагон ровно один раз так, чтобы утро прошло чисто.

        fixed - закреплённые выходы {вагон: номер выхода}: тогда выходы не раздаются заново."""
        night, d = self.night, self.depot
        tracks = list(pick)
        pool = {}
        if fixed is not None:
            when = dict(fixed)
        else:
            chains = [pick[c]["chain"] for c in tracks]
            try:
                slots = embed(self.runs, [ch for ch in chains if ch])
            except Unknown:
                return None
            if slots is None:
                return None
            when = {}
            it = iter(slots)
            for c in tracks:
                o = pick[c]
                if o["chain"]:
                    for w, k in zip(self.rows[c][o["l"]:o["l"] + o["d"]], next(it)):
                        when[w] = k
            taken = set(when.values())
            for k, models in enumerate(self.runs):
                if k not in taken:
                    for m in models:
                        pool.setdefault(m, []).append(k)
            for m in pool:
                pool[m].reverse()           # pop() берёт самый ранний

        rows = {c: list(r) for c, r in self.rows.items()}
        queue = {}                      # (путь, сторона) -> кого снимать по порядку
        for c in tracks:
            o, row = pick[c], self.rows[c]
            if row[:o["l"]]:
                queue[(c, "head")] = row[:o["l"]]
            if row[o["r"]:]:
                queue[(c, "tail")] = row[o["r"]:][::-1]
        stayers = {c for c in tracks if pick[c]["r"] > pick[c]["l"]}

        def time_of(w):
            return when.get(w, INF)

        def ready(c, side):
            if c in stayers:
                return (c, side) not in queue
            return (c, "head") not in queue and (c, "tail") not in queue

        steps = []
        while queue:
            best = None
            for (c, side), q in queue.items():
                w = q[0]
                m = self.model[w]
                t = when.get(w, INF) if fixed is not None else pool[m][-1] if pool.get(m) else INF
                for target in d.parking:
                    if target == c:
                        continue
                    row = rows.get(target, [])
                    for tside in ("head", "tail"):
                        if not ready(target, tside):
                            continue
                        if row:
                            edge = time_of(row[0]) if tside == "head" else time_of(row[-1])
                            if tside == "head" and t > edge:
                                continue
                            if tside == "tail" and t < edge:
                                continue
                            gap = abs(edge - t) if edge < INF and t < INF else 0
                        else:
                            gap = BIG // 2  # пустой путь - только если некуда больше
                        step = night.move(rows, w, target, tside)
                        if step is None:
                            continue
                        key = (gap, step["reversals"], step["meters"])
                        if best is None or key < best[0]:
                            best = (key, c, side, w, t, step)
            if best is None:
                return None
            _, c, side, w, t, step = best
            if t < INF and fixed is None:
                pool[self.model[w]].pop()
                when[w] = t
            rows = night.apply(rows, step)
            steps.append(step)
            queue[(c, side)].pop(0)
            if not queue[(c, side)]:
                del queue[(c, side)]

        departures = self.verify(rows, when)
        if departures is None:
            return None
        return {"steps": steps, "rows": rows, "when": when, "departures": departures}

    def verify(self, rows: dict, when: dict):
        """Проиграть утро по найденному распределению: каждый выезжает первым со своего пути."""
        rows = {c: list(r) for c, r in rows.items()}
        where = {w: c for c, r in rows.items() for w in r}
        by_run = {k: w for w, k in when.items()}
        out = []
        for k, run in enumerate(self.night.runs):
            w = by_run.get(k)
            if w is None:
                out.append({"run": run["id"], "k": k, "wagon": None, "track": None, "clean": False})
                continue
            c = where[w]
            if rows[c][0] != w or self.model[w] not in self.runs[k]:
                return None
            rows[c].pop(0)
            out.append({"run": run["id"], "k": k, "wagon": w, "track": c, "clean": True})
        return out


def solve(night, rows: dict, limit: float = 5.0) -> dict:
    """Минимальный план перестановок с доказательством или лучший найденный с нижней границей."""
    started = time.monotonic()
    opt = Optimal(night, rows)
    quick = night.solve(rows)                       # быстрый план - стартовая планка
    quick_stay = opt.movable - len(quick["steps"]) if quick["after"]["blocked"] == 0 else -1
    pick, finished, upper = opt.search(max(quick_stay - 1, -1), limit)
    lower = opt.movable - upper                     # меньше перестановок нельзя
    plan = opt.build(pick) if pick else None
    if plan is None or (quick["after"]["blocked"] == 0 and len(plan["steps"]) > len(quick["steps"])):
        plan = None
    result = {
        "lower": lower,
        "complete": finished,
        "trapped": sorted(opt.trapped),
        "missing": opt.missing,
        "seconds": round(time.monotonic() - started, 2),
    }
    if plan:
        result.update(steps=plan["steps"], rows=plan["rows"], departures=plan["departures"],
                      optimal=finished and len(plan["steps"]) == lower, method="точный")
    else:
        result.update(steps=quick["steps"], rows=quick["rows"], departures=quick["after"]["departures"],
                      optimal=finished and len(quick["steps"]) == lower and quick["after"]["blocked"] == 0,
                      method="быстрый")
    return result


# ---------- перестановки при закреплённых выходах

def fixed_pick(opt: Optimal, when: dict):
    """На каждом пути - самый длинный кусок, который можно не трогать при закреплённых выходах.

    Кусок годится, если выходы его вагонов идут строго по порядку от выезда, а вагоны без выхода
    (резерв, неисправные, зажатые) стоят за ними. Выходы закреплены, поэтому пути не зависят
    друг от друга и максимум по каждому пути - точный минимум перестановок."""
    key = {w: (INF if w in opt.fixed else when.get(w, INF)) for row in opt.rows.values() for w in row}
    pick = {}
    for c, row in opt.rows.items():
        stuck = [i for i, w in enumerate(row) if w in opt.fixed]
        best = None
        for l in range(len(row) + 1):
            for r in range(l, len(row) + 1):
                if stuck and not (l <= stuck[0] and r > stuck[-1]):
                    continue
                times = [key[w] for w in row[l:r]]
                if any(a >= b and a < INF for a, b in zip(times, times[1:])) or \
                        any(a == INF and b < INF for a, b in zip(times, times[1:])):
                    continue
                stay = sum(1 for w in row[l:r] if w not in opt.fixed)
                if best is None or stay > best["stay"]:
                    best = {"stay": stay, "l": l, "r": r, "d": sum(t < INF for t in times), "chain": [], "keep": Counter()}
        if best is None:
            return None             # неподвижный вагон мешает закреплённому выходу
        pick[c] = best
    return pick


def solve_fixed(night, rows: dict, when: dict) -> dict:
    """Минимум перестановок, если каждый вагон выезжает на тот же выход, что в прежнем плане.

    Нужен, когда диспетчер переставил вагоны руками: пересчитываются перестановки, а не выходы.
    Возвращает None, если с такими выходами утро не собрать (например, вагон зажат неисправными)."""
    started = time.monotonic()
    opt = Optimal(night, rows)
    when = {w: k for w, k in when.items() if w in opt.model and night.ok(w) and w not in opt.trapped
            and opt.model[w] in opt.runs[k]}
    pick = fixed_pick(opt, when)
    plan = opt.build(pick, fixed=when) if pick else None
    if plan is None:
        return None
    lower = opt.movable - sum(o["stay"] for o in pick.values())
    return {"lower": lower, "complete": True, "trapped": sorted(opt.trapped), "missing": opt.missing,
            "seconds": round(time.monotonic() - started, 2), "steps": plan["steps"], "rows": plan["rows"],
            "departures": plan["departures"], "optimal": len(plan["steps"]) == lower,
            "method": "закреплённые выходы"}


def main() -> None:
    depot, night, rows = load()
    r = solve(night, rows)
    print(f"Перестановок: {len(r['steps'])}; меньше {r['lower']} нельзя; "
          f"{'минимум доказан' if r['optimal'] else 'минимум не доказан'} ({r['method']}, {r['seconds']} с)")
    for n, s in enumerate(r["steps"], 1):
        print(f"{n:2}. {s['wagon']}: {'от выезда' if s['from_side'] == 'head' else 'с конца'} пути "
              f"{depot.name(s['from'])} -> {'к выезду' if s['to_side'] == 'head' else 'в конец'} пути "
              f"{depot.name(s['to'])}")


if __name__ == "__main__":
    main()
