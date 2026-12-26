"""Synthetic fixture tests for the offline M0.3 performance report tool."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

DESKTOP = Path(__file__).resolve().parent.parent
if str(DESKTOP) not in sys.path:
    sys.path.insert(0, str(DESKTOP))

import perf_report
import verify as verify_module


def doc(samples, *, synthetic=True, display_hz=60):
    return {
        'schema': 'touchweave.perf.v1',
        'synthetic': synthetic,
        'environment': {
            'machine': 'synthetic-fixture',
            'os': 'Windows 10 x64',
            'display_hz': display_hz,
        },
        'samples': samples,
    }


def sample(value, *, build='new', transport='usb', phase='cold',
           metric='start_interactive', **extra):
    item = {
        'build': build, 'transport': transport, 'phase': phase,
        'metric': metric, 'value': value, 'ok': True,
    }
    item.update(extra)
    return item


class ReportBasicsTest(unittest.TestCase):
    def test_start_interactive_median_p95_and_budget_pass(self):
        values = list(range(100, 120))
        report = perf_report.build_report(doc([
            sample(v, sample_id='s%d' % i) for i, v in enumerate(values)
        ]))
        group = report['groups'][0]
        self.assertEqual(group['metric'], 'start_interactive')
        self.assertEqual(group['valid_samples'], 20)
        self.assertEqual(group['failure_count'], 0)
        self.assertEqual(group['median_ms'], 109.5)
        self.assertEqual(group['p95_ms'], 118.0)
        self.assertEqual(group['budget'], {'kind': 'p95_max', 'limit': 1500.0, 'unit': 'ms'})
        self.assertEqual(group['status'], 'pass')
        self.assertEqual(report['synthetic'], True)
        self.assertEqual(report['acceptance_eligible'], False)

    def test_invalid_dimensions_and_non_object_verify_input_are_rejected(self):
        with self.assertRaises(ValueError):
            perf_report.build_report(doc([sample(400, transport='bluetooth')]))
        with self.assertRaises(ValueError):
            perf_report.build_report(doc([sample(400, phase='lukewarm')]))
        with self.assertRaises(ValueError):
            perf_report.adapt_verify([])
        with self.assertRaises(ValueError):
            perf_report.build_report({
                'schema': 'touchweave.perf.v1', 'environment': [], 'samples': [],
            })
        with self.assertRaises(ValueError):
            perf_report.build_report({
                'schema': 'touchweave.perf.v1',
                'environment': {'display_hz': 60}, 'samples': [],
            })
        with self.assertRaises(ValueError):
            perf_report.build_report({
                'schema': 'touchweave.perf.v1', 'synthetic': False,
                'environment': {}, 'samples': [],
            })

    def test_missing_evidence_is_not_acceptance_eligible(self):
        samples = [
            sample(400, build='new', transport='usb', phase='cold',
                   metric='start_interactive')
            for _ in range(20)
        ]
        report = perf_report.build_report(doc(samples, synthetic=False))
        self.assertFalse(report['acceptance_eligible'])
        self.assertEqual(report['acceptance_status'], 'untested')
        self.assertTrue(any(
            gap['reason'] == 'untested' and 'evidence' in gap['detail'].lower()
            for gap in report['gaps']
        ))
        declared = [
            sample(400, build='new', transport='usb', phase='cold',
                   metric='start_interactive', evidence='real_desktop')
            for _ in range(20)
        ]
        report = perf_report.build_report(doc(declared, synthetic=False))
        self.assertTrue(report['acceptance_eligible'])
        self.assertEqual(report['acceptance_status'], 'baseline_insufficient')

    def test_all_failed_groups_do_not_crash_comparison(self):
        samples = [
            {'build': build, 'transport': 'usb', 'phase': 'cold',
             'metric': 'start_interactive', 'ok': False,
             'sample_id': build, 'error': 'boom'}
            for build in ('old', 'new')
        ]
        report = perf_report.build_report(doc(samples))
        self.assertEqual(len(report['groups']), 2)
        self.assertEqual([g['valid_samples'] for g in report['groups']], [0, 0])
        compared = report['comparisons'][0]
        self.assertEqual(compared['status'], 'baseline_insufficient')
        self.assertIsNone(compared['delta_p95_ms'])

    def test_failed_samples_are_counted_and_excluded_from_valid_threshold(self):
        values = list(range(100, 119))  # 19 valid
        samples = [sample(v, sample_id='ok%d' % i) for i, v in enumerate(values)]
        samples += [
            {'build': 'new', 'transport': 'usb', 'phase': 'cold',
             'metric': 'start_interactive', 'ok': False, 'value': 3000.0,
             'sample_id': 'bad1', 'error': 'probe timeout'},
            {'build': 'new', 'transport': 'usb', 'phase': 'cold',
             'metric': 'start_interactive', 'sample_id': 'bad2',
             'error': 'no home_ms field'},
        ]
        report = perf_report.build_report(doc(samples))
        group = report['groups'][0]
        self.assertEqual(group['valid_samples'], 19)
        self.assertEqual(group['failure_count'], 2)
        self.assertEqual(group['total_attempts'], 21)
        self.assertEqual(group['status'], 'insufficient_samples')
        self.assertEqual(
            [(f['sample_id'], f['error']) for f in group['failures']],
            [('bad1', 'probe timeout'), ('bad2', 'no home_ms field')],
        )
        self.assertEqual(group['p95_ms'], 118.0)

    def test_perf03_startup_discovery_and_first_frame_budgets(self):
        def group_for(metric, transport, phase, values, build='new', **extra):
            samples = [
                sample(v, metric=metric, transport=transport, phase=phase,
                       build=build, **extra)
                for v in values
            ]
            report = perf_report.build_report(doc(samples))
            self.assertEqual(len(report['groups']), 1)
            return report['groups'][0]

        warm_pass = group_for('start_interactive', 'usb', 'warm', [500] * 18 + [600, 600])
        self.assertEqual(warm_pass['budget'], {'kind': 'p95_max', 'limit': 600.0, 'unit': 'ms'})
        self.assertEqual(warm_pass['status'], 'pass')
        warm_fail = group_for('start_interactive', 'usb', 'warm', [500] * 18 + [601, 601])
        self.assertEqual(warm_fail['status'], 'fail')

        first = group_for('start_interactive', 'usb', 'first_install', [100] * 20)
        self.assertIsNone(first['budget'])
        self.assertEqual(first['status'], 'informational')

        usb_discovery = group_for('usb_discovery', 'usb', 'cold', [1900] * 20)
        self.assertEqual(usb_discovery['budget'], {'kind': 'p95_max', 'limit': 2000.0, 'unit': 'ms'})
        self.assertEqual(usb_discovery['status'], 'pass')
        wireless_discovery = group_for('usb_discovery', 'wireless', 'cold', [1900] * 20)
        self.assertIsNone(wireless_discovery['budget'])
        self.assertEqual(wireless_discovery['status'], 'informational')

        usb_first_frame = group_for('select_to_first_frame', 'usb', 'cold', [2400] * 20)
        self.assertEqual(usb_first_frame['budget'], {'kind': 'p95_max', 'limit': 2500.0, 'unit': 'ms'})
        self.assertEqual(usb_first_frame['status'], 'pass')
        usb_first_frame_fail = group_for(
            'select_to_first_frame', 'usb', 'warm', [2400] * 18 + [2600, 2600])
        self.assertEqual(usb_first_frame_fail['status'], 'fail')
        deploy = group_for('select_to_first_frame', 'usb', 'first_install', [9000] * 20)
        self.assertIsNone(deploy['budget'])
        self.assertEqual(deploy['status'], 'informational')
        wireless_frame = group_for('select_to_first_frame', 'wireless', 'cold', [9000] * 20)
        self.assertIsNone(wireless_frame['budget'])
        self.assertEqual(wireless_frame['status'], 'informational')

    def test_groups_split_by_build_transport_phase_and_wireless(self):
        samples = []
        for transport, phase, value in [
            ('usb', 'cold', 100), ('usb', 'warm', 200),
            ('wireless', 'cold', 300), ('wireless', 'warm', 400),
        ]:
            samples += [
                sample(value + i, transport=transport, phase=phase, build='old')
                for i in range(20)
            ]
            samples += [
                sample(value + 10 + i, transport=transport, phase=phase, build='new')
                for i in range(20)
            ]
        report = perf_report.build_report(doc(samples))
        dimensions = sorted(
            (g['build'], g['transport'], g['phase']) for g in report['groups']
        )
        self.assertEqual(dimensions, [
            ('new', 'usb', 'cold'), ('new', 'usb', 'warm'),
            ('new', 'wireless', 'cold'), ('new', 'wireless', 'warm'),
            ('old', 'usb', 'cold'), ('old', 'usb', 'warm'),
            ('old', 'wireless', 'cold'), ('old', 'wireless', 'warm'),
        ])

    def test_latency_comparison_uses_one_display_frame_and_reports_baseline_gaps(self):
        def pair(metric, old_val, new_val, *, old_n=20, new_n=20, hz=60):
            samples = []
            samples += [
                sample(old_val, build='old', transport='usb', phase='steady',
                       metric=metric, method='unified_clock')
                for _ in range(old_n)
            ]
            samples += [
                sample(new_val, build='new', transport='usb', phase='steady',
                       metric=metric, method='unified_clock')
                for _ in range(new_n)
            ]
            report = perf_report.build_report(doc(samples, display_hz=hz))
            return report, report['comparisons'][0]

        report, cmp = pair('input_to_phone', 50, 60)
        self.assertEqual(cmp['status'], 'pass')
        self.assertEqual(cmp['delta_p95_ms'], 10.0)
        self.assertAlmostEqual(cmp['limit_ms'], 1000.0 / 60.0)
        self.assertEqual(cmp['old']['valid_samples'], 20)
        self.assertEqual(cmp['new']['valid_samples'], 20)
        self.assertEqual(report['groups'][0]['status'], 'informational')

        _report, cmp = pair('input_to_phone', 50, 70)
        self.assertEqual(cmp['status'], 'fail')
        self.assertEqual(cmp['delta_p95_ms'], 20.0)

        _report, cmp = pair('phone_to_desktop', 50, 60, hz=120)
        self.assertEqual(cmp['status'], 'fail')
        self.assertAlmostEqual(cmp['limit_ms'], 1000.0 / 120.0)

        only_new = [
            sample(60, build='new', transport='wireless', phase='steady',
                   metric='phone_to_desktop', method='unified_clock')
            for _ in range(20)
        ]
        report = perf_report.build_report(doc(only_new))
        cmp = report['comparisons'][0]
        self.assertEqual(cmp['status'], 'baseline_insufficient')
        self.assertIsNone(cmp['delta_p95_ms'])
        self.assertIn('old', cmp['detail'].lower())

        _report, cmp = pair('input_to_phone', 50, 60, old_n=19)
        self.assertEqual(cmp['status'], 'baseline_insufficient')
        _report, cmp = pair('input_to_phone', 50, 60, new_n=19)
        self.assertEqual(cmp['status'], 'insufficient_samples')

        # Missing measurement method is incomplete evidence; game hint text and
        # static-frame estimates are explicitly excluded by the spec.
        samples = [
            sample(60, build='new', transport='usb', phase='steady',
                   metric='input_to_phone', method='game_hint_text')
            for _ in range(20)
        ] + [
            sample(50, build='old', transport='usb', phase='steady',
                   metric='input_to_phone', method='unified_clock')
            for _ in range(20)
        ]
        report = perf_report.build_report(doc(samples))
        new_group = [g for g in report['groups'] if g['build'] == 'new'][0]
        self.assertEqual(new_group['status'], 'fail')
        self.assertTrue(any('method' in issue.lower() or 'game_hint_text' in issue
                            for issue in new_group['method_issues']))
        cmp = [
            c for c in report['comparisons']
            if c['new'] is not None and c['method'] == 'game_hint_text'
        ][0]
        self.assertEqual(cmp['status'], 'fail')
        self.assertIn('method', cmp['detail'].lower())

        missing_method = [
            sample(60, build='new', transport='usb', phase='steady',
                   metric='input_to_phone')
            for _ in range(20)
        ]
        report = perf_report.build_report(doc(missing_method))
        self.assertEqual(report['groups'][0]['status'], 'partial')

        mixed_methods = [
            sample(50, build='old', transport='usb', phase='steady',
                   metric='input_to_phone', method='unified_clock')
            for _ in range(20)
        ] + [
            sample(55, build='new', transport='usb', phase='steady',
                   metric='input_to_phone', method='high_speed_camera')
            for _ in range(20)
        ]
        report = perf_report.build_report(doc(mixed_methods))
        self.assertEqual(
            sorted(g['method'] for g in report['groups']),
            ['high_speed_camera', 'unified_clock'],
        )
        new_comparison = [
            c for c in report['comparisons']
            if c['new'] is not None and c['new']['valid_samples'] == 20
        ][0]
        self.assertEqual(new_comparison['status'], 'baseline_insufficient')


class PackageSizeTest(unittest.TestCase):
    def package(self, metric, value, variant='full_offline', **extra):
        item = sample(value, build='new', transport='none', phase='n/a',
                      metric=metric, variant=variant, **extra)
        report = perf_report.build_report(doc([item]))
        self.assertEqual(len(report['groups']), 1)
        return report['groups'][0]

    def test_package_budgets_resources_and_slim_variant(self):
        full = self.package(
            'package_compressed', 13.19,
            resources={'cache_mib': 310.0, 'total_disk_mib': 340.0},
        )
        self.assertEqual(full['budget'], {'kind': 'value_max', 'limit': 20.0, 'unit': 'MiB'})
        self.assertEqual(full['status'], 'pass')
        self.assertEqual(full['package']['resources']['cache_mib'], {'median': 310.0, 'max': 310.0})
        self.assertEqual(full['package']['resources']['total_disk_mib'], {'median': 340.0, 'max': 340.0})

        over = self.package(
            'package_expanded', 50.1,
            resources={'cache_mib': 310.0, 'total_disk_mib': 340.0},
        )
        self.assertEqual(over['budget'], {'kind': 'value_max', 'limit': 50.0, 'unit': 'MiB'})
        self.assertEqual(over['status'], 'fail')

        missing_resources = self.package('package_compressed', 13.19)
        self.assertEqual(missing_resources['status'], 'partial')
        self.assertIn('resources', missing_resources['package']['missing_evidence'])

        slim = self.package('package_compressed', 4.2, variant='slim')
        self.assertIsNone(slim['budget'])
        self.assertEqual(slim['status'], 'informational')

    def test_slim_needs_no_baseline_and_old_over_budget_is_still_a_baseline(self):
        resources = {'cache_mib': 310.0, 'total_disk_mib': 340.0}
        slim_report = perf_report.build_report(doc([
            sample(4.2, build='new', transport='none', phase='n/a',
                   metric='package_compressed', variant='slim',
                   resources=resources),
        ]))
        self.assertEqual(slim_report['comparisons'][0]['status'], 'informational')
        self.assertNotIn(
            'baseline_insufficient',
            [gap['reason'] for gap in slim_report['gaps']],
        )

        samples = [
            sample(24.97, build='old', transport='none', phase='n/a',
                   metric='package_compressed', variant='full_offline',
                   resources=resources),
            sample(13.19, build='new', transport='none', phase='n/a',
                   metric='package_compressed', variant='full_offline',
                   resources=resources),
        ]
        report = perf_report.build_report(doc(samples))
        old = [g for g in report['groups'] if g['build'] == 'old'][0]
        self.assertEqual(old['status'], 'fail')
        self.assertEqual(report['comparisons'][0]['status'], 'pass')
        self.assertNotIn(
            'baseline_insufficient',
            [gap['reason'] for gap in report['gaps']],
        )

    def test_disallowed_old_latency_method_is_not_a_valid_baseline(self):
        samples = []
        for _ in range(20):
            samples.append(sample(
                50, build='old', transport='usb', phase='steady',
                metric='input_to_phone', method='game_hint_text',
            ))
            samples.append(sample(
                55, build='new', transport='usb', phase='steady',
                metric='input_to_phone', method='unified_clock',
            ))
        report = perf_report.build_report(doc(samples))
        new_comparison = [
            c for c in report['comparisons']
            if c['new'] is not None and c['method'] == 'unified_clock'
        ][0]
        self.assertEqual(new_comparison['status'], 'baseline_insufficient')


def sustained_sample(**overrides):
    series = []
    for i in range(7):
        series.append({
            't_s': i * 300.0,
            'presented_fps': 57.0,
            'latency_ms': 30.0 if i <= 2 else 31.0,
            'backlog_frames': 0,
            'cpu_pct': 15.0,
            'gpu_pct': 9.0,
            'memory_mib': 240.0,
        })
    item = sample(
        57.0, build='new', transport='usb', phase='steady',
        metric='presentation_fps', duration_s=1800.0,
        decode_mode='software', downgraded=False,
        source={'width': 2400, 'height': 1080, 'fps': 60, 'dynamic': True},
        residual_touches=0, leaked_tunnels=0,
        received_fps=60.0, decoded_fps=59.0, dropped_frames=12,
        resources={'cpu_pct': 15.0, 'gpu_pct': 9.0, 'memory_mib': 240.0},
        series=series,
    )
    item.update(overrides)
    return item


class SustainedPresentationTest(unittest.TestCase):
    def group_for(self, **overrides):
        report = perf_report.build_report(doc([sustained_sample(**overrides)]))
        self.assertEqual(len(report['groups']), 1)
        return report['groups'][0]

    def test_30min_pass_reports_pipeline_resources_and_stability(self):
        group = self.group_for()
        self.assertEqual(group['status'], 'pass')
        self.assertEqual(group['budget'], {'kind': 'mean_min', 'limit': 55.0, 'unit': 'fps'})
        sustained = group['sustained']
        self.assertEqual(sustained['duration_s'], 1800.0)
        self.assertTrue(sustained['duration_ok'])
        self.assertTrue(sustained['source_ok'])
        self.assertTrue(sustained['dynamic_source'])
        self.assertTrue(sustained['fps_ok'])
        self.assertEqual(sustained['residual_touches'], 0)
        self.assertEqual(sustained['leaked_tunnels'], 0)
        self.assertEqual(sustained['decode_mode'], 'software')
        self.assertAlmostEqual(sustained['latency_growth_ms'], 1.0, places=2)
        self.assertEqual(sustained['backlog_growth_frames'], 0.0)
        self.assertEqual(sustained['pipeline']['received_fps'], 60.0)
        self.assertEqual(sustained['pipeline']['decoded_fps'], 59.0)
        self.assertEqual(sustained['pipeline']['presented_fps'], 57.0)
        self.assertEqual(sustained['pipeline']['dropped_frames'], 12)
        self.assertEqual(sustained['resources']['cpu_pct'], {'median': 15.0, 'max': 15.0})
        self.assertEqual(sustained['resources']['memory_mib'], {'median': 240.0, 'max': 240.0})

    def test_short_run_static_low_fps_residuals_and_trends_fail(self):
        cases = [
            ({'duration_s': 1799.0}, 'duration'),
            ({'source': {'width': 2400, 'height': 1080, 'fps': 60, 'dynamic': False}}, 'dynamic'),
            ({'source': {'width': 1920, 'height': 1080, 'fps': 60, 'dynamic': True}}, 'source'),
            ({'value': 54.9}, 'fps'),
            ({'residual_touches': 1}, 'residual'),
            ({'leaked_tunnels': 1}, 'tunnel'),
        ]
        for overrides, marker in cases:
            group = self.group_for(**overrides)
            self.assertEqual(group['status'], 'fail', (marker, group))
            joined = ' '.join(group['sustained']['issues']).lower()
            self.assertIn(marker, joined, (marker, group['sustained']['issues']))

        growing_latency = [
            {'t_s': float(t), 'presented_fps': 57.0, 'latency_ms': latency,
             'backlog_frames': 0}
            for t, latency in [(0, 30), (360, 30), (720, 30), (1080, 60), (1440, 60), (1800, 60)]
        ]
        group = self.group_for(series=growing_latency)
        self.assertEqual(group['status'], 'fail')
        self.assertTrue(any('latency' in issue.lower() for issue in group['sustained']['issues']))

        growing_backlog = [
            {'t_s': float(t), 'presented_fps': 57.0, 'latency_ms': 30.0,
             'backlog_frames': backlog}
            for t, backlog in [(0, 0), (360, 0), (720, 0), (1080, 2), (1440, 2), (1800, 2)]
        ]
        group = self.group_for(series=growing_backlog)
        self.assertEqual(group['status'], 'fail')
        self.assertTrue(any('backlog' in issue.lower() for issue in group['sustained']['issues']))

    def test_series_coverage_and_presented_fps_are_checked(self):
        short_span = [
            {'t_s': float(t), 'presented_fps': 57.0, 'latency_ms': 30.0,
             'backlog_frames': 0}
            for t in (0, 300, 600)
        ]
        group = self.group_for(series=short_span)
        self.assertEqual(group['status'], 'fail')
        self.assertTrue(any('span' in issue.lower() for issue in group['sustained']['issues']))

        two_points = [
            {'t_s': float(t), 'presented_fps': 57.0, 'latency_ms': 30.0,
             'backlog_frames': 0}
            for t in (0, 1800)
        ]
        group = self.group_for(series=two_points)
        self.assertEqual(group['status'], 'partial')
        self.assertIn('series', group['sustained']['missing_evidence'])

        no_presented = [
            {'t_s': float(t), 'latency_ms': 30.0, 'backlog_frames': 0}
            for t in (0, 600, 1200, 1800)
        ]
        group = self.group_for(series=no_presented)
        self.assertEqual(group['status'], 'partial')
        self.assertIn('series.presented_fps', group['sustained']['missing_evidence'])

        low_series = [
            {'t_s': float(t), 'presented_fps': 40.0, 'latency_ms': 30.0,
             'backlog_frames': 0}
            for t in (0, 600, 1200, 1800)
        ]
        group = self.group_for(series=low_series)
        self.assertEqual(group['status'], 'fail')
        self.assertTrue(any('presented' in issue.lower() for issue in group['sustained']['issues']))

    def test_downgrade_cannot_hide_residual_touches_or_leaked_tunnels(self):
        group = self.group_for(
            downgraded=True, downgrade_reason='reduced resolution',
            value=30.0, residual_touches=1, leaked_tunnels=1,
            source={'width': 1280, 'height': 720, 'fps': 30, 'dynamic': True},
        )
        self.assertEqual(group['status'], 'fail')
        joined = ' '.join(group['sustained']['issues']).lower()
        self.assertIn('residual', joined)
        self.assertIn('tunnel', joined)

    def test_downgrade_is_separate_and_missing_evidence_is_partial(self):
        downgraded = self.group_for(
            downgraded=True, downgrade_reason='reduced to 1280x720@30',
            decode_mode='software', value=30.0,
            source={'width': 1280, 'height': 720, 'fps': 30, 'dynamic': True},
        )
        self.assertEqual(downgraded['status'], 'downgraded')
        self.assertTrue(downgraded['downgraded'])
        self.assertEqual(downgraded['downgrade_reason'], 'reduced to 1280x720@30')
        self.assertEqual(downgraded['budget'], {'kind': 'mean_min', 'limit': 55.0, 'unit': 'fps'})

        missing = self.group_for(
            decode_mode='', series=[], resources={},
            received_fps=None, decoded_fps=None, dropped_frames=None,
            residual_touches=None, leaked_tunnels=None,
        )
        self.assertEqual(missing['status'], 'partial')
        self.assertTrue(missing['sustained']['missing_evidence'])
        self.assertIn('decode_mode', missing['sustained']['missing_evidence'])
        self.assertIn('series', missing['sustained']['missing_evidence'])
        self.assertIn('residual_touches', missing['sustained']['missing_evidence'])

        report = perf_report.build_report(doc([
            sustained_sample(downgraded=True),
            sustained_sample(downgraded=False),
        ]))
        self.assertEqual(
            sorted(g['status'] for g in report['groups']),
            ['downgraded', 'pass'],
        )

    def test_static_old_presentation_baseline_is_baseline_insufficient(self):
        report = perf_report.build_report(doc([
            sustained_sample(
                build='old',
                source={'width': 2400, 'height': 1080, 'fps': 60, 'dynamic': False},
            ),
            sustained_sample(build='new'),
        ]))
        self.assertEqual(report['comparisons'][0]['status'], 'baseline_insufficient')


def matrix_samples(presentation_new_overrides=None, presentation_old_overrides=None):
    samples = []

    def add_quant(metric, transport, phase, old_value, new_value, **extra):
        for build, value in (('old', old_value), ('new', new_value)):
            for _ in range(20):
                samples.append(sample(
                    value, build=build, transport=transport, phase=phase,
                    metric=metric, **extra
                ))

    for transport in ('usb', 'wireless'):
        for phase in ('cold', 'warm', 'first_install'):
            add_quant('start_interactive', transport, phase,
                      500 if phase != 'warm' else 300,
                      400 if phase != 'warm' else 250)
            add_quant('select_to_first_frame', transport, phase, 1500, 1200)
    for phase in ('cold', 'warm'):
        for condition in ('adb_running', 'adb_first_start'):
            add_quant('usb_discovery', 'usb', phase, 1000, 900,
                      condition=condition)
    add_quant('usb_discovery', 'usb', 'first_install', 1000, 900,
              condition='adb_first_start')

    for transport in ('usb', 'wireless'):
        for metric in ('input_to_phone', 'phone_to_desktop'):
            add_quant(metric, transport, 'steady', 50, 55,
                      method='unified_clock')

    for transport in ('usb', 'wireless'):
        for build, value, overrides in (
            ('old', 56.0, presentation_old_overrides),
            ('new', 57.0, presentation_new_overrides),
        ):
            kwargs = {'build': build, 'transport': transport, 'value': value}
            kwargs.update(overrides or {})
            samples.append(sustained_sample(**kwargs))

    for metric, old_value, new_value in (
        ('package_compressed', 18.0, 13.19),
        ('package_expanded', 45.0, 29.44),
    ):
        for build, value in (('old', old_value), ('new', new_value)):
            samples.append(sample(
                value, build=build, transport='none', phase='n/a',
                metric=metric, variant='full_offline',
                resources={'cache_mib': 310.0, 'total_disk_mib': 340.0},
            ))
    return samples


class CoverageAndAcceptanceTest(unittest.TestCase):
    def test_missing_groups_baselines_and_sample_summary_are_explicit(self):
        samples = [
            sample(400, build='new', transport='usb', phase='cold',
                   metric='start_interactive')
            for _ in range(20)
        ]
        report = perf_report.build_report(doc(samples))
        reasons = {}
        for gap in report['gaps']:
            key = (gap['build'], gap['metric'], gap['transport'], gap['phase'],
                   gap.get('condition', ''), gap['reason'])
            reasons[key] = gap
        self.assertIn(('new', 'start_interactive', 'wireless', 'warm', '', 'untested'), reasons)
        self.assertIn(('new', 'start_interactive', 'usb', 'first_install', '', 'untested'), reasons)
        self.assertIn(('new', 'presentation_fps', 'usb', 'steady', '', 'untested'), reasons)
        self.assertIn(('new', 'package_compressed', 'none', 'n/a', '', 'untested'), reasons)
        self.assertIn(('new', 'start_interactive', 'usb', 'cold', '', 'baseline_insufficient'), reasons)
        self.assertEqual(report['acceptance_status'], 'baseline_insufficient')
        self.assertEqual(report['summary']['valid_samples'], 20)
        self.assertEqual(report['summary']['failed_samples'], 0)
        self.assertEqual(report['summary']['group_status_counts'], {'pass': 1})
        self.assertEqual(report['acceptance_eligible'], False)

    def test_full_matrix_passes_budgets_and_has_no_gaps(self):
        report = perf_report.build_report(doc(matrix_samples()))
        self.assertEqual(report['gaps'], [])
        self.assertEqual(report['acceptance_status'], 'pass')
        self.assertEqual(report['synthetic'], True)
        self.assertEqual(report['acceptance_eligible'], False)
        self.assertTrue(report['summary']['valid_samples'] > 0)
        self.assertEqual(report['summary']['failed_samples'], 0)
        self.assertIn('software', report['decode_modes'])
        comparison_statuses = {c['status'] for c in report['comparisons']}
        self.assertEqual(comparison_statuses, {'pass', 'informational'})

    def test_downgrade_stays_visible_in_gaps_and_status(self):
        overrides = {
            'downgraded': True,
            'downgrade_reason': 'reduced resolution to keep 30 fps',
            'value': 30.0,
            'decode_mode': 'software',
            'source': {'width': 1280, 'height': 720, 'fps': 30, 'dynamic': True},
        }
        report = perf_report.build_report(doc(
            matrix_samples(presentation_new_overrides=overrides)
        ))
        self.assertEqual(report['acceptance_status'], 'downgraded')
        downgrades = [g for g in report['gaps'] if g['reason'] == 'downgraded']
        self.assertTrue(downgrades)
        self.assertEqual(downgrades[0]['metric'], 'presentation_fps')
        self.assertEqual(downgrades[0]['build'], 'new')

    def test_usb_discovery_requires_adb_running_and_first_start_conditions(self):
        samples = []
        for build in ('old', 'new'):
            samples += [
                sample(1000, build=build, transport='usb', phase='cold',
                       metric='usb_discovery', condition='adb_running')
                for _ in range(20)
            ]
            samples += [
                sample(1000, build=build, transport='usb', phase='warm',
                       metric='usb_discovery', condition='adb_running')
                for _ in range(20)
            ]
        report = perf_report.build_report(doc(samples))
        condition_gaps = [
            g for g in report['gaps']
            if g['metric'] == 'usb_discovery'
            and g.get('condition') == 'adb_first_start'
        ]
        self.assertTrue(condition_gaps)
        self.assertEqual(condition_gaps[0]['reason'], 'untested')


def verify_measurements():
    return {
        'first_run': {
            'home_ms': 410.0, 'home_gpu_ms': 560.0, 'process_total_ms': 3000.0,
        },
        'home': [
            {'home_ms': 400.0, 'home_gpu_ms': 520.0, 'process_total_ms': 2700.0}
            for _ in range(20)
        ],
        'decode': [
            {'frames': 180.0, 'first_ms': 10.5, 'decode_fps': 197.0,
             'process_total_ms': 995.0}
            for _ in range(20)
        ],
        'failures': [
            {'stage': 'home', 'attempt': 3, 'error': 'probe timeout'},
            {'stage': 'decode', 'attempt': 4, 'error': 'frames 179 != 180'},
        ],
    }


class VerifyAdapterAndCliTest(unittest.TestCase):
    def test_adapt_verify_marks_pre_experiment_and_preserves_failures(self):
        suite = perf_report.adapt_verify(verify_measurements())
        self.assertEqual(suite['schema'], 'touchweave.perf.v1')
        self.assertFalse(suite['synthetic'])
        report = perf_report.build_report(suite)
        self.assertFalse(report['acceptance_eligible'])
        self.assertEqual(report['acceptance_status'], 'untested')
        groups = {(g['metric'], g['condition']): g for g in report['groups']}
        self.assertEqual(groups[('home_update', 'first_run')]['valid_samples'], 1)
        repeated = groups[('home_update', 'repeated')]
        self.assertEqual(repeated['valid_samples'], 20)
        self.assertEqual(repeated['failure_count'], 1)
        self.assertEqual(repeated['status'], 'informational')
        decode = groups[('decode_throughput_fps', 'in_memory_stream')]
        self.assertEqual(decode['valid_samples'], 20)
        self.assertEqual(decode['failure_count'], 1)
        self.assertEqual(decode['status'], 'informational')
        for group in report['groups']:
            self.assertEqual(group['evidence'], ['offline_probe'])
            self.assertIsNone(group['budget'])
        self.assertTrue(any(
            gap['reason'] == 'untested' and gap['metric'] == 'start_interactive'
            for gap in report['gaps']
        ))

    def test_markdown_lists_synthetic_warning_failures_and_gaps(self):
        samples = [
            sample(400, sample_id='ok%d' % i) for i in range(20)
        ] + [
            {'build': 'new', 'transport': 'usb', 'phase': 'cold',
             'metric': 'start_interactive', 'ok': False,
             'sample_id': 'fail-one', 'error': 'probe timeout'},
        ]
        report = perf_report.build_report(doc(samples))
        text = perf_report.render_markdown(report)
        self.assertIn('SYNTHETIC FIXTURE', text)
        self.assertIn('Acceptance eligible: no', text)
        self.assertIn('start_interactive', text)
        self.assertIn('fail-one', text)
        self.assertIn('Gaps', text)
        self.assertIn('untested', text)

    def test_cli_json_markdown_verify_and_strict_exit_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            suite_path = root / 'suite.json'
            suite_path.write_text(
                json.dumps(perf_report.adapt_verify(verify_measurements())),
                encoding='utf8',
            )
            command = [sys.executable, '-I', str(DESKTOP / 'perf_report.py')]
            proc = subprocess.run(
                command + [str(suite_path), '--format', 'json'],
                capture_output=True, text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            report = json.loads(proc.stdout)
            self.assertEqual(report['schema'], 'touchweave.perf.report.v1')
            self.assertEqual(report['acceptance_status'], 'untested')

            out_path = root / 'report.md'
            proc = subprocess.run(
                command + [str(suite_path), '--format', 'markdown',
                           '--out', str(out_path)],
                capture_output=True, text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            text = out_path.read_text(encoding='utf8')
            self.assertIn('TouchWeave M0.3 performance report', text)
            self.assertIn('Gaps', text)

            measurements_path = root / 'measurements.json'
            measurements_path.write_text(
                json.dumps(verify_measurements()), encoding='utf8',
            )
            proc = subprocess.run(
                command + ['--verify', str(measurements_path), '--format', 'json'],
                capture_output=True, text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            report = json.loads(proc.stdout)
            self.assertEqual(report['acceptance_status'], 'untested')
            self.assertFalse(report['acceptance_eligible'])

            proc = subprocess.run(
                command + [str(suite_path), '--format', 'json', '--strict'],
                capture_output=True, text=True,
            )
            self.assertEqual(proc.returncode, 1)

            bad_path = root / 'bad.json'
            bad_path.write_text('{"schema": "nope"}', encoding='utf8')
            proc = subprocess.run(
                command + [str(bad_path), '--format', 'json'],
                capture_output=True, text=True,
            )
            self.assertEqual(proc.returncode, 2)

    def test_verify_script_records_failure_and_emits_suite_and_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / 'target'
            target.mkdir()
            old_root = verify_module.ROOT
            old_run = verify_module.run
            calls = {'probe': 0, 'bench': 0}

            def fake_run(*args):
                if args[0] == '--probe':
                    calls['probe'] += 1
                    return {
                        'home_ms': 400.0 + calls['probe'],
                        'home_gpu_ms': 520.0,
                        'process_total_ms': 2700.0,
                    }
                calls['bench'] += 1
                if calls['bench'] == 2:
                    raise RuntimeError('bench decode failed')
                return {
                    'frames': 180.0, 'first_ms': 10.5,
                    'decode_fps': 197.0, 'process_total_ms': 995.0,
                }

            suite_path = Path(tmp) / 'suite.json'
            output = io.StringIO()
            try:
                verify_module.ROOT = target
                verify_module.run = fake_run
                with redirect_stdout(output):
                    code = verify_module.main([
                        '-n', '2', '--suite-out', str(suite_path), '--report',
                    ])
            finally:
                verify_module.ROOT = old_root
                verify_module.run = old_run

            self.assertEqual(code, 1)
            measurements = json.loads(
                (target / 'measurements.json').read_text(encoding='utf8')
            )
            self.assertEqual(len(measurements['home']), 2)
            self.assertEqual(len(measurements['decode']), 1)
            self.assertEqual(len(measurements['failures']), 1)
            self.assertEqual(measurements['failures'][0]['stage'], 'decode')
            suite = json.loads(suite_path.read_text(encoding='utf8'))
            self.assertEqual(suite['schema'], 'touchweave.perf.v1')
            self.assertTrue(any(
                s.get('ok') is False and s.get('metric') == 'decode_throughput_fps'
                for s in suite['samples']
            ))
            self.assertIn('TouchWeave M0.3 performance report', output.getvalue())

    def test_verify_rejects_nonpositive_n_and_missing_required_fields(self):
        with self.assertRaises(SystemExit) as context:
            with redirect_stderr(io.StringIO()):
                verify_module.main(['-n', '0'])
        self.assertEqual(context.exception.code, 2)

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / 'target'
            target.mkdir()
            old_root = verify_module.ROOT
            old_run = verify_module.run
            calls = {'bench': 0}

            def incomplete_run(*args):
                if args[0] == '--probe':
                    return {'home_ms': 400.0, 'process_total_ms': 2700.0}
                calls['bench'] += 1
                return {'frames': 180.0, 'decode_fps': 197.0, 'process_total_ms': 995.0}

            try:
                verify_module.ROOT = target
                verify_module.run = incomplete_run
                with redirect_stdout(io.StringIO()):
                    code = verify_module.main(['-n', '1'])
            finally:
                verify_module.ROOT = old_root
                verify_module.run = old_run
            self.assertEqual(code, 1)
            measurements = json.loads(
                (target / 'measurements.json').read_text(encoding='utf8')
            )
            self.assertEqual(measurements['home'], [])
            self.assertEqual(measurements['decode'], [])
            stages = [failure['stage'] for failure in measurements['failures']]
            self.assertIn('first_run', stages)
            self.assertIn('home', stages)
            self.assertIn('decode', stages)
            self.assertEqual(calls['bench'], 1)

    def test_synthetic_example_fixture_is_directly_runnable(self):
        fixture = DESKTOP / 'tests' / 'fixtures' / 'synthetic-example.json'
        proc = subprocess.run(
            [sys.executable, '-I', str(DESKTOP / 'perf_report.py'),
             str(fixture), '--format', 'json'],
            capture_output=True, text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = json.loads(proc.stdout)
        self.assertTrue(report['synthetic'])
        self.assertFalse(report['acceptance_eligible'])
        self.assertGreater(report['summary']['valid_samples'], 0)
        self.assertGreater(report['summary']['failed_samples'], 0)
        sustained = [g for g in report['groups'] if g.get('sustained')]
        self.assertTrue(sustained)
        self.assertTrue(sustained[0]['sustained']['source_ok'])
        self.assertTrue(sustained[0]['sustained']['pipeline']['presented_fps'] > 0)
        self.assertTrue(sustained[0]['sustained']['resources'])
        self.assertTrue(any(g['status'] == 'downgraded' for g in report['groups']))


if __name__ == '__main__':
    unittest.main()
