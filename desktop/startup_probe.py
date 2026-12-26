"""Windows interactive warm-start sampler for the TouchWeave one-file EXE.

The sampler launches the real outer EXE (never a --probe path), times from
just before process creation until the home screen is operable as judged by
UI Automation: the primary and secondary home controls are enabled, visible,
support invocation (without invoking them), and the window answers a bounded
message/UIA liveness check. Only processes and windows created by this run are
inspected or closed. The raw JSON keeps every failed attempt; the generated
suite follows touchweave.perf.v1 and is accepted by desktop/perf_report.py.

Windows-only live sampling is in uia_start_probe.cs (compiled on demand).
This module and its tests run headlessly; no phone or existing window is used.
"""
from pathlib import Path
import argparse
import json
import math
import os
import platform
import re
import subprocess
import sys
import time

DESKTOP_DIR = Path(__file__).resolve().parent
if str(DESKTOP_DIR) not in sys.path:
    sys.path.insert(0, str(DESKTOP_DIR))
import perf_report  # noqa: E402

RAW_SCHEMA = 'touchweave.startup.raw.v1'
HELPER_SCHEMA = 'touchweave.startup.helper.v1'
CONDITION = 'uia_home_controls_ready'
HELPER_SOURCE = DESKTOP_DIR / 'uia_start_probe.cs'
DEFAULT_OUT_DIR = DESKTOP_DIR / 'target' / 'perf'
CREATE_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
_VERSION_RE = re.compile(r'^TouchWeave-M0-([0-9a-fA-F]+)-Windows-x64\.exe$')
_MIB = 1024.0 * 1024.0


class ProbeError(RuntimeError):
    """Live probe setup or helper failure."""


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number):
        return None
    return number


def version_from_exe(exe):
    match = _VERSION_RE.match(Path(exe).name)
    if not match:
        raise ValueError('cannot derive version from target executable name: %s'
                         % Path(exe).name)
    return match.group(1).lower()


def cache_label_for(version):
    return '%%LOCALAPPDATA%%\\TouchWeave\\M0\\%s' % version


def cache_dir_for(exe, local_app_data=None):
    version = version_from_exe(exe)
    local = local_app_data or os.environ.get('LOCALAPPDATA')
    if not local:
        raise ValueError('LOCALAPPDATA is not available')
    return Path(local) / 'TouchWeave' / 'M0' / version


def measure_package(exe, cache_dir):
    """Measure the compressed EXE and its single expanded on-disk cache.

    cache_mib is the expanded payload used by the launcher; total_disk_mib is
    EXE plus that payload counted once (no duplicate cache addition).
    """
    exe = Path(exe)
    cache_dir = Path(cache_dir)
    if not exe.is_file():
        raise ValueError('target executable does not exist: %s' % exe.name)
    if not cache_dir.is_dir():
        raise ValueError('warm package cache directory is missing')
    files = sorted(path for path in cache_dir.iterdir() if path.is_file())
    if not files:
        raise ValueError('warm package cache directory is empty')
    exe_bytes = exe.stat().st_size
    expanded_bytes = sum(path.stat().st_size for path in files)
    return {
        'exe_bytes': exe_bytes,
        'expanded_bytes': expanded_bytes,
        'cache_files': len(files),
        'compressed_mib': round(exe_bytes / _MIB, 3),
        'expanded_mib': round(expanded_bytes / _MIB, 3),
        'cache_mib': round(expanded_bytes / _MIB, 3),
        'total_disk_mib': round((exe_bytes + expanded_bytes) / _MIB, 3),
    }


def _failure_sample(sample_id, error):
    return {
        'build': 'new',
        'transport': 'none',
        'phase': 'warm',
        'metric': 'start_interactive',
        'condition': CONDITION,
        'evidence': 'real_desktop',
        'value': None,
        'ok': False,
        'sample_id': sample_id,
        'error': str(error or 'startup probe failed')[:500],
    }


def _clean_error(error):
    text = str(error or '').strip()
    return text[:500] if text else 'startup probe failed'


def build_suite(raw):
    """Convert canonical raw probe output into a touchweave.perf.v1 suite."""
    if not isinstance(raw, dict) or raw.get('schema') != RAW_SCHEMA:
        raise ValueError('raw document must declare schema %s' % RAW_SCHEMA)
    env = raw.get('environment')
    if not isinstance(env, dict):
        raise ValueError('raw environment must be an object')
    display_hz = _number(env.get('display_hz'))
    if display_hz is None or display_hz <= 0:
        raise ValueError('raw environment.display_hz must be a positive number')
    package = raw.get('package')
    if not isinstance(package, dict):
        raise ValueError('raw package must be an object')
    for key in ('compressed_mib', 'expanded_mib', 'cache_mib', 'total_disk_mib'):
        number = _number(package.get(key))
        if number is None or number < 0:
            raise ValueError('raw package.%s must be a non-negative number' % key)

    raw_samples = raw.get('samples')
    if not isinstance(raw_samples, list):
        raise ValueError('raw samples must be a list')
    warmup = raw.get('warmup')
    if warmup is None:
        warmup = []
    if not isinstance(warmup, list):
        raise ValueError('raw warmup must be a list')
    failed_warmups = [
        item for item in warmup
        if isinstance(item, dict) and item.get('ok') is not True
    ]
    aborted = str(raw.get('aborted') or '').strip()
    if not raw_samples and not aborted and not failed_warmups:
        raise ValueError('raw document has no startup attempts')

    out = []
    if not raw_samples:
        warmup_index = 1
        if failed_warmups:
            first = failed_warmups[0]
            if isinstance(first.get('index'), int) and first['index'] > 0:
                warmup_index = first['index']
        sample_id = ('warmup-%02d' % warmup_index) if failed_warmups else 'probe-01'
        detail = aborted or _clean_error(
            failed_warmups[0].get('error') if failed_warmups else ''
        )
        out.append(_failure_sample(sample_id, detail))
    else:
        for index, item in enumerate(raw_samples, 1):
            if not isinstance(item, dict):
                raise ValueError('each raw sample must be an object')
            if item.get('ok') is not True:
                attempt = item.get('attempt', index)
                sample_id = 'warm-attempt-%02d' % (
                    attempt if isinstance(attempt, int) and attempt > 0 else index
                )
                out.append(_failure_sample(
                    sample_id, _clean_error(item.get('error')) if item.get('error')
                    else 'startup probe failed'
                ))
                continue
            ms = _number(item.get('ms'))
            if ms is None:
                ms = _number(item.get('launch_to_interactive_ms'))
            attempt = item.get('attempt', index)
            sample_id = 'warm-attempt-%02d' % (
                attempt if isinstance(attempt, int) and attempt > 0 else index
            )
            if ms is None or ms <= 0:
                out.append(_failure_sample(
                    sample_id, 'startup timing missing or invalid'
                ))
                continue
            out.append({
                'build': 'new',
                'transport': 'none',
                'phase': 'warm',
                'metric': 'start_interactive',
                'condition': CONDITION,
                'evidence': 'real_desktop',
                'value': round(ms, 2),
                'ok': True,
                'sample_id': sample_id,
            })
        for w_index, item in enumerate(failed_warmups, 1):
            if not isinstance(item, dict):
                continue
            idx = item.get('index') if isinstance(item.get('index'), int) else w_index
            out.insert(len(out), _failure_sample(
                'warmup-%02d' % idx,
                _clean_error(item.get('error') or 'warmup failed'),
            ))
        if aborted and raw_samples:
            out.append(_failure_sample('probe-01', aborted))

    resources = {
        'cache_mib': round(float(package['cache_mib']), 3),
        'total_disk_mib': round(float(package['total_disk_mib']), 3),
    }
    for metric, key, sample_id in (
        ('package_compressed', 'compressed_mib', 'package-compressed'),
        ('package_expanded', 'expanded_mib', 'package-expanded'),
    ):
        out.append({
            'build': 'new',
            'transport': 'none',
            'phase': 'n/a',
            'metric': metric,
            'variant': 'full_offline',
            'evidence': 'real_desktop',
            'value': round(float(package[key]), 3),
            'ok': True,
            'resources': dict(resources),
            'sample_id': sample_id,
        })

    clean_env = dict(env)
    clean_env['display_hz'] = display_hz
    return {
        'schema': perf_report.SCHEMA,
        'synthetic': False,
        'environment': clean_env,
        'samples': out,
    }


def find_csc():
    if sys.platform != 'win32':
        return None
    root = os.environ.get('SystemRoot', r'C:\Windows')
    for sub in (
        r'Microsoft.NET\Framework64\v4.0.30319\csc.exe',
        r'Microsoft.NET\Framework\v4.0.30319\csc.exe',
    ):
        candidate = Path(root) / sub
        if candidate.is_file():
            return candidate
    return None


def _decode(data):
    if not data:
        return ''
    try:
        return data.decode('utf-8')
    except UnicodeDecodeError:
        return data.decode('mbcs' if sys.platform == 'win32' else 'latin-1',
                           'replace')


def compile_helper(build_dir):
    if sys.platform != 'win32':
        raise ProbeError('the UIA helper can only be built on Windows')
    csc = find_csc()
    if csc is None:
        raise ProbeError('csc.exe (.NET Framework 4.x) is not available')
    if not HELPER_SOURCE.is_file():
        raise ProbeError('missing helper source: %s' % HELPER_SOURCE.name)
    build_dir = Path(build_dir)
    build_dir.mkdir(parents=True, exist_ok=True)
    out = build_dir / 'uia_start_probe.exe'
    try:
        if out.is_file() and out.stat().st_mtime >= HELPER_SOURCE.stat().st_mtime:
            return out
    except OSError:
        pass
    wpf = csc.parent / 'WPF'
    refs = [
        wpf / 'UIAutomationClient.dll',
        wpf / 'UIAutomationTypes.dll',
        wpf / 'WindowsBase.dll',
    ]
    missing = [str(ref) for ref in refs if not ref.is_file()]
    if missing:
        raise ProbeError('missing UIA reference assemblies: %s' % ', '.join(missing))
    cmd = [
        str(csc), '/nologo', '/target:exe', '/platform:x64', '/optimize+',
        '/codepage:65001',
        '/r:' + str(refs[0]),
        '/r:' + str(refs[1]),
        '/r:' + str(refs[2]),
        '/out:' + str(out), str(HELPER_SOURCE),
    ]
    proc = subprocess.run(
        cmd, cwd=str(build_dir), stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, timeout=120, creationflags=CREATE_NO_WINDOW,
    )
    if proc.returncode != 0 or not out.is_file():
        raise ProbeError('failed to compile UIA helper (exit %s): %s'
                         % (proc.returncode, _decode(proc.stdout)[:400]))
    return out


def _stop_process_tree(pid):
    if sys.platform != 'win32':
        return
    try:
        subprocess.run(
            ['taskkill', '/PID', str(pid), '/T', '/F'],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15,
            creationflags=CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def helper_command(config, helper):
    return [
        str(helper),
        '--exe', str(config['exe']),
        '--cache-dir', str(config['cache_dir']),
        '--out', str(config['out']),
        '--samples', str(config['samples']),
        '--max-attempts', str(config['max_attempts']),
        '--warmup', str(config['warmup']),
        '--timeout-ms', str(config['timeout_ms']),
        '--response-timeout-ms', str(config['response_timeout_ms']),
        '--exit-timeout-ms', str(config['exit_timeout_ms']),
        '--settle-ms', str(config['settle_ms']),
        '--primary-name', str(config['primary_name']),
        '--secondary-name', str(config['secondary_name']),
    ]


def run_helper_probe(config):
    build_dir = Path(config.get('helper_dir') or DEFAULT_OUT_DIR)
    helper = compile_helper(build_dir)
    out_path = Path(config['out'])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    timeout_s = (
        (config['warmup'] + config['max_attempts'])
        * (config['timeout_ms'] + config['exit_timeout_ms']
           + config['settle_ms'] + 1500) / 1000.0
        + 120.0
    )
    proc = subprocess.Popen(
        helper_command(config, helper), stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, creationflags=CREATE_NO_WINDOW,
    )
    try:
        stdout, stderr = proc.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        _stop_process_tree(proc.pid)
        try:
            proc.communicate(timeout=10)
        except (subprocess.TimeoutExpired, OSError):
            proc.kill()
        raise ProbeError('UIA helper timed out after %.0f s; stopped its process tree'
                         % timeout_s)
    if not out_path.is_file():
        detail = _decode(stderr) or _decode(stdout)
        raise ProbeError('UIA helper produced no JSON (exit %s): %s'
                         % (proc.returncode, detail[:300]))
    try:
        payload = json.loads(out_path.read_text(encoding='utf8'))
    except (OSError, ValueError) as exc:
        raise ProbeError('cannot read UIA helper output: %s' % exc)
    if not isinstance(payload, dict) or payload.get('schema') != HELPER_SCHEMA:
        raise ProbeError('UIA helper output has an unexpected schema')
    return payload


def _assemble_raw(exe, cache_dir, cache_before, helper, args, version):
    if helper.get('interactive') is not True:
        raise ProbeError('UIA helper reports a non-interactive desktop session')
    display_hz = args.display_hz if args.display_hz is not None else helper.get('display_hz')
    display_hz = _number(display_hz)
    if display_hz is None or display_hz <= 0:
        raise ValueError('display refresh rate unavailable; pass --display-hz')
    package = measure_package(exe, cache_dir)
    warmup = helper.get('warmup')
    samples = helper.get('samples')
    if not isinstance(warmup, list) or not isinstance(samples, list):
        raise ProbeError('UIA helper output is missing warmup/samples lists')
    os_name = helper.get('os')
    if not isinstance(os_name, str) or not os_name:
        os_name = platform.platform()
    screen = helper.get('screen')
    environment = {
        'machine': 'Windows x64 interactive desktop',
        'os': os_name,
        'display_hz': int(display_hz) if float(display_hz).is_integer() else display_hz,
        'source': 'desktop/startup_probe.py + desktop/uia_start_probe.cs',
        'notes': (
            'Process creation of the real one-file EXE to UIA home controls '
            'ready and non-blocking response; warm process restart with '
            'existing package cache.'
        ),
    }
    if isinstance(screen, list) and len(screen) == 2:
        environment['screen'] = screen
    preexisting = helper.get('preexisting_instances')
    if not isinstance(preexisting, int):
        preexisting = 0
    preconditions = {
        'target_version': version,
        'cache_present_before': bool(cache_before),
        'cache_present_after': cache_dir.is_dir(),
        'cache_dir_label': cache_label_for(version),
        'interactive': True,
        'preexisting_instances': preexisting,
        'warmup_attempts': len(warmup),
    }
    return {
        'schema': RAW_SCHEMA,
        'exe': Path(exe).name,
        'target_samples': args.samples,
        'sampling': {
            'mode': 'home_path',
            'exe_args': [],
            'device_discovery': 'normal asynchronous home-page list only; no selection',
            'transport_connection_attempted': False,
            'warmup_launches': args.warmup,
            'target_valid_samples': args.samples,
            'max_attempts': (
                args.max_attempts if args.max_attempts is not None
                else args.samples + 5
            ),
            'poll_interval_ms': 8,
            'timeout_ms': args.timeout_ms,
            'response_timeout_ms': args.response_timeout_ms,
            'exit_timeout_ms': args.exit_timeout_ms,
            'settle_ms': args.settle_ms,
            'primary_control': args.primary_name,
            'secondary_control': args.secondary_name,
            'timing_start': (
                'immediately before Process.Start of outer one-file EXE'
            ),
            'timing_end': (
                'UIA home controls enabled/visible/invokable plus bounded '
                'WM_NULL and UIA reread response check'
            ),
            'overhead_excluded': [
                'helper compilation and helper startup',
                'warm-up launches',
                'window close and cleanup wait',
                'inter-sample settle delay',
            ],
            'overhead_included': [
                'launcher package validation and extraction check',
                'inner process, window, GPU and accessibility init',
                'UIA tree queries and ~8 ms polling interval',
            ],
        },
        'environment': environment,
        'preconditions': preconditions,
        'package': package,
        'warmup': warmup,
        'samples': samples,
        'aborted': helper.get('aborted') or '',
    }


def _required_target(raw):
    target = raw.get('target_samples') if isinstance(raw, dict) else None
    if isinstance(target, int) and not isinstance(target, bool) and target > 0:
        return target
    return 20


def _suite_ok(suite, required):
    start = [s for s in suite['samples'] if s['metric'] == 'start_interactive']
    valid = [s for s in start if s.get('ok') is True]
    failures = [s for s in start if s.get('ok') is not True]
    return not failures and len(valid) >= required


def _write_outputs(suite, args):
    report = perf_report.build_report(suite)
    suite_path = Path(args.suite_out)
    suite_path.parent.mkdir(parents=True, exist_ok=True)
    suite_path.write_text(
        json.dumps(suite, ensure_ascii=False, indent=2) + '\n', encoding='utf8'
    )
    markdown_text = perf_report.render_markdown(report)
    if args.report_out:
        report_path = Path(args.report_out)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(markdown_text, encoding='utf8')
    if args.report:
        print(markdown_text, end='')
    else:
        start = [g for g in report['groups'] if g['metric'] == 'start_interactive']
        if start:
            g = start[0]
            print('warm_start valid=%s failures=%s attempts=%s median_ms=%s p95_ms=%s status=%s'
                  % (g['valid_samples'], g['failure_count'], g['total_attempts'],
                     g['median_ms'], g['p95_ms'], g['status']))
        else:
            print('warm_start no valid start_interactive group')
    return report


def main(argv=None, runner=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exe', type=Path, help='absolute path to the outer one-file EXE')
    parser.add_argument('--from-raw', type=Path,
                        help='rebuild suite/report from existing canonical raw JSON')
    parser.add_argument('--samples', type=int, default=20,
                        help='valid warm samples required (default 20)')
    parser.add_argument('--max-attempts', type=int, default=None,
                        help='maximum launch attempts (default samples + 5)')
    parser.add_argument('--warmup', type=int, default=1,
                        help='untimed warm-up launches before measured attempts')
    parser.add_argument('--timeout-ms', type=int, default=10000)
    parser.add_argument('--response-timeout-ms', type=int, default=300)
    parser.add_argument('--exit-timeout-ms', type=int, default=5000)
    parser.add_argument('--settle-ms', type=int, default=150)
    parser.add_argument('--display-hz', type=float, default=None,
                        help='override detected display refresh rate')
    parser.add_argument('--primary-name', default='打开演示')
    parser.add_argument('--secondary-name', default='仅离线')
    parser.add_argument('--raw-out', type=Path,
                        default=DEFAULT_OUT_DIR / 'warm-start-raw.json')
    parser.add_argument('--suite-out', type=Path,
                        default=DEFAULT_OUT_DIR / 'warm-start-suite.json')
    parser.add_argument('--report-out', type=Path)
    parser.add_argument('--report', action='store_true',
                        help='print the perf_report markdown to stdout')
    args = parser.parse_args(argv)

    try:
        if args.from_raw and args.exe:
            raise ValueError('provide either --exe or --from-raw, not both')
        if not args.from_raw and not args.exe:
            raise ValueError('provide --exe PATH or --from-raw PATH')
        if args.display_hz is not None:
            hz = _number(args.display_hz)
            if hz is None or hz <= 0:
                raise ValueError('--display-hz must be a positive number')
        if args.from_raw:
            raw = json.loads(Path(args.from_raw).read_text(encoding='utf8'))
            if not isinstance(raw, dict):
                raise ValueError('raw document must be an object')
            suite = build_suite(raw)
            _write_outputs(suite, args)
            return 0 if _suite_ok(suite, _required_target(raw)) else 1

        if args.samples < 1:
            raise ValueError('--samples must be a positive integer')
        max_attempts = (args.samples + 5) if args.max_attempts is None \
            else args.max_attempts
        if max_attempts < args.samples:
            raise ValueError('--max-attempts must be at least --samples')
        if args.warmup < 0:
            raise ValueError('--warmup must be non-negative')
        for name in ('timeout_ms', 'response_timeout_ms', 'exit_timeout_ms'):
            if getattr(args, name) < 1:
                raise ValueError('--%s must be positive' % name.replace('_', '-'))
        if args.settle_ms < 0:
            raise ValueError('--settle-ms must be non-negative')

        exe = Path(args.exe).resolve()
        if not exe.is_file():
            raise ValueError('target executable does not exist: %s' % exe.name)
        version = version_from_exe(exe)
        cache_dir = cache_dir_for(exe).resolve()
        cache_before = cache_dir.is_dir() and any(
            path.is_file() for path in cache_dir.iterdir()
        )
        if not cache_before and args.warmup < 1:
            raise ValueError(
                'warm package cache is missing; use --warmup 1 to prepare it first'
            )
        raw_out = Path(args.raw_out)
        raw_out.parent.mkdir(parents=True, exist_ok=True)
        helper_out = raw_out.with_name(raw_out.stem + '.helper.json')
        config = {
            'exe': str(exe),
            'cache_dir': str(cache_dir),
            'out': str(helper_out),
            'samples': args.samples,
            'max_attempts': max_attempts,
            'warmup': args.warmup,
            'timeout_ms': args.timeout_ms,
            'response_timeout_ms': args.response_timeout_ms,
            'exit_timeout_ms': args.exit_timeout_ms,
            'settle_ms': args.settle_ms,
            'primary_name': args.primary_name,
            'secondary_name': args.secondary_name,
            'helper_dir': str(DEFAULT_OUT_DIR),
        }
        helper = (runner or run_helper_probe)(config)
        if not isinstance(helper, dict) or helper.get('schema') != HELPER_SCHEMA:
            raise ProbeError('UIA helper returned an unexpected payload')
        raw = _assemble_raw(exe, cache_dir, cache_before, helper, args, version)
        raw_out.write_text(
            json.dumps(raw, ensure_ascii=False, indent=2) + '\n', encoding='utf8'
        )
        suite = build_suite(raw)
        _write_outputs(suite, args)
        return 0 if _suite_ok(suite, args.samples) else 1
    except (OSError, ValueError, ProbeError, json.JSONDecodeError) as exc:
        print('error: %s' % exc, file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
