from . import fission as sf
import os
import os.path
import shutil
import traceback
import tempfile
from pathlib import Path
from django.db import transaction
from django.core.files import File
from django.core.files.storage import default_storage
from typing import Dict

from . import stems

from .inference import run_separation
from billiard.exceptions import SoftTimeLimitExceeded
from django.conf import settings
from django.core.files.base import ContentFile
from django.utils import timezone

from .celery import app
from .models import (DEMUCS_FAMILY, D3NET, SPLEETER, SPLEETER_PIANO, XUMX, BS_ROFORMER,
                     BS_ROFORMER_5S_GUITAR, BS_ROFORMER_5S_PIANO, BS_ROFORMER_6S,
                     BS_ROFORMER_FAMILY,
                     DynamicMix, DynamicMixStem, SourceFile, StaticMix, TaskStatus,
                     YTAudioDownloadTask)
from .util import output_format_to_ext, get_valid_filename
from .youtubedl import download_audio

"""
This module defines various Celery tasks used for Spleeter Web.
"""

LEGACY_SEPARATORS = {D3NET, XUMX}


def get_separator(separator: str, separator_args: Dict, bitrate: int,
                  cpu_separation: bool, performance=None):
    """Returns separator object for corresponding source separation model."""
    if separator in sf.MODELS:
        if not settings.STEM_FISSION_ENABLED:
            raise ValueError('Stem Fission is disabled on this worker')
        from .separators.stem_fission_separator import FissionSeparator
        return FissionSeparator(separator, separator_args, 'cpu' if cpu_separation else 'cuda', bitrate, performance)
    if separator == stems.DEFORMER:
        from .separators.deformer_separator import DeformerSeparator
        if not settings.DEFORMER_ENABLED:
            raise ValueError('DeFormer is disabled on this worker')
        if separator_args.get('lowmem') and not settings.DEFORMER_ZFTURBO:
            raise ValueError('ZFTurbo DeFormerLowMem is disabled on this worker')
        return DeformerSeparator(stems.deformer_args(separator_args),
                                 'cpu' if cpu_separation else 'cuda', bitrate, performance=performance)
    if separator in LEGACY_SEPARATORS:
        raise ValueError(
            f'{separator} is no longer supported for new separations.')
    if separator in (SPLEETER, SPLEETER_PIANO):
        from .separators.spleeter_separator import SpleeterSeparator
        return SpleeterSeparator(cpu_separation, bitrate, separator == SPLEETER_PIANO)
    if separator in BS_ROFORMER_FAMILY:
        from .separators.bs_roformer_separator import BSRoformerSeparator
        # Map separator to stem_mode
        stem_mode_map = {
            BS_ROFORMER: '4stem',
            BS_ROFORMER_5S_GUITAR: '5stem_guitar',
            BS_ROFORMER_5S_PIANO: '5stem_piano',
            BS_ROFORMER_6S: '6stem',
        }
        stem_mode = stem_mode_map.get(separator, '4stem')
        return BSRoformerSeparator(cpu_separation=cpu_separation, output_format=bitrate, stem_mode=stem_mode,
                                   performance=performance)
    if separator in DEMUCS_FAMILY:
        from .separators.demucs_separator import DemucsSeparator
        random_shifts = separator_args.get('random_shifts', 0)
        return DemucsSeparator(separator, cpu_separation, bitrate,
                               random_shifts)
    raise ValueError(f'Unknown separator "{separator}".')


def output_name(mix, part, ext):
    # Reserve room for the reversible suffix and the UUID in FileField(max_length=255).
    prefix = get_valid_filename(f'{mix.artist()} - {mix.title()}') or 'track'
    if part:
        suffix = f' ({part}) {mix.formatted_suffix()}.{ext}'
    else:
        suffix = mix.formatted_name()[len(f'{mix.artist()} - {mix.title()}'):] + '.' + ext
    subdir = f'{settings.SEPARATE_DIR}/{mix.pk}/'
    budget = 255 - len((subdir + suffix).encode())
    if budget < 1:
        raise ValueError('Mix description exceeds the storage filename limit')
    return subdir + (prefix.encode()[:budget].decode(errors='ignore').rstrip() or 'x') + suffix


def publish(job, mix, outputs, ext):
    """Publish a complete validated set. Local folders move as one unit."""
    from . import render_queue as rq, render_timing
    from .models import RenderJob as Job
    import subprocess
    from .native_cache import digest
    names = {part: output_name(mix, part, ext) for part in outputs}
    for path in outputs.values():
        if not path.is_file() or not path.stat().st_size:
            raise RuntimeError(f'Missing or empty output: {path.name}')
        codec = subprocess.check_output(['ffprobe', '-v', 'error', '-select_streams', 'a:0',
                                         '-show_entries', 'stream=codec_name', '-of', 'csv=p=0', str(path)])
        if not codec.strip():
            raise RuntimeError(f'No audio stream in {path.name}')
    local = settings.DEFAULT_FILE_STORAGE == 'api.storage.FileSystemStorage'
    published = []
    try:
        if local:
            base = Path(settings.MEDIA_ROOT, settings.SEPARATE_DIR)
            base.mkdir(parents=True, exist_ok=True)
            dest = base / str(mix.pk)
            stage = base / ('.render-' + str(job.storage))
            stage.mkdir(mode=0o755, exist_ok=True)
            for part, file in outputs.items():
                target = stage / Path(names[part]).name
                with file.open('rb') as src, target.open('wb') as dst:
                    shutil.copyfileobj(src, dst)
                    dst.flush()
                    os.fsync(dst.fileno())
            rq.sync_directory(stage)
            if dest.exists():
                # Recovery after rename but before the DB commit.
                if (set(p.name for p in dest.iterdir()) != set(p.name for p in stage.iterdir())
                        or any(digest(p) != digest(dest / p.name) for p in stage.iterdir())):
                    raise rq.Incompatible('Existing output differs. Inspect the mix files before retrying.')
                shutil.rmtree(stage)
        else:
            for part, file in outputs.items():
                with file.open('rb') as handle:
                    names[part] = default_storage.save(names[part], File(handle), max_length=255)
                    published.append(names[part])
        with rq.locked():
            current = Job.objects.filter(pk=job.pk, attempt=job.attempt, status=Job.RUNNING).first()
            if current is None:
                raise rq.Interrupted()
            if local and not dest.exists():
                stage.rename(dest)
                rq.sync_directory(base)
            fields = {}
            for key, name in names.items():
                if key is None:
                    fields['file'] = name
                elif key in stems.LEGACY:
                    fields[key + '_file'] = name
                else:
                    DynamicMixStem.objects.create(mix=mix, name=key, file=name)
            now = timezone.now()
            type(mix).objects.filter(pk=mix.pk).update(**fields, status=TaskStatus.DONE, date_finished=now)
            render_timing.sample(current, completed=True)
            Job.objects.filter(pk=job.pk).update(status=Job.DONE, attempt=None, updated=now, finished=now,
                                                  active_ms=current.active_ms, timing=current.timing)
            job.batches.all().delete()
        published.clear()
        rq.discard(job.storage)
    finally:
        for name in published:
            default_storage.delete(name)
        if local and 'stage' in locals():
            shutil.rmtree(stage, ignore_errors=True)


def create_mix(job):
    from . import render_queue as rq
    from .native_cache import digest
    mix = job.target
    spec = job.specification
    if spec.get('version') not in (1, 2):
        raise rq.Incompatible('Unsupported render configuration. Restore the matching worker version.')
    mix._render_job = job
    ext = output_format_to_ext(spec['bitrate'])
    available = stems.available(spec['separator'], spec['args'])
    parts = None if job.dynamic_id else {key: key in spec['parts'] for key in available}
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        source = sf.source_file(mix.source_track, spec['separator'], spec['args'])
        if settings.DEFAULT_FILE_STORAGE == 'api.storage.FileSystemStorage':
            path = source.path
        else:
            path = directory / ('input' + Path(source.name).suffix)
            with source.open('rb') as raw, path.open('wb') as copy:
                shutil.copyfileobj(raw, copy)
        if spec.get('source') and digest(path) != spec['source']:
            raise rq.Incompatible('Source audio changed. Restore it or explicitly restart.')
        target = directory / 'outputs'
        target.mkdir()
        run_separation(mix, path, target if job.dynamic_id else target / f'mix.{ext}', parts)
        outputs = {key: target / f'{key or "mix"}.{ext}' for key in (available if job.dynamic_id else [None])}
        publish(job, mix, outputs, ext)


@app.task(ignore_result=True)
def render(job_id, generation, token):
    from contextlib import nullcontext
    from . import render_queue as rq, render_timing, render_worker
    from .models import RenderJob
    import uuid
    if not render_worker.session or render_worker.stopping.is_set():
        return
    # A track deletion can cascade through an active job before its child exits.
    # Keep device exclusion for the entire process lifetime, even in that gap.
    spec = RenderJob.objects.filter(id=job_id, dispatch=token).values_list('specification', flat=True).first()
    if not spec:
        return
    device = render_worker.lock('device') if rq.uses_accelerator(spec['profile']) else nullcontext(True)
    with device as ready, render_worker.lock(str(uuid.UUID(token))) as acquired:
        if not ready or not acquired:
            return
        job = rq.claim(render_worker.session, job_id, generation, token)
        if job is None:
            return
        try:
            with render_timing.sampling(job.attempt):
                create_mix(job)
        except rq.Interrupted:
            rq.finish_attempt(job.attempt)
        except (SoftTimeLimitExceeded, rq.WorkerLost):
            rq.finish_attempt(job.attempt, interrupted=True)
        except Exception as error:
            traceback.print_exc()
            rq.finish_attempt(job.attempt, error)


# Drain old broker messages without granting them authority to start work.
@app.task(ignore_result=True)
def create_static_mix(static_mix_id):
    return None


@app.task(ignore_result=True)
def create_dynamic_mix(dynamic_mix_id):
    return None


@app.task(autoretry_for=(Exception, ),
          default_retry_delay=3,
          retry_kwargs={'max_retries': settings.YOUTUBE_MAX_RETRIES})
def fetch_youtube_audio(source_file_id, fetch_task_id, artist, title, link):
    """
    Task that uses youtubedl to extract the audio from a YouTube link.

    :param source_file_id: SourceFile id
    :param fetch_task_id: YouTube audio fetch task model id
    :param artist: Track artist
    :param title: Track title
    :param link: YouTube link
    """
    try:
        source_file = SourceFile.objects.get(id=source_file_id)
    except SourceFile.DoesNotExist:
        # Does not exist, perhaps due to stale task
        print('SourceFile does not exist')
        return
    fetch_task = YTAudioDownloadTask.objects.get(id=fetch_task_id)
    # Mark as in progress
    fetch_task.status = TaskStatus.IN_PROGRESS
    fetch_task.save()

    try:
        # Get paths
        directory = os.path.join(settings.MEDIA_ROOT, settings.UPLOAD_DIR,
                                 str(source_file_id))
        Path(directory).mkdir(parents=True, exist_ok=True)
        # get_valid_filename strips '%', so the track name cannot be mistaken for a
        # field of the output template
        path_template = os.path.join(
            directory,
            get_valid_filename(artist + ' - ' + title) + '.%(ext)s')

        # Start download. Only the download knows the real extension, so the paths
        # that get stored are derived from the file it actually wrote.
        rel_path = download_audio(link, path_template)
        filename = os.path.basename(rel_path)
        rel_media_path = os.path.join(settings.UPLOAD_DIR, str(source_file_id),
                                      filename)

        is_local = settings.DEFAULT_FILE_STORAGE == 'api.storage.FileSystemStorage'

        # Check file exists
        if os.path.exists(rel_path):
            fetch_task.status = TaskStatus.DONE
            fetch_task.date_finished = timezone.now()
            if is_local:
                # File is already on local filesystem
                source_file.file.name = rel_media_path
            else:
                # Need to copy local file to S3/Azure Blob/etc.
                raw_file = open(rel_path, 'rb')
                content_file = ContentFile(raw_file.read())
                content_file.name = filename
                source_file.file = content_file
                rel_dir_path = os.path.join(settings.MEDIA_ROOT,
                                            settings.UPLOAD_DIR,
                                            source_file_id)
                # Remove local file
                os.remove(rel_path)
                # Remove empty directory
                os.rmdir(rel_dir_path)
            fetch_task.save()
            source_file.save()
        else:
            raise Exception('Error writing to file')
    except SoftTimeLimitExceeded:
        print('Aborted!')
    except Exception as error:
        print(traceback.format_exc())
        fetch_task.status = TaskStatus.ERROR
        fetch_task.date_finished = timezone.now()
        fetch_task.error = str(error)
        fetch_task.save()
        raise error
