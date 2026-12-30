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
