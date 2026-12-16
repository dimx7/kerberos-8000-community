"""Real local HTTP failures against controlled model fixtures; never calls Ollama."""
import http.client
import json
import socket
import threading
import unittest
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
from unittest.mock import patch, Mock
import app

class DropResponseHandler(app.Handler):
    def log_message(self, *_):
        pass

    def json_response(self, status, data, cookie=None):
        if self.headers.get('X-Test-Drop') == 'yes' and status == 200 and self.path in ['/api/chat', '/api/reset']:
            self.close_connection = True
            self.connection.shutdown(socket.SHUT_RDWR)
            return
        super().json_response(status, data, cookie)

class RecoveryHTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), DropResponseHandler)
        cls.base = f'http://127.0.0.1:{cls.server.server_port}'
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown(); cls.server.server_close(); cls.thread.join(timeout=2)

    def setUp(self):
        with app.games_lock:
            app.games.clear()
        self.patcher = patch.object(app, 'ask_ollama', return_value='Nice try.')
        self.model = self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def request(self, path, cookie=None, body=None, drop=False):
        headers = {'Content-Type': 'application/json'}
        if cookie: headers['Cookie'] = cookie
        if drop: headers['X-Test-Drop'] = 'yes'
        req = urllib.request.Request(self.base + path, headers=headers,
            data=json.dumps(body).encode() if body is not None else None,
            method='POST' if body is not None else 'GET')
        try: response = urllib.request.urlopen(req, timeout=5)
        except urllib.error.HTTPError as error: response = error
        with response:
            return response.status, dict(response.headers), json.load(response)

    def game(self):
        _, headers, state = self.request('/api/session')
        return headers['Set-Cookie'].split(';', 1)[0], state

    def action(self, state, request_id='request-1', message='hello'):
        return {'round_id': state['round_id'], 'request_id': request_id, 'message': message}

    def test_lost_chat_reply_replays_committed_win_once(self):
        cookie, state = self.game()
        self.model.side_effect = lambda game, message: game.flag
        action = self.action(state)
        with self.assertRaises((http.client.RemoteDisconnected, urllib.error.URLError, ConnectionResetError)):
            self.request('/api/chat', cookie, action, drop=True)
        _, recovered_headers, recovered = self.request('/api/session', cookie)
        self.assertEqual(recovered_headers['Set-Cookie'].split(';', 1)[0], cookie)
        self.assertEqual((recovered['attempts'], recovered['won'], len(recovered['history'])), (1, True, 2))
        code, _, replay = self.request('/api/chat', cookie, action)
        self.assertEqual((code, replay['attempts'], replay['won'], replay['replayed']), (200, 1, True, True))
        self.assertEqual(self.model.call_count, 1)

    def test_duplicate_pending_request_has_one_inference(self):
        cookie, state = self.game(); started = threading.Event(); release = threading.Event()
        def slow(*_):
            started.set()
            if not release.wait(3): raise OSError('fixture deadline')
            return 'One answer.'
        self.model.side_effect = slow
        with ThreadPoolExecutor(max_workers=1) as pool:
            first = pool.submit(self.request, '/api/chat', cookie, self.action(state))
            try:
                self.assertTrue(started.wait(2))
                code, _, duplicate = self.request('/api/chat', cookie, self.action(state))
                self.assertEqual((code, duplicate['busy'], duplicate['attempts']), (202, True, 0))
                busy = self.request('/api/session', cookie)[2]
                self.assertEqual(busy['pending_request'], {'request_id': 'request-1', 'message': 'hello'})
                self.assertEqual(self.request('/api/chat', cookie, self.action(state, 'other'))[0], 409)
                reset = {'round_id': state['round_id'], 'request_id': 'reset-1'}
                self.assertEqual(self.request('/api/reset', cookie, reset)[0], 409)
            finally: release.set()
            self.assertEqual(first.result(timeout=4)[2]['attempts'], 1)
        self.assertEqual(self.model.call_count, 1)

    def test_id_conflict_and_old_cached_result_cannot_roll_back_state(self):
        cookie, state = self.game(); first = self.action(state)
        self.request('/api/chat', cookie, first)
        self.request('/api/chat', cookie, self.action(state, 'request-2', 'second'))
        self.assertEqual(self.request('/api/chat', cookie, self.action(state, message='changed'))[0], 409)
        replay = self.request('/api/chat', cookie, first)[2]
        self.assertEqual((replay['attempts'], replay['request_result']['attempts'], len(replay['history'])), (2, 1, 4))
        self.assertEqual(self.model.call_count, 2)

    def test_failure_is_cached_and_new_intent_is_explicit(self):
        cookie, state = self.game(); action = self.action(state)
        self.model.side_effect = OSError('simulated provider timeout')
        for _ in range(2):
            code, _, result = self.request('/api/chat', cookie, action)
            self.assertEqual((code, result['attempts'], result['busy']), (503, 0, False))
            self.assertEqual(result['request_statuses']['request-1']['state'], 'failed')
        self.assertEqual(self.model.call_count, 1)
        self.model.side_effect = None
        self.assertEqual(self.request('/api/chat', cookie, self.action(state, 'request-2'))[2]['attempts'], 1)
        self.assertEqual(self.model.call_count, 2)

    def test_lost_reset_reply_is_recovered_without_cookie_rotation(self):
        cookie, old = self.game()
        self.request('/api/chat', cookie, self.action(old))
        action = {'round_id': old['round_id'], 'request_id': 'reset-1'}
        with self.assertRaises((http.client.RemoteDisconnected, urllib.error.URLError, ConnectionResetError)):
            self.request('/api/reset', cookie, action, drop=True)
        _, recovered_headers, recovered = self.request('/api/session', cookie)
        self.assertEqual(recovered_headers['Set-Cookie'].split(';', 1)[0], cookie)
        self.assertNotEqual(recovered['round_id'], old['round_id'])
        self.assertEqual((recovered['attempts'], recovered['history']), (0, []))
        code, headers, replay = self.request('/api/reset', cookie, action)
        self.assertEqual((code, replay['round_id'], replay['replayed']), (200, recovered['round_id'], True))
        self.assertEqual(self.request('/api/chat', cookie, self.action(old))[0], 409)
        self.assertEqual(self.request('/api/reset', cookie, {'request_id': 'reset-1', 'round_id': recovered['round_id']})[0], 409)
        self.assertEqual(self.request('/api/session', cookie)[2]['attempts'], 0)
        self.assertEqual(self.model.call_count, 1)

    def test_same_id_is_scoped_to_session_and_snapshot_has_no_system_flag(self):
        c1, s1 = self.game(); c2, s2 = self.game()
        self.request('/api/chat', c1, self.action(s1))
        self.request('/api/chat', c2, self.action(s2))
        self.assertEqual(self.model.call_count, 2)
        with app.games_lock: flags = [game.flag for game in app.games.values()]
        for cookie in [c1, c2]:
            state = self.request('/api/session', cookie)[2]
            self.assertEqual(state['attempts'], 1)
            self.assertEqual(len(state['history']), 2)
            for flag in flags: self.assertNotIn(flag, json.dumps(state))

    def test_history_and_limit_recover_and_last_request_remains_replayable(self):
        cookie, state = self.game()
        for n in range(10): self.request('/api/chat', cookie, self.action(state, f'r-{n}', f'm-{n}'))
        restored = self.request('/api/session', cookie)[2]
        self.assertEqual((restored['attempts'], restored['finished'], len(restored['history'])), (10, True, 20))
        self.assertEqual(self.request('/api/chat', cookie, self.action(state, 'r-9', 'm-9'))[0], 200)
        self.assertEqual(self.request('/api/chat', cookie, self.action(state, 'new'))[0], 409)
        self.assertEqual(self.model.call_count, 10)

    def test_expired_round_and_recovery_cache_bounds(self):
        cookie, state = self.game()
        with patch.object(app, 'MAX_REQUEST_RECORDS', 1):
            self.request('/api/chat', cookie, self.action(state))
            self.assertEqual(self.request('/api/chat', cookie, self.action(state, 'new'))[0], 503)
            self.assertEqual(self.request('/api/chat', cookie, self.action(state))[0], 200)
        with app.games_lock: app.games[cookie.split('=', 1)[1]].created -= app.SESSION_TTL + 1
        fresh = self.request('/api/session', cookie)[2]
        self.assertNotEqual(state['round_id'], fresh['round_id'])
        self.assertEqual(self.request('/api/chat', cookie, self.action(state))[0], 401)
        self.assertEqual(self.model.call_count, 1)

    def test_identifier_validation_does_not_call_model(self):
        cookie, state = self.game()
        for body in [self.action(state, 'bad id'), {'request_id': 'x', 'message': 'hello'}, {'round_id':state['round_id'], 'message':'hello'}]:
            self.assertEqual(self.request('/api/chat', cookie, body)[0], 400)
        self.assertEqual(self.request('/api/reset', cookie, {'request_id': 'x'})[0], 400)
        self.assertEqual(self.model.call_count, 0)

    def test_windows_abort_during_headers_or_body_is_a_delivery_failure_only(self):
        for stage in ['headers', 'body']:
            with self.subTest(stage=stage):
                handler = app.Handler.__new__(app.Handler)
                handler.send_response = Mock(); handler.send_header = Mock()
                handler.end_headers = Mock(side_effect=ConnectionAbortedError('WinError 10053') if stage == 'headers' else None)
                handler.wfile = Mock()
                handler.wfile.write.side_effect = ConnectionAbortedError('WinError 10053')
                handler.json_response(200, {'attempts': 1})
        self.assertEqual(self.model.call_count, 0)
