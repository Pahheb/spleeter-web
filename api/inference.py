"""A fresh interpreter per separation. No ML imports in the Celery parent."""
import json
import logging
import os
import shutil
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
               source=str(source), destination=str(destination), parts=parts,
               precision=getattr(mix, 'inference_precision', ''))
    with tempfile.TemporaryDirectory() as tmp:
        # Wrappers which use pathlib cannot consume signed storage URLs.
        # Stage a private local input without sending credentials to the child.
        if job['source'].startswith(('https://', 'http://')):
            field = mix.source_track.source_file.file
            path = Path(tmp, 'source' + Path(field.name).suffix)
            with field.open('rb') as raw, path.open('wb') as copy:
                shutil.copyfileobj(raw, copy)
            job['source'] = str(path)
        request = Path(tmp, 'request.json')
        request.write_text(json.dumps(job))
        result = request.with_suffix('.precision')
        precision_recorded = False

        def record_precision():
            nonlocal precision_recorded
            if precision_recorded or not result.exists():
                return
            from .job_precision import EFFECTIVE
            from .models import TaskStatus
            effective = result.read_text()
            if effective in dict(EFFECTIVE):
                type(mix).objects.filter(pk=mix.pk, status=TaskStatus.IN_PROGRESS).update(
                    effective_precision=effective)
                precision_recorded = True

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
                    record_precision()
        except BaseException:
            stop_process(process)
            raise
        record_precision()
        if code:
            error = request.with_suffix('.error')
            if error.exists():
                raise RuntimeError(error.read_text())
            raise RuntimeError(f'Inference process exited with status {code}. '
                               'Check worker logs and available memory.')


def separate(job, precision_report=None):
    from django.conf import settings
    from .tasks import get_separator
    from .devices import requested, resolve
    choice = requested(job['separator'], settings.CPU_SEPARATION)
    device = resolve(choice)
    if device == 'cpu':
        os.environ['CUDA_VISIBLE_DEVICES'] = '-1'
        os.environ['HIP_VISIBLE_DEVICES'] = '-1'
    from .job_precision import job_policy
    selection = job.get('precision')
    policy = job_policy(job['separator'], job['args'], selection, device) if selection else None
    kwargs = {'performance': policy} if policy else {}
    model = get_separator(job['separator'], job['args'], job['bitrate'], device == 'cpu', **kwargs)
    policy = getattr(model, 'performance', None)
    if precision_report is not None:
        precision_report.write_text(policy.precision if policy else 'fp32')
    tuning = os.getenv('ROCM_TUNING_FILE')
    if device == 'rocm' and tuning and policy and policy.precision == 'fp32':
        from .tuning import replay_tuning
        replay_tuning(tuning)
    logging.warning('Separating model=%s requested=%s backend=%s precision=%s attention=%s rotary=%s',
                    job['separator'], choice, device, policy.precision.upper() if policy else 'FP32',
                    policy.attention if policy else 'default', policy.rotary if policy else 'default')
    try:
        if job['parts'] is None:
            model.separate_into_parts(job['source'], job['destination'])
        else:
            model.create_static_mix(job['parts'], job['source'], job['destination'])
    except RuntimeError as exc:
        if 'out of memory' in str(exc).lower():
            raise RuntimeError(f'{device} ran out of memory. Use batch size 1, CPU accumulation '
                               'or explicitly select CPU inference.') from exc
        raise
    finally:
        if device != 'cpu':
            import torch
            logging.warning('Peak allocated=%d reserved=%d bytes', torch.cuda.max_memory_allocated(),
                            torch.cuda.max_memory_reserved())


if __name__ == '__main__':
    import django
    request = Path(sys.argv[1])
    try:
        django.setup()
        separate(json.loads(request.read_text()), request.with_suffix('.precision'))
    except Exception as exc:
        request.with_suffix('.error').write_text(f'{type(exc).__name__}: {str(exc)[:500]}')
        raise
