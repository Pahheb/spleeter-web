"""A fresh interpreter per separation. No ML imports in the Celery parent."""
import json
import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path


def stop_process(process):
    """Stop the inference process and its FFmpeg children on Linux."""
    if os.name == 'posix':
        try:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    else:
        process.kill()
    process.wait()


def run_separation(mix, source, destination, parts=None):
    job = dict(separator=mix.separator, args=mix.separator_args, bitrate=mix.bitrate,
               source=str(source), destination=str(destination), parts=parts)
    with tempfile.TemporaryDirectory() as tmp:
        request = Path(tmp, 'request.json')
        request.write_text(json.dumps(job))
        process = subprocess.Popen([sys.executable, '-m', 'api.inference', str(request)],
                                   start_new_session=True)
        try:
            while True:
                try:
                    code = process.wait(timeout=2)
                    break
                except subprocess.TimeoutExpired:
                    # Celery revoke is a broadcast. A missed notification must
                    # not leave a deleted job occupying the accelerator.
                    if not type(mix).objects.filter(pk=mix.pk).exists():
                        raise mix.DoesNotExist('Mix cancelled') from None
        except BaseException:
            stop_process(process)
            raise
        if code:
            error = request.with_suffix('.error')
            if error.exists():
                raise RuntimeError(error.read_text())
            raise RuntimeError(f'Inference process exited with status {code}. '
                               'Check worker logs and available memory.')


def separate(job):
    from django.conf import settings
    from .tasks import get_separator
    model = get_separator(job['separator'], job['args'], job['bitrate'], settings.CPU_SEPARATION)
    if job['parts'] is None:
        model.separate_into_parts(job['source'], job['destination'])
    else:
        model.create_static_mix(job['parts'], job['source'], job['destination'])


if __name__ == '__main__':
    import django
    request = Path(sys.argv[1])
    try:
        django.setup()
        separate(json.loads(request.read_text()))
    except Exception as exc:
        request.with_suffix('.error').write_text(f'{type(exc).__name__}: {str(exc)[:500]}')
        raise
