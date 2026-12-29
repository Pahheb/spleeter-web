"""Make a compact Markdown table from offline api.benchmark logs. No source paths."""
import argparse
import json
from pathlib import Path


def reports(path):
    with path.open(errors='replace') as source:
        for line in source:
            if line.startswith('{"model":'):
                yield json.loads(line)


def table(paths):
    print('| Run | Audio s | Load s | First s | Warm s | End-to-end s | GPU MiB | RSS MiB | Max abs | Max rel L2 | Max spectral L2 | Min SER dB |')
    print('|' + ' --- |' * 12)
    for path in paths:
        for r in reports(path):
            def value(v, scale=1, fmt='.3f'):
                return format(v / scale, fmt) if v is not None else '–'

            def metric(key, fn=max):
                return value(fn((row[key] for row in r.get('differences', [])
                                 if row.get(key) is not None), default=None), fmt='.4g')

            row = [path.stem, value(r['duration_s']), value(r['load_s']),
                   value(r.get('first_s')), value(r['median_s']), value(r['end_to_end_s']),
                   value(r['peak_allocated_bytes'], 2**20, '.0f'),
                   value(r['host_max_rss_kib'], 1024, '.0f'), metric('max_abs'),
                   metric('relative_l2'), metric('spectral_l2'), metric('ser_db', min)]
            print('| ' + ' | '.join(row) + ' |')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('logs', type=Path, nargs='+')
    table(parser.parse_args().logs)
