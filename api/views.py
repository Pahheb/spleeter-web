from sys import platform
from . import fission as sf
import hashlib
import json
import os
import uuid
from contextlib import contextmanager
from django.db import transaction
from django.utils import timezone

from django.db.models import Q
from django.db.models.deletion import ProtectedError
from django.db.utils import IntegrityError
from django.http import JsonResponse
from django.utils.decorators import method_decorator
from django.views.decorators.cache import cache_page
from rest_framework import generics, viewsets
from rest_framework.views import APIView

from . import local_folder, recovery, render_queue as rq
from .celery import app
from .models import *
from .serializers import *
from .tasks import *
from .youtube_search import *

"""
This module defines Django views.
"""

# Windows users would need to use Celery with 'gevent', but 'gevent' does not support aborting in-progress tasks,
# so the SIGTERM would still fail...
KILL_SIGNAL = 'SIGTERM' if platform == 'win32' else 'SIGUSR1'

class YouTubeSearchView(APIView):
    """View that processes YouTube video search queries."""
    @method_decorator(cache_page(60 * 60 * 2))
    def get(self, request):
        serializer = YTSearchQuerySerializer(data=request.query_params)
        if not serializer.is_valid():
            return JsonResponse(
                {
                    'status': 'error',
                    'errors': ['Invalid YouTube search query']
                },
                status=400)
        data = serializer.validated_data
        query = data['query']
        page_token = data['page_token'] if 'page_token' in data else None
        try:
            next_page_token, result = perform_search(query, page_token)
            return JsonResponse({
                'next_page_token': next_page_token,
                'results': result
            })
        except YouTubeSearchError as e:
            return JsonResponse({
                'status': 'error',
                'errors': [str(e)]
            },
                                status=400)
        except Exception as e:
            return JsonResponse(
                {
                    'status':
                    'error',
                    'errors': [
                        'Could not perform search. Did you set the YOUTUBE_API_KEY env variable correctly?'
                    ]
                },
                status=400)

class YTLinkInfoView(APIView):
    """View that handles importing an audio track from a YouTube link."""
    @method_decorator(cache_page(60 * 60 * 2))
    def get(self, request):
        """Parse YouTube link and metadata."""
        serializer = YTLinkSerializer(data=request.query_params)
        if not serializer.is_valid():
            errors = list(map(str, serializer.errors['link']))
            return JsonResponse({
                'status': 'error',
                'errors': errors
            },
                                status=400)

        data = serializer.validated_data
        info = get_meta_info(data['link'])
        url = info['url']

        try:
            # Check if a track with given link already exists
            dupe = SourceFile.objects.get(youtube_link=url)
            return JsonResponse({
                'status': 'duplicate',
                'id': dupe.id
            }, status=400)
        except:
            pass

        artist = ''
        title = ''

        # Parse artist and title info
        if info['embedded_artist'] and info['embedded_title']:
            # Embedded meta info takes precedence
            artist = info['embedded_artist']
            title = info['embedded_title']
        elif info['parsed_artist'] and info['parsed_title']:
            # Followed by parsing the artist and title from the video title
            artist = info['parsed_artist']
            title = info['parsed_title']
        else:
            # Followed by uploader name and video title
            artist = info['uploader']
            title = info['title']

        # Return success response with parsed artist and title
        # Note that these are suggested values. The user has ability to set own artist and title.
        return JsonResponse({
            'status': 'success',
            'artist': artist,
            'title': title,
            'url': url
        })

class SourceFileListView(generics.ListAPIView):
    """View that returns list of all SourceFiles."""
    queryset = SourceFile.objects.all()
    serializer_class = SourceFileSerializer

class SourceFileView(viewsets.ModelViewSet):
    """View that handles SourceFile creation and deletion."""
    queryset = SourceFile.objects.all()
    serializer_class = SourceFileSerializer

    def create(self, request, *args, **kwargs):
        """Handle request to create a SourceFile (i.e. user uploads a new audio file.)"""
        serializer = self.get_serializer(data=request.data)
        if not serializer.is_valid():
            errors = list(map(str, serializer.errors['file']))
            return JsonResponse({
                'status': 'error',
                'errors': errors
            },
                                status=400)

        source_file = serializer.save()
        # Create response containing SourceFile ID and suggested artist/title metadata
        (artist, title) = source_file.metadata()
        return JsonResponse({
            'file_id': source_file.id,
            'artist': artist,
            'title': title
        })

    def perform_destroy(self, request):
        """Handle request to delete a SourceFile (i.e. user cancels upload operation)"""
        file_id = request.data['id']
        try:
            instance = SourceFile.objects.get(id=file_id)
            instance.delete()
            return JsonResponse({'status': 'success'})
        except SourceFile.DoesNotExist:
            return JsonResponse(
                {
                    'status': 'error',
                    'error': 'The instance does not exist'
                },
                status=400)
        except ProtectedError:
            return JsonResponse(
                {
                    'status': 'error',
                    'error': 'A Track currently references this file'
                },
                status=400)

class SourceTrackRetrieveUpdateDestroyView(generics.RetrieveUpdateDestroyAPIView):
    """View that handles SourceTrack deletion and retrieval."""
    queryset = SourceTrack.objects.select_related('source_file').prefetch_related(
        'static__render', 'dynamic__render', 'dynamic__additional_stems')
    serializer_class = LiteSourceTrackSerializer
    lookup_field = 'id'

    def delete(self, request, *args, **kwargs):
        """Handle request to delete SourceTrack."""
        instance_id = kwargs['id']
        instance = self.get_object()

        if instance is not None and not instance.url() and instance.source_file.is_youtube:
            # Empty URL
            celery_id = instance.source_file.youtube_fetch_task.celery_id
            print('Revoking celery task:', celery_id)
            app.control.revoke(str(celery_id), terminate=True, signal=KILL_SIGNAL)
            return super().destroy(request, *args, **kwargs)

        with rq.locked():
            for job in RenderJob.objects.filter(source_id=instance_id, status__in=RenderJob.UNFINISHED):
                rq.cancel(job)
            return super().destroy(request, *args, **kwargs)


class SourceTrackListView(generics.ListAPIView):
    """View that handles listing SourceTracks."""
    queryset = SourceTrack.objects.select_related('source_file').prefetch_related(
        'static__render', 'dynamic__render', 'dynamic__additional_stems')
    serializer_class = LiteSourceTrackSerializer

class FileSourceTrackView(generics.CreateAPIView):
    """View that handles SourceTrack creation from user-uploaded files."""
    serializer_class = FullSourceTrackSerializer

class YTSourceTrackView(generics.CreateAPIView):
    """View that handles SourceTrack creation from user-imported YouTube links."""
    queryset = SourceTrack.objects.select_related('source_file').prefetch_related(
        'static__render', 'dynamic__render', 'dynamic__additional_stems')
    serializer_class = YTSourceTrackSerializer

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)

        # Verify data
        if not serializer.is_valid():
            errors = list(map(str, list(serializer.errors.values())))
            return JsonResponse({
                'status': 'error',
                'errors': errors
            }, status=400)

        data = serializer.validated_data
        if 'youtube_link' not in data:
            return JsonResponse(
                {
                    'status': 'error',
                    'errors': ['Missing YouTube link']
                },
                status=400)

        # Create download task and source file models
        fetch_task = YTAudioDownloadTask()
        fetch_task.save()
        source_file = SourceFile(is_youtube=True,
                                 youtube_link=data['youtube_link'],
                                 youtube_fetch_task=fetch_task)

        try:
            # Try to save model
            source_file.save()
        except IntegrityError:
            # Failure to save SourceFile model means that it violated integrity constraints
            fetch_task.delete()
            return JsonResponse(
                {
                    'status':
                    'error',
                    'errors': [
                        'A source file with provided YouTube link already exists'
                    ]
                },
                status=400)

        source_track = serializer.save(source_file=source_file)

        try:
            # Kick off download task in background
            result = fetch_youtube_audio.delay(str(source_file.id), str(fetch_task.id),
                                               data['artist'], data['title'],
                                               data['youtube_link'])
            # Set the celery task ID in the model
            YTAudioDownloadTask.objects.filter(id=fetch_task.id).update(
                celery_id=result.id)

            return JsonResponse({
                'song_id': source_track.id,
                'youtube_link': source_track.youtube_link(),
                'fetch_task': result.id
            })
        except Exception as error:
            # YouTube library is flaky, so Celery will retry up to 2 additional times
            print(error)

class ModelCapabilitiesView(APIView):
    def get(self, request):
        from .job_precision import advertised

        from .inference_quality import capabilities
        fission = sf.capabilities()
        profile = RenderQueue.objects.filter(pk=1).values_list('profile', flat=True).first() or {}
        return JsonResponse({'stem_fission': fission, 'quality': capabilities(fission),
                             'precision': profile.get('precision') or advertised(settings.CPU_SEPARATION),
                             'deformer': settings.DEFORMER_ENABLED,
                             'zfturbo': settings.DEFORMER_ENABLED and settings.DEFORMER_ZFTURBO,
                             'overlap': settings.DEFORMER_OVERLAP})


class MixCreateView(generics.ListCreateAPIView):
    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        if not serializer.is_valid():
            return JsonResponse({'status': 'error', 'errors': [
                str(message) for errors in serializer.errors.values() for message in errors
            ]}, status=400)
        try:
            data = serializer.validated_data
            digest = rq.fingerprint(sf.source_file(data['source_track'], data['separator'], data['separator_args']))
            with rq.locked() as queue:
                if not queue.profile:
                    return JsonResponse({'status': 'error', 'errors': [
                        'Waiting for initial worker configuration. Please retry shortly.']}, status=503)
                # Repeat duplicate validation under the same write lock as insertion.
                serializer = self.get_serializer(data=request.data)
                serializer.is_valid(raise_exception=True)
                mix = serializer.save(celery_id=uuid.uuid4())
                rq.enqueue(mix, queue, digest)
        except IntegrityError:
            return JsonResponse({'status': 'error', 'errors': ['A mix with these options already exists.']},
                                status=400)
        except (OSError, ValueError):
            return JsonResponse({'status': 'error', 'errors': ['Source audio is unavailable.']}, status=409)
        return JsonResponse(serializer.data, status=201)


class MixDeleteMixin:
    def delete(self, request, *args, **kwargs):
        from rest_framework.response import Response
        with rq.locked():
            mix = self.get_object()
            kind = 'static' if isinstance(mix, StaticMix) else 'dynamic'
            if RenderJob.objects.filter(source=mix.source_track, status__in=RenderJob.UNFINISHED,
                                        specification__args__input=f'{kind}/{mix.pk}').exists():
                return Response({'error': 'Cancel the dependent vocal render first.'}, status=409)
            if hasattr(mix, 'render'):
                job = mix.render
                if job.status in RenderJob.UNFINISHED:
                    rq.cancel(job)
                    return Response(status=204)
                transaction.on_commit(lambda: rq.discard(job.storage))
                job.delete()
            mix.delete()
            return Response(status=204)


class DynamicMixCreateView(MixCreateView):
    serializer_class = FullDynamicMixSerializer
    queryset = DynamicMix.objects.prefetch_related('additional_stems')
    task = create_dynamic_mix


class DynamicMixRetrieveDestroyView(MixDeleteMixin, generics.RetrieveDestroyAPIView):
    """View for handling DynamicMix lookup by ID."""
    serializer_class = LiteDynamicMixSerializer
    queryset = DynamicMix.objects.all()
    lookup_field = 'id'


class StaticMixCreateView(MixCreateView):
    serializer_class = FullStaticMixSerializer
    queryset = StaticMix.objects.all()
    task = create_static_mix


class StaticMixRetrieveDestroyView(MixDeleteMixin, generics.RetrieveDestroyAPIView):
    """View for handling StaticMix deletion and retrieval."""
    serializer_class = LiteStaticMixSerializer
    queryset = StaticMix.objects.all()
    lookup_field = 'id'


class YTAudioDownloadTaskRetrieveView(generics.RetrieveAPIView):
    """View for handling YTAudioDownloadTask lookup by ID."""
    serializer_class = YTAudioDownloadTaskSerializer
    queryset = YTAudioDownloadTask.objects.all()
    lookup_field = 'id'

class YTAudioDownloadTaskListView(generics.ListAPIView):
    """View that handles listing YouTube download tasks."""
    queryset = YTAudioDownloadTask.objects.all()
    serializer_class = YTAudioDownloadTaskSerializer



class _BatchError(Exception):
    def __init__(self, errors, status=400):
        super().__init__(errors)
        self.errors = errors if isinstance(errors, list) else [str(errors)]
        self.status = status


def _flatten_errors(errors, prefix=None):
    messages = []
    if isinstance(errors, dict):
        for field, value in errors.items():
            label = field if field not in ('non_field_errors', 'detail') else None
            next_prefix = f'{prefix}.{label}' if prefix and label else label or prefix
            messages.extend(_flatten_errors(value, next_prefix))
    elif isinstance(errors, (list, tuple)):
        for value in errors:
            if isinstance(value, (dict, list, tuple)):
                messages.extend(_flatten_errors(value, prefix))
            else:
                messages.append(f'{prefix}: {value}' if prefix else str(value))
    else:
        messages.append(f'{prefix}: {errors}' if prefix else str(errors))
    return messages or ['Invalid request.']


def _cleanup_source_file(source_file, storage_allocated=False):
    try:
        if storage_allocated and source_file and source_file.file:
            source_file.file.delete(save=False)
    except Exception:
        pass


def _batch_request_fingerprint(upload, kind, config):
    digest = hashlib.sha256()
    upload.seek(0)
    for chunk in upload.chunks():
        digest.update(chunk)
    upload.seek(0)
    normalized = json.dumps(config, sort_keys=True, separators=(',', ':'), allow_nan=False)
    filename = os.path.basename(str(upload.name or '')).strip()
    identity = json.dumps(
        {'filename': filename, 'file_sha256': digest.hexdigest(), 'kind': kind, 'config': normalized},
        sort_keys=True, separators=(',', ':'),
    )
    return hashlib.sha256(identity.encode('utf-8')).hexdigest()


@contextmanager
def _batch_idempotency_lock(key):
    from filelock import FileLock

    folder = rq.root() / 'locks'
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    name = hashlib.sha256(key.encode('utf-8')).hexdigest()
    with FileLock(folder / f'batch-{name}.lock'):
        yield


class BatchSubmissionView(APIView):
    """Create one source, mix and render job for a batch item with idempotency."""
    def post(self, request):
        key = str(request.data.get('idempotency_key') or '').strip()
        if not key or len(key) > 128:
            return JsonResponse({'status': 'error', 'errors': ['A valid idempotency key is required.']},
                                status=400)
        upload = request.FILES.get('file')
        if not upload:
            return JsonResponse({'status': 'error', 'errors': ['No audio file was uploaded.']}, status=400)
        kind = request.data.get('kind')
        if kind not in ('static', 'dynamic'):
            return JsonResponse({'status': 'error', 'errors': ['Choose a static or dynamic mix.']}, status=400)
        raw_config = request.data.get('config')
        if isinstance(raw_config, str):
            try:
                config = json.loads(raw_config)
            except (TypeError, ValueError):
                return JsonResponse({'status': 'error', 'errors': ['Batch settings are invalid.']}, status=400)
        elif isinstance(raw_config, dict):
            config = dict(raw_config)
        else:
            return JsonResponse({'status': 'error', 'errors': ['Batch settings are required.']}, status=400)
        if not isinstance(config, dict):
            return JsonResponse({'status': 'error', 'errors': ['Batch settings are invalid.']}, status=400)
        config = dict(config)
        config.pop('source_track', None)
        if config.get('separator') == sf.DEREVERB:
            args = config.get('separator_args')
            if not isinstance(args, dict) or args.get('input') != 'isolated':
                return JsonResponse(
                    {'status': 'error', 'errors': ['Batch dereverb requires uploaded isolated vocal recordings.']},
                    status=400)
        try:
            fingerprint = _batch_request_fingerprint(upload, kind, config)
        except (OSError, ValueError, TypeError):
            return JsonResponse({'status': 'error', 'errors': ['Could not read the uploaded file.']}, status=400)
        saved_file = None
        storage_allocated = False
        try:
            with _batch_idempotency_lock(key):
                with rq.locked() as queue:
                    existing = BatchSubmission.objects.filter(pk=key).first()
                    if existing:
                        if existing.fingerprint != fingerprint:
                            raise _BatchError(
                                ['This idempotency key was already used for a different request.'], 409)
                        response = dict(existing.response)
                        response['replayed'] = True
                        return JsonResponse(response, status=200)
                    if not queue.profile:
                        raise _BatchError(['Waiting for initial worker configuration. Please retry shortly.'], 503)
                    source_serializer = SourceFileSerializer(data={'file': upload})
                    if not source_serializer.is_valid():
                        raise _BatchError(_flatten_errors(source_serializer.errors))
                    saved_file = SourceFile(**source_serializer.validated_data)
                    source_upload = saved_file.file
                    try:
                        saved_file.file.save(source_upload.name, source_upload, save=False)
                        storage_allocated = True
                    except (OSError, IOError) as exc:
                        raise _BatchError(['Could not store the uploaded file.'], 500) from exc
                    saved_file.save(force_insert=True)

                    artist, title = saved_file.metadata()
                    artist = (artist or '').strip()[:200] or 'Unknown artist'
                    fallback = os.path.splitext(os.path.basename(upload.name))[0][:200]
                    title = (title or '').strip()[:200] or fallback or 'Untitled'
                    track_serializer = FullSourceTrackSerializer(data={
                        'source_file': str(saved_file.id), 'artist': artist, 'title': title})
                    if not track_serializer.is_valid():
                        raise _BatchError(_flatten_errors(track_serializer.errors))
                    track = track_serializer.save()

                    mix_data = dict(config, source_track=str(track.id))
                    serializer_class = FullStaticMixSerializer if kind == 'static' else FullDynamicMixSerializer
                    mix_serializer = serializer_class(data=mix_data)
                    if not mix_serializer.is_valid():
                        raise _BatchError(_flatten_errors(mix_serializer.errors))
                    data = mix_serializer.validated_data
                    try:
                        digest = rq.fingerprint(sf.source_file(track, data['separator'], data['separator_args']))
                    except (OSError, ValueError) as exc:
                        message = str(exc) or 'Source audio is unavailable.'
                        raise _BatchError([message], 409)
                    mix = mix_serializer.save(celery_id=uuid.uuid4())
                    job = rq.enqueue(mix, queue, digest)
                    payload = {
                        'source_file': str(track.source_file_id),
                        'source_track': str(track.id),
                        'mix_type': kind,
                        'mix': str(mix.id),
                        'render': str(job.id),
                        'status': mix.get_status_display(),
                        'artist': track.artist,
                        'title': track.title,
                        'replayed': False,
                    }
                    BatchSubmission.objects.create(key=key, kind=kind, fingerprint=fingerprint, response=payload)
            return JsonResponse(payload, status=201)
        except _BatchError as exc:
            _cleanup_source_file(saved_file, storage_allocated)
            return JsonResponse({'status': 'error', 'errors': exc.errors}, status=exc.status)
        except IntegrityError:
            _cleanup_source_file(saved_file, storage_allocated)
            return JsonResponse({'status': 'error', 'errors': ['A mix with these options already exists.']},
                                status=400)
        except Exception:
            _cleanup_source_file(saved_file, storage_allocated)
            raise


class LocalFolderConfigView(APIView):
    """Return non-secret local folder helper availability."""
    @staticmethod
    def no_store(response):
        response['Cache-Control'] = 'no-store'
        response['Pragma'] = 'no-cache'
        return response

    def get(self, request):
        config = local_folder.local_folder_config()
        if not config:
            return self.no_store(JsonResponse({'available': False}))
        return self.no_store(JsonResponse({'available': True, 'helper_url': config['helper_url']}))


class LocalFolderView(APIView):
    """Resolve eligibility and safe relative mapping for one completed mix."""
    def get(self, request, kind, id):
        config = local_folder.local_folder_config()
        if not config:
            return LocalFolderConfigView.no_store(
                JsonResponse({'available': False, 'error': 'Local folder actions are unavailable.'}, status=404))
        if kind == 'static':
            queryset = StaticMix.objects.all()
        elif kind == 'dynamic':
            queryset = DynamicMix.objects.prefetch_related('additional_stems')
        else:
            return LocalFolderConfigView.no_store(
                JsonResponse({'available': False, 'error': 'Unknown result type.'}, status=404))
        try:
            mix = queryset.get(pk=id)
        except (StaticMix.DoesNotExist, DynamicMix.DoesNotExist):
            return LocalFolderConfigView.no_store(
                JsonResponse({'available': False, 'error': 'Result not found.'}, status=404))
        try:
            info = local_folder.folder_info(mix, kind)
        except local_folder.Ineligible as error:
            return LocalFolderConfigView.no_store(
                JsonResponse({'available': False, 'error': str(error)}, status=409))
        return LocalFolderConfigView.no_store(JsonResponse(info))


class RecoveryScanView(APIView):
    """View that scans the media directory for recoverable uploads and mixes."""
    def get(self, request):
        if not recovery.storage_is_local():
            return JsonResponse(
                {
                    'status': 'error',
                    'errors': ['Recovery requires local file storage']
                },
                status=400)
        return JsonResponse(recovery.perform_scan())

class RecoveryImportView(APIView):
    """View that imports user-confirmed recoverable uploads and mixes."""
    def post(self, request):
        if not recovery.storage_is_local():
            return JsonResponse(
                {
                    'status': 'error',
                    'errors': ['Recovery requires local file storage']
                },
                status=400)
        return JsonResponse(recovery.perform_import(request.data))
