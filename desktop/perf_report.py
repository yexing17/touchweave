"""Offline M0.3 (T39/T42) performance measurement adapter and report tool.

Reads a touchweave.perf.v1 JSON document (synthetic fixtures or measurements
collected on a real interactive desktop) and produces grouped statistics,
PERF-03 budget checks, A/B comparisons, and explicit gaps. No ADB, phone or
network access is performed.
"""
from pathlib import Path
import argparse
import json
import math
import statistics
import sys

SCHEMA = 'touchweave.perf.v1'
REPORT_SCHEMA = 'touchweave.perf.report.v1'
MIN_SAMPLES = 20
DISPLAY_HZ_DEFAULT = 60.0

# metric -> unit. Metrics without a PERF-03 budget are still grouped and
# reported as informational/pre-experiment data.
METRIC_UNITS = {
    'start_interactive': 'ms',
    'usb_discovery': 'ms',
    'select_to_first_frame': 'ms',
    'presentation_fps': 'fps',
    'input_to_phone': 'ms',
    'phone_to_desktop': 'ms',
    'package_compressed': 'MiB',
    'package_expanded': 'MiB',
    'home_update': 'ms',
    'home_gpu_readback': 'ms',
    'process_total': 'ms',
    'memory_first_frame_decode': 'ms',
    'decode_throughput_fps': 'fps',
}

BUILDS = ('old', 'new')
TRANSPORTS = ('usb', 'wireless', 'offline', 'none')
PHASES = ('first_install', 'cold', 'warm', 'steady', 'n/a')
LATENCY_METRICS = ('input_to_phone', 'phone_to_desktop')
PRE_EXPERIMENT_METRICS = {
    'home_update', 'home_gpu_readback', 'process_total',
    'memory_first_frame_decode', 'decode_throughput_fps',
}
COMPARISON_METRICS = tuple(
    metric for metric in METRIC_UNITS if metric not in PRE_EXPERIMENT_METRICS
)

REQUIRED_COVERAGE = (
    ('start_interactive', 'usb', 'cold'),
    ('start_interactive', 'usb', 'warm'),
    ('start_interactive', 'usb', 'first_install'),
    ('start_interactive', 'wireless', 'cold'),
    ('start_interactive', 'wireless', 'warm'),
    ('start_interactive', 'wireless', 'first_install'),
    ('usb_discovery', 'usb', 'cold'),
    ('usb_discovery', 'usb', 'warm'),
    ('usb_discovery', 'usb', 'first_install'),
    ('select_to_first_frame', 'usb', 'cold'),
    ('select_to_first_frame', 'usb', 'warm'),
    ('select_to_first_frame', 'usb', 'first_install'),
    ('select_to_first_frame', 'wireless', 'cold'),
    ('select_to_first_frame', 'wireless', 'warm'),
    ('select_to_first_frame', 'wireless', 'first_install'),
    ('presentation_fps', 'usb', 'steady'),
    ('presentation_fps', 'wireless', 'steady'),
    ('input_to_phone', 'usb', 'steady'),
    ('input_to_phone', 'wireless', 'steady'),
    ('phone_to_desktop', 'usb', 'steady'),
    ('phone_to_desktop', 'wireless', 'steady'),
    ('package_compressed', 'none', 'n/a'),
    ('package_expanded', 'none', 'n/a'),
)


def _required_samples(metric):
    if metric in PRE_EXPERIMENT_METRICS:
        return 1
    if metric in ('package_compressed', 'package_expanded', 'presentation_fps'):
        return 1
    return MIN_SAMPLES


def nearest_rank_p95(values):
    ordered = sorted(values)
    index = max(0, math.ceil(0.95 * len(ordered)) - 1)
    return float(ordered[index])


def _as_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number):
        return None
    return number


def _group_key(item):
    metric = item.get('metric', '')
    variant = item.get('variant', '') or ''
    if metric in ('package_compressed', 'package_expanded') and not variant:
        variant = 'full_offline'
    method = (item.get('method', '') or '') if metric in LATENCY_METRICS else ''
    return (
        item.get('build', 'new'),
        item.get('transport', 'usb'),
        item.get('phase', 'steady'),
        metric,
        item.get('condition', '') or '',
        variant,
        item.get('decode_mode', '') or '',
        bool(item.get('downgraded', False)),
        method,
    )


def _unique_append(values, item):
    if item not in values:
        values.append(item)


def _sorted_series(raw):
    if not isinstance(raw, list):
        return []
    points = []
    for point in raw:
        if not isinstance(point, dict):
            continue
        t_s = _as_number(point.get('t_s'))
        if t_s is None:
            continue
        points.append((t_s, point))
    points.sort(key=lambda pair: pair[0])
    return [point for _, point in points]


def _series_growth(points, field):
    values = []
    for point in points:
        number = _as_number(point.get(field))
        if number is not None:
            values.append(number)
    if len(values) < 2:
        return None
    size = max(1, len(values) // 3)
    return float(statistics.median(values[-size:]) - statistics.median(values[:size]))


def _resource_summary(items, sample_series, keys=('cpu_pct', 'gpu_pct', 'memory_mib')):
    summary = {}
    for key in keys:
        values = []
        for item in items:
            resources = item.get('resources')
            if isinstance(resources, dict):
                number = _as_number(resources.get(key))
                if number is not None:
                    values.append(number)
        if not values:
            for points in sample_series:
                for point in points:
                    number = _as_number(point.get(key))
                    if number is not None:
                        values.append(number)
        if values:
            summary[key] = {
                'median': float(statistics.median(values)),
                'max': float(max(values)),
            }
    return summary


def _sustained_details(key, items, values, display_hz):
    _build, _transport, _phase, _metric, _condition, _variant, decode_mode, downgraded, _method = key
    issues = []
    hard_issues = []
    missing = []
    sample_series = []
    durations = []
    sources_ok = []
    dynamic_flags = []
    residual_values = []
    leaked_values = []
    latency_growths = []
    backlog_growths = []

    for item, fps in zip(items, values):
        duration = _as_number(item.get('duration_s'))
        if duration is None:
            _unique_append(missing, 'duration_s')
        else:
            durations.append(duration)
            if duration < 1800.0:
                _unique_append(issues, 'duration %.1f s < 1800 s' % duration)
                _unique_append(hard_issues, 'duration %.1f s < 1800 s' % duration)

        source = item.get('source')
        if not isinstance(source, dict):
            _unique_append(missing, 'source')
            sources_ok.append(False)
            dynamic_flags.append(None)
        else:
            width = _as_number(source.get('width'))
            height = _as_number(source.get('height'))
            source_fps = _as_number(source.get('fps'))
            if width is None or height is None or source_fps is None:
                _unique_append(missing, 'source')
                sources_ok.append(False)
            else:
                ok = width >= 2400 and height >= 1080 and source_fps >= 60
                sources_ok.append(ok)
                if not ok:
                    _unique_append(
                        issues,
                        'source %dx%d@%g below target 2400x1080@60'
                        % (width, height, source_fps),
                    )
            dynamic = source.get('dynamic')
            if dynamic is True:
                dynamic_flags.append(True)
            elif dynamic is False:
                dynamic_flags.append(False)
                message = 'dynamic source required (static frames excluded)'
                _unique_append(issues, message)
                _unique_append(hard_issues, message)
            else:
                dynamic_flags.append(None)
                _unique_append(missing, 'source.dynamic')

        if fps < 55.0:
            _unique_append(issues, 'fps %.2f < 55.0' % fps)

        for field, bucket, label in (
            ('residual_touches', residual_values, 'residual'),
            ('leaked_tunnels', leaked_values, 'tunnel'),
        ):
            number = _as_number(item.get(field))
            if number is None:
                _unique_append(missing, field)
            else:
                bucket.append(number)
                if number != 0:
                    message = '%s %g != 0' % (field.replace('_', ' '), number)
                    _unique_append(issues, message)
                    _unique_append(hard_issues, message)

        points = _sorted_series(item.get('series'))
        sample_series.append(points)
        if len(points) < 3:
            _unique_append(missing, 'series')
            continue
        first_t = _as_number(points[0].get('t_s'))
        last_t = _as_number(points[-1].get('t_s'))
        if first_t is None or last_t is None or last_t - first_t < 1800.0:
            message = (
                'series span %.1f s < 1800 s'
                % ((last_t - first_t) if first_t is not None and last_t is not None else 0.0)
            )
            _unique_append(issues, message)
            _unique_append(hard_issues, message)
        presented_series = []
        for point in points:
            number = _as_number(point.get('presented_fps'))
            if number is not None:
                presented_series.append(number)
        if len(presented_series) < 2:
            _unique_append(missing, 'series.presented_fps')
        else:
            presented_mean = sum(presented_series) / len(presented_series)
            if presented_mean < 55.0:
                message = 'series presented fps %.2f < 55.0' % presented_mean
                _unique_append(issues, message)
        latency_growth = _series_growth(points, 'latency_ms')
        if latency_growth is None:
            _unique_append(missing, 'series.latency_ms')
        else:
            latency_growths.append(latency_growth)
            limit_ms = 1000.0 / display_hz
            if latency_growth > limit_ms:
                message = 'latency growth %.2f ms exceeds %.2f ms' % (latency_growth, limit_ms)
                _unique_append(issues, message)
                _unique_append(hard_issues, message)
        backlog_growth = _series_growth(points, 'backlog_frames')
        if backlog_growth is None:
            _unique_append(missing, 'series.backlog_frames')
        else:
            backlog_growths.append(backlog_growth)
            if backlog_growth > 1.0:
                message = 'backlog growth %.2f frames exceeds 1.0' % backlog_growth
                _unique_append(issues, message)
                _unique_append(hard_issues, message)

    if decode_mode not in ('software', 'hardware'):
        _unique_append(missing, 'decode_mode')

    resources = _resource_summary(items, sample_series)
    if any(key not in resources for key in ('cpu_pct', 'gpu_pct', 'memory_mib')):
        _unique_append(missing, 'resources')

    pipeline = {'presented_fps': float(statistics.median(values))}
    for source_field, target_field, aggregate in (
        ('received_fps', 'received_fps', statistics.median),
        ('decoded_fps', 'decoded_fps', statistics.median),
        ('dropped_frames', 'dropped_frames', max),
    ):
        found = []
        for item in items:
            number = _as_number(item.get(source_field))
            if number is not None:
                found.append(number)
        if found:
            pipeline[target_field] = float(aggregate(found))
        else:
            _unique_append(missing, source_field)

    downgrade_reason = ''
    for item in items:
        reason = item.get('downgrade_reason')
        if isinstance(reason, str) and reason:
            downgrade_reason = reason
            break

    if downgraded and not hard_issues:
        status = 'downgraded'
    elif issues:
        status = 'fail'
    elif missing:
        status = 'partial'
    else:
        status = 'pass'

    return status, {
        'duration_s': min(durations) if durations else None,
        'duration_ok': bool(durations) and all(d >= 1800.0 for d in durations),
        'source_ok': bool(sources_ok) and all(sources_ok),
        'dynamic_source': (
            None if any(flag is None for flag in dynamic_flags)
            else all(dynamic_flags)
        ),
        'fps_ok': all(v >= 55.0 for v in values),
        'decode_mode': decode_mode,
        'downgraded': downgraded,
        'downgrade_reason': downgrade_reason,
        'residual_touches': max(residual_values) if residual_values else None,
        'leaked_tunnels': max(leaked_values) if leaked_values else None,
        'latency_growth_ms': max(latency_growths) if latency_growths else None,
        'latency_growth_limit_ms': 1000.0 / display_hz,
        'backlog_growth_frames': max(backlog_growths) if backlog_growths else None,
        'pipeline': pipeline,
        'resources': resources,
        'issues': issues,
        'missing_evidence': missing,
    }


def _budget_for(metric, phase, transport, build, variant):
    if metric == 'start_interactive':
        if phase == 'cold':
            return {'kind': 'p95_max', 'limit': 1500.0, 'unit': 'ms'}
        if phase == 'warm':
            return {'kind': 'p95_max', 'limit': 600.0, 'unit': 'ms'}
    elif metric == 'usb_discovery':
        if transport == 'usb' and phase in ('cold', 'warm'):
            return {'kind': 'p95_max', 'limit': 2000.0, 'unit': 'ms'}
    elif metric == 'select_to_first_frame':
        if transport == 'usb' and phase in ('cold', 'warm'):
            return {'kind': 'p95_max', 'limit': 2500.0, 'unit': 'ms'}
    elif metric == 'presentation_fps':
        return {'kind': 'mean_min', 'limit': 55.0, 'unit': 'fps'}
    elif metric == 'package_compressed':
        if variant == 'full_offline':
            return {'kind': 'value_max', 'limit': 20.0, 'unit': 'MiB'}
    elif metric == 'package_expanded':
        if variant == 'full_offline':
            return {'kind': 'value_max', 'limit': 50.0, 'unit': 'MiB'}
    return None


def _evaluate_group(key, items, display_hz):
    (build, transport, phase, metric, condition, variant,
     decode_mode, downgraded, method) = key
    unit = METRIC_UNITS[metric]
    valid = []
    valid_items = []
    failures = []
    for item in items:
        number = _as_number(item.get('value'))
        ok = item.get('ok', True)
        if ok and number is not None:
            valid.append(number)
            valid_items.append(item)
        else:
            failures.append({
                'sample_id': item.get('sample_id', ''),
                'error': item.get('error', 'invalid or failed sample'),
            })

    result = {
        'build': build,
        'transport': transport,
        'phase': phase,
        'metric': metric,
        'condition': condition,
        'variant': variant,
        'decode_mode': decode_mode,
        'downgraded': downgraded,
        'method': method,
        'downgrade_reason': '',
        'unit': unit,
        'valid_samples': len(valid),
        'failure_count': len(failures),
        'total_attempts': len(items),
        'failures': failures,
        'required_samples': _required_samples(metric),
    }
    if valid:
        result['median_' + unit] = float(statistics.median(valid))
        result['p95_' + unit] = nearest_rank_p95(valid)
        result['min_' + unit] = float(min(valid))
        result['max_' + unit] = float(max(valid))
        result['mean_' + unit] = float(sum(valid) / len(valid))
    else:
        result['median_' + unit] = None
        result['p95_' + unit] = None
        result['min_' + unit] = None
        result['max_' + unit] = None
        result['mean_' + unit] = None

    budget = _budget_for(metric, phase, transport, build, variant)
    result['budget'] = budget
    if metric in LATENCY_METRICS:
        methods = []
        method_issues = []
        has_missing_method = False
        has_invalid_method = False
        for item in valid_items:
            method = item.get('method')
            if isinstance(method, str) and method in ('unified_clock', 'high_speed_camera'):
                _unique_append(methods, method)
            elif not method:
                has_missing_method = True
                _unique_append(
                    method_issues,
                    'measurement method missing; use unified_clock or high_speed_camera',
                )
            else:
                has_invalid_method = True
                _unique_append(
                    method_issues,
                    'measurement method %r excluded; use unified_clock or high_speed_camera'
                    % (method,),
                )
        result['measurement_methods'] = methods
        result['method_issues'] = method_issues
    if not valid:
        result['status'] = 'untested'
    elif metric == 'presentation_fps':
        status, sustained = _sustained_details(
            key, valid_items, valid, display_hz
        )
        result['sustained'] = sustained
        result['downgrade_reason'] = sustained['downgrade_reason']
        result['status'] = status
    elif metric in ('package_compressed', 'package_expanded'):
        resource_summary = _resource_summary(
            valid_items, [], keys=('cache_mib', 'total_disk_mib')
        )
        missing = []
        if any(key not in resource_summary for key in ('cache_mib', 'total_disk_mib')):
            missing.append('resources')
        result['package'] = {
            'variant': variant,
            'resources': resource_summary,
            'missing_evidence': missing,
        }
        if len(valid) < result['required_samples']:
            result['status'] = 'insufficient_samples'
        elif budget is None:
            result['status'] = 'informational'
        elif max(valid) > budget['limit']:
            result['status'] = 'fail'
        elif missing:
            result['status'] = 'partial'
        else:
            result['status'] = 'pass'
    elif metric in LATENCY_METRICS:
        if len(valid) < result['required_samples']:
            result['status'] = 'insufficient_samples'
        elif has_invalid_method:
            result['status'] = 'fail'
        elif has_missing_method:
            result['status'] = 'partial'
        else:
            result['status'] = 'informational'
    elif len(valid) < result['required_samples']:
        result['status'] = 'insufficient_samples'
    elif budget is None:
        result['status'] = 'informational'
    elif budget['kind'] == 'p95_max':
        result['status'] = 'pass' if result['p95_' + unit] <= budget['limit'] else 'fail'
    elif budget['kind'] == 'mean_min':
        result['status'] = 'pass' if result['mean_' + unit] >= budget['limit'] else 'fail'
    elif budget['kind'] == 'value_max':
        result['status'] = 'pass' if result['max_' + unit] <= budget['limit'] else 'fail'
    else:
        result['status'] = 'informational'
    return result


def _comparison_side(group):
    if group is None:
        return None
    unit = group['unit']
    keys = ('median_' + unit, 'p95_' + unit, 'mean_' + unit, 'min_' + unit, 'max_' + unit)
    side = {
        'valid_samples': group['valid_samples'],
        'failure_count': group['failure_count'],
        'required_samples': group['required_samples'],
        'status': group['status'],
    }
    for key in keys:
        side[key] = group[key]
    return side


def _environment(document):
    raw = document.get('environment', {})
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError('environment must be an object')
    return dict(raw)


def _display_hz(document):
    environment = _environment(document)
    if 'display_hz' not in environment:
        raise ValueError('environment.display_hz must be explicitly declared')
    raw = environment.get('display_hz')
    number = _as_number(raw)
    if number is None or number <= 0:
        raise ValueError('environment.display_hz must be a positive number')
    return number


def _old_baseline_valid(metric, old):
    evidence = set(old.get('evidence', []))
    if 'real_desktop' not in evidence and 'synthetic' not in evidence:
        return False
    if old['status'] == 'partial':
        return False
    if metric in LATENCY_METRICS:
        return not old.get('method_issues')
    if metric == 'presentation_fps':
        sustained = old.get('sustained') or {}
        return (
            bool(sustained.get('source_ok'))
            and sustained.get('dynamic_source') is True
            and bool(sustained.get('duration_ok'))
        )
    return True


def _build_comparisons(groups, display_hz):
    indexed = {}
    order = []
    for group in groups:
        if group['metric'] not in COMPARISON_METRICS:
            continue
        base = (
            group['transport'], group['phase'], group['metric'],
            group['condition'], group['variant'], group['decode_mode'],
            group['downgraded'], group.get('method', ''),
        )
        if base not in indexed:
            indexed[base] = {}
            order.append(base)
        indexed[base][group['build']] = group

    comparisons = []
    for base in order:
        (transport, phase, metric, condition, variant, decode_mode,
         downgraded, method) = base
        old = indexed[base].get('old')
        new = indexed[base].get('new')
        unit = METRIC_UNITS[metric]
        compared = {
            'metric': metric,
            'transport': transport,
            'phase': phase,
            'condition': condition,
            'variant': variant,
            'decode_mode': decode_mode,
            'downgraded': downgraded,
            'method': method,
            'unit': unit,
            'old': _comparison_side(old),
            'new': _comparison_side(new),
            'delta_p95_' + unit: None,
            'delta_mean_' + unit: None,
            'limit_ms': None,
            'status': '',
            'detail': '',
        }
        if old is not None and new is not None:
            if old['p95_' + unit] is not None and new['p95_' + unit] is not None:
                compared['delta_p95_' + unit] = new['p95_' + unit] - old['p95_' + unit]
            if old['mean_' + unit] is not None and new['mean_' + unit] is not None:
                compared['delta_mean_' + unit] = new['mean_' + unit] - old['mean_' + unit]

        slim_package = (
            metric in ('package_compressed', 'package_expanded')
            and variant != 'full_offline'
        )
        if new is None:
            if slim_package:
                compared['status'] = 'informational'
                compared['detail'] = 'slim variant reported separately; no new group required'
            else:
                compared['status'] = 'untested'
                compared['detail'] = 'new build group missing for these conditions'
        elif metric in LATENCY_METRICS and new.get('method_issues'):
            compared['status'] = new['status']
            compared['detail'] = 'new build measurement method issue: %s' % '; '.join(
                new.get('method_issues', [])
            )
        elif old is None:
            if slim_package:
                compared['status'] = 'informational'
                compared['detail'] = 'slim variant reported separately; no old baseline required'
            else:
                compared['status'] = 'baseline_insufficient'
                compared['detail'] = 'missing old build baseline for the same conditions'
        elif old['valid_samples'] < old['required_samples']:
            compared['status'] = 'baseline_insufficient'
            compared['detail'] = (
                'old baseline has %d valid samples, needs %d'
                % (old['valid_samples'], old['required_samples'])
            )
        elif new['valid_samples'] < new['required_samples']:
            compared['status'] = 'insufficient_samples'
            compared['detail'] = (
                'new build has %d valid samples, needs %d'
                % (new['valid_samples'], new['required_samples'])
            )
        elif not _old_baseline_valid(metric, old):
            compared['status'] = 'baseline_insufficient'
            compared['detail'] = 'old baseline measurement evidence is invalid or incomplete'
        elif metric in LATENCY_METRICS:
            limit = 1000.0 / display_hz
            delta = compared['delta_p95_' + unit]
            compared['limit_ms'] = limit
            compared['status'] = 'pass' if delta <= limit else 'fail'
            compared['detail'] = (
                'new P95 minus old P95 is %.2f ms; limit is %.2f ms (1 frame at %.2f Hz)'
                % (delta, limit, display_hz)
            )
        else:
            compared['status'] = new['status']
            compared['detail'] = 'comparison uses new build status: %s' % new['status']
        comparisons.append(compared)
    return comparisons


def _gap_entry(metric, build, transport, phase, condition='', variant='',
               decode_mode='', downgraded=False, reason='', detail=''):
    return {
        'metric': metric,
        'build': build,
        'transport': transport,
        'phase': phase,
        'condition': condition,
        'variant': variant,
        'decode_mode': decode_mode,
        'downgraded': downgraded,
        'reason': reason,
        'detail': detail,
    }


def _build_gaps(groups, comparisons):
    gaps = []
    new_groups = [g for g in groups if g['build'] == 'new']
    for metric, transport, phase in REQUIRED_COVERAGE:
        matches = []
        for group in new_groups:
            if (group['metric'] != metric or group['transport'] != transport
                    or group['phase'] != phase):
                continue
            if metric in ('package_compressed', 'package_expanded') and \
                    group['variant'] != 'full_offline':
                continue
            matches.append(group)
        if not matches:
            gaps.append(_gap_entry(
                metric, 'new', transport, phase, reason='untested',
                detail='no measured group for required T39/T42 coverage',
            ))

    usb_discovery = [
        g for g in new_groups
        if g['metric'] == 'usb_discovery' and g['transport'] == 'usb'
    ]
    if usb_discovery:
        seen_conditions = {g['condition'] for g in usb_discovery}
        for condition in ('adb_running', 'adb_first_start'):
            if condition not in seen_conditions:
                gaps.append(_gap_entry(
                    'usb_discovery', 'new', 'usb', '', condition=condition,
                    reason='untested',
                    detail='usb discovery must distinguish ADB running from first start',
                ))

    for compared in comparisons:
        if compared['status'] in ('pass', 'informational'):
            continue
        gaps.append(_gap_entry(
            compared['metric'], 'new', compared['transport'], compared['phase'],
            condition=compared['condition'], variant=compared['variant'],
            decode_mode=compared['decode_mode'], downgraded=compared['downgraded'],
            reason=compared['status'], detail=compared['detail'],
        ))

    for group in new_groups:
        if 'unspecified' in group.get('evidence', []):
            gaps.append(_gap_entry(
                group['metric'], 'new', group['transport'], group['phase'],
                condition=group['condition'], variant=group['variant'],
                decode_mode=group['decode_mode'], downgraded=group['downgraded'],
                reason='untested',
                detail='sample evidence is not declared as real_desktop (source/provenance missing)',
            ))
    for group in new_groups:
        if group['status'] != 'downgraded':
            continue
        exists = any(
            gap['reason'] == 'downgraded' and gap['metric'] == group['metric']
            and gap['transport'] == group['transport'] and gap['phase'] == group['phase']
            and gap['condition'] == group['condition'] and gap['variant'] == group['variant']
            and gap['decode_mode'] == group['decode_mode']
            and gap['downgraded'] == group['downgraded']
            for gap in gaps
        )
        if not exists:
            gaps.append(_gap_entry(
                group['metric'], 'new', group['transport'], group['phase'],
                condition=group['condition'], variant=group['variant'],
                decode_mode=group['decode_mode'], downgraded=group['downgraded'],
                reason='downgraded',
                detail=group['downgrade_reason'] or 'downgraded configuration reported separately',
            ))
    return gaps


def _status_counts(statuses):
    counts = {}
    for status in statuses:
        counts[status] = counts.get(status, 0) + 1
    return counts


def _acceptance_status(groups, comparisons, gaps):
    new_groups = [
        g for g in groups
        if g['build'] == 'new'
        and set(g.get('evidence', [])) & {'real_desktop', 'synthetic'}
    ]
    if not new_groups:
        return 'untested'
    if any(g['status'] == 'fail' for g in new_groups) or any(
        c['status'] == 'fail' and c['new'] is not None for c in comparisons
    ):
        return 'fail'
    if any(g['status'] == 'downgraded' for g in new_groups) or any(
        c['status'] == 'downgraded' for c in comparisons
    ):
        return 'downgraded'
    if any(gap['reason'] == 'baseline_insufficient' for gap in gaps):
        return 'baseline_insufficient'
    if gaps:
        statuses = [g['status'] for g in new_groups] + [
            c['status'] for c in comparisons if c['new'] is not None
        ]
        if any(status in ('pass', 'informational') for status in statuses):
            return 'partial'
        return 'untested'
    return 'pass'


def build_report(document):
    if document.get('schema') != SCHEMA:
        raise ValueError('expected schema %s' % SCHEMA)
    synthetic = document.get('synthetic')
    if not isinstance(synthetic, bool):
        raise ValueError('synthetic must be explicitly true or false')
    samples = document.get('samples')
    if not isinstance(samples, list):
        raise ValueError('samples must be a list')

    grouped = {}
    order = []
    for item in samples:
        if not isinstance(item, dict):
            raise ValueError('sample must be an object')
        metric = item.get('metric')
        if metric not in METRIC_UNITS:
            raise ValueError('unknown metric: %r' % (metric,))
        build = item.get('build', 'new')
        if build not in BUILDS:
            raise ValueError('unknown build: %r' % (build,))
        transport = item.get('transport', 'usb')
        if transport not in TRANSPORTS:
            raise ValueError('unknown transport: %r' % (transport,))
        phase = item.get('phase', 'steady')
        if phase not in PHASES:
            raise ValueError('unknown phase: %r' % (phase,))
        key = _group_key(item)
        if key not in grouped:
            grouped[key] = []
            order.append(key)
        grouped[key].append(item)

    display_hz = _display_hz(document)
    groups = []
    for key in order:
        group = _evaluate_group(key, grouped[key], display_hz)
        if synthetic:
            evidence = ['synthetic']
        else:
            declared = set()
            for item in grouped[key]:
                value = item.get('evidence')
                if value in ('real_desktop', 'offline_probe'):
                    declared.add(value)
                else:
                    declared.add('unspecified')
            evidence = sorted(declared)
        group['evidence'] = evidence
        groups.append(group)
    comparisons = _build_comparisons(groups, display_hz)
    gaps = _build_gaps(groups, comparisons)
    all_evidence = [e for group in groups for e in group['evidence']]
    acceptance_eligible = (
        not synthetic
        and bool(groups)
        and all(e == 'real_desktop' for e in all_evidence)
    )
    summary = {
        'valid_samples': sum(group['valid_samples'] for group in groups),
        'failed_samples': sum(group['failure_count'] for group in groups),
        'total_attempts': sum(group['total_attempts'] for group in groups),
        'group_status_counts': _status_counts([group['status'] for group in groups]),
        'comparison_status_counts': _status_counts([c['status'] for c in comparisons]),
        'gap_reason_counts': _status_counts([gap['reason'] for gap in gaps]),
        'gap_count': len(gaps),
    }
    decode_modes = sorted({
        group['decode_mode'] for group in groups
        if group.get('decode_mode')
    })
    report = {
        'schema': REPORT_SCHEMA,
        'synthetic': synthetic,
        'acceptance_eligible': acceptance_eligible,
        'acceptance_status': _acceptance_status(groups, comparisons, gaps),
        'display_hz': display_hz,
        'environment': _environment(document),
        'decode_modes': decode_modes,
        'summary': summary,
        'groups': groups,
        'comparisons': comparisons,
        'gaps': gaps,
    }
    return report


VERIFY_PROBE_FIELDS = (
    ('home_ms', 'home_update'),
    ('home_gpu_ms', 'home_gpu_readback'),
    ('process_total_ms', 'process_total'),
)
VERIFY_DECODE_FIELDS = (
    ('first_ms', 'memory_first_frame_decode'),
    ('decode_fps', 'decode_throughput_fps'),
)


def adapt_verify(measurements, environment=None):
    """Convert desktop/verify.py measurements.json into touchweave.perf.v1.

    All samples are tagged evidence='offline_probe': the offline --probe and
    --bench measurements are pre-experiment data, not T39/T42 real-desktop
    acceptance evidence.
    """
    if not isinstance(measurements, dict):
        raise ValueError('measurements must be a JSON object')
    env = {
        'machine': 'offline-verify-probe',
        'os': '',
        'display_hz': DISPLAY_HZ_DEFAULT,
        'source': 'desktop/verify.py',
        'notes': (
            'Offline --probe/--bench pre-experiment data; '
            'not T39/T42 real-desktop evidence.'
        ),
    }
    if environment:
        env.update(environment)
    samples = []

    def probe_sample(field, metric, value, condition, prefix):
        return {
            'build': 'new', 'transport': 'offline', 'phase': 'n/a',
            'metric': metric, 'value': value, 'ok': True,
            'condition': condition, 'evidence': 'offline_probe',
            'sample_id': '%s-%s' % (prefix, field),
        }

    def failure_sample(metric, condition, prefix, error):
        return {
            'build': 'new', 'transport': 'offline', 'phase': 'n/a',
            'metric': metric, 'ok': False, 'value': None,
            'condition': condition, 'evidence': 'offline_probe',
            'sample_id': '%s-%s' % (prefix, metric),
            'error': error,
        }

    def add_probe(item, condition, prefix):
        for field, metric in VERIFY_PROBE_FIELDS:
            value = _as_number(item.get(field))
            if value is not None:
                samples.append(probe_sample(field, metric, value, condition, prefix))

    def add_decode(item, prefix):
        frames = _as_number(item.get('frames'))
        if frames is not None and frames != 180:
            error = 'frames %g != 180' % frames
            for _field, metric in VERIFY_DECODE_FIELDS:
                samples.append(failure_sample(
                    metric, 'in_memory_stream', prefix, error,
                ))
            return
        for field, metric in VERIFY_DECODE_FIELDS:
            value = _as_number(item.get(field))
            if value is not None:
                samples.append(probe_sample(
                    field, metric, value, 'in_memory_stream', prefix,
                ))

    first_run = measurements.get('first_run')
    if isinstance(first_run, dict):
        add_probe(first_run, 'first_run', 'first-run')
    for index, item in enumerate(measurements.get('home') or []):
        if isinstance(item, dict):
            add_probe(item, 'repeated', 'home-%d' % index)
    for index, item in enumerate(measurements.get('decode') or []):
        if isinstance(item, dict):
            add_decode(item, 'decode-%d' % index)

    for index, failure in enumerate(measurements.get('failures') or []):
        if not isinstance(failure, dict):
            continue
        stage = failure.get('stage') or failure.get('kind') or ''
        error = failure.get('error') or 'verify probe failed'
        attempt = failure.get('attempt')
        prefix = '%s-%s' % (
            stage or 'failure',
            attempt if attempt is not None else index,
        )
        if stage in ('first_run', 'probe', 'home'):
            condition = 'first_run' if stage == 'first_run' else 'repeated'
            for _field, metric in VERIFY_PROBE_FIELDS:
                samples.append(failure_sample(metric, condition, prefix, error))
        elif stage == 'decode':
            for _field, metric in VERIFY_DECODE_FIELDS:
                samples.append(failure_sample(
                    metric, 'in_memory_stream', prefix, error,
                ))

    return {
        'schema': SCHEMA,
        'synthetic': False,
        'environment': env,
        'samples': samples,
    }


def _fmt(value, digits=2):
    if value is None:
        return '-'
    if isinstance(value, bool):
        return 'yes' if value else 'no'
    if isinstance(value, (int, float)):
        if float(value).is_integer():
            return str(int(value))
        return ('%.*f' % (digits, value)).rstrip('0').rstrip('.')
    return str(value)


def _budget_text(budget):
    if not budget:
        return '-'
    kind = budget.get('kind')
    op = {
        'p95_max': 'p95 <=',
        'mean_min': 'mean >=',
        'value_max': 'max <=',
    }.get(kind, kind)
    return '%s %s %s' % (op, _fmt(budget.get('limit')), budget.get('unit', ''))


def render_markdown(report):
    lines = ['# TouchWeave M0.3 performance report', '']
    if report.get('synthetic'):
        lines.append('SYNTHETIC FIXTURE: not acceptance evidence.')
    lines.append('Acceptance status: %s' % (report.get('acceptance_status') or 'untested'))
    lines.append(
        'Acceptance eligible: %s'
        % ('yes' if report.get('acceptance_eligible') else 'no')
    )
    environment = report.get('environment') or {}
    if environment:
        lines.append('Environment: ' + ', '.join(
            '%s=%s' % (key, environment[key]) for key in sorted(environment)
        ))
    lines.append('Display Hz: %s' % _fmt(report.get('display_hz')))
    summary = report.get('summary') or {}
    lines += ['', '## Summary', '']
    lines.append(
        'Valid samples: %s; failed samples: %s; total attempts: %s'
        % (
            summary.get('valid_samples', 0),
            summary.get('failed_samples', 0),
            summary.get('total_attempts', 0),
        )
    )

    def join_counts(label, counts):
        if not counts:
            return '%s: none' % label
        return '%s: %s' % (
            label,
            ', '.join('%s=%s' % (k, counts[k]) for k in sorted(counts)),
        )

    lines.append(join_counts('Groups', summary.get('group_status_counts', {})))
    lines.append(join_counts('Comparisons', summary.get('comparison_status_counts', {})))
    lines.append(join_counts('Gaps', summary.get('gap_reason_counts', {})))
    if report.get('decode_modes'):
        lines.append('Decode modes observed: ' + ', '.join(report['decode_modes']))

    lines += ['', '## Groups', '']
    groups = report.get('groups') or []
    if not groups:
        lines.append('No sample groups.')
    else:
        lines.append(
            '| Build | Transport | Phase | Metric | Condition | Method | Variant | Decode | '
            'Downgraded | Valid | Failures | Median | P95 | Budget | Status |'
        )
        lines.append(
            '|---|---|---|---|---|---|---|---|---|---:|---:|---:|---:|---|---|'
        )
        for group in groups:
            unit = group['unit']
            lines.append('| %s |' % ' | '.join([
                str(group['build']),
                str(group['transport']),
                str(group['phase']),
                str(group['metric']),
                str(group.get('condition') or '-'),
                str(group.get('method') or '-'),
                str(group.get('variant') or '-'),
                str(group.get('decode_mode') or '-'),
                'yes' if group.get('downgraded') else 'no',
                str(group['valid_samples']),
                str(group['failure_count']),
                _fmt(group.get('median_' + unit)),
                _fmt(group.get('p95_' + unit)),
                _budget_text(group.get('budget')),
                str(group['status']),
            ]))

    lines += ['', '## T42 comparisons', '']
    comparisons = report.get('comparisons') or []
    if not comparisons:
        lines.append('No old/new comparison groups.')
    else:
        lines.append(
            '| Metric | Transport | Phase | Condition | Method | Variant | Decode | Downgraded | '
            'Old n | Old median | Old P95 | New n | New median | New P95 | '
            'Delta P95 | Limit ms | Status | Detail |'
        )
        lines.append(
            '|---|---|---|---|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|'
        )
        for compared in comparisons:
            unit = compared['unit']
            old = compared.get('old') or {}
            new = compared.get('new') or {}
            lines.append('| %s |' % ' | '.join([
                str(compared['metric']),
                str(compared['transport']),
                str(compared['phase']),
                str(compared.get('condition') or '-'),
                str(compared.get('method') or '-'),
                str(compared.get('variant') or '-'),
                str(compared.get('decode_mode') or '-'),
                'yes' if compared.get('downgraded') else 'no',
                str(old.get('valid_samples', 0)),
                _fmt(old.get('median_' + unit)),
                _fmt(old.get('p95_' + unit)),
                str(new.get('valid_samples', 0)),
                _fmt(new.get('median_' + unit)),
                _fmt(new.get('p95_' + unit)),
                _fmt(compared.get('delta_p95_' + unit)),
                _fmt(compared.get('limit_ms')),
                str(compared['status']),
                str(compared.get('detail') or ''),
            ]))

    lines += ['', '## Sustained 30 min checks', '']
    sustained_groups = [g for g in groups if g.get('sustained')]
    if not sustained_groups:
        lines.append('None.')
    else:
        for group in sustained_groups:
            sustained = group['sustained']
            pipeline = sustained.get('pipeline') or {}
            resources = sustained.get('resources') or {}
            resource_text = '; '.join(
                '%s median=%s max=%s' % (
                    key, _fmt(resources[key].get('median')),
                    _fmt(resources[key].get('max')),
                )
                for key in sorted(resources)
            ) or '-'
            lines.append(
                '- %s/%s/%s method=%s decode=%s downgraded=%s: %s; duration=%ss; '
                'source_ok=%s; dynamic=%s; fps_ok=%s; latency_growth=%sms (limit %sms); '
                'backlog_growth=%s; residual_touches=%s; leaked_tunnels=%s'
                % (
                    group['build'], group['transport'], group['phase'],
                    group.get('method') or '-',
                    group.get('decode_mode') or '-',
                    'yes' if group.get('downgraded') else 'no',
                    group['status'],
                    _fmt(sustained.get('duration_s')),
                    _fmt(sustained.get('source_ok')),
                    _fmt(sustained.get('dynamic_source')),
                    _fmt(sustained.get('fps_ok')),
                    _fmt(sustained.get('latency_growth_ms')),
                    _fmt(sustained.get('latency_growth_limit_ms')),
                    _fmt(sustained.get('backlog_growth_frames')),
                    _fmt(sustained.get('residual_touches')),
                    _fmt(sustained.get('leaked_tunnels')),
                )
            )
            lines.append(
                '  pipeline: received=%s decoded=%s presented=%s dropped=%s'
                % (
                    _fmt(pipeline.get('received_fps')),
                    _fmt(pipeline.get('decoded_fps')),
                    _fmt(pipeline.get('presented_fps')),
                    _fmt(pipeline.get('dropped_frames')),
                )
            )
            lines.append('  resources: %s' % resource_text)
            issues = sustained.get('issues') or []
            missing = sustained.get('missing_evidence') or []
            lines.append('  issues: %s' % ('; '.join(issues) if issues else 'none'))
            lines.append('  missing evidence: %s' % ('; '.join(missing) if missing else 'none'))

    lines += ['', '## Failures', '']
    failure_rows = []
    for group in groups:
        for failure in group.get('failures') or []:
            failure_rows.append(
                '- %s/%s/%s %s (%s, %s): %s: %s'
                % (
                    group['build'], group['transport'], group['phase'],
                    group['metric'], group.get('condition') or '-',
                    group.get('variant') or '-',
                    failure.get('sample_id') or '-',
                    failure.get('error') or '-',
                )
            )
    if failure_rows:
        lines.extend(failure_rows)
    else:
        lines.append('None.')

    lines += ['', '## Gaps', '']
    gaps = report.get('gaps') or []
    if not gaps:
        lines.append('None.')
    else:
        for gap in gaps:
            lines.append(
                '- [%s] %s %s/%s/%s condition=%s variant=%s decode=%s downgraded=%s: %s'
                % (
                    gap['reason'], gap['build'], gap['transport'], gap['phase'],
                    gap['metric'], gap.get('condition') or '-',
                    gap.get('variant') or '-', gap.get('decode_mode') or '-',
                    'yes' if gap.get('downgraded') else 'no',
                    gap.get('detail') or '',
                )
            )
    return '\n'.join(lines) + '\n'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', nargs='?', type=Path)
    parser.add_argument(
        '--verify', type=Path,
        help='read desktop/verify.py measurements.json as offline pre-experiment data',
    )
    parser.add_argument('--format', choices=('json', 'markdown'), default='markdown')
    parser.add_argument('--out', type=Path)
    parser.add_argument(
        '--strict', action='store_true',
        help='exit 1 unless acceptance_status is pass and evidence is eligible',
    )
    args = parser.parse_args(argv)
    if args.input is None and args.verify is None:
        parser.error('provide an input suite JSON or --verify measurements.json')
    if args.input is not None and args.verify is not None:
        parser.error('provide either input or --verify, not both')
    source = args.verify if args.verify is not None else args.input
    try:
        document = json.loads(source.read_text(encoding='utf8'))
        if args.verify is not None:
            document = adapt_verify(document)
        report = build_report(document)
    except (OSError, ValueError) as exc:
        print('error: %s' % exc, file=sys.stderr)
        return 2
    if args.format == 'json':
        text = json.dumps(report, indent=2, ensure_ascii=False)
    else:
        text = render_markdown(report)
    try:
        if args.out:
            args.out.write_text(text, encoding='utf8')
        else:
            print(text, end='' if text.endswith('\n') else '\n')
    except OSError as exc:
        print('error: %s' % exc, file=sys.stderr)
        return 2
    if args.strict and not (
        report.get('acceptance_eligible') and report.get('acceptance_status') == 'pass'
    ):
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
