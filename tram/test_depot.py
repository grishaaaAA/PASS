import json
import unittest
from pathlib import Path

from depot import check, if_failed

HERE = Path(__file__).parent


def load(name):
    return json.loads((HERE / name).read_text(encoding="utf-8"))


def make_depot(kind="through", extra=()):
    tracks = [{"id": "П1", "kind": kind, "length_m": 100, "routes": [{"exit": "E1", "through": []}]}]
    return {"meta": {"name": "тест"}, "gap_m": 1.5,
            "exits": [{"id": "E1", "name": "Выезд 1", "min_interval_min": 1},
                      {"id": "E2", "name": "Выезд 2", "min_interval_min": 1}],
            "tracks": tracks + list(extra)}


def make_day(places, departures, arrivals=None):
    """departures: {вагон: время выхода}."""
    ids = [w for row in places.values() for w in row]
    return {"meta": {"name": "тест"},
            "wagons": [{"id": w, "model": "М", "length_m": 20, "condition": "ok"} for w in ids],
            "runs": [{"id": "н" + w, "route": "36", "departure": t, "models": ["М"]}
                     for w, t in departures.items()],
            "places": places, "assign": {"н" + w: w for w in departures},
            "arrivals": arrivals or {}}


def codes(problems):
    return [p["code"] for p in problems]


class Departure(unittest.TestCase):
    def test_front_leaves_first(self):
        day = make_day({"П1": ["а", "б"]}, {"а": "05:00", "б": "05:10"})
        self.assertEqual(check(make_depot(), day), [])

    def test_back_wagon_is_blocked_by_later_one(self):
        day = make_day({"П1": ["а", "б"]}, {"а": "05:10", "б": "05:00"})
        problems = check(make_depot(), day)
        self.assertEqual(codes(problems), ["blocked"])
        self.assertEqual((problems[0]["wagon"], problems[0]["blockers"]), ("б", ["а"]))

    def test_reserve_in_front_blocks(self):
        day = make_day({"П1": ["р", "б"]}, {"б": "05:00"})
        self.assertEqual(check(make_depot(), day)[0]["blockers"], ["р"])

    def test_same_time_front_goes_first_but_interval_is_reported(self):
        day = make_day({"П1": ["а", "б"]}, {"б": "05:00", "а": "05:00"})
        self.assertEqual(codes(check(make_depot(), day)), ["interval"])

    def test_two_exits_have_separate_intervals(self):
        other = {"id": "П2", "kind": "through", "length_m": 100, "routes": [{"exit": "E2", "through": []}]}
        day = make_day({"П1": ["а"], "П2": ["б"]}, {"а": "05:00", "б": "05:00"})
        self.assertEqual(check(make_depot(extra=[other]), day), [])

    def test_required_exit(self):
        day = make_day({"П1": ["а"]}, {"а": "05:00"})
        day["runs"][0]["exits"] = ["E2"]
        self.assertEqual(codes(check(make_depot(), day)), ["exit"])

    def test_blocked_through_another_track(self):
        back = {"id": "П2", "kind": "through", "length_m": 100, "routes": [{"exit": "E1", "through": ["П1"]}]}
        day = make_day({"П1": ["а"], "П2": ["б"]}, {"а": "05:10", "б": "05:00"})
        self.assertEqual(check(make_depot(extra=[back]), day)[0]["blockers"], ["а"])

    def test_free_second_road_is_used(self):
        back = {"id": "П2", "kind": "through", "length_m": 100,
                "routes": [{"exit": "E1", "through": ["П1"]}, {"exit": "E2", "through": []}]}
        day = make_day({"П1": ["а"], "П2": ["б"]}, {"а": "05:10", "б": "05:00"})
        self.assertEqual(check(make_depot(extra=[back]), day), [])

    def test_model_and_unassigned(self):
        day = make_day({"П1": ["а"]}, {"а": "05:00"})
        day["runs"][0]["models"] = ["Другая"]
        day["runs"].append({"id": "x", "route": "41", "departure": "06:00", "models": ["М"]})
        self.assertEqual(codes(check(make_depot(), day)), ["model", "unassigned"])


class NightAndData(unittest.TestCase):
    def test_through_track_keeps_arrival_order(self):
        day = make_day({"П1": ["а", "б"]}, {}, {"а": "23:00", "б": "24:30"})
        self.assertEqual(check(make_depot("through"), day), [])
        self.assertEqual(codes(check(make_depot("dead_end"), day)), ["arrival_order"])

    def test_dead_end_reverses_arrival_order(self):
        day = make_day({"П1": ["а", "б"]}, {}, {"а": "24:30", "б": "23:00"})
        self.assertEqual(check(make_depot("dead_end"), day), [])
        self.assertEqual(codes(check(make_depot("through"), day)), ["arrival_order"])

    def test_capacity_counts_gaps(self):
        depot = make_depot()
        day = make_day({"П1": ["а", "б", "в", "г", "д"]}, {})
        self.assertEqual(codes(check(depot, day)), ["capacity"])  # 100 м вагонов и 6 м зазоров
        depot["tracks"][0]["length_m"] = 106
        self.assertEqual(check(depot, day), [])

    def test_wagon_twice_is_data_error(self):
        day = make_day({"П1": ["а"]}, {"а": "05:00"})
        day["places"]["П1"].append("а")
        self.assertIn("data", codes(check(make_depot(), day)))


class Failure(unittest.TestCase):
    def test_front_failure_traps_everyone_behind(self):
        day = make_day({"П1": ["а", "б", "в"]}, {"а": "05:00", "б": "05:10", "в": "05:20"})
        risk = if_failed(make_depot(), day, "а")
        self.assertEqual([p["run"] for p in risk], ["на", "нб", "нв"])
        self.assertEqual(day["wagons"][0]["condition"], "ok")  # исходный день не меняется

    def test_last_failure_hits_only_own_run(self):
        day = make_day({"П1": ["а", "б"]}, {"а": "05:00", "б": "05:10"})
        self.assertEqual([p["run"] for p in if_failed(make_depot(), day, "б")], ["нб"])

    def test_unknown_wagon(self):
        with self.assertRaises(KeyError):
            if_failed(make_depot(), make_day({}, {}), "нет")


class Park8(unittest.TestCase):
    def test_depot_file(self):
        depot = load("парк8.json")
        self.assertEqual(len(depot["tracks"]), 14)
        self.assertFalse(depot["meta"]["verified_by_depot"])

    def test_training_day_has_exactly_the_planted_mistake(self):
        problems = check(load("парк8.json"), load("учебный_день.json"))
        self.assertEqual(codes(problems), ["blocked"])
        self.assertEqual((problems[0]["wagon"], problems[0]["blockers"]), ("У-06", ["У-05"]))


if __name__ == "__main__":
    unittest.main()
