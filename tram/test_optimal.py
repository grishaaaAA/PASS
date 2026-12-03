"""Точный поиск: сверка с полным перебором перестановок на маленьких ночах."""

import json
import random
import unittest
from pathlib import Path

import optimal
from optimal import brute_embed, embed, solve
from shunt import Depot, Night, load

HERE = Path(__file__).parent
DEPOT = Depot(json.loads((HERE / "граф.json").read_text(encoding="utf-8")))


def tiny_night(seed):
    """2-3 пути по 2-3 вагона двух моделей; выходов ровно столько, сколько вагонов."""
    r = random.Random(seed)
    tracks = [DEPOT.index[n] for n in r.sample(["Ю1", "Ю2", "Ю3", "Ю4"], r.choice([2, 3]))]
    wagons, rows, n = [], {}, 0
    for c in tracks:
        rows[c] = []
        for _ in range(r.choice([2, 3])):
            n += 1
            model = r.choice(["А", "Б"])
            wagons.append({"id": f"В{n:02d}", "model": model, "length_m": 17, "condition": "ok"})
            rows[c].append(f"В{n:02d}")
    models = [w["model"] for w in wagons]
    r.shuffle(models)
    runs = [{"id": f"н{k:02d}", "route": "1", "departure": f"05:{k:02d}", "models": [m]} for k, m in enumerate(models)]
    return Night(DEPOT, wagons, runs), rows


def clean(night, rows):
    """Утро чистое: каждый выход по порядку может взять первый вагон какого-то пути."""
    runs = [set(r["models"]) for r in night.runs]
    chains = [[night.wagons[w]["model"] for w in row] for row in rows.values() if row]
    return embed(runs, chains) is not None


def brute_minimum(night, rows, places, depth=3):
    """Полный перебор: наименьшее число перестановок (по путям places), не больше depth."""
    def key(rs):
        return tuple(sorted((c, tuple(night.wagons[w]["model"] for w in r)) for c, r in rs.items() if r))

    level, seen = [rows], {key(rows)}
    for moves in range(depth + 1):
        if any(clean(night, rs) for rs in level):
            return moves
        nxt = []
        for rs in level:
            for c, row in rs.items():
                for w in {row[0], row[-1]} if row else ():
                    for target in places:
                        for side in ("head", "tail"):
                            step = night.move(rs, w, target, side)
                            if step is None:
                                continue
                            new = night.apply(rs, step)
                            if key(new) not in seen:
                                seen.add(key(new))
                                nxt.append(new)
        level = nxt
    return None


class Embed(unittest.TestCase):
    def test_matches_plain_search(self):
        r = random.Random(5)
        for _ in range(1500):
            runs = [{r.choice("ab")} for _ in range(r.randint(3, 12))]
            chains = [[r.choice("ab") for _ in range(r.randint(0, 4))] for _ in range(r.randint(1, 4))]
            got = embed(runs, chains)
            self.assertEqual(got is not None, brute_embed(runs, chains))
            if got is not None:
                used = [k for slots in got for k in slots]
                self.assertEqual(len(used), len(set(used)))
                for chain, slots in zip(chains, got):
                    self.assertEqual(slots, sorted(slots))
                    self.assertTrue(all(chain[i] in runs[slots[i]] for i in range(len(chain))))


class Minimum(unittest.TestCase):
    def test_equals_brute_force_on_small_nights(self):
        checked = 0
        for seed in range(40):
            night, rows = tiny_night(seed)
            result = solve(night, rows)
            places = list(rows) + [DEPOT.index["П1"], DEPOT.index["П2"]]
            brute = brute_minimum(night, rows, places)
            if brute is None:
                continue
            checked += 1
            # перебор ограничен несколькими путями, поэтому точный поиск может быть только лучше или равен
            self.assertLessEqual(len(result["steps"]), brute, seed)
            # и никогда не ниже своей доказанной границы
            self.assertGreaterEqual(len(result["steps"]), result["lower"], seed)
            if result["optimal"]:
                self.assertEqual(len(result["steps"]), result["lower"])
        self.assertGreater(checked, 25)

    def test_every_wagon_unique(self):
        # у каждого вагона своя модель: важен каждый номер, перестановок нужно до 4
        deep = 0
        for seed in range(20):
            r = random.Random(seed)
            tracks = [DEPOT.index[n] for n in r.sample(["Ю1", "Ю2", "Ю3", "Ю4"], 2)]
            wagons, rows, n = [], {}, 0
            for c in tracks:
                rows[c] = []
                for _ in range(3):
                    n += 1
                    wagons.append({"id": f"В{n:02d}", "model": f"м{n}", "length_m": 17, "condition": "ok"})
                    rows[c].append(f"В{n:02d}")
            order = list(range(1, n + 1))
            r.shuffle(order)
            runs = [{"id": f"н{k:02d}", "route": "1", "departure": f"05:{k:02d}", "models": [f"м{i}"]}
                    for k, i in enumerate(order)]
            night = Night(DEPOT, wagons, runs)
            result = solve(night, rows)
            places = list(rows) + [DEPOT.index["П1"], DEPOT.index["П2"]]
            self.assertEqual(len(result["steps"]), brute_minimum(night, rows, places, depth=5), seed)
            self.assertTrue(result["optimal"], seed)
            deep += len(result["steps"]) >= 3
        self.assertGreaterEqual(deep, 5)

    def test_lower_bound_never_exceeds_a_real_plan(self):
        _, base, _ = load()
        ids = sorted(base.wagons)
        for seed in range(1, 31):
            r = random.Random(seed)
            broken = set(r.sample(ids, r.choice([0, 1, 2, 3])))
            depot, night, rows = load(seed=seed, broken=broken)
            quick = night.solve(rows)
            result = solve(night, rows)
            if quick["after"]["blocked"] == 0:
                self.assertLessEqual(result["lower"], len(quick["steps"]), seed)
            self.assertLessEqual(len(result["steps"]), len(quick["steps"]), seed)

    def test_training_night_is_proven(self):
        depot, night, rows = load()
        result = solve(night, rows)
        self.assertTrue(result["optimal"])
        self.assertEqual(len(result["steps"]), result["lower"])


class FixedDepartures(unittest.TestCase):
    """Ручная перестановка: выходы закреплены, пересчитываются только перестановки."""

    def test_departures_stay_and_plan_is_minimal(self):
        depot, night, rows = load(seed=2)
        first = solve(night, rows)
        keep = {d["wagon"]: d["k"] for d in first["departures"] if d["wagon"]}
        r = random.Random(3)
        checked = 0
        for _ in range(40):
            moved = {c: list(x) for c, x in rows.items()}
            src = r.choice([c for c in moved if moved[c]])
            wagon = moved[src].pop(r.choice([0, -1]))
            dst = r.choice([c for c in depot.parking if c != src])
            moved.setdefault(dst, []).append(wagon)
            if not night.room({**moved, dst: moved[dst][:-1]}, dst, wagon):
                continue
            result = optimal.solve_fixed(night, moved, keep)
            if result is None:
                continue
            checked += 1
            after = {d["wagon"]: d["k"] for d in result["departures"] if d["wagon"]}
            self.assertEqual(after, keep)
            self.assertEqual(len(result["steps"]), result["lower"])
        self.assertGreater(checked, 5)


if __name__ == "__main__":
    unittest.main()
