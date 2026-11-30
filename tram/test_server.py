import json
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

from server import Handler, Night, Refused, load


def new_night():
    return Night(load("парк8.json"), load("учебная_ночь.json"))


class Actions(unittest.TestCase):
    def test_park_and_undo(self):
        night = new_night()
        wagon = night.waiting()[0]
        night.park(wagon, "Ю3")
        self.assertEqual(night.night["parked"], {"Ю3": [wagon]})
        night.undo()
        self.assertEqual(night.night["parked"], {})
        with self.assertRaises(Refused):
            night.undo()

    def test_same_wagon_twice_and_unknown_track(self):
        night = new_night()
        wagon = night.waiting()[0]
        with self.assertRaises(Refused):
            night.park(wagon, "нет")
        night.park(wagon, "Ю1")
        with self.assertRaises(Refused):
            night.park(wagon, "Ю2")

    def test_full_track_is_refused_and_nothing_changes(self):
        night = new_night()
        with self.assertRaises(Refused):
            for wagon in night.waiting():
                night.park(wagon, "Ю1")
        view = night.view()
        track = view["tracks"][0]
        standing = [w for w in track["wagons"] if w["parked"]]
        used = sum(w["length_m"] for w in standing) + view["gap_m"] * (len(standing) - 1)
        self.assertLessEqual(used, track["length_m"])

    def test_whole_night_by_plan(self):
        night = new_night()
        night.park_by_plan(10)
        self.assertEqual(night.view()["parked"], 10)
        night.park_by_plan(1000)
        view = night.view()
        self.assertEqual((view["parked"], view["waiting"], view["blocked"], view["no_wagon"], view["problems"]),
                         (view["total"], [], 0, [], []))
        with self.assertRaises(Refused):
            night.park_by_plan(1)

    def test_front_wagon_failure_has_consequences(self):
        night = new_night()
        front = night.view()["tracks"][0]["wagons"][0]["id"]
        self.assertIn(front, [p["wagon"] for p in night.failed(front)])


class Http(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Handler.night = new_night()
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def request(self, path, body=None, headers=None):
        req = urllib.request.Request(self.url + path, data=body, headers=headers or {})
        try:
            with urllib.request.urlopen(req) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.read()

    def test_pages_and_state(self):
        for path in ("/", "/geometry", "/api/state"):
            self.assertEqual(self.request(path)[0], 200, path)
        self.assertEqual(self.request("/server.py")[0], 404)
        self.assertEqual(self.request("/../server.py")[0], 404)

    def test_design_system_files_are_served(self):
        page = self.request("/")[1].decode("utf-8")
        for name in ("ds/tokens.css", "ds/bundle.css", "ds/bundle.js", "ds/logo.svg", "ds/mark.svg"):
            self.assertIn(name, page)
            self.assertEqual(self.request("/" + name)[0], 200, name)
        for weight in ("Regular", "Medium", "Bold"):
            self.assertEqual(self.request(f"/ds/fonts/Ubuntu-{weight}.ttf")[0], 200)
        self.assertEqual(self.request("/ds/../server.py")[0], 404)

    def test_map_script_and_geometry(self):
        self.assertIn("map.js", self.request("/")[1].decode("utf-8"))
        self.assertEqual(self.request("/map.js")[0], 200)
        geo = json.loads(self.request("/geometry")[1])
        ids = {t["id"] for t in load("парк8.json")["tracks"]}
        self.assertEqual(set(geo["tracks"]), ids)
        self.assertEqual(set(geo["exit_end"]), ids)
        for key in ("streets", "buildings", "labels", "line", "gate", "area"):
            self.assertTrue(geo[key], key)
        self.assertIn("проспект Стачек", [label["name"] for label in geo["labels"]])
        # выезд - на том конце пути, что ближе к стрелке движения: открытые на восточном, через здание на западном
        for track, points in geo["tracks"].items():
            way_out, way_in = (points[-1], points[0]) if geo["exit_end"][track] == "end" else (points[0], points[-1])
            check_east = track.startswith("Ю")
            self.assertEqual(way_out[0] > way_in[0], check_east, track)

    def test_post_needs_json_type_and_local_host(self):
        self.assertEqual(self.request("/api/reset", b"{}")[0], 403)
        headers = {"Content-Type": "application/json", "Host": "example.com"}
        self.assertEqual(self.request("/api/reset", b"{}", headers)[0], 403)

    def test_errors_are_words(self):
        headers = {"Content-Type": "application/json"}
        status, body = self.request("/api/park", json.dumps({"wagon": "нет", "track": "Ю1"}).encode(), headers)
        self.assertEqual(status, 409)
        self.assertIn("нет в заезде", json.loads(body)["error"])
        self.assertEqual(self.request("/api/park", b"{}", headers)[0], 400)


if __name__ == "__main__":
    unittest.main()
