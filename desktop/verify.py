"""Local M0 release probes. No ADB calls or Android device required."""
from pathlib import Path
import argparse
import json
import math
import re
import statistics
import subprocess
import sys
import time

DESKTOP_DIR = str(Path(__file__).resolve().parent)
if DESKTOP_DIR not in sys.path:
    sys.path.insert(0, DESKTOP_DIR)
import perf_report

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


def validate_item(stage, item):
    if not isinstance(item, dict):
        raise ValueError('%s probe returned non-object: %r' % (stage, item))
    if stage in ('first_run', 'home'):
        home = item.get('home_ms')
        gpu = item.get('home_gpu_ms')
        if not isinstance(home, (int, float)) or isinstance(home, bool) or home <= 0:
            raise ValueError('home probe missing positive home_ms: %r' % (item,))
        if not isinstance(gpu, (int, float)) or isinstance(gpu, bool) or gpu <= 0:
            raise ValueError('home probe missing positive home_gpu_ms: %r' % (item,))
    elif stage == 'decode':
        frames = item.get('frames')
        first = item.get('first_ms')
        fps = item.get('decode_fps')
        if frames != 180:
            raise ValueError('decode probe frames != 180: %r' % (item,))
        if not isinstance(first, (int, float)) or isinstance(first, bool) or first < 0:
            raise ValueError('decode probe missing first_ms: %r' % (item,))
        if not isinstance(fps, (int, float)) or isinstance(fps, bool) or fps <= 0:
            raise ValueError('decode probe missing decode_fps: %r' % (item,))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('-n', type=int, default=20)
    parser.add_argument(
        '--suite-out', type=Path,
        help='write touchweave.perf.v1 offline-probe suite for perf_report.py',
    )
    parser.add_argument(
        '--report', action='store_true',
        help='print the grouped offline-probe performance report after measuring',
    )
    args = parser.parse_args(argv)
    if args.n < 1:
        parser.error('-n must be a positive integer')
    sample = ROOT / 'bench.twv'
    output = ROOT / 'measurements.json'
    results = {'first_run': None, 'home': [], 'decode': [], 'failures': []}

    def record_failure(stage, attempt, exc):
        results['failures'].append({
            'stage': stage, 'attempt': attempt, 'error': str(exc)[:500],
        })
        output.write_text(json.dumps(results, indent=2), encoding='utf8')

    try:
        first = run('--probe')
        validate_item('first_run', first)
        results['first_run'] = first
    except Exception as exc:
        record_failure('first_run', 1, exc)
    output.write_text(json.dumps(results, indent=2), encoding='utf8')
    for key, cmd in [('home', ['--probe']), ('decode', ['--bench', str(sample)])]:
        for attempt in range(1, args.n + 1):
            try:
                item = run(*cmd)
                validate_item(key, item)
                results[key].append(item)
            except Exception as exc:
                record_failure(key, attempt, exc)
            output.write_text(json.dumps(results, indent=2), encoding='utf8')
        if not results[key]:
            print(key, 'no valid samples', 'failures', len(results['failures']), flush=True)
            continue
        for name in results[key][0]:
            values = sorted(v[name] for v in results[key] if name in v)
            if not values:
                continue
            print(key, name, 'n', len(values), 'median', round(statistics.median(values), 2),
                  'p95', values[math.ceil(.95 * len(values))-1], flush=True)
    if results['failures']:
        print('failures', len(results['failures']), flush=True)
    if args.suite_out:
        suite = perf_report.adapt_verify(results, environment={
            'machine': 'local-offline-verify-probe',
            'source': 'desktop/verify.py',
        })
        args.suite_out.write_text(json.dumps(suite, indent=2), encoding='utf8')
    if args.report:
        report = perf_report.build_report(perf_report.adapt_verify(results))
        print(perf_report.render_markdown(report))
    return 1 if results['failures'] else 0


if __name__ == '__main__':
    sys.exit(main())
