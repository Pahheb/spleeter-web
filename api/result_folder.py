"""Metadata for a published local result, expressed relative to the separation root."""
from pathlib import PurePosixPath

from django.conf import settings
from django.http import JsonResponse
from rest_framework.views import APIView

from .models import DynamicMix, StaticMix, TaskStatus


def result_files(mix):
    if settings.DEFAULT_FILE_STORAGE != 'api.storage.FileSystemStorage' or mix.status != TaskStatus.DONE:
        return None
    if isinstance(mix, DynamicMix):
        fields = mix.stem_files()
        if not set(mix.parts()).issubset(fields):
            return None
        files = list(fields.values())
    else:
        files = [mix.file]
    root = PurePosixPath(settings.SEPARATE_DIR).parts
    names = []
    for field in files:
        if not field or '\\' in field.name or any(ord(char) < 32 for char in field.name):
            return None
        parts = tuple(field.name.split('/'))
        if parts[:len(root)] != root or len(parts) < len(root) + 2 or any(
                part in ('', '.', '..') for part in parts):
            return None
        names.append(parts[len(root):])
    if not names or any(parts[:-1] != names[0][:-1] for parts in names):
        return None
    directory = names[0][:-1]
    if any(part.startswith('.') for part in directory):
        return None
    return {'directory': list(directory), 'files': sorted({parts[-1] for parts in names})}


class ResultFolderView(APIView):
    def get(self, request, kind, id):
        model = {'static': StaticMix, 'dynamic': DynamicMix}.get(kind)
        mix = model.objects.filter(pk=id, status=TaskStatus.DONE).first() if model else None
        result = result_files(mix) if mix else None
        if result is None:
            return JsonResponse({'error': 'No published local result folder.'}, status=404)
        return JsonResponse(result)
