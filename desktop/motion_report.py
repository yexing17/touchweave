"""Analyze frame-number sequences sampled on a unified timebase (T58/T59 help).

This tool reports observational metrics only. It does not apply the proposed
PERF-04/PERF-05 acceptance thresholds and it never treats source
requestAnimationFrame timestamps as actual desktop presentation evidence.
"""
from pathlib import Path
import argparse
import json
import math
import sys

SCHEMA_IN = "touchweave.motion.v1"
SCHEMA_OUT = "touchweave.motion.report.v1"
ALLOWED_EVIDENCE = ("external_presentation", "source_raf", "simulated")
SOURCE_RAF_NOTE = (
    "source_raf records source requestAnimationFrame timing only; "
    "it is not independent actual desktop presentation evidence."
)
SIMULATED_NOTE = "simulated sequence; not independent actual desktop presentation evidence."
EXTERNAL_NOTE = (
    "Declared independent presentation capture on a unified timebase; "
    "provenance must be verified externally."
)
NO_THRESHOLDS_NOTE = (
    "No proposed PERF-04/PERF-05 thresholds are applied; metrics are informational."
)
GAP_BASIS_NOTE = (
    "Missing frame counts use the observed frame-number range unless source_frames "
    "is supplied; gaps alone do not attribute loss to source, reception or display."
)
SAMPLING_RULE = (
    "Sampling is adequate when at least two samples exist and the median raw sample "
    "interval is <= 1.05 x the source frame period (1000 / source_hz)."
)


def _finite_number(value):
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _non_negative_int(value):
    return (
        isinstance(value, int)
        and not isinstance(value, bool)
        and value >= 0
    )


def _percentile(sorted_values, fraction):
    if not sorted_values:
        return None
    index = math.ceil(fraction * len(sorted_values)) - 1
    index = max(0, min(index, len(sorted_values) - 1))
    return float(sorted_values[index])


def _stats(values):
    if not values:
        return None
    ordered = sorted(values)
    return {
        "min": float(ordered[0]),
        "p50": _percentile(ordered, 0.50),
        "p95": _percentile(ordered, 0.95),
        "p99": _percentile(ordered, 0.99),
        "max": float(ordered[-1]),
    }


def _worst_rolling_1s(event_times, observation_end_ms, window_ms=1000.0):
    """Minimum distinct appearances in any closed window [s, s + window_ms].

    Window starts cover the full measurement span: s in [first event, end - window].
    Eventless windows remain candidates, so a static or stalled span reports 0.
    """
    if not event_times:
        return None, None
    first = event_times[0]
    if observation_end_ms - first + 1e-9 < window_ms:
        return None, None
    last_start = observation_end_ms - window_ms

    def count_closed(start):
        return sum(1 for t in event_times if start - 1e-9 <= t <= start + window_ms + 1e-9)

    def count_just_after(event_time):
        # Limit as s -> event_time+ : events strictly after event_time, up to +window.
        return sum(
            1 for t in event_times
            if t > event_time + 1e-9 and t <= event_time + window_ms + 1e-9
        )

    candidates = [(count_closed(first), first), (count_closed(last_start), last_start)]
    for t in event_times:
        if first + 1e-9 < t < last_start - 1e-9:
            candidates.append((count_just_after(t), t))
    best_count, best_start = min(candidates, key=lambda item: (item[0], item[1]))
    return best_count, best_start


def _validate_samples(samples):
    if not isinstance(samples, list):
        raise ValueError("samples must be an array")
    used = []
    exact_duplicates = 0
    previous_t = None
    previous_frame = None
    for index, item in enumerate(samples):
        if not isinstance(item, dict):
            raise ValueError("sample %d must be an object" % index)
        t_ms = item.get("t_ms")
        frame = item.get("frame")
        if not _finite_number(t_ms) or t_ms < 0:
            raise ValueError("sample %d has invalid t_ms: %r" % (index, t_ms))
        if not _non_negative_int(frame):
            raise ValueError("sample %d has invalid frame: %r" % (index, frame))
        t_ms = float(t_ms)
        if previous_t is not None:
            if t_ms < previous_t:
                raise ValueError("sample timestamps must be non-decreasing at index %d" % index)
            if frame < previous_frame:
                raise ValueError("source frame numbers must be non-decreasing at index %d" % index)
            if t_ms == previous_t:
                if frame != previous_frame:
                    raise ValueError(
                        "different frames share timestamp at index %d" % index
                    )
                exact_duplicates += 1
                continue
        used.append((t_ms, frame))
        previous_t = t_ms
        previous_frame = frame
    return used, exact_duplicates


def analyze(payload):
    if not isinstance(payload, dict):
        raise ValueError("input must be a JSON object")
    if payload.get("schema") != SCHEMA_IN:
        raise ValueError("schema must be %s" % SCHEMA_IN)
    source_hz = payload.get("source_hz")
    if not _finite_number(source_hz) or source_hz <= 0:
        raise ValueError("source_hz must be a positive finite number")
    source_hz = float(source_hz)
    evidence = payload.get("evidence")
    if evidence not in ALLOWED_EVIDENCE:
        raise ValueError("evidence must be one of %s" % ", ".join(ALLOWED_EVIDENCE))
    samples = payload.get("samples")
    if samples is None:
        raise ValueError("samples is required")
    source_frames = payload.get("source_frames")
    if source_frames is not None:
        if not isinstance(source_frames, list):
            raise ValueError("source_frames must be an array when present")
        for index, frame in enumerate(source_frames):
            if not _non_negative_int(frame):
                raise ValueError("source_frames[%d] must be a non-negative integer" % index)
        if any(source_frames[i] <= source_frames[i - 1] for i in range(1, len(source_frames))):
            raise ValueError("source_frames must be strictly increasing")

    used, exact_duplicates = _validate_samples(samples)
    raw_sample_count = len(samples)
    sample_count = len(used)
    duration_s = ((used[-1][0] - used[0][0]) / 1000.0) if len(used) >= 2 else 0.0

    raw_intervals = [
        used[i][0] - used[i - 1][0] for i in range(1, len(used))
    ]
    raw_interval_stats = _stats(raw_intervals)

    events = []
    repeat_observations = 0
    for t_ms, frame in used:
        if events and events[-1][1] == frame:
            repeat_observations += 1
        else:
            events.append((t_ms, frame))

    distinct_frames = len(events)
    adjacent_pairs = max(0, sample_count - 1)
    repeat_rate = (
        repeat_observations / float(adjacent_pairs) if adjacent_pairs else None
    )

    event_times = [t for t, _ in events]
    frame_intervals = [
        event_times[i] - event_times[i - 1] for i in range(1, len(event_times))
    ]
    frame_interval_stats = _stats(frame_intervals)
    max_stall_ms = frame_interval_stats["max"] if frame_interval_stats else None

    if distinct_frames >= 2:
        event_span_ms = event_times[-1] - event_times[0]
        independent_fps = (
            (distinct_frames - 1) * 1000.0 / event_span_ms
            if event_span_ms > 0
            else None
        )
    elif distinct_frames == 1 and duration_s > 0:
        independent_fps = 0.0
    else:
        independent_fps = None

    if events:
        first_frame = events[0][1]
        last_frame = events[-1][1]
        observed_frames = [frame for _, frame in events]
        if source_frames is not None:
            observed_set = set(observed_frames)
            unknown = observed_set.difference(source_frames)
            if unknown:
                raise ValueError(
                    "sample frame(s) absent from source_frames: %s"
                    % ", ".join(str(f) for f in sorted(unknown)[:5])
                )
            expected_frames = [
                frame for frame in source_frames
                if first_frame <= frame <= last_frame
            ]
            expected_count = len(expected_frames)
            missing_list = [frame for frame in expected_frames if frame not in observed_set]
            missing_frames = len(missing_list)
            missing_frame_rate = missing_frames / float(expected_count) if expected_count else None
            gap_count = 0
            max_consecutive_missing = 0
            run_length = 0
            previous_missing = None
            for frame in missing_list:
                if previous_missing is not None and frame == previous_missing + 1:
                    run_length += 1
                else:
                    if run_length > 0:
                        gap_count += 1
                        max_consecutive_missing = max(max_consecutive_missing, run_length)
                    run_length = 1
                previous_missing = frame
            if run_length > 0:
                gap_count += 1
                max_consecutive_missing = max(max_consecutive_missing, run_length)
            expected_basis = "source_frames"
        else:
            expected_count = last_frame - first_frame + 1
            missing_frames = expected_count - distinct_frames
            missing_frame_rate = missing_frames / float(expected_count) if expected_count else None
            gap_count = 0
            max_consecutive_missing = 0
            for i in range(1, distinct_frames):
                gap = events[i][1] - events[i - 1][1] - 1
                if gap > 0:
                    gap_count += 1
                    max_consecutive_missing = max(max_consecutive_missing, gap)
            expected_basis = "frame_number_range"
    else:
        first_frame = None
        last_frame = None
        expected_count = 0
        missing_frames = None
        missing_frame_rate = None
        gap_count = 0
        max_consecutive_missing = None
        expected_basis = "frame_number_range"

    observation_end_ms = used[-1][0] if used else 0.0
    worst_1s, worst_1s_start = _worst_rolling_1s(event_times, observation_end_ms)
    duration_ok = duration_s + 1e-9 >= 1.0

    source_period_ms = 1000.0 / source_hz
    sampling_issues = []
    if sample_count < 2 or raw_interval_stats is None:
        sampling_issues.append("too_few_samples")
        sampling_adequate = False
        median_sample_interval_ms = None
    else:
        median_sample_interval_ms = raw_interval_stats["p50"]
        sampling_adequate = median_sample_interval_ms <= source_period_ms * 1.05
        if not sampling_adequate:
            sampling_issues.append("sampling_slower_than_source")
    quality_issues = list(sampling_issues)
    if not duration_ok:
        quality_issues.append("duration_lt_1s_window")

    if evidence == "source_raf":
        evidence_note = SOURCE_RAF_NOTE
    elif evidence == "simulated":
        evidence_note = SIMULATED_NOTE
    else:
        evidence_note = EXTERNAL_NOTE

    return {
        "schema": SCHEMA_OUT,
        "source_hz": source_hz,
        "evidence": evidence,
        "presentation_evidence": evidence == "external_presentation",
        "evidence_note": evidence_note,
        "thresholds_applied": False,
        "duration_s": round(duration_s, 6),
        "raw_sample_count": raw_sample_count,
        "sample_count": sample_count,
        "exact_duplicate_samples": exact_duplicates,
        "repeat_observations": repeat_observations,
        "repeat_rate": round(repeat_rate, 6) if repeat_rate is not None else None,
        "repeat_rate_denominator": "adjacent_sample_pairs_after_exact_duplicate_collapse",
        "raw_sample_intervals_ms": raw_interval_stats,
        "distinct_frames": distinct_frames,
        "first_frame": first_frame,
        "last_frame": last_frame,
        "expected_source_frames": expected_count,
        "expected_basis": expected_basis,
        "missing_frames": missing_frames,
        "missing_frame_rate": (
            round(missing_frame_rate, 6) if missing_frame_rate is not None else None
        ),
        "gap_count": gap_count,
        "max_consecutive_missing": max_consecutive_missing,
        "independent_frame_rate_fps": (
            round(independent_fps, 6) if independent_fps is not None else None
        ),
        "frame_intervals_ms": frame_interval_stats,
        "max_stall_ms": max_stall_ms,
        "worst_1s_distinct_frames": worst_1s,
        "worst_1s_window_ms": 1000.0,
        "worst_1s_start_ms": worst_1s_start,
        "worst_1s_basis": (
            "Distinct independent frame appearances in any closed [s, s + 1000 ms] "
            "window with s in [first event, last sample - 1000 ms]; eventless windows "
            "are included."
        ),
        "quality": {
            "sampling_adequate": sampling_adequate,
            "sampling_rule": SAMPLING_RULE,
            "source_frame_period_ms": source_period_ms,
            "median_sample_interval_ms": median_sample_interval_ms,
            "sampling_issues": sampling_issues,
            "duration_sufficient_for_1s_window": duration_ok,
            "has_independent_intervals": len(frame_intervals) > 0,
            "issues": quality_issues,
        },
        "notes": [NO_THRESHOLDS_NOTE, GAP_BASIS_NOTE],
    }


def _value_text(value):
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return ("%.6f" % value).rstrip("0").rstrip(".") or "0"
    return str(value)


def _intervals_text(stats):
    if not stats:
        return "null"
    return "min=%s p50=%s p95=%s p99=%s max=%s" % (
        _value_text(stats["min"]),
        _value_text(stats["p50"]),
        _value_text(stats["p95"]),
        _value_text(stats["p99"]),
        _value_text(stats["max"]),
    )


def render_markdown(report):
    quality = report["quality"]
    lines = [
        "# TouchWeave motion sequence report (T58/T59 supporting metrics)",
        "",
        "- schema: %s" % report["schema"],
        "- thresholds_applied: %s -- %s"
        % (_value_text(report["thresholds_applied"]), NO_THRESHOLDS_NOTE),
        "- evidence: %s (presentation_evidence: %s)"
        % (report["evidence"], _value_text(report["presentation_evidence"])),
        "- evidence_note: %s" % report["evidence_note"],
        "- source_hz: %s" % _value_text(report["source_hz"]),
        "- duration_s: %s" % _value_text(report["duration_s"]),
        "- raw_sample_count: %s; sample_count: %s; exact_duplicate_samples: %s"
        % (
            report["raw_sample_count"],
            report["sample_count"],
            report["exact_duplicate_samples"],
        ),
        "- distinct_frames: %s (first_frame=%s, last_frame=%s)"
        % (
            report["distinct_frames"],
            _value_text(report["first_frame"]),
            _value_text(report["last_frame"]),
        ),
        "- repeat_rate: %s; repeat_observations: %s; denominator: %s"
        % (
            _value_text(report["repeat_rate"]),
            report["repeat_observations"],
            report["repeat_rate_denominator"],
        ),
        "- independent_frame_rate_fps: %s"
        % _value_text(report["independent_frame_rate_fps"]),
        "- raw_sample_intervals_ms: %s" % _intervals_text(report["raw_sample_intervals_ms"]),
        "- frame_intervals_ms: %s" % _intervals_text(report["frame_intervals_ms"]),
        "- max_stall_ms: %s" % _value_text(report["max_stall_ms"]),
        "- missing_frames: %s; missing_frame_rate: %s; expected_source_frames: %s; "
        "expected_basis: %s"
        % (
            _value_text(report["missing_frames"]),
            _value_text(report["missing_frame_rate"]),
            report["expected_source_frames"],
            report["expected_basis"],
        ),
        "- gap_count: %s; max_consecutive_missing: %s"
        % (report["gap_count"], _value_text(report["max_consecutive_missing"])),
        "- worst_1s_distinct_frames: %s (window_ms=%s, start_ms=%s)"
        % (
            _value_text(report["worst_1s_distinct_frames"]),
            _value_text(report["worst_1s_window_ms"]),
            _value_text(report["worst_1s_start_ms"]),
        ),
        "- worst_1s_basis: %s" % report["worst_1s_basis"],
        "- sampling_adequate: %s (issues: %s)"
        % (
            _value_text(quality["sampling_adequate"]),
            ", ".join(quality["sampling_issues"]) or "none",
        ),
        "- sampling_rule: %s" % quality["sampling_rule"],
        "- duration_sufficient_for_1s_window: %s; has_independent_intervals: %s"
        % (
            _value_text(quality["duration_sufficient_for_1s_window"]),
            _value_text(quality["has_independent_intervals"]),
        ),
        "- quality issues: %s" % (", ".join(quality["issues"]) or "none"),
        "",
        "## Notes",
        "",
    ]
    lines.extend("- %s" % note for note in report["notes"])
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Report motion frame-number metrics from a unified-timebase sample sequence."
    )
    parser.add_argument("input", type=Path, help="touchweave.motion.v1 JSON sample file")
    parser.add_argument("--format", choices=("json", "markdown"), default="markdown")
    parser.add_argument("--out", type=Path, help="write the report here instead of stdout")
    args = parser.parse_args(argv)
    try:
        payload = json.loads(args.input.read_text(encoding="utf8"))
        report = analyze(payload)
    except (OSError, ValueError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    if args.format == "json":
        text = json.dumps(report, indent=2, ensure_ascii=False)
    else:
        text = render_markdown(report).rstrip("\n")
    if args.out is not None:
        try:
            args.out.write_text(text + "\n", encoding="utf8")
        except OSError as exc:
            print("error: %s" % exc, file=sys.stderr)
            return 2
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
