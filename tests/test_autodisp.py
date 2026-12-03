"""Страница выбора AUTODISP Bus / AUTODISP Tram (autodisp.py, hub/index.html)."""

import json
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer

import autodisp


class FakeApp:
    def __init__(self, key, port, state):
        self.key, self.port, self._state = key, port, state

    def state(self):
        return self._state


class HubTest(unittest.TestCase):
    def test_every_listed_file_exists(self):
        for path, file in autodisp.FILES.items():
            self.assertTrue(file.is_file(), path)

    def test_page_has_both_apps(self):
        html = autodisp.FILES["/"].read_text(encoding="utf-8")
        self.assertIn('data-app="bus"', html)
        self.assertIn('data-app="tram"', html)

    def test_status_and_files(self):
        apps = [FakeApp("bus", 9101, "ready"), FakeApp("tram", 9110, "starting")]
        server = ThreadingHTTPServer(("127.0.0.1", 0), autodisp.handler(apps))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            status = json.loads(urllib.request.urlopen(base + "/status").read())
            self.assertEqual(status, {"bus": {"port": 9101, "state": "ready"},
                                      "tram": {"port": 9110, "state": "starting"}})
            self.assertEqual(urllib.request.urlopen(base + "/ds/tokens.css").status, 200)
            with self.assertRaises(urllib.error.HTTPError):
                urllib.request.urlopen(base + "/../autodisp.py")
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
