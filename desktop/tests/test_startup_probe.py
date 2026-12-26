"""Tests for the Windows interactive warm-start sampler (desktop/startup_probe.py).

All tests run headlessly. No TouchWeave window, ADB, or phone is touched.
Windows-only tests compile the UIA helper and invoke its usage output only.
"""
import io
import json
import os
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

DESKTOP = Path(__file__).resolve().parent.parent
if str(DESKTOP) not in sys.path:
    sys.path.insert(0, str(DESKTOP))

import perf_report
import startup_probe


def make_raw(samples=None, *, display_hz=32, package=None, warmup=None,
             aborted='', preconditions=None):
    if samples is None:
        samples = [
            {'attempt': i + 1, 'ok': True, 'ms': 450.0 + i}
            for i in range(20)
        ]
    if package is None:
        package = {
            'exe_bytes': 13854720,
            'expanded_bytes': 30924756,
            'cache_files': 12,
            'compressed_mib': 13.213,
            'expanded_mib': 29.492,
            'cache_mib': 29.492,
            'total_disk_mib': 42.705,
        }
    if warmup is None:
        warmup = [{'index': 1, 'ok': True, 'ms': 700.0}]
    return {
        'schema': startup_probe.RAW_SCHEMA,
        'exe': 'TouchWeave-M0-7557c54-Windows-x64.exe',
        'environment': {
            'machine': 'Windows x64 interactive desktop',
            'os': 'Windows-10-10.0.19041-SP0',
            'display_hz': display_hz,
            'screen': [1920, 1080],
            'source': 'desktop/startup_probe.py + desktop/uia_start_probe.cs',
        },
        'preconditions': preconditions or {
            'target_version': '7557c54',
            'cache_present_before': True,
            'cache_present_after': True,
            'cache_dir_label': '%LOCALAPPDATA%\\TouchWeave\\M0\\7557c54',
            'interactive': True,
            'preexisting_instances': 0,
            'warmup_attempts': len(warmup),
        },
        'package': package,
        'warmup': warmup,
        'samples': samples,
        'aborted': aborted,
    }


class BuildSuiteTest(unittest.TestCase):
    def test_valid_warm_samples_and_package_are_perf_report_compatible(self):
        raw = make_raw()
        suite = startup_probe.build_suite(raw)
        self.assertEqual(suite['schema'], 'touchweave.perf.v1')
        self.assertIs(suite['synthetic'], False)
        self.assertEqual(suite['environment']['display_hz'], 32)

        report = perf_report.build_report(suite)
        groups = {g['metric']: g for g in report['groups']}
        start = groups['start_interactive']
        self.assertEqual(start['build'], 'new')
        self.assertEqual(start['transport'], 'none')
        self.assertEqual(start['phase'], 'warm')
        self.assertEqual(start['condition'], 'uia_home_controls_ready')
        self.assertEqual(start['valid_samples'], 20)
        self.assertEqual(start['failure_count'], 0)
        self.assertEqual(start['total_attempts'], 20)
        self.assertEqual(start['median_ms'], 459.5)
        # Nearest rank: ceil(0.95 * 20) - 1 = index 18.
        self.assertEqual(start['p95_ms'], 468.0)
        self.assertEqual(start['budget']['limit'], 600.0)
        self.assertEqual(start['status'], 'pass')

        compressed = groups['package_compressed']
        self.assertEqual(compressed['valid_samples'], 1)
        self.assertEqual(compressed['variant'], 'full_offline')
        self.assertEqual(compressed['status'], 'pass')
        self.assertEqual(compressed['median_MiB'], 13.213)
        self.assertEqual(compressed['package']['resources']['cache_mib'],
                         {'median': 29.492, 'max': 29.492})
        self.assertEqual(compressed['package']['resources']['total_disk_mib'],
                         {'median': 42.705, 'max': 42.705})
        expanded = groups['package_expanded']
        self.assertEqual(expanded['status'], 'pass')
        self.assertEqual(expanded['median_MiB'], 29.492)

        self.assertTrue(report['acceptance_eligible'])
        # No old baseline and no USB/wireless coverage: never an overall pass.
        self.assertEqual(report['acceptance_status'], 'baseline_insufficient')
        gap_metrics = {(g['metric'], g['transport'], g['phase'], g['reason'])
                       for g in report['gaps']}
        self.assertIn(('start_interactive', 'usb', 'warm', 'untested'), gap_metrics)
        self.assertIn(('start_interactive', 'wireless', 'warm', 'untested'), gap_metrics)
        self.assertIn(('presentation_fps', 'usb', 'steady', 'untested'), gap_metrics)

        for sample in suite['samples']:
            self.assertEqual(sample['evidence'], 'real_desktop')
            self.assertEqual(sample['build'], 'new')
            self.assertEqual(sample['phase'], 'warm' if sample['metric'] == 'start_interactive' else 'n/a')
            self.assertNotIn('7557c54.exe', json.dumps(sample))
            self.assertNotIn('Users', json.dumps(sample))

    def test_failures_are_retained_while_twenty_valid_samples_pass(self):
        samples = [
            {'attempt': 1, 'ok': False, 'ms': None, 'error': 'UIA home controls timeout'},
        ]
        samples += [
            {'attempt': i, 'ok': True, 'ms': 499.0 + i}
            for i in range(2, 22)
        ]
        raw = make_raw(samples)
        report = perf_report.build_report(startup_probe.build_suite(raw))
        start = [g for g in report['groups'] if g['metric'] == 'start_interactive'][0]
        self.assertEqual(start['valid_samples'], 20)
        self.assertEqual(start['failure_count'], 1)
        self.assertEqual(start['total_attempts'], 21)
        self.assertEqual(start['status'], 'pass')
        self.assertEqual(start['failures'][0]['sample_id'], 'warm-attempt-01')
        self.assertIn('UIA home controls timeout', start['failures'][0]['error'])
        self.assertEqual(start['median_ms'], 510.5)
        self.assertEqual(start['p95_ms'], 519.0)

    def test_missing_timing_with_ok_true_is_a_failure_and_shortfall_is_reported(self):
        samples = [
            {'attempt': i + 1, 'ok': True, 'ms': 400.0}
            for i in range(19)
        ] + [
            {'attempt': 20, 'ok': True, 'ms': None},
        ]
        raw = make_raw(samples)
        suite = startup_probe.build_suite(raw)
        report = perf_report.build_report(suite)
        start = [g for g in report['groups'] if g['metric'] == 'start_interactive'][0]
        self.assertEqual(start['valid_samples'], 19)
        self.assertEqual(start['failure_count'], 1)
        self.assertEqual(start['total_attempts'], 20)
        self.assertEqual(start['status'], 'insufficient_samples')
        failure = start['failures'][0]
        self.assertEqual(failure['sample_id'], 'warm-attempt-20')
        self.assertIn('timing', failure['error'].lower())

    def test_warmup_failure_and_aborted_run_are_recorded_as_failures(self):
        raw = make_raw(
            samples=[],
            warmup=[{'index': 1, 'ok': False, 'ms': None, 'error': 'home controls timeout'}],
            aborted='warmup failed: home controls timeout',
        )
        suite = startup_probe.build_suite(raw)
        start_samples = [s for s in suite['samples'] if s['metric'] == 'start_interactive']
        self.assertEqual(len(start_samples), 1)
        self.assertFalse(start_samples[0]['ok'])
        self.assertIsNone(start_samples[0]['value'])
        self.assertEqual(start_samples[0]['sample_id'], 'warmup-01')
        self.assertIn('warmup failed', start_samples[0]['error'])
        report = perf_report.build_report(suite)
        start = [g for g in report['groups'] if g['metric'] == 'start_interactive'][0]
        self.assertEqual(start['valid_samples'], 0)
        self.assertEqual(start['failure_count'], 1)
        self.assertEqual(start['status'], 'untested')

        aborted_only = make_raw(samples=[], warmup=[], aborted='helper exited without samples')
        suite2 = startup_probe.build_suite(aborted_only)
        failures = [s for s in suite2['samples'] if s['metric'] == 'start_interactive']
        self.assertEqual(len(failures), 1)
        self.assertEqual(failures[0]['sample_id'], 'probe-01')
        self.assertIn('helper exited', failures[0]['error'])

    def test_invalid_raw_documents_are_rejected(self):
        for mutate in (
            lambda r: r.update(schema='wrong'),
            lambda r: r['environment'].pop('display_hz'),
            lambda r: r['environment'].update(display_hz=0),
            lambda r: r['environment'].update(display_hz=True),
            lambda r: r.update(package=[]),
            lambda r: r['package'].pop('total_disk_mib'),
            lambda r: r.update(samples='not-a-list'),
            lambda r: r['samples'].append('not-an-object'),
            lambda r: r.update(samples=[]),
        ):
            raw = make_raw()
            mutate(raw)
            with self.assertRaises(ValueError):
                startup_probe.build_suite(raw)


class PackageMetricsTest(unittest.TestCase):
    def test_measure_package_counts_exe_plus_single_expanded_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            exe = root / 'TouchWeave-M0-7557c54-Windows-x64.exe'
            exe.write_bytes(b'x' * (2 * 1024 * 1024))
            cache = root / 'cache'
            cache.mkdir()
            (cache / 'a.bin').write_bytes(b'a' * (3 * 1024 * 1024))
            (cache / 'b.bin').write_bytes(b'b' * (1 * 1024 * 1024))
            metrics = startup_probe.measure_package(exe, cache)
            self.assertEqual(metrics['exe_bytes'], 2 * 1024 * 1024)
            self.assertEqual(metrics['expanded_bytes'], 4 * 1024 * 1024)
            self.assertEqual(metrics['compressed_mib'], 2.0)
            self.assertEqual(metrics['expanded_mib'], 4.0)
            self.assertEqual(metrics['cache_mib'], 4.0)
            self.assertEqual(metrics['total_disk_mib'], 6.0)
            self.assertEqual(metrics['cache_files'], 2)

            missing = root / 'missing'
            with self.assertRaises(ValueError):
                startup_probe.measure_package(exe, missing)

    def test_cache_dir_for_extracts_version_from_exe_name(self):
        local = r'C:\Users\example\AppData\Local'
        got = startup_probe.cache_dir_for(
            Path(r'C:\somewhere\TouchWeave-M0-7557c54-Windows-x64.exe'),
            local_app_data=local,
        )
        self.assertEqual(got, Path(local) / 'TouchWeave' / 'M0' / '7557c54')
        self.assertEqual(startup_probe.cache_label_for('7557c54'),
                         '%LOCALAPPDATA%\\TouchWeave\\M0\\7557c54')
        with self.assertRaises(ValueError):
            startup_probe.cache_dir_for(Path('unexpected.exe'), local_app_data=local)


class CliFromRawTest(unittest.TestCase):
    def test_from_raw_writes_suite_and_report_without_launching(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw_path = root / 'raw.json'
            suite_path = root / 'suite.json'
            report_path = root / 'report.md'
            raw_path.write_text(json.dumps(make_raw()), encoding='utf8')
            out = io.StringIO()
            with redirect_stdout(out):
                code = startup_probe.main([
                    '--from-raw', str(raw_path),
                    '--suite-out', str(suite_path),
                    '--report-out', str(report_path),
                ])
            self.assertEqual(code, 0)
            suite = json.loads(suite_path.read_text(encoding='utf8'))
            self.assertEqual(suite['schema'], 'touchweave.perf.v1')
            self.assertIn('TouchWeave M0.3 performance report',
                          report_path.read_text(encoding='utf8'))
            # perf_report.py accepts it and never turns partial evidence into pass.
            proc = subprocess.run(
                [sys.executable, '-I', str(DESKTOP / 'perf_report.py'),
                 str(suite_path), '--format', 'json'],
                capture_output=True, text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            report = json.loads(proc.stdout)
            self.assertEqual(report['acceptance_status'], 'baseline_insufficient')
            proc = subprocess.run(
                [sys.executable, '-I', str(DESKTOP / 'perf_report.py'),
                 str(suite_path), '--format', 'json', '--strict'],
                capture_output=True, text=True,
            )
            self.assertEqual(proc.returncode, 1)

    def test_from_raw_returns_one_when_failures_exist_and_two_on_bad_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = make_raw(samples=[
                {'attempt': 1, 'ok': False, 'ms': None, 'error': 'probe timeout'},
                {'attempt': 2, 'ok': True, 'ms': 420.0},
            ])
            raw_path = root / 'raw.json'
            raw_path.write_text(json.dumps(raw), encoding='utf8')
            suite_path = root / 'suite.json'
            with redirect_stdout(io.StringIO()):
                code = startup_probe.main([
                    '--from-raw', str(raw_path), '--suite-out', str(suite_path),
                ])
            self.assertEqual(code, 1)
            suite = json.loads(suite_path.read_text(encoding='utf8'))
            self.assertTrue(any(s['ok'] is False for s in suite['samples']))

            bad = root / 'bad.json'
            bad.write_text('{"schema": "nope"}', encoding='utf8')
            err = io.StringIO()
            with redirect_stderr(err):
                code = startup_probe.main(['--from-raw', str(bad)])
            self.assertEqual(code, 2)
            self.assertIn('error', err.getvalue().lower())

    def test_live_path_uses_runner_and_sanitizes_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bin_dir = root / 'bin'
            bin_dir.mkdir()
            exe = bin_dir / 'TouchWeave-M0-7557c54-Windows-x64.exe'
            exe.write_bytes(b'x' * 4096)
            local = root / 'Local'
            cache = local / 'TouchWeave' / 'M0' / '7557c54'
            cache.mkdir(parents=True)
            (cache / 'touchweave-m0.exe').write_bytes(b'y' * 2048)
            raw_out = root / 'raw.json'
            suite_out = root / 'suite.json'
            report_out = root / 'report.md'
            seen = {}

            def fake_runner(config):
                seen.update(config)
                return {
                    'schema': 'touchweave.startup.helper.v1',
                    'interactive': True,
                    'display_hz': 32,
                    'screen': [1920, 1080],
                    'preexisting_instances': 0,
                    'warmup': [{'index': 1, 'ok': True, 'ms': 600.0}],
                    'samples': [
                        {'attempt': i + 1, 'ok': True, 'ms': 410.0 + i}
                        for i in range(config['samples'])
                    ],
                    'aborted': '',
                }

            with mock.patch.dict(os.environ, {'LOCALAPPDATA': str(local)}):
                with redirect_stdout(io.StringIO()):
                    code = startup_probe.main([
                        '--exe', str(exe), '--samples', '3', '--max-attempts', '4',
                        '--warmup', '1', '--display-hz', '32',
                        '--raw-out', str(raw_out), '--suite-out', str(suite_out),
                        '--report-out', str(report_out),
                    ], runner=fake_runner)
            self.assertEqual(code, 0)
            self.assertEqual(seen['exe'], str(exe.resolve()))
            self.assertEqual(seen['cache_dir'], str(cache.resolve()))
            self.assertEqual(seen['samples'], 3)
            self.assertEqual(seen['max_attempts'], 4)
            self.assertEqual(seen['warmup'], 1)
            self.assertEqual(seen['primary_name'], '打开演示')
            self.assertEqual(seen['secondary_name'], '仅离线')
            raw = json.loads(raw_out.read_text(encoding='utf8'))
            self.assertEqual(raw['schema'], startup_probe.RAW_SCHEMA)
            self.assertEqual(raw['environment']['display_hz'], 32)
            self.assertEqual(raw['preconditions']['cache_present_before'], True)
            self.assertEqual(raw['sampling']['mode'], 'home_path')
            self.assertEqual(raw['sampling']['exe_args'], [])
            self.assertEqual(raw['sampling']['response_timeout_ms'], 300)
            self.assertEqual(raw['sampling']['poll_interval_ms'], 8)
            self.assertEqual(raw['sampling']['max_attempts'], 4)
            self.assertFalse(raw['sampling']['transport_connection_attempted'])
            self.assertNotIn(str(root), json.dumps(raw, ensure_ascii=False))
            suite = json.loads(suite_out.read_text(encoding='utf8'))
            self.assertEqual(len([s for s in suite['samples']
                              if s['metric'] == 'start_interactive']), 3)
            self.assertIn('TouchWeave M0.3 performance report',
                          report_out.read_text(encoding='utf8'))

            err = io.StringIO()
            with redirect_stderr(err):
                code = startup_probe.main(['--exe', str(root / 'missing.exe')])
            self.assertEqual(code, 2)
            self.assertIn('error', err.getvalue().lower())

            err = io.StringIO()
            with redirect_stderr(err):
                code = startup_probe.main([
                    '--exe', str(exe), '--samples', '2', '--max-attempts', '1',
                ])
            self.assertEqual(code, 2)


@unittest.skipUnless(sys.platform == 'win32', 'Windows UIA helper only')
class HelperBuildTest(unittest.TestCase):
    def test_helper_compiles_and_prints_usage_without_touching_gui(self):
        if startup_probe.find_csc() is None:
            self.skipTest('csc.exe (.NET Framework 4.x) is not available')
        with tempfile.TemporaryDirectory() as tmp:
            helper = startup_probe.compile_helper(Path(tmp))
            self.assertTrue(helper.is_file())
            proc = subprocess.run(
                [str(helper), '--help'], capture_output=True, timeout=30,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
            text = (proc.stdout + proc.stderr).decode('utf-8', 'replace')
            self.assertEqual(proc.returncode, 0, text)
            self.assertIn('--exe', text)
            self.assertIn('--samples', text)
            self.assertIn('UIA', text)

    def test_helper_rejects_missing_arguments_without_launching(self):
        if startup_probe.find_csc() is None:
            self.skipTest('csc.exe (.NET Framework 4.x) is not available')
        with tempfile.TemporaryDirectory() as tmp:
            helper = startup_probe.compile_helper(Path(tmp))
            proc = subprocess.run(
                [str(helper)], capture_output=True, timeout=30,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
            self.assertEqual(proc.returncode, 2)


if __name__ == '__main__':
    unittest.main()
