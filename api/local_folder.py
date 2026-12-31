"""Eligibility and host-path mapping for opening published result folders."""
import os
import stat
import urllib.parse
from pathlib import Path, PurePosixPath

from django.conf import settings

from .models import TaskStatus
from .recovery import storage_is_local

LOCAL_FOLDER_CONFIG_ENV = (
    'LOCAL_FOLDER_HELPER_URL',
    'LOCAL_FOLDER_TOKEN',
    'LOCAL_FOLDER_HOST_ROOT',
)
MIN_TOKEN_LENGTH = 16


class Ineligible(Exception):
    """The mix does not have a safe published local folder."""


def _clean_env(name):
    value = os.getenv(name, '').strip()
    return value or None


def _is_loopback_helper_url(value):
    try:
        parsed = urllib.parse.urlsplit(value)
    except ValueError:
        return False
    if parsed.scheme != 'http' or not parsed.netloc:
        return False
    if parsed.username is not None or parsed.password is not None:
        return False
    if parsed.path not in ('', '/') or parsed.query or parsed.fragment:
        return False
    if parsed.hostname not in ('127.0.0.1', 'localhost'):
        return False
    try:
        if parsed.port is None:
            return False
        parsed.port
    except ValueError:
        return False
    return True


def local_folder_config():
    """Return the opt-in helper configuration, or None when unavailable."""
    if not storage_is_local():
        return None
    helper_url = _clean_env('LOCAL_FOLDER_HELPER_URL')
    token = _clean_env('LOCAL_FOLDER_TOKEN')
    host_root = _clean_env('LOCAL_FOLDER_HOST_ROOT')
    if not helper_url or not token or not host_root:
        return None
    if not _is_loopback_helper_url(helper_url):
        return None
    normalized_helper = helper_url.rstrip('/')
    if not normalized_helper or not _is_loopback_helper_url(normalized_helper):
        return None
    if len(token) < MIN_TOKEN_LENGTH or any(character.isspace() for character in token):
        return None
    root = Path(host_root)
    if not root.is_absolute() or '..' in root.parts:
        return None
    return {
        'helper_url': normalized_helper,
        'token': token,
        'root': str(root),
    }


def _media_prefix():
    separate = Path(settings.SEPARATE_DIR)
    if separate.is_absolute() or '..' in separate.parts:
        raise Ineligible('Invalid published folder configuration.')
    return Path(*separate.parts)


def _storage_outputs(mix, kind):
    if kind == 'static':
        return [mix.file] if mix.file else []
    if kind == 'dynamic':
        return list(mix.stem_files().values())
    raise Ineligible('Unsupported result type.')


def _ensure_regular_without_symlinks(path, base=None):
    """Verify an existing regular file and reject symlinks along the relative path."""
    try:
        info = path.lstat()
    except OSError:
        raise Ineligible('A result file is missing.')
    if stat.S_ISLNK(info.st_mode):
        raise Ineligible('Result files may not be symbolic links.')
    if not stat.S_ISREG(info.st_mode):
        raise Ineligible('A result file is missing.')
    if base is not None:
        try:
            relative = path.relative_to(base)
        except ValueError:
            raise Ineligible('Result file is outside the media directory.')
        current = base
        for part in relative.parts:
            current = current / part
            try:
                component = current.lstat()
            except OSError:
                raise Ineligible('A result file is missing.')
            if stat.S_ISLNK(component.st_mode):
                raise Ineligible('Result files may not use symbolic links.')


def resolve_published_folder(mix, kind):
    """Return the relative published folder path for a completed local mix."""
    if not storage_is_local():
        raise Ineligible('Local media storage is required.')
    if mix.status != TaskStatus.DONE:
        raise Ineligible('The result has not been published yet.')
    outputs = _storage_outputs(mix, kind)
    if not outputs:
        raise Ineligible('The result has no published outputs.')

    expected_parent = _media_prefix() / str(mix.id)
    media_root = Path(settings.MEDIA_ROOT)
    try:
        media_base = media_root.resolve(strict=True)
    except OSError:
        raise Ineligible('The media directory is unavailable.')

    for field in outputs:
        name = getattr(field, 'name', '') or ''
        if not name or '\\' in name:
            raise Ineligible('A result file has an invalid path.')
        relative = PurePosixPath(name)
        if relative.is_absolute() or '..' in relative.parts or '.' in relative.parts:
            raise Ineligible('A result file has an invalid path.')
        if relative.parent != PurePosixPath(*expected_parent.parts):
            raise Ineligible('Result outputs are not all in the published folder.')
        try:
            physical = Path(field.path)
        except (AttributeError, NotImplementedError, ValueError):
            raise Ineligible('Local media storage is required.')
        try:
            physical.relative_to(media_root)
        except ValueError:
            # FileSystemStorage.path can be absolute when MEDIA_ROOT is absolute.
            try:
                physical.relative_to(media_base)
            except ValueError:
                raise Ineligible('Result file is outside the media directory.')
        _ensure_regular_without_symlinks(physical, media_base)

    return expected_parent


def folder_info(mix, kind, config=None):
    """Build the eligibility response for a published mix."""
    active = config or local_folder_config()
    if not active:
        raise Ineligible('Local folder actions are not configured.')
    relative = resolve_published_folder(mix, kind)
    host_path = Path(active['root']) / str(mix.id)
    return {
        'available': True,
        'folder': str(mix.id),
        'relative_path': relative.as_posix(),
        'path': str(host_path),
    }
