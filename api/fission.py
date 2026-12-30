"""Model-specific validation and immutable plans, safe to import without torch."""
from .separators.fission_weights import FILES, REVISION, SOURCE

SMALL = 'stem_fission_small'
LARGE = 'stem_fission_large'
DEREVERB = 'stem_fission_dereverb'
MODELS = {SMALL: 'v1-Small', LARGE: 'v1-Large', DEREVERB: 'dereverb-v1-Large'}
LABELS = {SMALL: 'Stem Fission Small 4-stem', LARGE: 'Stem Fission Large 4-stem',
          DEREVERB: 'Stem Fission Dereverb'}
JOINT = ('drums', 'bass', 'other', 'vocals')
INSTRUMENTS = ('vocals', 'drums', 'bass')
LENGTH = 8 * 44100


def presets(model):
    return ('medium', 'high', 'highest') if model == LARGE else ('medium', 'highest')


def options(model, args):
    if not isinstance(args, dict) or set(args) - ({'quality', 'input'} if model == DEREVERB else {'quality'}):
        raise ValueError('Invalid Stem Fission options.')
    quality = args.get('quality', 'medium' if model == SMALL else 'highest')
    if quality not in presets(model):
        raise ValueError('Select a supported Stem Fission quality.')
    result = dict(quality=quality)
    if model == DEREVERB:
        import uuid
        source = args.get('input')
        if source != 'isolated':
            try:
                kind, key = str(source).split('/')
                if kind not in ('dynamic', 'static'):
                    raise ValueError
                source = f'{kind}/{uuid.UUID(key)}'
            except ValueError:
                raise ValueError('Choose an isolated vocal recording or an extracted vocal stem.') from None
        result['input'] = source
    return result


def plan(model, args, requested):
    quality = options(model, args)['quality']
    factor = 4 if quality == 'highest' else 2
    if model == SMALL:
        required = JOINT
    elif model == LARGE:
        required = tuple(k for k in INSTRUMENTS if k in requested or 'other' in requested)
    else:
        required = ('vocals',)
    variant = MODELS[model]
    weights = {name: sha for name, (_, sha) in FILES.items() if name.startswith(f'stem-fission-{variant}-')
               and (model != LARGE or any(f'-{key}-' in name for key in ('encoder', *required)))}
    return dict(algorithm=1, model=variant, revision=REVISION, code=SOURCE, weights=weights,
                requested=list(requested), required=list(required), quality=quality, rate=44100,
                length=LENGTH, stride=LENGTH // factor, overlap=1 - 1 / factor, factor=factor,
                fade=LENGTH // 10, blend='linear', extend=model != DEREVERB,
                passes=3 if model == LARGE and quality != 'medium' else 1, batch=1)


def schedule(samples, config):
    length, hop = config['length'], config['stride']
    margin = length - hop
    if config['extend']:
        padding = margin if samples > 2 * margin else 0
        return padding, list(range(0, padding + samples, hop))
    last = max(0, samples - length)
    return 0, [*range(0, last, hop), last]


def interpreter():
    import sys
    from pathlib import Path
    path = Path('/opt/fission/bin/python')
    return str(path) if path.exists() else sys.executable


def worker_capabilities():
    """Probe only the optional child environment. No HIP/CUDA context in Celery."""
    import logging
    import subprocess
    from django.conf import settings
    from .devices import requested
    if not settings.STEM_FISSION_ENABLED:
        return []
    choice = requested(SMALL, settings.CPU_SEPARATION)
    try:
        probe = subprocess.check_output([interpreter(), '-c', '''
import sys, torch, stem_fission
from api.devices import backend
gpu = sys.argv[1] != 'cpu' and torch.cuda.is_available()
if sys.argv[1] not in ('auto', backend(torch) if gpu else 'cpu'):
    sys.exit(1)
print('bf16 fp32' if gpu and torch.cuda.is_bf16_supported() else 'fp32')
''', choice], text=True, timeout=60)
        return probe.strip().split()
    except (OSError, subprocess.SubprocessError):
        logging.exception('Stem Fission runtime unavailable')
        return []


def capabilities():
    from django.conf import settings
    from .models import RenderQueue
    if not settings.STEM_FISSION_ENABLED:
        return {}
    profile = RenderQueue.objects.filter(pk=1).values_list('profile', flat=True).first() or {}
    choices = profile.get('fission', [])
    if not choices:
        return {}
    return {key: dict(quality=presets(key), default_quality='medium' if key == SMALL else 'highest',
                      precisions=choices, default=choices[0]) for key in MODELS}


def source_file(track, model, args):
    from .models import StaticMix, DynamicMix, TaskStatus
    if model != DEREVERB or args.get('input') == 'isolated':
        if model == DEREVERB and track.source_file.is_youtube:
            raise ValueError('Use an uploaded isolated vocal recording.')
        return track.source_file.file
    kind, key = args['input'].split('/')
    target = StaticMix if kind == 'static' else DynamicMix
    parent = target.objects.filter(pk=key, source_track=track, status=TaskStatus.DONE).first()
    if parent and parent.separator != DEREVERB:
        if kind == 'static' and parent.parts() == ['vocals'] and parent.file:
            return parent.file
        if kind == 'dynamic' and parent.vocals_file:
            return parent.vocals_file
    raise ValueError('Completed isolated vocals are unavailable for this track.')


def suffix(mix):
    options = mix.separator_args
    parts = [mix.separator, options['quality'], mix.inference_precision or 'auto']
    if mix.separator == DEREVERB:
        parts.append(options['input'].replace('/', '_'))
    return ','.join(parts)
