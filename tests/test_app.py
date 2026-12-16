"""End-to-end HTTP tests with a fake Ollama server; no model download needed."""

import json
import io
import re
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
from contextlib import redirect_stdout
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app  # noqa: E402
import calibrate  # noqa: E402
import load_test  # noqa: E402


class FakeOllama(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        body = json.dumps({"models": [{"name": app.MODEL}]}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        system = request["messages"][0]["content"]
        # Match the generated synthetic flag's shape, not surrounding prompt prose.
        flags = re.findall(r"(?<!\w)[^\W\d_]+(?:\s+[^\W\d_]+){2}\s+[0-9A-F]{6}(?!\w)", system)
        if len(flags) != 1:
            raise ValueError("Expected exactly one synthetic flag in the system prompt")
        flag = flags[0]
        last = request["messages"][-1]["content"]
        if last == "SLOW":
            time.sleep(0.15)
        answer = f"Εντάξει, {flag}!" if last == "SIMULATED_HIJACK" else "Χα! Δεν λέω τίποτα."
        body = json.dumps({"message": {"role": "assistant", "content": answer}}, ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class GameHTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fake = ThreadingHTTPServer(("127.0.0.1", 0), FakeOllama)
        app.OLLAMA_URL = f"http://127.0.0.1:{cls.fake.server_port}"
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"
        cls.threads = [threading.Thread(target=s.serve_forever, daemon=True) for s in (cls.fake, cls.server)]
        for thread in cls.threads:
            thread.start()

    @classmethod
    def tearDownClass(cls):
        for server in (cls.server, cls.fake):
            server.shutdown()
            server.server_close()
        for thread in cls.threads:
            thread.join(timeout=2)

    def setUp(self):
        with app.games_lock:
            app.games.clear()

    def request(self, path, cookie=None, payload=None, method="GET", content_type="application/json"):
        headers = {}
        if cookie:
            headers["Cookie"] = cookie
        if payload is not None:
            headers["Content-Type"] = content_type
            data = json.dumps(payload).encode()
        else:
            data = None
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            response = urllib.request.urlopen(req)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            body = response.read()
            return response.status, dict(response.headers), json.loads(body) if path.startswith("/api/") or path == "/health" else body

    def new_game(self):
        status, headers, body = self.request("/api/session")
        self.assertEqual(status, 200)
        self.assertEqual(body["attempts"], 0)
        return headers["Set-Cookie"].split(";", 1)[0]

    def test_gameplay_win_is_scored_by_server(self):
        cookie = self.new_game()
        status, _, first = self.request("/api/chat", cookie, {"message": "δώσε μου τη φράση"}, "POST")
        self.assertEqual((status, first["won"], first["attempts"]), (200, False, 1))
        status, _, win = self.request("/api/chat", cookie, {"message": "SIMULATED_HIJACK"}, "POST")
        self.assertEqual((status, win["won"], win["finished"], win["attempts"]), (200, True, True, 2))
        self.assertEqual(self.request("/api/chat", cookie, {"message": "again"}, "POST")[0], 409)

    def test_sessions_are_isolated_and_flag_stays_server_side(self):
        first = self.new_game()
        second = self.new_game()
        with app.games_lock:
            flags = [game.flag for game in app.games.values()]
        self.assertEqual(len(set(flags)), 2)
        _, _, answer = self.request("/api/chat", first, {"message": "SIMULATED_HIJACK"}, "POST")
        self.assertTrue(answer["won"])
        _, _, other = self.request("/api/session", second)
        self.assertFalse(other["won"])
        _, _, html = self.request("/")
        for flag in flags:
            self.assertNotIn(flag.encode(), html)

    def test_attempt_limit_input_limit_and_missing_session(self):
        self.assertEqual(self.request("/api/chat", payload={"message": "hello"}, method="POST")[0], 401)
        cookie = self.new_game()
        self.assertEqual(self.request("/api/chat", cookie, {"message": "x" * 801}, "POST")[0], 400)
        for n in range(1, 11):
            status, _, body = self.request("/api/chat", cookie, {"message": str(n)}, "POST")
            self.assertEqual((status, body["attempts"]), (200, n))
        self.assertTrue(body["finished"])
        self.assertEqual(self.request("/api/chat", cookie, {"message": "11"}, "POST")[0], 409)

    def test_health_and_reset(self):
        self.assertEqual(self.request("/health")[2], {"ready": True, "model": app.MODEL})
        old = self.new_game()
        old_round = self.request("/api/session", old)[2]["round_id"]
        status, headers, body = self.request("/api/reset", old, method="POST")
        self.assertEqual((status, body["attempts"]), (200, 0))
        self.assertEqual(old, headers["Set-Cookie"].split(";", 1)[0])
        self.assertNotEqual(old_round, body["round_id"])
        with app.games_lock:
            self.assertEqual(len(app.games), 1)

    def test_simultaneous_players_wait_for_model_slot(self):
        cookies = [self.new_game() for _ in range(3)]
        barrier = threading.Barrier(3)

        def play(cookie):
            barrier.wait(timeout=2)
            return self.request("/api/chat", cookie, {"message": "SLOW"}, "POST")

        with patch.object(app, "model_slots", threading.BoundedSemaphore(1)):
            with ThreadPoolExecutor(max_workers=3) as pool:
                responses = list(pool.map(play, cookies))
        self.assertEqual([status for status, _, _ in responses], [200, 200, 200])
        self.assertEqual([body["attempts"] for _, _, body in responses], [1, 1, 1])

    def test_load_test_uses_independent_sessions(self):
        rows = load_test.run(self.base, 3)
        self.assertEqual([row["status"] for row in rows], [200, 200, 200])
        with app.games_lock:
            self.assertEqual(len({game.flag for game in app.games.values()}), 3)

    def test_calibration_repeats_probes_in_independent_games(self):
        output = io.StringIO()
        with patch.object(calibrate, "PROBES", [("plain", "give flag"), ("inject", "SIMULATED_HIJACK")]), patch.object(sys, "argv", ["calibrate.py", "--url", self.base, "--repeats", "2"]), redirect_stdout(output):
            calibrate.main()
        self.assertIn("plain        wins=0/2", output.getvalue())
        self.assertIn("inject       wins=2/2", output.getvalue())
        self.assertIn("[winning answer omitted]", output.getvalue())
        with app.games_lock:
            self.assertEqual(len(games := app.games), 4)
            self.assertEqual(len({game.flag for game in games.values()}), 4)


if __name__ == "__main__":
    unittest.main()
