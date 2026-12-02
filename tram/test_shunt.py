import random
import unittest

import shunt
from shunt import GAP, load, other


def replay(test, night, rows, result):
    """Независимая проверка плана: каждый шаг берёт вагон с края, места хватает, утро совпадает."""
    depot = night.depot
    current = {c: list(r) for c, r in rows.items()}
    for step in result["steps"]:
        row, wagon = current[step["from"]], step["wagon"]
        test.assertTrue(night.ok(wagon), "неисправный сам не ездит")
        test.assertEqual(row[0] if step["from_side"] == "head" else row[-1], wagon, "вагон не с края пути")
        test.assertNotEqual(step["from"], step["to"])
        test.assertTrue(night.room(current, step["to"], wagon), "на пути нет места")
        test.assertTrue(step["trail"], "у манёвра нет пути по карте")
        current = night.apply(current, step)
    for c, row in current.items():
        used = sum(night.size(w) for w in row) + GAP * (len(row) - 1)
        test.assertLessEqual(used, depot.capacity(c) + 1e-6)
    test.assertEqual(sorted(w for r in current.values() for w in r), sorted(w for r in rows.values() for w in r))
    test.assertEqual(night.morning(current)["blocked"], result["after"]["blocked"])


class Graph(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.depot, cls.night, cls.rows = load()

    def test_twenty_parking_tracks_all_with_forward_exit(self):
        d = self.depot
        self.assertEqual(len(d.parking), 20)
        self.assertTrue(all(d.clean[c] for c in d.parking))
        for name in [f"Ю{i}" for i in range(1, 8)] + [f"З{i}" for i in range(1, 8)]:
            self.assertIn(name, d.index)

    def test_exit_sides_match_the_map(self):
        # открытые пути выезжают на восток, через здание - на запад (по разметке OpenStreetMap)
        d = self.depot
        for name in ("Ю1", "Ю7", "З1", "З7"):
            c = d.index[name]
            pts = d.chains[c]["points"]
            out, inn = (pts[0], pts[-1]) if d.exit[c] == "a" else (pts[-1], pts[0])
            self.assertEqual(out[0] > inn[0], name[0] == "Ю", name)

    def test_any_track_reaches_any_other(self):
        d = self.depot
        for a in d.parking:
            for b in d.parking:
                if a == b:
                    continue
                tables = [d.routes(a, d.exit[a], 1, 34)["to"], d.routes(a, other(d.exit[a]), -1, 34)["to"]]
                self.assertTrue(any((b, d.exit[b], -1) in t or (b, other(d.exit[b]), 1) in t for t in tables),
                                (d.name(a), d.name(b)))

    def test_sharp_turn_needs_reversal(self):
        # с выезда одного пути на соседний через ту же горловину вперёд не проехать: нужен задний ход
        d = self.depot
        a, b = d.index["Ю1"], d.index["Ю2"]
        hit = d.routes(a, d.exit[a], 1, 17)["to"].get((b, d.exit[b], -1))
        self.assertIsNotNone(hit)
        self.assertGreaterEqual(hit[0], 1)


class Morning(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.depot, cls.night, cls.rows = load()

    def test_head_of_right_model_leaves_first(self):
        n, d = self.night, self.depot
        runs = n.runs
        model = runs[0]["models"][0]
        w = next(x for x in sorted(n.wagons) if n.wagons[x]["model"] == model and n.ok(x))
        rows = {d.index["Ю1"]: [w]}
        out = n.morning(rows)
        self.assertEqual(out["departures"][0]["wagon"], w)
        self.assertTrue(out["departures"][0]["clean"])

    def test_late_wagon_in_front_blocks(self):
        n, d = self.night, self.depot
        first_model = n.runs[0]["models"][0]
        last = max(range(len(n.runs)), key=lambda k: k if n.runs[k]["models"] != [first_model] else -1)
        late_model = n.runs[last]["models"][0]
        early = next(x for x in sorted(n.wagons) if n.wagons[x]["model"] == first_model and n.ok(x))
        late = next(x for x in sorted(n.wagons) if n.wagons[x]["model"] == late_model and n.ok(x))
        out = n.morning({d.index["Ю1"]: [late, early]})
        self.assertGreaterEqual(out["blocked"], 1)
        self.assertFalse(out["departures"][0]["clean"])

    def test_missing_model_is_not_blocked(self):
        n, d = self.night, self.depot
        out = n.morning({})
        self.assertEqual((out["blocked"], out["missing"]), (0, len(n.runs)))


class Solve(unittest.TestCase):
    def test_training_night(self):
        depot, night, rows = load()
        result = night.solve(rows)
        self.assertGreater(result["before"]["blocked"], 0)
        self.assertEqual(result["after"]["blocked"], 0)
        replay(self, night, rows, result)

    def test_random_nights_leave_only_trapped(self):
        _, base, _ = load()
        ids = sorted(base.wagons)
        for seed in range(1, 41):
            r = random.Random(seed)
            broken = set(r.sample(ids, r.choice([0, 1, 2, 3])))
            depot, night, rows = load(seed=seed, broken=broken)
            result = night.solve(rows)
            replay(self, night, rows, result)
            left = [d for d in result["after"]["departures"] if d["wagon"] and not d["clean"]]
            self.assertTrue(all(d["trapped"] for d in left), seed)

    def test_same_answer_every_time(self):
        depot, night, rows = load(seed=3)
        a, b = night.solve(rows), night.solve(rows)
        self.assertEqual([(s["wagon"], s["to"], s["to_side"]) for s in a["steps"]],
                         [(s["wagon"], s["to"], s["to_side"]) for s in b["steps"]])

    def test_broken_wagon_does_not_move(self):
        _, base, _ = load()
        broken = sorted(base.wagons)[:3]
        depot, night, rows = load(seed=7, broken=set(broken))
        result = night.solve(rows)
        self.assertFalse(any(s["wagon"] in broken for s in result["steps"]))


if __name__ == "__main__":
    unittest.main()
