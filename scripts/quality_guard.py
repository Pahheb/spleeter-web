"""Optional Linux host guard for a local benchmark subprocess, never for a shared worker."""
import json
import os
from pathlib import Path
import signal
import subprocess
import time


def sensor(name):
    matches = [p.parent for p in Path('/sys/class/hwmon').glob('hwmon*/name')
               if p.read_text().strip() == name]
    if len(matches) != 1:
        raise RuntimeError(f'Cannot uniquely identify {name} sensor')
    return matches[0]


def monitor():
    gpu, cpu = sensor('amdgpu'), sensor('k10temp')
    for folder, label in ((gpu, 'edge'), (cpu, 'Tctl')):
        if (folder / 'temp1_label').read_text().strip().lower() != label.lower():
            raise RuntimeError(f'Cannot identify {label} temperature')
    device = gpu / 'device'

    def sample():
        def number(path):
            return int(path.read_text().strip())
        return dict(timestamp=time.time(), edge=number(gpu / 'temp1_input') / 1000,
                    tctl=number(cpu / 'temp1_input') / 1000,
                    available_mib=int(Path('/proc/meminfo').read_text().split('MemAvailable:')[1].split()[0]) // 1024,
                    busy=number(device / 'gpu_busy_percent'),
                    gtt=number(device / 'mem_info_gtt_used'), vram=number(device / 'mem_info_vram_used'))
    return sample


def safe(row):
    return 0 < row['edge'] < 78 and 0 < row['tctl'] < 90 and row['available_mib'] >= 4096


def guarded(cmd, stream, target, remaining):
    """Stop only a fresh local child process group. Keep raw samples after interrupted trials."""
    sample = monitor()
    deadline = time.monotonic() + 180
    while True:
        row = sample()
        if not safe(row):
            raise RuntimeError('Unsafe starting conditions')
        if row['edge'] < 56 and row['tctl'] < 62 and row['available_mib'] >= 8000 and row['busy'] < 20:
            break
        if time.monotonic() >= deadline:
            raise TimeoutError('Host did not become idle')
        time.sleep(2)
    if remaining <= 0:
        raise TimeoutError('Campaign budget exhausted')
    start = time.monotonic()
    with (target / f'{time.time_ns()}.sensors').open('x', buffering=1) as log:
        proc = subprocess.Popen(cmd, start_new_session=True, stdout=stream, stderr=subprocess.STDOUT)
        try:
            while proc.poll() is None:
                row = sample()
                row['active_s'] = time.monotonic() - start
                print(json.dumps(row), file=log)
                if not safe(row) or row['active_s'] >= remaining:
                    raise RuntimeError('Benchmark stopped by resource guard')
                time.sleep(.05)
            if proc.returncode:
                raise subprocess.CalledProcessError(proc.returncode, cmd)
        finally:
            if proc.poll() is None:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait()
    return time.monotonic() - start


def remaining_seconds(output):
    total = 0.
    for path in output.glob('*/*.sensors'):
        with path.open() as stream:
            last = None
            for line in stream:
                last = line
            if last:
                total += json.loads(last)['active_s']
    return 12 * 3600 - total
