import copy
import json
import unittest
from pathlib import Path

from depot import check
from place import assign_runs, plan, runs_by_position, suggest

HERE = Path(__file__).parent


def load(name):
    return json.loads((HERE / name).read_text(encoding="utf-8"))


def make_depot(count=2, length=100, kind="through"):
    return {"meta": {"name": "тест"}, "gap_m": 1.5,
            "exits": [{"id": "E1", "name": "Выезд 1", "min_interval_min": 1},
                      {"id": "E2", "name": "Выезд 2", "min_interval_min": 1}],
            "tracks": [{"id": f"П{i}", "kind": kind, "length_m": length,
                        "routes": [{"exit": "E1", "through": []}]} for i in range(1, count + 1)]}


def make_night(arrivals, departures, models=None, pinned=None, parked=None):
    """arrivals: {вагон: заезд}; departures: {наряд: выход}; models: {вагон или наряд: модель}."""
    models = models or {}
    parked = parked or {}
    ids = list(arrivals) + [w for row in parked.values() for w in row if w not in arrivals]
    return {"meta": {"name": "тест"},
            "wagons": [{"id": w, "model": models.get(w, "М"), "length_m": 20, "condition": "ok"} for w in ids],
            "runs": [{"id": r, "route": "36", "departure": t, "models": [models.get(r, "М")]}
                     for r, t in departures.items()],
            "arrivals": dict(arrivals), "pinned": pinned or {}, "parked": parked}


class Runs(unittest.TestCase):
    def test_first_in_gets_earliest_run(self):
        night = make_night({"а": "23:00", "б": "23:10"}, {"поздний": "06:00", "ранний": "05:00"})
        self.assertEqual(assign_runs(night, ["а", "б"]), {"ранний": "а", "поздний": "б"})

    def test_reserve_is_the_last_arrival(self):
        night = make_night({"а": "23:00", "б": "23:10", "в": "23:20"}, {"н1": "05:00", "н2": "05:10"})
        self.assertEqual(sorted(assign_runs(night, ["а", "б", "в"]).values()), ["а", "б"])

    def test_broken_wagon_gets_nothing(self):
        night = make_night({"а": "23:00", "б": "23:10"}, {"н1": "05:00"})
        night["wagons"][0]["condition"] = "repair"
        self.assertEqual(assign_runs(night, ["а", "б"]), {"н1": "б"})

    def test_flexible_run_does_not_take_the_only_fitting_wagon(self):
        night = make_night({"а": "23:00", "б": "23:10"}, {"любой": "05:00", "только А": "05:10"},
                           models={"а": "А", "б": "Б", "только А": "А"})
        night["runs"][0]["models"] = ["А", "Б"]
        self.assertEqual(assign_runs(night, ["а", "б"]), {"любой": "б", "только А": "а"})

    def test_pinned_run_stays(self):
        night = make_night({"а": "23:00", "б": "23:10"}, {"н1": "05:00", "н2": "05:10"}, pinned={"н1": "б"})
        self.assertEqual(assign_runs(night, ["а", "б"]), {"н1": "б", "н2": "а"})


class Placement(unittest.TestCase):
    def assert_clean(self, depot, result):
        self.assertEqual((result["unplaced"], result["no_wagon"], result["blocked"]), ([], [], 0))
        self.assertEqual(check(depot, result["day"]), [])

    def test_spreads_wagons_to_reduce_risk(self):
        depot = make_depot(2)
        result = plan(depot, make_night({"а": "23:00", "б": "23:10"}, {"н1": "05:00", "н2": "05:10"}))
        self.assert_clean(depot, result)
        self.assertEqual(sorted(len(r) for r in result["day"]["places"].values()), [1, 1])

    def test_pinned_late_run_arriving_first_goes_to_separate_track(self):
        depot = make_depot(2)
        night = make_night({"а": "23:00", "б": "23:10", "в": "23:20"},
                           {"н1": "05:00", "н2": "05:10", "н3": "05:20"}, pinned={"н3": "а"})
        result = plan(depot, night)
        self.assert_clean(depot, result)
        self.assertIn(["а"], list(result["day"]["places"].values()))

    def test_unavoidable_block_is_reported(self):
        depot = make_depot(1)
        night = make_night({"а": "23:00", "б": "23:10"}, {"н1": "05:00", "н2": "05:10"}, pinned={"н2": "а"})
        result = plan(depot, night)
        self.assertEqual(result["blocked"], 1)
        self.assertEqual([p["code"] for p in check(depot, result["day"])], ["blocked"])

    def test_dead_end_gives_early_runs_to_last_arrivals(self):
        depot = make_depot(2, kind="dead_end")
        arrivals = {"а": "23:00", "б": "23:10", "в": "23:20", "г": "23:30"}
        runs = {"н1": "05:00", "н2": "05:10", "н3": "05:20", "н4": "05:30"}
        result = plan(depot, make_night(arrivals, runs))
        self.assert_clean(depot, result)
        self.assertEqual(result["day"]["assign"]["н1"], "г")

    def test_dead_end_with_pinned_reverse_order(self):
        depot = make_depot(1, kind="dead_end")
        night = make_night({"а": "23:00", "б": "23:10"}, {"н1": "05:00", "н2": "05:10"},
                           pinned={"н2": "а", "н1": "б"})
        self.assert_clean(depot, plan(depot, night))

    def test_no_room(self):
        depot = make_depot(1, length=30)
        result = plan(depot, make_night({"а": "23:00", "б": "23:10"}, {"н1": "05:00", "н2": "05:10"}))
        self.assertEqual(result["unplaced"], ["б"])
        self.assertEqual(result["no_wagon"], ["н2"])

    def test_required_exit(self):
        depot = make_depot(2)
        depot["tracks"][1]["routes"] = [{"exit": "E2", "through": []}]
        night = make_night({"а": "23:00"}, {"н1": "05:00"})
        night["runs"][0]["exits"] = ["E2"]
        self.assertEqual(plan(depot, night)["day"]["places"], {"П2": ["а"]})

    def test_parked_wagons_do_not_move_and_input_is_unchanged(self):
        depot = make_depot(2)
        night = make_night({"б": "23:10"}, {"н1": "05:00", "н2": "05:10"}, parked={"П1": ["а"]})
        before = copy.deepcopy(night)
        result = plan(depot, night)
        self.assert_clean(depot, result)
        self.assertEqual(result["day"]["places"]["П1"][0], "а")
        self.assertEqual(night, before)

    def test_parked_dead_end_order_is_kept(self):
        depot = make_depot(1, kind="dead_end")
        night = make_night({}, {}, parked={"П1": ["а", "б", "в"]})
        self.assertEqual(plan(depot, night)["day"]["places"]["П1"], ["а", "б", "в"])

    def test_unknown_arrival(self):
        night = make_night({"а": "23:00"}, {})
        night["arrivals"]["чужой"] = "23:05"
        with self.assertRaises(ValueError):
            plan(make_depot(), night)


class ByPosition(unittest.TestCase):
    def test_runs_follow_the_heads_of_tracks(self):
        # Что бы ни говорило расписание, выходы идут по порядку тех, кто стоит первым.
        night = make_night({}, {"н1": "05:00", "н2": "05:10", "н3": "05:20"},
                           parked={"П1": ["в", "а"], "П2": ["б"]})
        result = plan(make_depot(), night)
        self.assertEqual((result["blocked"], check(make_depot(), result["day"])), (0, []))

    def test_prefers_head_that_uncovers_the_needed_model(self):
        night = make_night({}, {"н1": "05:00", "н2": "05:10"}, models={"в": "Б", "н2": "Б"},
                           parked={"П1": ["а"], "П2": ["б", "в"]})
        places = night["parked"]
        self.assertEqual(runs_by_position(make_depot(), night, places), {"н1": "б", "н2": "в"})

    def test_pinned_wagon_is_not_given_away(self):
        night = make_night({}, {"н1": "05:00", "н2": "05:10"}, pinned={"н2": "а"},
                           parked={"П1": ["а"], "П2": ["б"]})
        self.assertEqual(runs_by_position(make_depot(), night, night["parked"]), {"н1": "б", "н2": "а"})


class Live(unittest.TestCase):
    def test_late_wagon_swaps_runs_instead_of_blocking(self):
        # По расписанию первым ждали «а», а подъехал «б»: ранний наряд переходит ему.
        depot = make_depot(1)
        night = make_night({"а": "23:00", "б": "23:10"}, {"н1": "05:00", "н2": "05:10"})
        self.assertEqual(plan(depot, night)["day"]["assign"], {"н1": "а", "н2": "б"})
        self.assertEqual(suggest(depot, night, "б")[0]["run"], "н1")

    def test_standing_positions_matter_more_than_timetable(self):
        # «а» по расписанию первый, но опоздал и стоит позади «б»: ранний наряд у «б».
        depot = make_depot(1)
        night = make_night({"а": "23:00", "б": "23:10"}, {"н1": "05:00", "н2": "05:10"},
                           parked={"П1": ["б", "а"]})
        result = plan(depot, night)
        self.assertEqual(result["day"]["assign"], {"н1": "б", "н2": "а"})
        self.assertEqual((result["blocked"], check(depot, result["day"])), (0, []))

    def test_standing_dead_end_order(self):
        # В тупике ближе к выезду заехавший последним, ранний наряд - ему.
        depot = make_depot(1, kind="dead_end")
        night = make_night({"а": "23:00", "б": "23:10"}, {"н1": "05:00", "н2": "05:10"},
                           parked={"П1": ["а", "б"]})
        result = plan(depot, night)
        self.assertEqual(result["day"]["assign"], {"н1": "а", "н2": "б"})
        self.assertEqual(result["blocked"], 0)

    def test_suggestion_avoids_blocking(self):
        depot = make_depot(2)
        night = make_night({"б": "23:10"}, {"н1": "05:00", "н2": "05:10"}, parked={"П1": ["а"]},
                           pinned={"н2": "а"})
        options = suggest(depot, night, "б")
        self.assertEqual([(o["track"], o["blocked"]) for o in options], [("П2", 0), ("П1", 1)])

    def test_full_track_is_not_offered(self):
        depot = make_depot(2, length=30)
        night = make_night({"б": "23:10"}, {"н1": "05:00"}, parked={"П1": ["а"]})
        self.assertEqual([o["track"] for o in suggest(depot, night, "б")], ["П2"])

    def test_already_parked_wagon_cannot_arrive_again(self):
        night = make_night({}, {}, parked={"П1": ["а"]})
        with self.assertRaises(KeyError):
            suggest(make_depot(), night, "а")


class Park8Night(unittest.TestCase):
    def test_training_night_is_placed_without_problems(self):
        depot, night = load("парк8.json"), load("учебная_ночь.json")
        result = plan(depot, night)
        self.assertEqual((result["unplaced"], result["no_wagon"], result["blocked"]), ([], [], 0))
        self.assertEqual(check(depot, result["day"]), [])

    def test_wagon_behind_pinned_late_one_gets_no_early_run_on_any_track(self):
        # Запасных вагонов хватает: вставшему за поздним закреплённым ранний выход не нужен.
        depot, night = load("парк8.json"), load("учебная_ночь.json")
        for track in ("Ю1", "Ю6", "З7"):
            night["parked"] = {track: ["Т-40", "Т-35"]}
            result = plan(depot, night, width=15)
            self.assertEqual((result["blocked"], result["no_wagon"]), (0, []), track)

    def test_same_answer_every_time(self):
        depot, night = load("парк8.json"), load("учебная_ночь.json")
        self.assertEqual(plan(depot, night), plan(depot, night))


if __name__ == "__main__":
    unittest.main()
