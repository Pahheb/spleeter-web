"""Streaming downloads and bounded server-side mixdown of saved stems."""
from . import fission as sf
import math
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

import numpy as np

from django.http import FileResponse, JsonResponse, StreamingHttpResponse
from django.shortcuts import get_object_or_404
from rest_framework.views import APIView

from . import stems
from .models import DynamicMix, TaskStatus
from .util import output_format_to_ext


class ZipBuffer:
    """Non-seekable output lets zipfile emit data descriptors while streaming."""
    def __init__(self):
        self.blocks = []

    def write(self, block):
        self.blocks.append(block)
        return len(block)

    def flush(self):
        pass

    def drain(self):
        blocks, self.blocks = self.blocks, []
        return blocks


def archive(files, extension):
    buffer = ZipBuffer()
    with zipfile.ZipFile(buffer, 'w', compression=zipfile.ZIP_STORED) as output:
        for name, field in files.items():
            with field.open('rb') as source, output.open(f'{name}.{extension}', 'w', force_zip64=True) as entry:
                for chunk in source.chunks(256 * 1024):
                    entry.write(chunk)
                    yield from buffer.drain()
    yield from buffer.drain()


def completed(mix_id):
    return get_object_or_404(DynamicMix, pk=mix_id, status=TaskStatus.DONE)


class StemArchive(APIView):
    def get(self, request, id):
        mix = completed(id)
        files = mix.stem_files()
        if not files or not set(files).issubset(stems.LEGACY + stems.NATIVE + stems.available(sf.DEREVERB, {})):
            return JsonResponse({'error': 'Missing or invalid stems'}, status=409)
        if mix.separator in (stems.DEFORMER, *sf.MODELS) and set(files) != set(mix.parts()):
            return JsonResponse({'error': 'Incomplete separation'}, status=409)
        response = StreamingHttpResponse(archive(files, output_format_to_ext(mix.bitrate)),
                                         content_type='application/zip')
        response['Content-Disposition'] = f'attachment; filename="{mix.pk}.zip"'
        response['X-Accel-Buffering'] = 'no'
        return response


def render(files, gains, bitrate, output):
    ext = output_format_to_ext(bitrate)
    cmd = ['ffmpeg', '-v', 'error', '-nostdin', '-y']
    filters = []
    with tempfile.TemporaryDirectory() as tmp:
        for index, (name, field) in enumerate(files.items()):
            # Stage remote storage through Django. No client filenames, URLs or filters.
            path = Path(tmp, f'{index}.{ext}')
            with field.open('rb') as source, path.open('wb') as copy:
                shutil.copyfileobj(source, copy)
            cmd.extend(['-protocol_whitelist', 'file,pipe', '-f', ext, '-i', str(path)])
            filters.append(f'[{index}:a]volume={float(gains[name])}[a{index}]')
        inputs = ''.join(f'[a{i}]' for i in range(len(filters)))
        filters.append(f'{inputs}amix=inputs={len(filters)}:duration=first:normalize=0[out]')
        cmd.extend(['-filter_complex', ';'.join(filters), '-map', '[out]'])
        # Keep the entire mix in float until the final encoding. Bounded
        # codecs get a single gain adjustment only when the sum exceeds full scale.
        mixed = output if ext == 'wav' else Path(tmp, 'float.wav')
        subprocess.run(cmd + ['-c:a', 'pcm_f32le', str(mixed)], check=True, timeout=100)
        if ext == 'wav':
            return
        peak = 0.0
        with subprocess.Popen(['ffmpeg', '-v', 'error', '-nostdin', '-i', str(mixed),
                               '-f', 'f32le', '-'], stdout=subprocess.PIPE) as decoder:
            while block := decoder.stdout.read(1024 * 1024):
                peak = max(peak, float(np.abs(np.frombuffer(block, dtype='<f4')).max()))
            if decoder.wait(timeout=10):
                raise ValueError('Unable to measure the mix peak')
        gain = 1 / max(1.0, peak / 0.999999)
        options = ['-c:a', 'flac', '-sample_fmt', 's32'] if ext == 'flac' else ['-b:a', f'{bitrate}k']
        subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', '-i', str(mixed), '-af', f'volume={gain}',
                        *options, str(output)], check=True, timeout=100)


class MixExport(APIView):
    def post(self, request, id):
        mix = completed(id)
        files = mix.stem_files()
        gains = request.data.get('gains') if isinstance(request.data, dict) else None
        if (mix.separator not in (stems.DEFORMER, *sf.MODELS) or set(files) != set(mix.parts())
                or not isinstance(gains, dict)
                or set(gains) != set(files)
                or any(type(g) not in (int, float) or not 0 <= g <= 1 or not math.isfinite(g)
                       for g in gains.values())):
            return JsonResponse({'error': 'Expected one linear gain from 0 to 1 per output stem.'}, status=400)
        ext = output_format_to_ext(mix.bitrate)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, 'mix.' + ext)
            try:
                render(files, gains, mix.bitrate, path)
                # The open handle survives unlink on Unix and is closed by FileResponse.
                return FileResponse(path.open('rb'), as_attachment=True, filename=path.name)
            except (OSError, ValueError, subprocess.SubprocessError):
                return JsonResponse({'error': 'Mix export failed. Check FFmpeg and storage.'}, status=500)
