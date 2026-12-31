import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import uuid

from django.test import SimpleTestCase, TestCase

from .models import DynamicMix, DynamicMixStem, SourceFile, SourceTrack, StaticMix, TaskStatus
from scripts.open_result_folder import FolderBridge, InvalidResult, resolve_folder


class ResultMetadataTests(TestCase):
    def setUp(self):
        self.track = SourceTrack.objects.create(source_file=SourceFile.objects.create())

    def test_exact_metadata_and_no_absolute_path(self):
        mix = StaticMix.objects.create(source_track=self.track, status=TaskStatus.DONE,
                                       vocals=True, drums=False, bass=False, other=False,
                                       file='separate/imported/output.wav')
        url = f'/api/mix/static/{mix.pk}/folder/'
        self.assertEqual(self.client.get(url).json(), {'directory': ['imported'], 'files': ['output.wav']})
        with self.settings(DEFAULT_FILE_STORAGE='api.storage.S3Boto3Storage'):
            self.assertEqual(self.client.get(url).status_code, 404)
        for name in ('separate/output.wav', 'separate/sub/../output.wav', 'separate/.stage/output.wav',
                     '/separate/sub/output.wav', 'uploads/sub/output.wav', 'separate/sub\\x/output.wav'):
            mix.file = name
            mix.save()
            self.assertEqual(self.client.get(url).status_code, 404)

    def test_dynamic_stems_agree_on_one_published_directory(self):
        mix = DynamicMix.objects.create(source_track=self.track, status=TaskStatus.QUEUED, separator='deformer',
                                        separator_args={'mode': 12})
        url = f'/api/mix/dynamic/{mix.pk}/folder/'
        self.assertEqual(self.client.get(url).status_code, 404)
        mix.status = TaskStatus.DONE
        for part in mix.parts():
            name = 'separate/recorded-elsewhere/' + part + '.wav'
            if hasattr(mix, part + '_file'):
                setattr(mix, part + '_file', name)
            else:
                DynamicMixStem.objects.create(mix=mix, name=part, file=name)
        mix.save()
        self.assertEqual(self.client.get(url).json()['directory'], ['recorded-elsewhere'])
        mix.vocals_file = 'separate/unrelated/vocals.wav'
        mix.save()
        self.assertEqual(self.client.get(url).status_code, 404)


class FolderBridgeTests(SimpleTestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'separate'
        self.target = self.root / 'actual result'
        self.target.mkdir(parents=True)
        self.file = self.target / 'stem.wav'
        self.file.touch()
        self.result = {'directory': [self.target.name], 'files': ['stem.wav']}

    def test_traversal_symlinks_root_and_command_characters(self):
        for relative in ([], ['..'], ['/'], ['a/b'], ['a\\b'], ['.hidden']):
            with self.assertRaises(InvalidResult):
                resolve_folder(self.root, {**self.result, 'directory': relative})
        (self.root / 'linked').symlink_to(self.target, target_is_directory=True)
        with self.assertRaises(InvalidResult):
            resolve_folder(self.root, {**self.result, 'directory': ['linked']})
        self.file.unlink()
        self.file.symlink_to('/etc/passwd')
        with self.assertRaises(InvalidResult):
            resolve_folder(self.root, self.result)
        name = 'result;echo hello'
        target = self.root / name
        target.mkdir()
        (target / 'stem.wav').touch()
        seen = []
        path, opened = resolve_folder(self.root, {**self.result, 'directory': [name]}, seen.append)
        self.assertEqual(seen, [str(target)])
        self.assertEqual(path, str(target))
        self.assertIsNone(opened)

    def run_server(self, server):
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def test_bridge_requires_origin_host_and_current_token(self):
        result = self.result
        seen = []
        mix_id = str(uuid.uuid4())

        class Upstream(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                code = 200 if self.path == f'/api/mix/static/{mix_id}/folder/' else 404
                self.send_response(code)
                self.end_headers()
                self.wfile.write(json.dumps(result).encode())

        upstream = ThreadingHTTPServer(('127.0.0.1', 0), Upstream)
        self.run_server(upstream)
        origin = f'http://127.0.0.1:{upstream.server_port}'
        bridge = FolderBridge(origin, self.root, opener=lambda path: seen.append(path) or True)
        self.run_server(bridge)

        def post(data=None, **headers):
            connection = http.client.HTTPConnection('127.0.0.1', bridge.server_port, timeout=5)
            try:
                connection.request('POST', '/result', json.dumps(data if data is not None else {
                    'id': mix_id, 'kind': 'static', 'action': 'open',
                }), headers={'Content-Type': 'application/json', 'Origin': origin,
                            'Authorization': 'Bearer ' + bridge.token, **headers})
                response = connection.getresponse()
                body = response.read()
                return response.status, json.loads(body) if body else {}
            finally:
                connection.close()

        self.assertEqual(post(Origin='https://example.test')[0], 403)
        self.assertEqual(post(Host='example.test')[0], 403)
        self.assertEqual(post(Authorization='Bearer invalid')[0], 401)
        self.assertEqual(post({'id': '../unsafe', 'kind': 'static', 'action': 'open'})[0], 400)
        self.assertEqual(post({'id': str(uuid.uuid4()), 'kind': 'static', 'action': 'open'})[0], 404)
        self.assertEqual(seen, [])
        self.assertEqual(post({'id': mix_id, 'kind': 'static', 'action': 'copy'}),
                         (200, {'path': str(self.target), 'opened': None}))
        self.assertEqual(seen, [])
        self.assertEqual(post(), (200, {'path': str(self.target), 'opened': True}))
        self.assertEqual(seen, [str(self.target)])
