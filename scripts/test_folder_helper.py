"""Security and stub-opener tests for the host-side folder helper."""
import http.server
import json
import os
import stat
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from scripts import folder_helper as fh


def request(opener, url, method='POST', headers=None, body=None):
    data = None
    if body is not None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode('utf-8')
    req = urllib.request.Request(url, data=data, method=method)
    for name, value in (headers or {}).items():
        if value is not None:
            req.add_header(name, value)
    try:
        with opener.open(req, timeout=5) as response:
            return response.status, dict(response.headers), response.read()
    except urllib.error.HTTPError as error:
        try:
            return error.code, dict(error.headers), error.read()
        finally:
            error.close()


class FolderHelperTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / 'separate'
        self.root.mkdir()
        self.app_origin = None
        self.app_state = {'status': 200, 'payload': {}, 'hits': []}
        state = self.app_state

        class AppHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def do_GET(self):
                state['hits'].append(self.path)
                body = json.dumps(state['payload']).encode('utf-8')
                self.send_response(state['status'])
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.app_server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), AppHandler)
        self.app_thread = threading.Thread(target=self.app_server.serve_forever, daemon=True)
        self.app_thread.start()
        self.addCleanup(self.app_server.server_close)
        self.addCleanup(self.app_server.shutdown)
        self.app_origin = f'http://127.0.0.1:{self.app_server.server_address[1]}'

        self.opener_log = self.base / 'opener.json'
        self.opener = self.base / 'stub-opener'
        self.opener.write_text(
            '#!/usr/bin/env python3\n'
            'import json, os, sys\n'
            'open(os.environ["STUB_OPENER_LOG"], "w").write(json.dumps(sys.argv[1:]))\n'
            'sys.exit(int(os.environ.get("STUB_OPENER_EXIT", "0")))\n'
        )
        self.opener.chmod(self.opener.stat().st_mode | stat.S_IXUSR)
        self.env = patch.dict(os.environ, {
            'STUB_OPENER_LOG': str(self.opener_log),
            'STUB_OPENER_EXIT': '0',
        })
        self.env.start()
        self.addCleanup(self.env.stop)

        self.service = fh.FolderService(str(self.root), self.app_origin, str(self.opener))
        self.pairing_code = self.service.pairing_code
        self.token = self.service.pair(self.pairing_code)
        self.helper_server = fh.create_server(self.service, 0)
        self.helper_thread = threading.Thread(target=self.helper_server.serve_forever, daemon=True)
        self.helper_thread.start()
        self.addCleanup(self.helper_server.server_close)
        self.addCleanup(self.helper_server.shutdown)
        self.helper_url = f'http://127.0.0.1:{self.helper_server.server_address[1]}/open'
        self.opener_http = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.valid_id = str(uuid4())
        (self.root / self.valid_id).mkdir()

    def app_payload(self, folder=None, available=True):
        folder_id = folder or self.valid_id
        self.app_state['payload'] = {
            'available': available,
            'folder': folder_id,
            'relative_path': f'separate/{folder_id}',
        }
        self.app_state['status'] = 200

    def call(self, method='POST', body=None, origin=None, token=None, headers=None, path='/open'):
        merged = {'Origin': self.app_origin if origin is None else origin}
        if method == 'POST':
            merged['Content-Type'] = 'application/json'
            if token is None:
                token = self.token
            if token is not False:
                merged['Authorization'] = f'Bearer {token}'
        merged.update(headers or {})
        url = f'http://127.0.0.1:{self.helper_server.server_address[1]}{path}'
        status, response_headers, raw = request(
            self.opener_http, url, method=method,
            headers={key: value for key, value in merged.items() if value is not None},
            body=body,
        )
        return status, response_headers, json.loads(raw.decode('utf-8')) if raw else None

    def assert_not_opened(self):
        self.assertFalse(self.opener_log.exists())

    def test_valid_request_opens_exact_absolute_directory_and_allows_preflight(self):
        self.app_payload()
        status, headers, payload = self.call(body={'kind': 'static', 'id': self.valid_id})
        self.assertEqual(status, 200, payload)
        self.assertTrue(payload['opened'])
        expected = str((self.root.resolve() / self.valid_id))
        self.assertNotIn('path', payload)
        self.assertEqual(json.loads(self.opener_log.read_text()), [expected])
        self.assertEqual(headers.get('Access-Control-Allow-Origin'), self.app_origin)
        self.assertEqual(self.app_state['hits'], [f'/api/local-folder/static/{self.valid_id}/'])

        status, _, path = self.call(body={'kind': 'static', 'id': self.valid_id}, path='/path')
        self.assertEqual(status, 200)
        self.assertEqual(path, {'available': True, 'path': expected})

        preflight = {
            'Origin': self.app_origin,
            'Access-Control-Request-Method': 'POST',
            'Access-Control-Request-Headers': 'authorization,content-type',
        }
        status, headers, payload = self.call(method='OPTIONS', headers=preflight)
        self.assertEqual(status, 204)
        self.assertEqual(headers.get('Access-Control-Allow-Origin'), self.app_origin)
        self.assertIn('POST', headers.get('Access-Control-Allow-Methods', ''))
        allow_headers = headers.get('Access-Control-Allow-Headers', '').lower()
        self.assertIn('authorization', allow_headers)
        self.assertIn('content-type', allow_headers)

    def test_dynamic_kind_is_accepted(self):
        self.app_payload()
        status, headers, payload = self.call(body={'kind': 'dynamic', 'id': self.valid_id})
        self.assertEqual(status, 200, payload)
        self.assertEqual(self.app_state['hits'], [f'/api/local-folder/dynamic/{self.valid_id}/'])
        self.assertEqual(json.loads(self.opener_log.read_text()), [str(self.root.resolve() / self.valid_id)])

    def test_rejects_missing_and_unauthorized_origin(self):
        self.app_payload()
        status, headers, payload = self.call(origin='http://evil.example')
        self.assertEqual(status, 403)
        self.assertNotIn('Access-Control-Allow-Origin', headers)
        self.assert_not_opened()
        status, headers, payload = self.call(origin=None, headers={'Origin': None})
        self.assertEqual(status, 403)
        self.assert_not_opened()
        status, headers, payload = self.call(
            method='OPTIONS', headers={'Origin': 'http://evil.example', 'Access-Control-Request-Method': 'POST'})
        self.assertEqual(status, 403)
        self.assertNotIn('Access-Control-Allow-Origin', headers)
        self.assertEqual(self.app_state['hits'], [])

    def test_rejects_missing_and_wrong_tokens(self):
        self.app_payload()
        status, headers, payload = self.call(token=False)
        self.assertEqual(status, 401)
        self.assertEqual(headers.get('Access-Control-Allow-Origin'), self.app_origin)
        status, _, _ = self.call(token='wrong-token-0123456789abcdef')
        self.assertEqual(status, 401)
        status, _, _ = self.call(headers={'Authorization': 'Basic abc'})
        self.assertEqual(status, 401)
        self.assert_not_opened()
        self.assertEqual(self.app_state['hits'], [])

    def test_rejects_malformed_identifiers_and_bodies(self):
        self.app_payload()
        bad_bodies = [
            b'{',
            {'kind': 'static'},
            {'kind': 'static', 'id': self.valid_id, 'extra': 1},
            {'kind': '../static', 'id': self.valid_id},
            {'kind': 'static', 'id': '../../etc/passwd'},
            {'kind': 'static', 'id': self.valid_id.upper()},
            {'kind': 'static', 'id': 123},
        ]
        for body in bad_bodies:
            status, _, payload = self.call(body=body)
            self.assertEqual(status, 400, (body, payload))
        self.assertEqual(self.call(body={'kind': 'static', 'id': self.valid_id},
                                   headers={'Content-Type': 'text/plain'})[0], 415)
        self.assertEqual(self.call(headers=None, body={'kind': 'static', 'id': self.valid_id},
                                   path='/other')[0], 404)
        self.assertEqual(self.call(method='GET')[0], 405)
        self.assert_not_opened()
        self.assertEqual(self.app_state['hits'], [])

    def test_rejects_traversal_response_corrupt_response_and_unpublished_result(self):
        self.app_payload(folder='../outside')
        status, headers, payload = self.call(body={'kind': 'static', 'id': self.valid_id})
        self.assertEqual(status, 502)
        self.assertFalse(payload['opened'])
        self.assert_not_opened()

        self.app_payload(folder=str(uuid4()))
        self.assertEqual(self.call(body={'kind': 'static', 'id': self.valid_id})[0], 502)
        self.assert_not_opened()

        self.app_state['status'] = 409
        self.app_state['payload'] = {'available': False, 'error': 'not published'}
        self.assertEqual(self.call(body={'kind': 'static', 'id': self.valid_id})[0], 409)
        self.assert_not_opened()

        self.app_state['status'] = 200
        self.app_state['payload'] = {'available': False}
        self.assertEqual(self.call(body={'kind': 'static', 'id': self.valid_id})[0], 409)
        self.assert_not_opened()

        self.app_state['status'] = 500
        self.app_state['payload'] = {}
        self.assertEqual(self.call(body={'kind': 'static', 'id': self.valid_id})[0], 502)
        self.assert_not_opened()

    def test_rejects_symlink_and_missing_folders(self):
        outside = self.base / 'outside'
        outside.mkdir()
        symlink_id = str(uuid4())
        os.symlink(outside, self.root / symlink_id, target_is_directory=True)
        self.app_payload(folder=symlink_id)
        status, _, payload = self.call(body={'kind': 'static', 'id': symlink_id})
        self.assertEqual(status, 409)
        self.assertFalse(payload['opened'])
        self.assert_not_opened()

        missing_id = str(uuid4())
        self.app_payload(folder=missing_id)
        status, _, payload = self.call(body={'kind': 'static', 'id': missing_id})
        self.assertEqual(status, 409)
        self.assert_not_opened()

    def test_opener_failure_reports_launch_error(self):
        self.app_payload()
        with patch.dict(os.environ, {'STUB_OPENER_EXIT': '1'}):
            status, headers, payload = self.call(body={'kind': 'static', 'id': self.valid_id})
        self.assertEqual(status, 502)
        self.assertFalse(payload['opened'])
        self.assertEqual(json.loads(self.opener_log.read_text()), [str(self.root.resolve() / self.valid_id)])

    def test_foreground_desktop_opener_that_stays_running_is_reported_as_launched(self):
        self.app_payload()
        foreground = self.base / 'foreground-opener'
        foreground.write_text(
            '#!/usr/bin/env python3\n'
            'import os, time\n'
            'open(os.environ["STUB_OPENER_LOG"], "w").write(str(os.getpid()))\n'
            'time.sleep(30)\n'
        )
        foreground.chmod(foreground.stat().st_mode | stat.S_IXUSR)
        service = fh.FolderService(str(self.root), self.app_origin, str(foreground))
        token = service.pair(service.pairing_code)
        server = fh.create_server(service, 0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = f'http://127.0.0.1:{server.server_address[1]}/open'
        try:
            status, _, raw = request(
                self.opener_http, url, headers={
                    'Origin': self.app_origin,
                    'Authorization': f'Bearer {token}',
                    'Content-Type': 'application/json',
                },
                body={'kind': 'static', 'id': self.valid_id},
            )
            self.assertEqual(status, 200, raw)
            payload = json.loads(raw)
            self.assertTrue(payload['opened'])
            pid = int(self.opener_log.read_text())
            try:
                os.kill(pid, 15)
            except ProcessLookupError:
                pass
        finally:
            # The foreground opener runs this extra process; terminate it even
            # if assertions fail.
            if self.opener_log.exists():
                try:
                    os.kill(int(self.opener_log.read_text()), 15)
                except (ProcessLookupError, ValueError):
                    pass

    def test_pairing_code_is_single_use_short_lived_and_not_an_app_response(self):
        clock = [10.0]
        service = fh.FolderService(str(self.root), self.app_origin, str(self.opener),
                                   clock=lambda: clock[0])
        server = fh.create_server(service, 0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = f'http://127.0.0.1:{server.server_address[1]}/pair'
        code = service.pairing_code
        status, headers, payload = request(self.opener_http, url, headers={
            'Origin': 'http://evil.example', 'Content-Type': 'application/json',
        }, body={'code': code})
        self.assertEqual(status, 403)
        self.assertNotIn(b'token', payload or b'')
        self.assertIsNone(service.token)

        status, headers, payload = request(self.opener_http, url, headers={
            'Origin': self.app_origin, 'Content-Type': 'application/json',
        }, body={'code': code})
        self.assertEqual(status, 200, payload)
        payload = json.loads(payload)
        self.assertTrue(payload['paired'])
        self.assertEqual(payload['expires_in'], fh.SESSION_TTL)
        self.assertEqual(headers.get('Cache-Control'), 'no-store')
        self.assertNotIn('path', payload)
        status, _, replay = request(self.opener_http, url, headers={
            'Origin': self.app_origin, 'Content-Type': 'application/json',
        }, body={'code': code})
        self.assertEqual(status, 401)
        replay = json.loads(replay)
        self.assertFalse(replay['paired'])

        expired = fh.FolderService(str(self.root), self.app_origin, str(self.opener),
                                   clock=lambda: clock[0])
        clock[0] += fh.PAIRING_TTL
        with self.assertRaises(fh.LaunchError):
            expired.pair(expired.pairing_code)

    def test_config_validation(self):
        self.assertEqual(fh.validate_app_origin('http://127.0.0.1:18492/'), 'http://127.0.0.1:18492')
        for bad in ('', 'http://example.com', 'http://127.0.0.1:18492/path',
                    'http://user@127.0.0.1:18492', 'ftp://127.0.0.1:1'):
            with self.assertRaises(fh.ConfigError):
                fh.validate_app_origin(bad)
        with self.assertRaises(fh.ConfigError):
            fh.validate_root('relative')
        with self.assertRaises(fh.ConfigError):
            fh.validate_root(str(self.base / 'absent'))
        link = self.base / 'root-link'
        os.symlink(self.root, link, target_is_directory=True)
        with self.assertRaises(fh.ConfigError):
            fh.validate_root(str(link))


if __name__ == '__main__':
    unittest.main()
