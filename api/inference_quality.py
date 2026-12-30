"""Public choices are deliberately narrower than the offline experiment matrix."""
import math
import secrets

from django.conf import settings

from . import fission as sf, stems
from .models import BS_ROFORMER_FAMILY, DEMUCS_FAMILY

V4 = ('htdemucs', 'htdemucs_ft')
SHIFTS = (0, 1, 2, 4)
CANDIDATES = tuple(i / 8 for i in range(8))
# Expand per checkpoint only after matched musical validation.
VALIDATED = {**{k: (.5,) for k in stems.CHECKPOINTS},
             **{k: (.5,) for k in BS_ROFORMER_FAMILY},
             **{k: (.25,) for k in V4}}


def fission_pairs(model):
    if model == sf.LARGE:
        return {'medium': (.5, 1), 'high': (.5, 3), 'highest': (.75, 3)}
    return {'medium': (.5, None), 'highest': (.75, None)}


def choices(model, checkpoint=None):
    if model in sf.MODELS:
        pairs = fission_pairs(model)
        return dict(overlaps=[.5, .75], presets={key: dict(overlap=o, refinement_passes=p)
                    for key, (o, p) in pairs.items()},
                    default_overlap=.5 if model == sf.SMALL else .75)
    if model == stems.DEFORMER:
        # A deployment may already have selected a custom default. Never silently change it.
        default = float(settings.DEFORMER_OVERLAP)
        return dict(overlaps=sorted({*VALIDATED[checkpoint], default}), default_overlap=default)
    if model in V4:
        return dict(overlaps=VALIDATED[model], default_overlap=.25, shifts=SHIFTS, default_shifts=0)
    if model in BS_ROFORMER_FAMILY:
        return dict(overlaps=VALIDATED[model], default_overlap=.5)
    return {}


def capabilities(fission):
    result = {k: choices(k) for k in (*V4, *BS_ROFORMER_FAMILY, *fission)}
    if settings.DEFORMER_ENABLED:
        result[stems.DEFORMER] = {k: choices(stems.DEFORMER, k) for k in stems.CHECKPOINTS}
    return result


def numeric(value):
    return type(value) in (float, int) and 0 <= value < 1 and math.isfinite(value)


def validate(model, args):
    """Validate new submissions only. Legacy plans and recovered names bypass public gates."""
    if model in sf.MODELS:
        if 'overlap' not in args and 'refinement_passes' not in args:
            return sf.options(model, args)
        if 'quality' in args or (model != sf.LARGE and 'refinement_passes' in args):
            raise ValueError('Use one supported Stem Fission configuration.')
        raw = args.copy()
        o, p = raw.pop('overlap', None), raw.pop('refinement_passes', None)
        if numeric(o) and (model != sf.LARGE or type(p) is int):
            for name, pair in fission_pairs(model).items():
                if pair == (o, p):
                    return sf.options(model, dict(raw, quality=name))
        raise ValueError('Unsupported overlap or refinement passes.')
    if model == stems.DEFORMER:
        args = stems.deformer_args(args, settings.DEFORMER_OVERLAP)
        allowed = choices(model, args['checkpoint'])
    else:
        allowed = choices(model)
    if 'overlap' in args and (not numeric(args['overlap']) or args['overlap'] not in allowed.get('overlaps', ())):
        raise ValueError('Unsupported overlap for this checkpoint.')
    if model == stems.DEFORMER:
        return args
    if set(args) - {'random_shifts', 'overlap'}:
        raise ValueError('Unsupported inference options.')
    shifts = args.get('random_shifts', 0)
    if type(shifts) is not int or shifts < 0:
        raise ValueError('Expected a non-negative integer shift count.')
    if model in DEMUCS_FAMILY:
        if model in V4 and shifts not in SHIFTS:
            raise ValueError('Unsupported Demucs shift count.')
        result = dict(random_shifts=shifts)
    elif shifts:
        raise ValueError('Shifts are unavailable for this model.')
    else:
        # Older clients sent random_shifts=0 even for Spleeter and BS.
        result = {}
    if 'overlap' in args and args['overlap'] != (.25 if model in V4 else .5):
        result['overlap'] = float(args['overlap'])
    return result


def freeze(spec):
    """Save explicit numbers even if the historical mix index omits default options."""
    model, args = spec['separator'], spec['args']
    if model in sf.MODELS:
        config = spec['fission']
        plan = {key: config[key] for key in ('overlap', 'stride', 'length', 'blend', 'fade', 'passes')}
    elif model in V4:
        shifts = args.get('random_shifts', 0)
        plan = dict(overlap=args.get('overlap', .25), shifts=shifts, blend='triangle', transition_power=1,
                    seed=secrets.randbits(63) if shifts else None, checkpoint=model,
                    segment=spec['profile']['env'].get('DEMUCS_SEGMENT_SIZE') or None)
    elif model == stems.DEFORMER or model in BS_ROFORMER_FAMILY:
        deformer = model == stems.DEFORMER
        length = 176400 if deformer else 563200
        overlap = args.get('overlap', .5)
        plan = dict(overlap=overlap, length=length, stride=round(length * (1 - overlap)),
                    blend='hann-periodic-0.01' if deformer else 'linear',
                    checkpoint=args.get('checkpoint') if deformer else 'bs_6stem_fixed')
        if not deformer:
            plan['fade'] = length // 10
        selection = spec['precision']
        if selection == 'auto':
            policy = spec['profile'].get('precision', {}).get('deformer' if deformer else 'bs_roformer')
            if policy:
                selection = 'fp32' if args.get('lowmem') else policy['default']
        if selection:
            spec['resolved_precision'] = selection
    else:
        return
    spec.update(version=2, quality=plan)
