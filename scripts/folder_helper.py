#!/usr/bin/env python3
"""Opt-in loopback helper that opens published result folders in the desktop file manager.

Run this process as your desktop user, on the host (not in a container), with the
same per-session token configured in the application. It validates the browser
Origin and bearer token, asks the configured local app for the published result,
maps the returned mix UUID under the trusted host media root, rejects traversal
and symlinks, and invokes the opener with one validated absolute directory path.
"""
import argparse
import hmac
import http.server
import json
import os
import re
import stat
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

UUID_RE = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')
MIN_TOKEN_LENGTH = 16
MAX_BODY = 4096
LOOPBACK_HOSTS = {'127.0.0.1', 'localhost', '::1'}


class ConfigError(ValueError):
    """Invalid helper configuration."""


class LaunchError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def validate_app_origin(value):
    raw = (value or '').strip()
    if not raw:
        raise ConfigError('An app origin is required.')
    try:
        parsed = urllib.parse.urlsplit(raw)
        port = parsed.port
    except ValueError as error:
        raise ConfigError('Invalid app origin.') from error
    if parsed.scheme not in ('http', 'https'):
        raise ConfigError('App origin must use http or https.')
    if parsed.username is not None or parsed.password is not None:
        raise ConfigError('App origin may not include credentials.')
    if parsed.path not in ('', '/') or parsed.query or parsed.fragment:
        raise ConfigError('App origin must not include a path, query or fragment.')
    hostname = (parsed.hostname or '').lower()
    if hostname not in LOOPBACK_HOSTS:
        raise ConfigError('App origin must be a loopback address.')
    host = '[::1]' if hostname == '::1' else hostname
    netloc = host if port is None else f'{host}:{port}'
    return f'{parsed.scheme}://{netloc}'


def validate_token(value):
    token = (value or '').strip()
    if len(token) < MIN_TOKEN_LENGTH or any(character.isspace() for character in token):
        raise ConfigError('A per-session token of at least 16 non-whitespace characters is required.')
    return token


def validate_root(value):
    raw = Path(value or '')
    if not raw.is_absolute():
        raise ConfigError('Trusted root must be an absolute path.')
    try:
        if raw.is_symlink():
            raise ConfigError('Trusted root may not be a symbolic link.')
        resolved = raw.resolve(strict=True)
    except OSError as error:
        raise ConfigError('Trusted root must exist.') from error
    if not resolved.is_dir():
        raise ConfigError('Trusted root must be a directory.')
    return resolved


class FolderService:
    def __init__(self, root, app, token, opener='xdg-open'):
        self.root = validate_root(root)
        self.app = validate_app_origin(app)
        self.token = validate_token(token)
        if not isinstance(opener, str) or not opener.strip():
            raise ConfigError('An opener command is required.')
        self.opener = opener.strip()

    def fetch_folder_id(self, kind, id):
        url = f'{self.app}/api/local-folder/{kind}/{id}/'
        request = urllib.request.Request(url, headers={'Accept': 'application/json'})

        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, headers, newurl):
                return None

        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        try:
            with opener.open(request, timeout=5) as response:
                if response.status != 200:
                    raise LaunchError(502, 'Could not verify the result with the local app.')
                body = response.read(MAX_BODY + 1)
        except urllib.error.HTTPError as error:
            try:
                if error.code in (404, 409):
                    raise LaunchError(409, 'This result does not have a published local folder.')
                raise LaunchError(502, 'Could not verify the result with the local app.')
            finally:
                error.close()
        except LaunchError:
            raise
        except (urllib.error.URLError, OSError, TimeoutError):
            raise LaunchError(502, 'Could not reach the local app to verify the result.')
        if len(body) > MAX_BODY:
            raise LaunchError(502, 'The local app returned an invalid response.')
        try:
            payload = json.loads(body.decode('utf-8'))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise LaunchError(502, 'The local app returned an invalid response.')
        if not isinstance(payload, dict) or payload.get('available') is not True:
            raise LaunchError(409, 'This result does not have a published local folder.')
        folder = payload.get('folder')
        if not isinstance(folder, str):
            raise LaunchError(502, 'The local app returned an invalid response.')
        return folder

    def resolve_directory(self, folder, expected_id):
        if not isinstance(folder, str) or not UUID_RE.fullmatch(folder) or folder != expected_id:
            raise LaunchError(409, 'The result folder is invalid.')
        candidate = self.root / folder
        if candidate.parent != self.root:
            raise LaunchError(409, 'The result folder is invalid.')
        try:
            info = os.lstat(candidate)
        except OSError:
            raise LaunchError(409, 'The result folder is not available locally.')
        if stat.S_ISLNK(info.st_mode):
            raise LaunchError(409, 'The result folder may not be a symbolic link.')
        if not stat.S_ISDIR(info.st_mode):
            raise LaunchError(409, 'The result folder is not available locally.')
        try:
            resolved = candidate.resolve(strict=True)
        except OSError:
            raise LaunchError(409, 'The result folder is not available locally.')
        if resolved != candidate or resolved.parent != self.root:
            raise LaunchError(409, 'The result folder is invalid.')
        return candidate

    def open_directory(self, directory):
        try:
            process = subprocess.Popen(
                [self.opener, str(directory)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError:
            raise LaunchError(502, 'Could not launch the desktop file manager.')
        try:
            returncode = process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            # Some desktop file managers (notably Dolphin when xdg-open falls
            # back to its generic launcher) stay in the foreground after opening
            # a window. Treat a still-running opener as launched, not as failure.
            return str(directory)
        if returncode != 0:
            raise LaunchError(502, 'Could not launch the desktop file manager.')
        return str(directory)

    def open_result(self, kind, id):
        if kind not in ('static', 'dynamic'):
            raise LaunchError(400, 'Invalid result type.')
        if not isinstance(id, str) or not UUID_RE.fullmatch(id):
            raise LaunchError(400, 'Invalid result identifier.')
        folder = self.fetch_folder_id(kind, id)
        directory = self.resolve_directory(folder, id)
        return self.open_directory(directory)


def make_handler(service):
    class FolderRequestHandler(http.server.BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_message(self, format, *args):
            # Do not write request headers or identifiers to logs.
            return

        def origin_allowed(self):
            return self.headers.get('Origin') == service.app

        def send_json(self, status, payload, extra=None):
            body = json.dumps(payload).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Vary', 'Origin')
            if self.origin_allowed():
                self.send_header('Access-Control-Allow-Origin', service.app)
            for name, value in (extra or {}).items():
                self.send_header(name, value)
            self.end_headers()
            if self.command != 'HEAD':
                self.wfile.write(body)

        def do_OPTIONS(self):
            if not self.origin_allowed():
                self.send_json(403, {'error': 'Origin not allowed.'})
                return
            if self.path != '/open':
                self.send_json(404, {'error': 'Not found.'})
                return
            if self.headers.get('Access-Control-Request-Method') != 'POST':
                self.send_json(403, {'error': 'Method not allowed.'})
                return
            self.send_response(204)
            self.send_header('Content-Length', '0')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Access-Control-Allow-Origin', service.app)
            self.send_header('Access-Control-Allow-Methods', 'POST, OPTIONS')
            self.send_header('Access-Control-Allow-Headers', 'Authorization, Content-Type')
            self.send_header('Access-Control-Max-Age', '600')
            self.send_header('Vary', 'Origin')
            self.end_headers()

        def do_POST(self):
            if not self.origin_allowed():
                self.send_json(403, {'error': 'Origin not allowed.'})
                return
            if self.path != '/open':
                self.send_json(404, {'error': 'Not found.'})
                return
            authorization = self.headers.get('Authorization', '')
            if not hmac.compare_digest(authorization, f'Bearer {service.token}'):
                self.send_json(401, {'error': 'Authorization required.'})
                return
            content_type = self.headers.get('Content-Type', '').split(';', 1)[0].strip().lower()
            if content_type != 'application/json':
                self.send_json(415, {'error': 'Expected application/json.'})
                return
            length_header = self.headers.get('Content-Length')
            if length_header is None:
                self.send_json(411, {'error': 'Content length required.'})
                return
            try:
                length = int(length_header)
            except ValueError:
                self.send_json(400, {'error': 'Invalid content length.'})
                return
            if length < 0:
                self.send_json(400, {'error': 'Invalid content length.'})
                return
            if length > MAX_BODY:
                self.send_json(413, {'error': 'Request too large.'})
                return
            body = self.rfile.read(length)
            try:
                payload = json.loads(body.decode('utf-8'))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self.send_json(400, {'error': 'Invalid JSON body.'})
                return
            if not isinstance(payload, dict) or set(payload) != {'kind', 'id'}:
                self.send_json(400, {'error': 'Expected kind and id.'})
                return
            try:
                path = service.open_result(payload.get('kind'), payload.get('id'))
            except LaunchError as error:
                self.send_json(error.status, {'opened': False, 'error': error.message})
                return
            self.send_json(200, {'opened': True, 'path': path})

        def do_GET(self):
            self.send_json(405, {'error': 'Method not allowed.'}, {'Allow': 'POST, OPTIONS'})

    return FolderRequestHandler


class LoopbackServer(http.server.ThreadingHTTPServer):
    daemon_threads = True


def create_server(service, port=18765):
    return LoopbackServer(('127.0.0.1', int(port)), make_handler(service))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True, help='Trusted host path for the separate media directory')
    parser.add_argument('--app', required=True, help='Configured local app origin, e.g. http://127.0.0.1:18492')
    parser.add_argument('--token', default=os.getenv('LOCAL_FOLDER_TOKEN', ''),
                        help='Per-session token shared with the local app')
    parser.add_argument('--port', type=int, default=18765, help='Loopback port (default: 18765)')
    parser.add_argument('--opener', default='xdg-open', help='Desktop opener command (default: xdg-open)')
    args = parser.parse_args(argv)
    try:
        service = FolderService(args.root, args.app, args.token, args.opener)
    except ConfigError as error:
        parser.error(str(error))
    server = create_server(service, args.port)
    host, port = server.server_address
    print(f'Folder helper listening on http://{host}:{port}', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
