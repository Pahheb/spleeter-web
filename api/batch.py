"""One independently retryable upload and render submission."""
import hashlib
import json
import logging
from pathlib import PurePosixPath
import uuid

import mutagen
from django.http import JsonResponse
from rest_framework import serializers
from rest_framework.parsers import MultiPartParser
from rest_framework.views import APIView

from . import render_queue as rq
from .models import BatchSubmission, SourceFile, SourceTrack
from .serializers import FullDynamicMixSerializer, FullStaticMixSerializer

LOG = logging.getLogger(__name__)
MIX_SERIALIZERS = {'static': FullStaticMixSerializer, 'dynamic': FullDynamicMixSerializer}
OPTIONS = {'separator', 'separator_args', 'bitrate', 'inference_precision', 'parts'}


class BatchItem(serializers.Serializer):
    key = serializers.UUIDField()
    file = serializers.FileField(validators=SourceFile._meta.get_field('file').validators)
    kind = serializers.ChoiceField(choices=MIX_SERIALIZERS)
    options = serializers.JSONField()

    def validate_options(self, value):
        if not isinstance(value, dict) or value.keys() - OPTIONS:
            raise serializers.ValidationError('Invalid mix settings.')
        return value


def file_identity(upload, kind, options):
    digest = hashlib.sha256()
    for chunk in upload.chunks():
        digest.update(chunk)
    upload.seek(0)
    audio = digest.hexdigest()
    request = json.dumps([audio, upload.name, kind, options], sort_keys=True, separators=(',', ':'), allow_nan=False)
    return audio, hashlib.sha256(request.encode()).hexdigest()


def metadata(upload):
    try:
        tags = mutagen.File(upload, easy=True)
        if tags is not None:
            artist = str(tags.get('artist', [''])[0]).strip()
            title = str(tags.get('title', [''])[0]).strip()
            return artist[:200] or 'Unknown artist', title[:200] or PurePosixPath(upload.name).stem[:200]
    except (mutagen.MutagenError, OSError, ValueError, IndexError):
        pass
    finally:
        upload.seek(0)
    return 'Unknown artist', PurePosixPath(upload.name).stem[:200]


def replay(receipt, identity):
    if receipt.identity != identity:
        return JsonResponse({'error': 'This submission key already belongs to a different file or configuration.'},
                            status=409)
    return JsonResponse(receipt.result)


def stage(source, upload):
    field = source.file
    # Allocate a fresh UUID namespace. Only the exact, previously absent key can be ours.
    original = PurePosixPath(upload.name)
    filename = original.stem[:140] + original.suffix
    expected = field.field.generate_filename(source, filename)
    if field.storage.exists(expected):
        raise OSError('Batch upload allocation already exists.')
    field.save(filename, upload, save=False)
    if field.name != expected:
        raise OSError('Storage returned an unexpected upload allocation.')
    return expected


class BatchItemView(APIView):
    parser_classes = [MultiPartParser]

    def post(self, request):
        serializer = BatchItem(data=request.data)
        serializer.is_valid(raise_exception=True)
        key, upload, kind, options = (serializer.validated_data[name] for name in ('key', 'file', 'kind', 'options'))
        try:
            digest, identity = file_identity(upload, kind, options)
        except (ValueError, OSError):
            return JsonResponse({'error': 'Could not read the file or settings.'}, status=400)
        receipt = BatchSubmission.objects.filter(pk=key).first()
        if receipt:
            return replay(receipt, identity)

        artist, title = metadata(upload)
        source = SourceFile()
        owned = None
        keep = False
        try:
            owned = stage(source, upload)
            with rq.locked() as queue:
                receipt = BatchSubmission.objects.filter(pk=key).first()
                if receipt:
                    return replay(receipt, identity)
                if not queue.profile:
                    return JsonResponse({'error': 'Waiting for the render worker. Retry shortly.'}, status=503)
                source.save(force_insert=True)
                song = SourceTrack.objects.create(source_file=source, artist=artist, title=title)
                mix = MIX_SERIALIZERS[kind](data={**options, 'source_track': song.pk})
                mix.is_valid(raise_exception=True)
                target = mix.save(celery_id=uuid.uuid4())
                job = rq.enqueue(target, queue, digest)
                result = {'source': song.pk, 'mix': target.pk, 'job': job.id}
                BatchSubmission.objects.create(key=key, identity=identity, result={
                    name: str(value) for name, value in result.items()
                })
            keep = True
            return JsonResponse(result, status=201)
        except OSError:
            return JsonResponse({'error': 'Could not store the file. Retry shortly.'}, status=503)
        finally:
            if owned and not keep:
                try:
                    source.file.storage.delete(owned)
                except Exception:
                    LOG.exception('Could not remove a failed batch upload.')
