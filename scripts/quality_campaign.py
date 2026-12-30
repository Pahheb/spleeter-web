"""Private matched trials on user-supplied, aligned 44.1 kHz stereo WAVs.

Use one supervised worker at a time. No downloads or automatic hardware discovery.
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import statistics
import subprocess
import sys
import time

import numpy as np

from api.quality import compare


def db(signal, error):
    return 10 * math.log10(signal / error) if signal > 0 and error > 0 else None


def dot(x, y):
    return float(np.einsum('ij,ij->', x, y, dtype=np.float64))


def score(mix, predicted, truth, boundaries, left, right):
    """Fixed alignment. Project onto source subspace without fitting time filters."""
    if not 0 <= left < right <= mix.shape[1] or set(predicted) != set(truth):
        raise ValueError('Check excerpt and stem mapping')
    if any(v.shape != mix.shape or not np.isfinite(v).all() for v in [mix, *predicted.values(), *truth.values()]):
        raise ValueError('Invalid or unaligned stems')
    span = slice(left, right)
    targets = [v[:, span] for v in truth.values()]
    gram = np.array([[dot(x, y) for y in targets] for x in targets])
    inverse = np.linalg.pinv(gram, rcond=1e-10)
    result = {}
    for i, (name, ref) in enumerate(zip(truth, targets)):
        actual = predicted[name][:, span]
        stats = compare(actual, ref, ref)
        energy = gram[i, i]
        active = stats['reference_rms'] >= 1e-4
        stats['active'] = active
        stats['sdr_db'] = stats['ser_db'] if active else None
        stats['estimate_rms'] = math.sqrt(dot(actual, actual) / actual.size)
        if not active:
            stats['si_sdr_db'] = None
        elif len(targets) > 1:
            xy = np.array([dot(x, actual) for x in targets])
            explained = float(xy @ inverse @ xy)
            target = xy[i] ** 2 / energy
            stats['projection_sir_db'] = db(target, explained - target)
            stats['projection_sar_db'] = db(explained, dot(actual, actual) - explained)
        steps, errors = [], []
        for point in boundaries:
            if left + 441 <= point < right - 441:
                window = slice(point - left - 441, point - left + 441)
                diff = actual[:, window] - ref[:, window]
                steps.append(float(np.max(abs(np.diff(diff, axis=-1)))))
                errors.append(float(np.mean(diff ** 2)))
        stats['boundary_step'] = max(steps, default=None)
        stats['boundary_rms'] = math.sqrt(statistics.mean(errors)) if errors else None
        result[name] = stats
    return dict(stems=result, reconstruction=compare(sum(predicted.values())[:, span], mix[:, span]),
                truth_reconstruction=compare(sum(truth.values())[:, span], mix[:, span]))


def fingerprint(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def read(path):
    import soundfile
    data, rate = soundfile.read(path, dtype='float32', always_2d=True)
    if rate != 44100 or data.shape[1] != 2:
        raise ValueError('Provide aligned stereo material at 44100 Hz')
    return data.T


def atomic(path, value):
    temp = path.with_suffix('.tmp')
    with temp.open('w') as stream:
        json.dump(value, stream, allow_nan=False, sort_keys=True)
        stream.flush()
        os.fsync(stream.fileno())
    temp.replace(path)


def execute(case, config, root, output, guard=False):
    model = case['model']
    fission = model.startswith(('v1-', 'dereverb-'))
    source = root / case['mix']
    files = {k: fingerprint(root / v) for k, v in case['truth'].items()}
    # Reuse results only for the same private checkpoint files, runtime and code.
    weights = {str(p): fingerprint(Path(p)) for p in case['weights']}
    if not weights or not case['runtime']:
        raise ValueError('Specify exact weights and an immutable runtime identifier')
    recipe = dict(guard=guard, case=case, config=config, mix=fingerprint(source), truth=files, weights=weights,
                  code={str(p): fingerprint(p) for p in (Path(__file__), Path('api/quality.py'),
                        Path('api/benchmark.py'), Path('scripts/benchmark_fission.py'),
                        *sorted(Path('api/separators').rglob('*.py')))})
    key = hashlib.sha256(json.dumps(recipe, sort_keys=True).encode()).hexdigest()
    target = output / key
    target.mkdir(exist_ok=True)
    result = target / 'result.json'
    if result.is_file():
        return json.loads(result.read_text())
    path = target / ('predictions.npz' if fission else 'predictions.npy')
    log = target / 'inference.json'
    if not log.exists():
        stage = path.with_suffix('.pending')
        stage.unlink(missing_ok=True)
        cmd = [sys.executable, '-m', 'scripts.benchmark_fission' if fission else 'api.benchmark',
               model, str(source)]
        if fission:
            cmd += [str(stage)]
        else:
            cmd += ['--save-output', str(stage)]
        cmd += case['flags'] + config['flags']
        start = time.monotonic()
        with (target / 'worker.log').open('w') as stream:
            if guard:
                from scripts.quality_guard import guarded, remaining_seconds
                elapsed = guarded(cmd, stream, target, remaining_seconds(output))
            else:
                subprocess.run(cmd, check=True, stdout=stream, stderr=subprocess.STDOUT)
                elapsed = time.monotonic() - start
        reports = [json.loads(line) for line in (target / 'worker.log').read_text().splitlines()
                   if line.startswith('{')]
        report = reports[0]
        if fission:
            report['first_s'] = reports[0]['seconds']
            report['median_s'] = statistics.median(r['seconds'] for r in reports[1:]) if len(reports) > 1 else None
        stage.replace(path)
        atomic(log, dict(report=report, elapsed_s=elapsed, sha256=fingerprint(path)))
    measured = json.loads(log.read_text())
    if fingerprint(path) != measured['sha256']:
        raise ValueError('Prediction checksum mismatch')
    report = measured['report']
    mix = read(source)
    if fission:
        with np.load(path, allow_pickle=False) as data:
            native = {k: data[k] for k in data.files}
    else:
        values = np.load(path, allow_pickle=False, mmap_mode='r')
        native = dict(zip(report['options']['names'], values, strict=True))
    predicted = {name: sum(native[k] for k in members) for name, members in case['groups'].items()}
    truth = {name: read(root / file) for name, file in case['truth'].items()}
    left, right = case['score_frames']
    scores = score(mix, predicted, truth, report['boundaries'], left, right)
    row = dict(id=key, track=case['track'], split=case['split'], model=model, setting=config['name'],
               recipe=recipe, **measured, **scores)
    atomic(result, row)
    return row


def paired(rows, baseline):
    result = {}
    for name in sorted({r['setting'] for r in rows} - {baseline}):
        base = {r['track']: r for r in rows if r['setting'] == baseline}
        pairs = [(r, base[r['track']]) for r in rows if r['setting'] == name and r['track'] in base]
        if not pairs:
            continue
        def summary(values):
            if not values:
                return None
            rng = np.random.default_rng(42)
            ci = np.percentile([np.median(rng.choice(values, len(values))) for _ in range(1000)], [2.5, 97.5])
            return dict(n=len(values), median=statistics.median(values), worst=min(values),
                        bootstrap95=ci.tolist() if len(values) >= 3 else None)
        deltas = {}
        for stem in pairs[0][0]['stems']:
            deltas[stem] = {metric: summary([a['stems'][stem][metric] - b['stems'][stem][metric]
                             for a, b in pairs if all(r['stems'][stem][metric] is not None for r in (a, b))])
                            for metric in ('sdr_db', 'si_sdr_db')}
        result[name] = dict(deltas=deltas, warm_time_saved=summary([
            1 - a['report']['median_s'] / b['report']['median_s'] for a, b in pairs
            if a['report']['median_s'] and b['report']['median_s']]))
    return result


def frontier(rows):
    # Compare only fully paired material and active stems with both defined metrics.
    tracks = {r['track'] for r in rows}
    by_setting = {k: {r['track']: r for r in rows if r['setting'] == k}
                  for k in {r['setting'] for r in rows}}
    if len(by_setting) < 2 or any(set(group) != tracks for group in by_setting.values()):
        return []
    metrics = ('sdr_db', 'si_sdr_db')
    points = {}
    for key, group in by_setting.items():
        durations = [r['report']['median_s'] for r in group.values()]
        if not all(durations):
            return []
        values = [-statistics.median(durations)]
        for stem in sorted(rows[0]['stems']):
            active = [r['stems'][stem] for r in group.values() if r['stems'][stem]['active']]
            if active:
                for metric in metrics:
                    if any(s[metric] is None for s in active):
                        return []
                    values.append(statistics.median(s[metric] for s in active))
        if len(values) == 1:
            return []
        points[key] = np.array(values)
    return sorted(k for k, point in points.items() if not any(
        np.all(other >= point) and np.any(other > point) for other in points.values()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--guard-780m', action='store_true', help='Require local Linux AMD sensors and 12 h budget')
    args = parser.parse_args()
    settings = json.loads(args.manifest.read_text())
    args.output.mkdir(parents=True, exist_ok=True)
    if len({x['name'] for x in settings['settings']}) != len(settings['settings']):
        parser.error('Use unique setting names')
    if settings['baseline'] not in {x['name'] for x in settings['settings']}:
        parser.error('The baseline must be one of the tested settings')
    groups = {}
    seen = set()
    for i, clip in enumerate(settings['clips']):
        case = dict(settings['common'], **clip)
        if set(clip) & {'weights', 'runtime', 'model', 'flags', 'groups'}:
            parser.error('Use the same model, runtime, flags and grouping across clips')
        if case['track'] in seen:
            parser.error('Use independent tracks for screening and validation')
        seen.add(case['track'])
        bucket = groups.setdefault(case['split'], [])
        for config in settings['settings'][::1 if i % 2 == 0 else -1]:
            row = execute(case, config, args.manifest.parent, args.output, args.guard_780m)
            bucket.append(row)
            print(row['id'], row['track'], row['setting'], flush=True)
            atomic(args.output / 'summary.json', {k: dict(pairs=paired(v, settings['baseline']),
                   frontier=frontier(v) if len({r['setting'] for r in v}) == len(settings['settings']) else [])
                   for k, v in groups.items()})


if __name__ == '__main__':
    main()
