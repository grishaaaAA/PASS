import base64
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
        first = session.view()["start"]["rows"]
        session.shuffle()
        self.assertTrue(session.view()["shuffled"])
        self.assertNotEqual(session.view()["start"]["rows"], first)
        session.reset()
        self.assertEqual(session.view()["start"]["rows"], first)


class Arrange(unittest.TestCase):
    def test_text_round_trip_and_short_numbers(self):
        session = Session()
        text = session.view()["text"]
        moves = session.view()["summary"]["moves"]
        session.arrange(text)
        self.assertEqual(session.view()["summary"]["moves"], moves)
        self.assertTrue(session.view()["typed"])
        # номера без «Т-», без ведущего нуля и с латинской T тоже понимаются
        short = text.replace("Т-0", "").replace("Т-", "T-")
        session.arrange(short)
        self.assertEqual(session.view()["text"], text)

    def test_mistakes_are_explained(self):
        session = Session()
        text = session.view()["text"]
        lines = text.splitlines()
        with self.assertRaisesRegex(Refused, "нет пути"):
            session.arrange(text + "\nЮ99: ")
        with self.assertRaisesRegex(Refused, "уже стоит"):
            first = lines[0].split(":")[1].split(",")[0].strip()
            session.arrange(text + "\nП1: " + first)
        with self.assertRaisesRegex(Refused, "не указаны на путях"):
            session.arrange("\n".join(lines[1:]))
        with self.assertRaisesRegex(Refused, "путь: вагоны"):
            session.arrange("просто текст")
        self.assertEqual(session.view()["text"], text)       # при ошибке расстановка не меняется

    def test_moving_wagons_onto_one_track_reports_capacity(self):
        session = Session()
        everyone = ", ".join(w for row in session.view()["start"]["rows"].values() for w in row)
        with self.assertRaisesRegex(Refused, "не помещается"):
            session.arrange("Ю1: " + everyone)

    def test_plan_is_minimal_and_report_fields(self):
        view = Session().view()
        s = view["summary"]
        self.assertTrue(s["optimal"])
        self.assertEqual(s["moves"], s["lower"])
        self.assertEqual(view["start"]["blocked"], [step["wagon"] for step in view["steps"]])
        for step in view["steps"]:
            self.assertIn(step["from_side"], ("head", "tail"))
            self.assertIn(step["to_side"], ("head", "tail"))
        placed = sorted(w for row in view["final"].values() for w in row)
        self.assertEqual(placed, sorted(view["wagons"]))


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

    def test_design_system_files_are_served(self):
        page = self.request("/")[1].decode("utf-8")
        for name in ("ds/tokens.css", "ds/bundle.css", "ds/bundle.js", "ds/logo.svg", "ds/mark.svg"):
            self.assertIn(name, page)
            self.assertEqual(self.request("/" + name)[0], 200, name)
        for weight in ("Regular", "Medium", "Bold"):
            self.assertEqual(self.request(f"/ds/fonts/Ubuntu-{weight}.ttf")[0], 200)

    def test_page_has_no_gate_or_night_controls(self):
        page = self.request("/")[1].decode("utf-8")
        for gone in ("У ворот", "Куда ставить", "Ход ночи", "+10 по плану", "Пути списком", "outList", "С улицами",
                     "Учебный режим", "вымышлен", "Стоянки крупно", "Вся схема", "geo.source", "Случайная ночь",
                     "Сбросить", "Отчёт для печати", "Перестановки за ночь", "Расписание выпуска", "вагон у выезда",
                     "Минимум доказан", "по разу каждый", "Дальше", "Назад", "Скачать шаблон"):
            self.assertNotIn(gone, page)

    def test_geometry_has_all_parking_tracks(self):
        geo = json.loads(self.request("/geometry")[1])
        plan = json.loads(self.request("/api/plan")[1])
        ids = {t["id"] for t in plan["tracks"]}
        self.assertEqual(set(geo["tracks"]), ids)
        self.assertEqual(set(geo["exit_end"]), ids)
        for key in ("gate", "bounds", "background"):
            self.assertTrue(geo[key], key)
        for gone in ("streets", "buildings", "labels"):
            self.assertNotIn(gone, geo)            # схема без улиц и зданий
        # пути на схеме лежат почти горизонтально
        for name in ("Ю1", "Ю7", "З1", "З7"):
            p = geo["tracks"][name]
            dx, dy = abs(p[-1][0] - p[0][0]), abs(p[-1][1] - p[0][1])
            self.assertLess(dy, dx * 0.3, name)

    def test_trails_are_drawn_on_the_scheme(self):
        # путь манёвра должен начинаться и кончаться на путях схемы, а не в координатах карты
        geo = json.loads(self.request("/geometry")[1])
        plan = json.loads(self.request("/api/plan")[1])
        tracks = [p for line in geo["tracks"].values() for p in line] + [p for line in geo["background"] for p in line]
        for step in plan["steps"]:
            for line in step["trail"]:
                for x, y in (line[0], line[-1]):
                    nearest = min((x - p[0]) ** 2 + (y - p[1]) ** 2 for p in tracks)
                    self.assertLess(nearest, 1.0, step["title"])

    def test_post_needs_json_type_and_local_host(self):
        self.assertEqual(self.request("/api/reset", b"{}")[0], 403)
        headers = {"Content-Type": "application/json", "Host": "example.com"}
        self.assertEqual(self.request("/api/reset", b"{}", headers)[0], 403)

    def test_template_and_upload(self):
        status, body = self.request("/api/template")
        self.assertEqual(status, 200)
        text = body.decode("utf-8-sig")
        self.assertTrue(text.startswith("Путь;Позиция;Вагон"))
        headers = {"Content-Type": "application/json"}
        payload = json.dumps({"name": "r.csv", "data": base64.b64encode(text.encode()).decode()}).encode()
        status, body = self.request("/api/upload", payload, headers)
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["typed"])
        bad = json.dumps({"name": "r.xls", "data": base64.b64encode(b"x").decode()}).encode()
        status, body = self.request("/api/upload", bad, headers)
        self.assertEqual(status, 409)
        self.assertIn(".xls", json.loads(body)["error"])

    def test_errors_are_words(self):
        headers = {"Content-Type": "application/json"}
        status, body = self.request("/api/broken", json.dumps({"wagon": "нет"}).encode(), headers)
        self.assertEqual(status, 409)
        self.assertIn("Нет вагона", json.loads(body)["error"])
        self.assertEqual(self.request("/api/broken", b"{}", headers)[0], 400)


if __name__ == "__main__":
    unittest.main()
