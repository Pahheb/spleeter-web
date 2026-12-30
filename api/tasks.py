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


def create_mix(model, mix_id):
    rows = model.objects.filter(pk=mix_id)
    if not rows.filter(status=TaskStatus.QUEUED).update(status=TaskStatus.IN_PROGRESS):
        return
    published = {}
    try:
        mix = rows.select_related('source_track__source_file').get()
        dynamic = model is DynamicMix
        ext = output_format_to_ext(mix.bitrate)
        available = stems.available(mix.separator, mix.separator_args)
        parts = None if dynamic else {key: key in mix.parts() for key in available}
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            source = mix.source_track.source_file.file
            if settings.DEFAULT_FILE_STORAGE == 'api.storage.FileSystemStorage':
                path = source.path
            else:
                path = directory / ('input' + Path(source.name).suffix)
                with source.open('rb') as raw, path.open('wb') as copy:
                    shutil.copyfileobj(raw, copy)
            target = directory / 'outputs'
            target.mkdir()
            run_separation(mix, path, target if dynamic else target / f'mix.{ext}', parts)
            outputs = {key: target / f'{key or "mix"}.{ext}' for key in (available if dynamic else [None])}
            for key, file in outputs.items():
                if not file.is_file() or file.stat().st_size == 0:
                    raise RuntimeError(f'Missing or empty output: {file.name}')
            for key, file in outputs.items():
                name = output_name(mix, key, ext)
                with file.open('rb') as handle:
                    published[key] = default_storage.save(name, File(handle), max_length=255)
            fields = {}
            with transaction.atomic():
                for key, name in published.items():
                    if key is None:
                        fields['file'] = name
                    elif key in stems.LEGACY:
                        fields[key + '_file'] = name
                    else:
                        DynamicMixStem.objects.create(mix=mix, name=key, file=name)
                if not rows.filter(status=TaskStatus.IN_PROGRESS).update(
                        **fields, status=TaskStatus.DONE, date_finished=timezone.now()):
                    raise RuntimeError('Mix was cancelled')
            published.clear()
    except model.DoesNotExist:
        return  # Cancelled during inference
    except SoftTimeLimitExceeded:
        rows.update(status=TaskStatus.ERROR, date_finished=timezone.now(), error='Separation interrupted')
    except Exception as error:
        traceback.print_exc()
        rows.update(status=TaskStatus.ERROR, date_finished=timezone.now(), error=str(error)[:600])
    finally:
        for name in published.values():
            default_storage.delete(name)


@app.task()
def create_static_mix(static_mix_id):
    create_mix(StaticMix, static_mix_id)


@app.task()
def create_dynamic_mix(dynamic_mix_id):
    create_mix(DynamicMix, dynamic_mix_id)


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
