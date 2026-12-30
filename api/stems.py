"""Stable API identifiers. Each output is a disjoint set of native sources."""
from . import fission as sf
import math

DEFORMER = 'deformer'
CHECKPOINTS = ('s', 'm', 'paper', 'paper_adv')
NATIVE = ('drums', 'bass', 'vocals', 'piano', 'ac_guitar', 'e_guitar', 'wind',
          'pitched_perc', 'keys', 'sitar', 'sfx', 'strings')
BASE = ('vocals', 'other', 'bass', 'drums')
LEGACY = BASE + ('guitar', 'piano')
VARIANTS = {
    sf.DEREVERB: ('dry_vocals', 'reverb'),
    'spleeter_5stems': BASE + ('piano',),
    'bs_roformer_5s_piano': BASE + ('piano',),
    'bs_roformer_5s_guitar': BASE + ('guitar',),
    'bs_roformer_6s': LEGACY,
}
MODES = {4: BASE, 6: LEGACY, 12: NATIVE}


def deformer_args(args, default_overlap=0.5):
    if not isinstance(args, dict) or set(args) - {'checkpoint', 'mode', 'overlap', 'lowmem'}:
        raise ValueError('Expected checkpoint, mode and optionally overlap.')
    checkpoint = args.get('checkpoint')
    mode = args.get('mode')
    overlap = args.get('overlap', default_overlap)
    if checkpoint not in CHECKPOINTS or type(mode) is not int or mode not in MODES:
        raise ValueError('Select a released DeFormer checkpoint and 4, 6 or 12 stems.')
    if type(overlap) not in (int, float) or not 0 <= overlap <= 0.95 or not math.isfinite(overlap):
        raise ValueError('Overlap must be between 0 and 0.95.')
    # Deterministic field order matters for the existing PickledObjectField index.
    result = dict(checkpoint=checkpoint, mode=mode, overlap=float(overlap) or 0.0)
    if type(args.get('lowmem', False)) is not bool:
        raise ValueError('lowmem must be true or false.')
    if args.get('lowmem'):
        result['lowmem'] = True
    return result


def available(separator, args):
    return MODES[args['mode']] if separator == DEFORMER else VARIANTS.get(separator, BASE)


def groups(mode):
    if mode == 12:
        return {key: (key,) for key in NATIVE}
    result = {key: (key,) for key in NATIVE[:3]}
    if mode == 6:
        result.update(piano=('piano',), guitar=NATIVE[4:6], other=NATIVE[6:])
    elif mode == 4:
        result['other'] = NATIVE[3:]
    else:
        raise ValueError('Unknown output mode')
    return result


def selection(parts, allowed):
    if not isinstance(parts, list) or not all(isinstance(p, str) and p in allowed for p in parts):
        raise ValueError('Select valid parts for this mode.')
    if len(set(parts)) != len(parts) or not 0 < len(parts) < len(allowed):
        raise ValueError('Select at least one part and leave at least one unchecked. No duplicates.')
    return [p for p in allowed if p in parts]


def suffix(args):
    variant = ',lowmem' if args.get('lowmem') else ''
    return f"deformer,{args['checkpoint']},{args['mode']}s,overlap {args['overlap']}{variant}"


def extra_info(mix):
    args = mix.separator_args
    return [mix.get_bitrate_display(), f"DeFormer {args['checkpoint'].upper()}",
            f"{args['mode']} stems", f"Overlap {args['overlap']}"] + (['ZFTurbo LowMem'] if args.get('lowmem') else [])
