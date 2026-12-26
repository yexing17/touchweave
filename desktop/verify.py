"""Local M0 release probes. No ADB calls or Android device required."""
from pathlib import Path
import argparse
import json
import math
import re
import statistics
import subprocess
import time

ROOT = Path(__file__).resolve().parent / 'target'
EXE = ROOT / 'm0-win64' / 'touchweave-m0.exe'


def run(*args):
    start = time.perf_counter()
    proc = subprocess.run([str(EXE), *args], capture_output=True, timeout=18)
    elapsed = round((time.perf_counter()-start)*1000, 2)
    if proc.returncode or proc.stderr:
        raise RuntimeError((proc.returncode, proc.stderr[:500]))
    values = {k: float(v) for k, v in re.findall(r'(\w+)=([\d.]+)', proc.stdout.decode())}
    values['process_total_ms'] = elapsed
    return values


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('-n', type=int, default=20)
    args = parser.parse_args()
    sample = ROOT / 'bench.twv'
    output = ROOT / 'measurements.json'
    results = {'first_run': run('--probe'), 'home': [], 'decode': []}
    for key, cmd in [('home', ['--probe']), ('decode', ['--bench', str(sample)])]:
        for _ in range(args.n):
            item = run(*cmd)
            if key == 'decode' and item['frames'] != 180:
                raise ValueError(item)
            if key == 'home' and not item.get('home_gpu_ms'):
                raise ValueError(item)
            results[key].append(item)
            output.write_text(json.dumps(results, indent=2), encoding='utf8')
        for name in results[key][0]:
            values = sorted(v[name] for v in results[key])
            print(key, name, 'n', len(values), 'median', round(statistics.median(values), 2),
                  'p95', values[math.ceil(.95 * len(values))-1], flush=True)


if __name__ == '__main__':
    main()
