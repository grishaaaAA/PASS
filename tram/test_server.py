import json
import threading
import unittest
import urllib.error
import urllib.request
from urllib.parse import quote
from http.server import ThreadingHTTPServer

import server
from server import Handler, Refused, Session


class Actions(unittest.TestCase):
    def test_plan_view(self):
        view = Session().view()
        self.assertEqual(len(view["tracks"]), 20)
        self.assertEqual(view["summary"]["moves"], len(view["steps"]))
        # шаги можно проиграть по порядку: каждый следующий снимок отличается одним вагоном
        rows = view["start"]["rows"]
        for step in view["steps"]:
            before = {w: t for t, r in rows.items() for w in r}
            after = {w: t for t, r in step["rows"].items() for w in r}
            self.assertEqual(set(before), set(after))
            self.assertEqual({w for w in after if after[w] != before[w]}, {step["wagon"]})
            rows = step["rows"]
        self.assertEqual(view["steps"][-1]["blocked"] if view["steps"] else view["start"]["blocked"], [])
        self.assertTrue(all(m["time"][0] != "0" and m["time"] < "9" for m in view["morning"]))
        geo = server.geometry()
        waiting = {track: list(wagons) for track, wagons in rows.items()}
        for departure in view["morning"]:
            self.assertTrue(departure["clean"])
            track = departure["track"]
            self.assertEqual(waiting[track].pop(0), departure["wagon"])
            start = geo["tracks"][track][0 if geo["exit_end"][track] == "start" else -1]
            trail = departure["trail"]
            if trail:
                self.assertEqual(trail[0][0], start)
                self.assertTrue(all(a[-1] == b[0] for a, b in zip(trail, trail[1:])))


    def test_broken_and_shuffle(self):
        session = Session()
        wagon = session.view()["morning"][0]["wagon"]
        session.toggle(wagon)
        self.assertFalse(session.view()["wagons"][wagon]["ok"])
        self.assertNotIn(wagon, [m["wagon"] for m in session.view()["morning"]])
        session.toggle(wagon)
        self.assertTrue(session.view()["wagons"][wagon]["ok"])
        original = next(w for w, v in session.view()["wagons"].items() if not v["can_toggle"])
        with self.assertRaises(Refused):
            session.toggle(original)
        with self.assertRaises(Refused):
            session.toggle("нет такого")
        initial = session.view()
        first = initial["start"]["rows"]
        session.shuffle()
        shuffled = session.view()
        self.assertTrue(shuffled["shuffled"])
        self.assertNotEqual(shuffled["start"]["rows"], first)
        self.assertNotEqual(shuffled["arrivals"], initial["arrivals"])
        self.assertEqual([item["time"] for item in shuffled["arrivals"]],
                         sorted(session.data["arrivals"].values()))
        arrival_index = {item["wagon"]: index for index, item in enumerate(shuffled["arrivals"])}
        self.assertEqual(set(arrival_index), set(shuffled["wagons"]))
        for wagons in shuffled["start"]["rows"].values():
            self.assertEqual(wagons, sorted(wagons, key=arrival_index.__getitem__))
        session.reset()
        self.assertEqual(session.view()["start"]["rows"], first)


class Http(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        server.setup()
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

    def test_pages_and_plan(self):
        for path in ("/", "/map.js", "/geometry", "/api/plan"):
            self.assertEqual(self.request(path)[0], 200, path)
        for path in ("/server.py", "/../server.py", "/ds/../server.py", "/" + quote("граф.json")):
            self.assertEqual(self.request(path)[0], 404, path)

    def test_shuffle_preview_keeps_current_plan_until_accepted(self):
        headers = {"Content-Type": "application/json"}
        initial = json.loads(self.request("/api/plan")[1])
        status, body = self.request("/api/shuffle/preview", b"{}", headers)
        self.assertEqual(status, 200)
        preview = json.loads(body)
        self.assertEqual(json.loads(self.request("/api/plan")[1]), initial)
        source = json.dumps({"source": preview["source"]}).encode()
        try:
            status, body = self.request("/api/shuffle", source, headers)
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body), preview["plan"])
            self.assertEqual(self.request("/api/shuffle", source, headers)[0], 409)
        finally:
            self.request("/api/reset", b"{}", headers)

    def test_design_system_files_are_served(self):
        page = self.request("/")[1].decode("utf-8")
        for name in ("ds/tokens.css", "ds/bundle.css", "ds/bundle.js", "ds/logo.svg", "ds/mark.svg"):
            self.assertIn(name, page)
            self.assertEqual(self.request("/" + name)[0], 200, name)
        for weight in ("Regular", "Medium", "Bold"):
            self.assertEqual(self.request(f"/ds/fonts/Ubuntu-{weight}.ttf")[0], 200)

    def test_page_has_no_gate_or_night_controls(self):
        page = self.request("/")[1].decode("utf-8")
        for gone in ("У ворот", "Куда ставить", "Ход ночи", "+10 по плану"):
            self.assertNotIn(gone, page)

    def test_geometry_has_all_parking_tracks(self):
        geo = json.loads(self.request("/geometry")[1])
        plan = json.loads(self.request("/api/plan")[1])
        ids = {t["id"] for t in plan["tracks"]}
        self.assertEqual(set(geo["tracks"]), ids)
        self.assertEqual(set(geo["exit_end"]), ids)
        for key in ("gate", "bounds", "background"):
            self.assertTrue(geo[key], key)
        self.assertNotIn("streets", geo)
        self.assertNotIn("buildings", geo)

    def test_post_needs_json_type_and_local_host(self):
        self.assertEqual(self.request("/api/reset", b"{}")[0], 403)
        headers = {"Content-Type": "application/json", "Host": "example.com"}
        self.assertEqual(self.request("/api/reset", b"{}", headers)[0], 403)

    def test_errors_are_words(self):
        headers = {"Content-Type": "application/json"}
        status, body = self.request("/api/broken", json.dumps({"wagon": "нет"}).encode(), headers)
        self.assertEqual(status, 409)
        self.assertIn("Нет вагона", json.loads(body)["error"])
        self.assertEqual(self.request("/api/broken", b"{}", headers)[0], 400)


if __name__ == "__main__":
    unittest.main()
