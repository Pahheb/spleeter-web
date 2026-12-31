"""Opt-in desktop bridge for a single loopback Spleeter Web installation."""
import argparse
import contextlib
import hmac
from http import client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import threading
import uuid
import webbrowser

LOOPBACK = '127.0.0.1'
ORIGIN = re.compile(r'http://127\.0\.0\.1:([1-9][0-9]{0,4})')
LIMIT = 8192


class InvalidResult(Exception):
    pass


def app_port(origin):
    match = ORIGIN.fullmatch(origin)
    if not match or int(match[1]) > 65535:
        raise ValueError('Use the explicit loopback app origin, such as http://127.0.0.1:18492.')
    return int(match[1])


def safe_component(value, *, directory=False):
    return (isinstance(value, str) and value not in ('', '.', '..')
            and '/' not in value and '\\' not in value
            and not any(ord(char) < 32 or ord(char) == 127 for char in value)
            and (not directory or not value.startswith('.')))


@contextlib.contextmanager
def directories(parts):
    flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_RDONLY
    fd = os.open('/', flags)
    try:
        for part in parts:
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
            info = os.fstat(fd)
            writable = info.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
            if info.st_uid not in (0, os.getuid()) or (writable and not info.st_mode & stat.S_ISVTX):
                raise InvalidResult('The separation folder is outside a trusted local directory.')
        yield fd
    finally:
        os.close(fd)


def resolve_folder(root, result, opener=None):
    if not isinstance(result, dict):
        raise InvalidResult('Invalid result metadata.')
    relative = result.get('directory')
    files = result.get('files')
    if (not isinstance(relative, list) or not relative
            or not all(safe_component(part, directory=True) for part in relative)
            or not isinstance(files, list) or not files or not all(safe_component(name) for name in files)):
        raise InvalidResult('Invalid result metadata.')
    if not root.is_absolute() or '..' in root.parts or root.name != 'separate':
        raise InvalidResult('Configure the absolute host separation root.')
    target = root.joinpath(*relative)
    try:
        with directories(target.parts[1:]) as fd:
            folder_info = os.fstat(fd)
            if folder_info.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
                raise InvalidResult('The result directory is writable by other users.')
            for name in files:
                info = os.stat(name, dir_fd=fd, follow_symlinks=False)
                if not stat.S_ISREG(info.st_mode):
                    raise InvalidResult('A published result is not a regular file.')
            opened = opener(str(target)) if opener else None
    except OSError as exc:
        raise InvalidResult('The result folder or its published files are unavailable on this host.') from exc
    return str(target), opened


def open_desktop(path):
    try:
        proc = subprocess.Popen(['/usr/bin/xdg-open', path],
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            return proc.wait(timeout=0.25) == 0
        except subprocess.TimeoutExpired:
            threading.Thread(target=proc.wait, daemon=True).start()
            return True
    except OSError:
        return False


class FolderBridge(ThreadingHTTPServer):
    def __init__(self, origin, root, port=0, opener=open_desktop):
        self.upstream = app_port(origin)
        self.origin = origin
        self.root = root
        self.token = secrets.token_urlsafe(32)
        self.opener = opener
        super().__init__((LOOPBACK, port), FolderRequest)
        self.host = f'{LOOPBACK}:{self.server_port}'

    def result(self, kind, mix_id, action):
        connection = client.HTTPConnection(LOOPBACK, self.upstream, timeout=4)
        try:
            connection.request('GET', f'/api/mix/{kind}/{mix_id}/folder/')
            response = connection.getresponse()
            body = response.read(LIMIT + 1)
            if response.status != 200 or len(body) > LIMIT:
                raise InvalidResult('No published local result folder.')
            metadata = json.loads(body)
        except (OSError, ValueError, client.HTTPException) as exc:
            raise InvalidResult('Could not read the result from the local application.') from exc
        finally:
            connection.close()
        return resolve_folder(self.root, metadata, self.opener if action == 'open' else None)


class FolderRequest(BaseHTTPRequestHandler):
    def log_message(self, _format, *_args):
        # Local results and session details need not appear in access logs.
        pass

    def trusted_origin(self):
        return (self.path == '/result' and self.client_address[0] == LOOPBACK
                and self.headers.get_all('Host') == [self.server.host]
                and self.headers.get_all('Origin') == [self.server.origin])

    def reply(self, status, data=None, *, cors=False):
        self.send_response(status)
        self.send_header('Cache-Control', 'no-store')
        if cors:
            self.send_header('Access-Control-Allow-Origin', self.server.origin)
            self.send_header('Vary', 'Origin')
            self.send_header('Access-Control-Allow-Methods', 'POST')
            self.send_header('Access-Control-Allow-Headers', 'authorization, content-type')
        if data is not None:
            payload = json.dumps(data).encode()
            self.send_header('Content-Type', 'application/json')
        else:
            payload = b''
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        if payload:
            self.wfile.write(payload)

    def do_OPTIONS(self):
        valid = self.trusted_origin() and self.headers.get('Access-Control-Request-Method') == 'POST'
        self.reply(204 if valid else 403, cors=valid)

    def do_POST(self):
        if not self.trusted_origin():
            return self.reply(403)
        proof = self.headers.get_all('Authorization') or []
        if len(proof) != 1 or not hmac.compare_digest(
                proof[0].encode(), ('Bearer ' + self.server.token).encode()):
            return self.reply(401, {'error': 'The local folder session expired.'}, cors=True)
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if not 0 < size <= LIMIT or self.headers.get_content_type() != 'application/json':
                raise ValueError
            self.connection.settimeout(4)
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict) or set(data) != {'kind', 'id', 'action'}:
                raise ValueError
            kind, mix_id, action = data['kind'], data['id'], data['action']
            if (kind not in ('static', 'dynamic') or action not in ('open', 'copy')
                    or not isinstance(mix_id, str) or str(uuid.UUID(mix_id)) != mix_id):
                raise ValueError
        except (ValueError, OSError):
            return self.reply(400, {'error': 'Invalid folder request.'}, cors=True)
        try:
            path, opened = self.server.result(kind, mix_id, action)
        except InvalidResult as exc:
            return self.reply(404, {'error': str(exc)}, cors=True)
        return self.reply(200, {'path': path, 'opened': opened}, cors=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app-origin', required=True)
    parser.add_argument('--separation-root', required=True, type=Path)
    args = parser.parse_args()
    if os.getuid() == 0:
        parser.error('Run the folder helper as your desktop user.')
    try:
        if (not args.separation_root.is_absolute() or '..' in args.separation_root.parts
                or args.separation_root.name != 'separate'):
            raise ValueError('Configure the absolute host separation root.')
        with directories(args.separation_root.parts[1:]):
            pass
        server = FolderBridge(args.app_origin, args.separation_root)
    except (ValueError, InvalidResult, OSError) as exc:
        parser.error(str(exc))
    with server:
        fragment = f'local-folders={server.server_port}.{server.token}'
        if not webbrowser.open(f'{server.origin}/#{fragment}'):
            parser.error('Could not open the local app in the desktop browser.')
        print('Local folder helper is ready. Press Ctrl-C to stop.', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
