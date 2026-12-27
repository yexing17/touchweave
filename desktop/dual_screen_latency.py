"""Pair same-source frames observed on phone and desktop screens (T60).

Offline analysis of per-camera-frame observations on one unified millisecond
timebase.  The 17-bit frame bar and phase schedule reuse the motion test source
in ``desktop/fixtures/motion.html``.  This tool reports observational latency,
pairing coverage and anomalies only; it does not control a phone, a desktop
window or a camera, and simulated input is never physical acceptance evidence.
"""
from pathlib import Path
import argparse
import json
import math
import sys

SCHEMA_IN = "touchweave.dual_screen.v1"
SCHEMA_OUT = "touchweave.dual_screen.report.v1"

FRAME_BAR_BITS = 17
FRAME_BAR_MODULO = 1 << FRAME_BAR_BITS
FRAME_BAR_MODEL = {
    "bits": FRAME_BAR_BITS,
    "modulo": FRAME_BAR_MODULO,
    "msb_first": True,
    "white_is_one": True,
}
# Same 15 s / 900-frame 60 Hz cycle as desktop/fixtures/motion.html.
MOTION_PHASES = (
    ("static", "静止基线", 120, 0),
    ("uniform", "匀速横移", 180, 240),
    ("fast", "快速横移", 180, 960),
    ("stop", "运动停止", 120, 0),
    ("resume", "恢复横移", 180, 240),
    ("settle", "静止恢复", 120, 0),
)
MOTION_CYCLE_FRAMES = sum(phase[2] for phase in MOTION_PHASES)

EVIDENCE_VALUES = ("simulated", "external_camera")
TIMING_VALUES = ("per_frame", "fixed_rate")
DIRECTION_VALUES = ("dark_to_light", "light_to_dark")
READING_STATES = ("frame", "unreadable", "occluded", "absent")
DISPOSITIONS = (
    "first_visible",
    "repeat_hold",
    "repeat_reappearance",
    "out_of_order",
    "unknown_frame",
    "unreadable",
    "occluded",
    "absent",
)

UNGRADED_LABEL = "证据不足"
GRADE_LABELS = {
    "excellent": "优秀",
    "good": "良好",
    "acceptable": "可接受",
    "needs_optimization": "需优化",
}
# LAT-05 proposed dual-screen D-P engineering targets (uncalibrated).
GRADE_THRESHOLDS = (
    ("excellent", 25.0, 40.0),
    ("good", 40.0, 60.0),
    ("acceptable", 55.0, 80.0),
)
MIN_PAIRED_SAMPLES = 40
MIN_CAMERA_FPS = 120.0

NO_POOLED_QUANTILES_NOTE = (
    "Percentiles are computed per pairing group only and are never pooled "
    "across sessions, directions, event edges or phases."
)
MISSING_NOT_ZERO_NOTE = (
    "Missing source frame numbers are reported as gaps and are never filled "
    "with zero latency or counted as pairable."
)
SIGNED_DIFF_NOTE = (
    "difference_ms is signed D-P (desktop first-visible time minus phone "
    "first-visible time); positive means desktop appears later, negative "
    "values stay in values, denominator and quantiles but are flagged for "
    "review. Negative differences outside stated uncertainty, negatives only "
    "within scan/error uncertainty, and positive-point intervals crossing "
    "zero leave the group ungraded with explicit reasons."
)
DENOMINATOR_BASIS = (
    "Distinct source frame identities with a valid first-visible appearance "
    "on at least one screen in the pairing group; unpaired identities stay "
    "in the denominator."
)
ERROR_BOUND_BASIS = (
    "Each first-visible appearance interval starts at the previous fresh "
    "camera sample for that screen (minus its error_bound_ms), or one nominal "
    "camera frame before the first sample when no previous sample exists; it "
    "ends at the current sample timestamp plus scan_offset_ms and "
    "error_bound_ms. D-P bounds are [D_lower - P_upper, D_upper - P_lower] "
    "and error_ms is the conservative maximum distance of the point estimate "
    "from either bound."
)
PHYSICAL_BOUNDARY_NOTE = (
    "Offline analysis only: it does not verify camera calibration or real "
    "two-screen hardware capture; #41 real-camera validation is separate and "
    "not performed here."
)
GRADE_SCOPE_NOTE = (
    "Grades apply only the proposed LAT-05 dual-screen targets per group with "
    "at least 40 paired frames; they do not replace PERF-03/PERF-05, T58/T59, "
    "or acceptance of #6/#7."
)
SYNTHETIC_NOTE = (
    "Synthetic/simulated input is regression evidence only; it is not "
    "independent physical dual-screen or real-camera acceptance evidence."
)
EXTERNAL_NOTE = (
    "Declared external camera capture on a unified millisecond timebase; "
    "provenance and physical comparability must be verified externally."
)
OFFLINE_NOTE = (
    "Offline JSON-only analysis: no phone, desktop application, camera or "
    "network is accessed."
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


def _require_object(value, name):
    if not isinstance(value, dict):
        raise ValueError("%s must be an object" % name)
    return value


def _check_keys(obj, name, required, optional=()):
    _require_object(obj, name)
    allowed = set(required) | set(optional)
    for key in obj:
        if key not in allowed:
            raise ValueError("%s has unknown field: %r" % (name, key))
    for key in required:
        if key not in obj:
            raise ValueError("%s is missing field: %r" % (name, key))
    return obj


def _round(value, places=6):
    if value is None:
        return None
    rounded = round(float(value), places)
    if rounded == 0:
        rounded = 0.0
    return rounded


def _percentile(sorted_values, fraction):
    if not sorted_values:
        return None
    index = math.ceil(fraction * len(sorted_values)) - 1
    index = max(0, min(index, len(sorted_values) - 1))
    return float(sorted_values[index])


def _stats_with_exact(values):
    if not values:
        return None, None
    ordered = sorted(values)
    exact = {
        "min": float(ordered[0]),
        "p50": _percentile(ordered, 0.50),
        "p95": _percentile(ordered, 0.95),
        "max": float(ordered[-1]),
    }
    rounded = dict((key, _round(value)) for key, value in exact.items())
    return rounded, exact


def _phase_at(seq):
    index = seq % MOTION_CYCLE_FRAMES
    for phase_id, label, frames, _velocity in MOTION_PHASES:
        if index < frames:
            return phase_id, label, index
        index -= frames
    raise AssertionError("phase schedule mismatch")


def _validate_frame_bar(source):
    frame_bar = source.get("frame_bar")
    _check_keys(
        frame_bar,
        "source.frame_bar",
        ("bits", "modulo", "msb_first", "white_is_one"),
    )
    if not _non_negative_int(frame_bar["bits"]) or frame_bar["bits"] != FRAME_BAR_BITS:
        raise ValueError("source.frame_bar.bits must be %d" % FRAME_BAR_BITS)
    if (
        not _non_negative_int(frame_bar["modulo"])
        or frame_bar["modulo"] != FRAME_BAR_MODULO
    ):
        raise ValueError(
            "source.frame_bar.modulo must be %d" % FRAME_BAR_MODULO
        )
    if frame_bar["msb_first"] is not True:
        raise ValueError("source.frame_bar.msb_first must be true")
    if frame_bar["white_is_one"] is not True:
        raise ValueError("source.frame_bar.white_is_one must be true")


def _validate_source(source):
    _check_keys(
        source,
        "source",
        ("source_hz", "frame_bar"),
        ("known_frames",),
    )
    source_hz = source["source_hz"]
    if not _finite_number(source_hz) or source_hz <= 0:
        raise ValueError("source.source_hz must be a positive finite number")
    _validate_frame_bar(source)
    known_frames = None
    if "known_frames" in source:
        raw_known = source["known_frames"]
        if not isinstance(raw_known, list):
            raise ValueError("source.known_frames must be an array")
        seen = set()
        for index, value in enumerate(raw_known):
            if not _non_negative_int(value) or value >= FRAME_BAR_MODULO:
                raise ValueError(
                    "source.known_frames[%d] must be an integer in 0..%d"
                    % (index, FRAME_BAR_MODULO - 1)
                )
            if value in seen:
                raise ValueError(
                    "source.known_frames contains duplicate value: %d" % value
                )
            seen.add(value)
        known_frames = frozenset(seen)
    return float(source_hz), known_frames


def _validate_camera(camera):
    _require_object(camera, "camera")
    timing = camera.get("timing")
    if timing not in TIMING_VALUES:
        raise ValueError("camera.timing must be one of %s" % ", ".join(TIMING_VALUES))
    if timing == "fixed_rate":
        _check_keys(
            camera,
            "camera",
            ("timebase", "timing", "fps"),
            ("start_ms", "scan_readout_ms"),
        )
        fps = camera["fps"]
        if not _finite_number(fps) or fps <= 0:
            raise ValueError("camera.fps must be a positive finite number")
        start_ms = camera.get("start_ms", 0.0)
        if not _finite_number(start_ms) or start_ms < 0:
            raise ValueError("camera.start_ms must be a non-negative finite number")
        scan_readout_ms = camera.get("scan_readout_ms")
        if scan_readout_ms is not None:
            if not _finite_number(scan_readout_ms) or scan_readout_ms < 0:
                raise ValueError(
                    "camera.scan_readout_ms must be a non-negative finite number"
                )
        if camera.get("timebase") != "unified_ms":
            raise ValueError("camera.timebase must be unified_ms")
        return {
            "timing": timing,
            "fps": float(fps),
            "start_ms": float(start_ms),
            "scan_readout_ms": (
                float(scan_readout_ms) if scan_readout_ms is not None else None
            ),
        }
    _check_keys(
        camera,
        "camera",
        ("timebase", "timing"),
        ("scan_readout_ms",),
    )
    if camera.get("timebase") != "unified_ms":
        raise ValueError("camera.timebase must be unified_ms")
    scan_readout_ms = camera.get("scan_readout_ms")
    if scan_readout_ms is not None:
        if not _finite_number(scan_readout_ms) or scan_readout_ms < 0:
            raise ValueError(
                "camera.scan_readout_ms must be a non-negative finite number"
            )
    return {
        "timing": timing,
        "fps": None,
        "start_ms": None,
        "scan_readout_ms": (
            float(scan_readout_ms) if scan_readout_ms is not None else None
        ),
    }


def _validate_reading(reading, name, camera):
    if not isinstance(reading, dict):
        raise ValueError("%s must be an object" % name)
    state = reading.get("state")
    if state not in READING_STATES:
        raise ValueError(
            "%s.state must be one of %s" % (name, ", ".join(READING_STATES))
        )
    if state != "frame":
        _check_keys(reading, name, ("state",))
        return {"state": state}
    _check_keys(
        reading,
        name,
        ("state", "frame", "direction", "event_edge"),
        ("scan_offset_ms", "error_bound_ms"),
    )
    frame = reading["frame"]
    if not _non_negative_int(frame) or frame >= FRAME_BAR_MODULO:
        raise ValueError(
            "%s.frame must be an integer in 0..%d" % (name, FRAME_BAR_MODULO - 1)
        )
    direction = reading["direction"]
    if direction not in DIRECTION_VALUES:
        raise ValueError(
            "%s.direction must be one of %s" % (name, ", ".join(DIRECTION_VALUES))
        )
    event_edge = reading["event_edge"]
    if not _non_negative_int(event_edge):
        raise ValueError("%s.event_edge must be a non-negative integer" % name)
    scan_offset_ms = reading.get("scan_offset_ms", 0.0)
    if not _finite_number(scan_offset_ms):
        raise ValueError("%s.scan_offset_ms must be a finite number" % name)
    error_bound_ms = reading.get("error_bound_ms", 0.0)
    if not _finite_number(error_bound_ms) or error_bound_ms < 0:
        raise ValueError(
            "%s.error_bound_ms must be a non-negative finite number" % name
        )
    readout = camera["scan_readout_ms"]
    if readout is not None and abs(scan_offset_ms) > readout + 1e-9:
        raise ValueError(
            "%s.scan_offset_ms must be within camera.scan_readout_ms" % name
        )
    return {
        "state": "frame",
        "frame": frame,
        "direction": direction,
        "event_edge": event_edge,
        "scan_offset_ms": float(scan_offset_ms),
        "error_bound_ms": float(error_bound_ms),
    }


def _validate_session_observations(observations, name, camera):
    if not isinstance(observations, list):
        raise ValueError("%s.observations must be an array" % name)
    rows = []
    seen_frames = set()
    for index, item in enumerate(observations):
        row_name = "%s.observations[%d]" % (name, index)
        _require_object(item, row_name)
        if camera["timing"] == "per_frame":
            _check_keys(
                item,
                row_name,
                ("camera_frame", "phone", "desktop"),
                ("t_ms", "camera_duplicate"),
            )
            if "t_ms" not in item:
                raise ValueError("%s.t_ms is required for per_frame timing" % row_name)
            t_ms = item["t_ms"]
            if not _finite_number(t_ms) or t_ms < 0:
                raise ValueError("%s.t_ms must be a non-negative finite number" % row_name)
            t_ms = float(t_ms)
        else:
            _check_keys(
                item,
                row_name,
                ("camera_frame", "phone", "desktop"),
                ("camera_duplicate",),
            )
            t_ms = None
        camera_frame = item["camera_frame"]
        if not _non_negative_int(camera_frame):
            raise ValueError("%s.camera_frame must be a non-negative integer" % row_name)
        if camera_frame in seen_frames:
            raise ValueError("%s has duplicate camera_frame %d" % (name, camera_frame))
        seen_frames.add(camera_frame)
        camera_duplicate = item.get("camera_duplicate", False)
        if not isinstance(camera_duplicate, bool):
            raise ValueError("%s.camera_duplicate must be boolean" % row_name)
        phone = _validate_reading(item["phone"], row_name + ".phone", camera)
        desktop = _validate_reading(item["desktop"], row_name + ".desktop", camera)
        rows.append({
            "camera_frame": camera_frame,
            "t_ms": t_ms,
            "camera_duplicate": camera_duplicate,
            "phone": phone,
            "desktop": desktop,
        })
    return rows


def _validate_sessions(sessions):
    if not isinstance(sessions, list):
        raise ValueError("sessions must be an array")
    return sessions


def _validate_payload(payload):
    _check_keys(
        payload,
        "input",
        ("schema", "evidence", "source", "camera", "sessions"),
    )
    if payload["schema"] != SCHEMA_IN:
        raise ValueError("schema must be %s" % SCHEMA_IN)
    evidence = payload["evidence"]
    if evidence not in EVIDENCE_VALUES:
        raise ValueError("evidence must be one of %s" % ", ".join(EVIDENCE_VALUES))
    source_hz, known_frames = _validate_source(payload["source"])
    camera = _validate_camera(payload["camera"])
    sessions = _validate_sessions(payload["sessions"])
    return evidence, source_hz, known_frames, camera, sessions


def _new_dispositions():
    return dict((key, 0) for key in DISPOSITIONS)


def _resolve_times(rows, camera):
    """Return rows sorted by camera_frame with resolved t_ms and input order count."""
    ordered = sorted(rows, key=lambda row: row["camera_frame"])
    reordered = 0
    for index in range(1, len(rows)):
        if rows[index]["camera_frame"] < rows[index - 1]["camera_frame"]:
            reordered += 1
    if camera["timing"] == "fixed_rate":
        fps = camera["fps"]
        start_ms = camera["start_ms"]
        for row in ordered:
            row["t_ms"] = start_ms + row["camera_frame"] * 1000.0 / fps
    else:
        previous_t = None
        previous_frame = None
        for row in ordered:
            if previous_t is not None:
                if row["camera_frame"] <= previous_frame:
                    raise AssertionError("duplicate camera frame escaped validation")
                if row["t_ms"] <= previous_t:
                    raise ValueError(
                        "per-frame t_ms must be strictly increasing with camera_frame"
                    )
            previous_t = row["t_ms"]
            previous_frame = row["camera_frame"]
    gaps = 0
    gap_runs = 0
    for index in range(1, len(ordered)):
        diff = ordered[index]["camera_frame"] - ordered[index - 1]["camera_frame"]
        if diff > 1:
            gaps += diff - 1
            gap_runs += 1
    return ordered, reordered, gaps, gap_runs


def _nominal_interval_ms(rows, camera):
    if camera["timing"] == "fixed_rate":
        return 1000.0 / camera["fps"]
    intervals = []
    for index in range(1, len(rows)):
        delta_frame = rows[index]["camera_frame"] - rows[index - 1]["camera_frame"]
        if delta_frame <= 0:
            continue
        delta_t = rows[index]["t_ms"] - rows[index - 1]["t_ms"]
        intervals.append(delta_t / delta_frame)
    if not intervals:
        return None
    intervals.sort()
    return _percentile(intervals, 0.50)


def _validate_effective_times(ordered):
    """Reject per-screen effective sample times that move backwards.

    Effective frame time is t_ms + scan_offset_ms; non-frame states have no
    scan offset.  A trusted camera timeline (and any real scan offset within
    one camera row) cannot make an observation time go backwards; rejecting
    keeps every first-visible interval and pair bound well ordered.
    """
    last = {"phone": None, "desktop": None}
    for row in ordered:
        if row["camera_duplicate"]:
            continue
        for screen in ("phone", "desktop"):
            reading = row[screen]
            if reading["state"] == "frame":
                sample_t = row["t_ms"] + reading["scan_offset_ms"]
            else:
                sample_t = row["t_ms"]
            if not math.isfinite(sample_t):
                raise ValueError(
                    "%s effective time must be a finite number" % screen
                )
            previous = last[screen]
            if previous is not None and sample_t < previous:
                raise ValueError(
                    "%s effective time (t_ms + scan_offset_ms) must be "
                    "non-decreasing with camera_frame" % screen
                )
            last[screen] = sample_t


def _analyze_session(session, index, camera, known_frames, seen_scopes):
    session_name = "sessions[%d]" % index
    _check_keys(
        session,
        session_name,
        ("run_id", "session_generation", "device_id", "observations"),
        ("source_sequence_offset",),
    )
    run_id = session["run_id"]
    generation = session["session_generation"]
    device_id = session["device_id"]
    if not _non_negative_int(run_id):
        raise ValueError("%s.run_id must be a non-negative integer" % session_name)
    if not _non_negative_int(generation):
        raise ValueError(
            "%s.session_generation must be a non-negative integer" % session_name
        )
    if not isinstance(device_id, str) or not device_id.strip():
        raise ValueError("%s.device_id must be a non-empty string" % session_name)
    offset = session.get("source_sequence_offset", 0)
    if not _non_negative_int(offset):
        raise ValueError(
            "%s.source_sequence_offset must be a non-negative integer" % session_name
        )
    scope = (run_id, generation, device_id)
    if scope in seen_scopes:
        raise ValueError("duplicate session scope: %r" % (scope,))
    seen_scopes.add(scope)
    rows = _validate_session_observations(
        session["observations"], session_name, camera
    )
    ordered, reordered, gaps, gap_runs = _resolve_times(rows, camera)
    _validate_effective_times(ordered)
    nominal_ms = _nominal_interval_ms(ordered, camera)
    dispositions = {
        "phone": _new_dispositions(),
        "desktop": _new_dispositions(),
    }
    first_seen = {"phone": {}, "desktop": {}}
    seen_seqs = {"phone": set(), "desktop": set()}
    edge_directions = {}
    last_sample = {"phone": None, "desktop": None}
    cursors = {"phone": None, "desktop": None}
    wrap_counts = {"phone": 0, "desktop": 0}
    session_max_seq = None
    duplicate_rows = 0
    for row in ordered:
        if row["camera_duplicate"]:
            duplicate_rows += 1
            continue
        for screen in ("phone", "desktop"):
            reading = row[screen]
            state = reading["state"]
            if state != "frame":
                dispositions[screen][state] += 1
                # Only absent proves the target frame was not visible before
                # this camera sample.  Occluded/unreadable samples cannot
                # sharpen the lower bound and must not replace last_sample.
                if state == "absent":
                    last_sample[screen] = {
                        "t_ms": row["t_ms"],
                        "error_bound_ms": 0.0,
                    }
                continue
            raw = reading["frame"]
            direction = reading["direction"]
            edge = reading["event_edge"]
            previous_direction = edge_directions.get(edge)
            if previous_direction is not None and previous_direction != direction:
                raise ValueError(
                    "event_edge %d has conflicting directions in one session" % edge
                )
            edge_directions[edge] = direction
            if known_frames is not None and raw not in known_frames:
                dispositions[screen]["unknown_frame"] += 1
                # An unknown frame in the manifest is not a verified known
                # source frame, so it also cannot tighten a lower bound.
                continue
            t_eff = row["t_ms"] + reading["scan_offset_ms"]
            error = reading["error_bound_ms"]
            cursor = cursors[screen]
            if cursor is None:
                if session_max_seq is not None:
                    k = (session_max_seq - raw) // FRAME_BAR_MODULO
                    seq = raw + k * FRAME_BAR_MODULO
                    if session_max_seq - seq > FRAME_BAR_MODULO // 2:
                        seq += FRAME_BAR_MODULO
                else:
                    seq = raw
                cursor = {"last_raw": raw, "last_seq": seq}
                cursors[screen] = cursor
                disposition = "first_visible"
            else:
                last_raw = cursor["last_raw"]
                last_seq = cursor["last_seq"]
                if raw == last_raw:
                    disposition = "repeat_hold"
                    seq = last_seq
                else:
                    delta_mod = (raw - last_raw) % FRAME_BAR_MODULO
                    if 0 < delta_mod < FRAME_BAR_MODULO // 2:
                        seq = last_seq + delta_mod
                        if raw < last_raw:
                            wrap_counts[screen] += 1
                        cursor["last_raw"] = raw
                        cursor["last_seq"] = seq
                        disposition = "first_visible"
                    else:
                        delta_signed = delta_mod - FRAME_BAR_MODULO
                        candidate = last_seq + delta_signed
                        disposition = (
                            "repeat_reappearance"
                            if candidate in seen_seqs[screen]
                            else "out_of_order"
                        )
                        seq = candidate
            if session_max_seq is None or seq > session_max_seq:
                session_max_seq = seq
            dispositions[screen][disposition] += 1
            if disposition == "first_visible":
                previous = last_sample[screen]
                if previous is None:
                    if nominal_ms is not None:
                        lower = t_eff - nominal_ms - error
                        lower_basis = "nominal_interval_estimate"
                    else:
                        lower = None
                        lower_basis = "unavailable"
                else:
                    lower = previous["t_ms"] - previous["error_bound_ms"]
                    lower_basis = "previous_sample"
                upper = t_eff + error
                if lower is not None and (
                    not math.isfinite(lower)
                    or not math.isfinite(upper)
                    or lower > upper
                ):
                    raise ValueError(
                        "%s first-visible interval must satisfy lower <= upper"
                        % screen
                    )
                appearance = {
                    "camera_frame": row["camera_frame"],
                    "t_ms": t_eff,
                    "lower_ms": lower,
                    "upper_ms": upper,
                    "lower_basis": lower_basis,
                }
                key = (direction, edge, seq)
                first_seen[screen][key] = appearance
                seen_seqs[screen].add(seq)
            last_sample[screen] = {"t_ms": t_eff, "error_bound_ms": error}
    identity_mismatch_details = []
    phone_by_seq = dict(
        (seq, (direction, edge))
        for (direction, edge, seq) in first_seen["phone"]
    )
    desktop_by_seq = dict(
        (seq, (direction, edge))
        for (direction, edge, seq) in first_seen["desktop"]
    )
    for seq in sorted(set(phone_by_seq) & set(desktop_by_seq)):
        if phone_by_seq[seq] != desktop_by_seq[seq]:
            identity_mismatch_details.append({
                "source_seq": seq + offset,
                "phone": {
                    "direction": phone_by_seq[seq][0],
                    "event_edge": phone_by_seq[seq][1],
                },
                "desktop": {
                    "direction": desktop_by_seq[seq][0],
                    "event_edge": desktop_by_seq[seq][1],
                },
            })
    groups = {}
    phone_seen = first_seen["phone"]
    desktop_seen = first_seen["desktop"]
    all_keys = set(phone_seen) | set(desktop_seen)
    for key in all_keys:
        direction, edge, seq = key
        source_seq = seq + offset
        phase_id, phase_label, _phase_offset = _phase_at(source_seq)
        group_key = (direction, edge, phase_id)
        group = groups.setdefault(group_key, {
            "direction": direction,
            "event_edge": edge,
            "phase": phase_id,
            "phase_label": phase_label,
            "phone_seen": {},
            "desktop_seen": {},
        })
        if key in phone_seen:
            group["phone_seen"][source_seq] = phone_seen[key]
        if key in desktop_seen:
            group["desktop_seen"][source_seq] = desktop_seen[key]
    group_reports = []
    phase_order = dict((phase[0], index) for index, phase in enumerate(MOTION_PHASES))
    for group_key in sorted(
        groups,
        key=lambda item: (item[0], item[1], phase_order[item[2]]),
    ):
        group = groups[group_key]
        phone_map = group["phone_seen"]
        desktop_map = group["desktop_seen"]
        all_seq = set(phone_map) | set(desktop_map)
        sorted_seq = sorted(all_seq)
        missing_source_frames = 0
        source_gap_count = 0
        for index in range(1, len(sorted_seq)):
            previous_seq = sorted_seq[index - 1]
            current_seq = sorted_seq[index]
            if current_seq - previous_seq > 1:
                same_cycle = (
                    previous_seq // MOTION_CYCLE_FRAMES
                    == current_seq // MOTION_CYCLE_FRAMES
                )
                if same_cycle:
                    missing_source_frames += current_seq - previous_seq - 1
                    source_gap_count += 1
        pairs = []
        unpaired_frames = []
        raw_points = []
        error_bounds = []
        negative_count = 0
        negative_outside_count = 0
        negative_within_count = 0
        zero_crossing_count = 0
        positive_zero_crossing_count = 0
        for seq in sorted_seq:
            phone = phone_map.get(seq)
            desktop = desktop_map.get(seq)
            if phone is not None and desktop is not None:
                point = desktop["t_ms"] - phone["t_ms"]
                raw_points.append(point)
                if phone["lower_ms"] is None or desktop["lower_ms"] is None:
                    lower_diff = None
                    upper_diff = None
                    error_bound_ms = None
                    bounded = False
                    crosses_zero = None
                else:
                    lower_diff = desktop["lower_ms"] - phone["upper_ms"]
                    upper_diff = desktop["upper_ms"] - phone["lower_ms"]
                    error_bound_ms = max(
                        point - lower_diff, upper_diff - point
                    )
                    if (
                        not math.isfinite(lower_diff)
                        or not math.isfinite(upper_diff)
                        or not math.isfinite(error_bound_ms)
                        or lower_diff > upper_diff
                        or error_bound_ms < 0.0
                    ):
                        raise ValueError(
                            "difference interval must satisfy lower <= upper "
                            "and non-negative error_bound_ms"
                        )
                    bounded = True
                    crosses_zero = lower_diff < 0.0
                    error_bounds.append(error_bound_ms)
                if point < 0.0:
                    negative_count += 1
                    needs_review = True
                    if bounded and upper_diff < 0.0:
                        negative_class = "outside_uncertainty"
                        negative_outside_count += 1
                        review_hint = (
                            "negative difference outside stated uncertainty: "
                            "verify camera sync, pairing and scan offsets before using"
                        )
                    elif bounded:
                        negative_class = "scan_boundary_within_uncertainty"
                        negative_within_count += 1
                        review_hint = (
                            "negative difference within stated scan/error "
                            "uncertainty: sign not confirmed; review before using"
                        )
                    else:
                        negative_class = "unbounded"
                        review_hint = (
                            "negative difference without complete bounds: "
                            "verify camera sync, pairing and scan offsets before using"
                        )
                else:
                    negative_class = None
                    if crosses_zero:
                        needs_review = True
                        positive_zero_crossing_count += 1
                        review_hint = (
                            "difference interval crosses zero: sign not confirmed "
                            "within stated uncertainty; review before using"
                        )
                    else:
                        needs_review = False
                        review_hint = None
                if crosses_zero:
                    zero_crossing_count += 1
                pairs.append({
                    "source_seq": seq,
                    "phone_camera_frame": phone["camera_frame"],
                    "desktop_camera_frame": desktop["camera_frame"],
                    "phone_t_ms": _round(phone["t_ms"]),
                    "desktop_t_ms": _round(desktop["t_ms"]),
                    "difference_ms": _round(point),
                    "difference_lower_ms": _round(lower_diff),
                    "difference_upper_ms": _round(upper_diff),
                    "error_bound_ms": _round(error_bound_ms),
                    "phone_lower_bound_basis": phone["lower_basis"],
                    "desktop_lower_bound_basis": desktop["lower_basis"],
                    "bounded": bounded,
                    "crosses_zero": crosses_zero,
                    "negative_class": negative_class,
                    "needs_review": needs_review,
                    "review_hint": review_hint,
                })
            else:
                unpaired_frames.append({
                    "source_seq": seq,
                    "reason": "phone_only" if phone is not None else "desktop_only",
                    "phone_camera_frame": (
                        phone["camera_frame"] if phone is not None else None
                    ),
                    "desktop_camera_frame": (
                        desktop["camera_frame"] if desktop is not None else None
                    ),
                })
        raw_denominator = len(all_seq)
        paired_count = len(pairs)
        pairable_rate = (
            paired_count / float(raw_denominator) if raw_denominator else None
        )
        complete = len(error_bounds) == paired_count
        stats_ms, exact_stats = _stats_with_exact(raw_points)
        group_report = {
            "direction": group["direction"],
            "event_edge": group["event_edge"],
            "phase": group["phase"],
            "phase_label": group["phase_label"],
            "raw_denominator": raw_denominator,
            "raw_denominator_basis": DENOMINATOR_BASIS,
            "paired_count": paired_count,
            "unpaired_count": raw_denominator - paired_count,
            "pairable_rate": _round(pairable_rate),
            "unpaired_by_reason": {
                "phone_only": sum(
                    1 for item in unpaired_frames
                    if item["reason"] == "phone_only"
                ),
                "desktop_only": sum(
                    1 for item in unpaired_frames
                    if item["reason"] == "desktop_only"
                ),
            },
            "source_seq_min": min(all_seq) if all_seq else None,
            "source_seq_max": max(all_seq) if all_seq else None,
            "missing_source_frames_in_gaps": missing_source_frames,
            "source_gap_count": source_gap_count,
            "stats_ms": stats_ms,
            "error_ms": _round(max(error_bounds)) if error_bounds else None,
            "error_bounds_complete": complete,
            "timing_resolution_ms": _round(nominal_ms),
            "negative_difference_count": negative_count,
            "negative_outside_uncertainty_count": negative_outside_count,
            "negative_within_uncertainty_count": negative_within_count,
            "zero_crossing_count": zero_crossing_count,
            "positive_zero_crossing_count": positive_zero_crossing_count,
            "review_required": (
                negative_count > 0
                or zero_crossing_count > 0
            ),
            "pairs": pairs,
            "unpaired_frames": unpaired_frames,
        }
        group_report["grade"] = _grade_group(group_report, nominal_ms, exact_stats)
        group_reports.append(group_report)
    return {
        "run_id": run_id,
        "session_generation": generation,
        "device_id": device_id,
        "source_sequence_offset": offset,
        "observation_count": len(rows),
        "reading_count": 2 * len(rows),
        "first_camera_frame": ordered[0]["camera_frame"] if ordered else None,
        "last_camera_frame": ordered[-1]["camera_frame"] if ordered else None,
        "capture_gap_frames": gaps,
        "capture_gap_runs": gap_runs,
        "input_rows_reordered": reordered,
        "camera_duplicate_frames": duplicate_rows,
        "camera_duplicate_readings_skipped": 2 * duplicate_rows,
        "timing_resolution_ms": _round(nominal_ms),
        "wrap_transitions": {
            "phone": wrap_counts["phone"],
            "desktop": wrap_counts["desktop"],
            "total": wrap_counts["phone"] + wrap_counts["desktop"],
        },
        "identity_mismatch_frames": len(identity_mismatch_details),
        "identity_mismatch_details": identity_mismatch_details,
        "dispositions": dispositions,
        "pairing_groups": group_reports,
    }


def _grade_group(group, nominal_ms, exact_stats=None):
    reasons = []
    if group["paired_count"] < MIN_PAIRED_SAMPLES:
        reasons.append("insufficient_samples")
    if not group["error_bounds_complete"]:
        reasons.append("incomplete_timing_bounds")
    if nominal_ms is None:
        reasons.append("camera_timing_unknown")
    elif 1000.0 / nominal_ms < MIN_CAMERA_FPS - 1e-9:
        reasons.append("camera_rate_below_120fps")
    if group.get("negative_outside_uncertainty_count", 0) > 0:
        reasons.append("unexplained_negative_difference")
    if group.get("negative_within_uncertainty_count", 0) > 0:
        reasons.append("negative_within_scan_uncertainty")
    if group.get("positive_zero_crossing_count", 0) > 0:
        reasons.append("interval_crosses_zero")
    thresholds = dict(
        (level, {"p50_max": p50_max, "p95_max": p95_max})
        for level, p50_max, p95_max in GRADE_THRESHOLDS
    )
    if reasons or exact_stats is None:
        return {
            "status": "ungraded",
            "level": None,
            "label": UNGRADED_LABEL,
            "reasons": reasons,
            "thresholds_ms": thresholds,
            "exceeded": [],
        }
    p50 = exact_stats["p50"]
    p95 = exact_stats["p95"]
    level = None
    for candidate, p50_max, p95_max in GRADE_THRESHOLDS:
        if p50 <= p50_max and p95 <= p95_max:
            level = candidate
            break
    exceeded = []
    if level is None:
        level = "needs_optimization"
        if p50 > GRADE_THRESHOLDS[-1][1]:
            exceeded.append({
                "metric": "p50_ms",
                "value": _round(p50),
                "limit": GRADE_THRESHOLDS[-1][1],
            })
        if p95 > GRADE_THRESHOLDS[-1][2]:
            exceeded.append({
                "metric": "p95_ms",
                "value": _round(p95),
                "limit": GRADE_THRESHOLDS[-1][2],
            })
    return {
        "status": "graded",
        "level": level,
        "label": GRADE_LABELS[level],
        "reasons": [],
        "thresholds_ms": thresholds,
        "exceeded": exceeded,
    }


def _aggregate(dispositions_list):
    total = dict((key, 0) for key in DISPOSITIONS)
    for item in dispositions_list:
        for key in DISPOSITIONS:
            total[key] += item[key]
    return total


def _sum_dispositions(session):
    return _aggregate([session["dispositions"]["phone"], session["dispositions"]["desktop"]])


def analyze(payload):
    evidence, source_hz, known_frames, camera, sessions = _validate_payload(payload)
    session_reports = []
    seen_scopes = set()
    for index, session in enumerate(sessions):
        session_reports.append(
            _analyze_session(session, index, camera, known_frames, seen_scopes)
        )
    session_reports.sort(
        key=lambda item: (
            item["run_id"], item["session_generation"], item["device_id"]
        )
    )
    all_groups = [
        group for session_report in session_reports
        for group in session_report["pairing_groups"]
    ]
    raw_denominator = sum(group["raw_denominator"] for group in all_groups)
    paired_count = sum(group["paired_count"] for group in all_groups)
    unpaired_count = raw_denominator - paired_count
    total_dispositions = _aggregate(
        [_sum_dispositions(session_report) for session_report in session_reports]
    )
    notes = [
        OFFLINE_NOTE,
        MISSING_NOT_ZERO_NOTE,
        SIGNED_DIFF_NOTE,
        NO_POOLED_QUANTILES_NOTE,
        GRADE_SCOPE_NOTE,
        PHYSICAL_BOUNDARY_NOTE,
    ]
    notes.append(SYNTHETIC_NOTE if evidence == "simulated" else EXTERNAL_NOTE)
    return {
        "schema": SCHEMA_OUT,
        "evidence": evidence,
        "camera_evidence_declared": evidence == "external_camera",
        "synthetic": evidence == "simulated",
        "thresholds_applied": True,
        "threshold_basis": "LAT-05 proposed dual-screen D-P targets (uncalibrated)",
        "min_paired_samples_per_group": MIN_PAIRED_SAMPLES,
        "denominator_basis": DENOMINATOR_BASIS,
        "error_bound_basis": ERROR_BOUND_BASIS,
        "source": {
            "source_hz": source_hz,
            "frame_bar": dict(FRAME_BAR_MODEL),
            "known_frames_supplied": known_frames is not None,
            "known_frame_count": (
                len(known_frames) if known_frames is not None else None
            ),
            "motion_phases": [
                {
                    "id": phase_id,
                    "label": label,
                    "frames": frames,
                    "velocity_px_per_s": velocity,
                }
                for phase_id, label, frames, velocity in MOTION_PHASES
            ],
        },
        "camera": {
            "timebase": "unified_ms",
            "timing": camera["timing"],
            "fps": camera["fps"],
            "start_ms": camera["start_ms"],
            "scan_readout_ms": camera["scan_readout_ms"],
        },
        "summary": {
            "session_count": len(session_reports),
            "pairing_group_count": len(all_groups),
            "graded_group_count": sum(
                1 for group in all_groups if group["grade"]["status"] == "graded"
            ),
            "ungraded_group_count": sum(
                1 for group in all_groups if group["grade"]["status"] == "ungraded"
            ),
            "raw_observation_count": sum(
                item["observation_count"] for item in session_reports
            ),
            "raw_reading_count": sum(
                item["reading_count"] for item in session_reports
            ),
            "raw_denominator": raw_denominator,
            "paired_count": paired_count,
            "unpaired_count": unpaired_count,
            "pairable_rate": _round(
                paired_count / float(raw_denominator) if raw_denominator else None
            ),
            "negative_difference_count": sum(
                group["negative_difference_count"] for group in all_groups
            ),
            "negative_outside_uncertainty_count": sum(
                group["negative_outside_uncertainty_count"] for group in all_groups
            ),
            "negative_within_uncertainty_count": sum(
                group["negative_within_uncertainty_count"] for group in all_groups
            ),
            "zero_crossing_count": sum(
                group["zero_crossing_count"] for group in all_groups
            ),
            "review_required": any(group["review_required"] for group in all_groups),
            "camera_duplicate_frames": sum(
                item["camera_duplicate_frames"] for item in session_reports
            ),
            "camera_duplicate_readings_skipped": sum(
                item["camera_duplicate_readings_skipped"] for item in session_reports
            ),
            "capture_gap_frames": sum(
                item["capture_gap_frames"] for item in session_reports
            ),
            "capture_gap_runs": sum(
                item["capture_gap_runs"] for item in session_reports
            ),
            "input_rows_reordered": sum(
                item["input_rows_reordered"] for item in session_reports
            ),
            "wrap_transitions": sum(
                item["wrap_transitions"]["total"] for item in session_reports
            ),
            "identity_mismatch_frames": sum(
                item["identity_mismatch_frames"] for item in session_reports
            ),
            "missing_source_frames_in_gaps": sum(
                group["missing_source_frames_in_gaps"] for group in all_groups
            ),
            "source_gap_count": sum(
                group["source_gap_count"] for group in all_groups
            ),
            "dispositions": total_dispositions,
        },
        "sessions": session_reports,
        "notes": notes,
    }


def _value_text(value):
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return ("%.6f" % value).rstrip("0").rstrip(".") or "0"
    return str(value)


def _stats_text(stats):
    if not stats:
        return "null"
    return "min=%s p50=%s p95=%s max=%s" % (
        _value_text(stats["min"]),
        _value_text(stats["p50"]),
        _value_text(stats["p95"]),
        _value_text(stats["max"]),
    )


def render_markdown(report):
    summary = report["summary"]
    lines = [
        "# TouchWeave dual-screen same-frame latency report",
        "",
        "- schema: %s" % report["schema"],
        "- evidence: %s (camera_evidence_declared=%s, synthetic=%s)"
        % (
            report["evidence"],
            _value_text(report["camera_evidence_declared"]),
            _value_text(report["synthetic"]),
        ),
        "- thresholds_applied: %s -- %s; min paired samples per group: %d"
        % (
            _value_text(report["thresholds_applied"]),
            report["threshold_basis"],
            report["min_paired_samples_per_group"],
        ),
        "- camera timing: %s (fps=%s, start_ms=%s)"
        % (
            report["camera"]["timing"],
            _value_text(report["camera"]["fps"]),
            _value_text(report["camera"]["start_ms"]),
        ),
        "- sessions: %d; pairing groups: %d (graded=%d, ungraded=%d)"
        % (
            summary["session_count"],
            summary["pairing_group_count"],
            summary["graded_group_count"],
            summary["ungraded_group_count"],
        ),
        "- raw_denominator: %d; paired_count: %d; unpaired_count: %d; "
        "pairable_rate: %s"
        % (
            summary["raw_denominator"],
            summary["paired_count"],
            summary["unpaired_count"],
            _value_text(summary["pairable_rate"]),
        ),
        "- negative_difference_count: %d; review_required: %s"
        % (
            summary["negative_difference_count"],
            _value_text(summary["review_required"]),
        ),
        "- anomalies: camera_duplicate_frames=%d, capture_gap_frames=%d, "
        "capture_gap_runs=%d, input_rows_reordered=%d"
        % (
            summary["camera_duplicate_frames"],
            summary["capture_gap_frames"],
            summary["capture_gap_runs"],
            summary["input_rows_reordered"],
        ),
        "- dispositions: %s"
        % ", ".join(
            "%s=%d" % (key, summary["dispositions"][key])
            for key in DISPOSITIONS
        ),
        "",
        "## Pairing groups",
        "",
    ]
    for session in report["sessions"]:
        lines.append(
            "### run_id=%d session_generation=%d device_id=%s"
            % (
                session["run_id"],
                session["session_generation"],
                session["device_id"],
            )
        )
        lines.append("")
        if not session["pairing_groups"]:
            lines.append("- no pairing groups")
            lines.append("")
            continue
        for group in session["pairing_groups"]:
            grade = group["grade"]
            lines.extend([
                "- direction=%s event_edge=%d phase=%s"
                % (group["direction"], group["event_edge"], group["phase"]),
                "  - raw_denominator=%d paired_count=%d unpaired_count=%d "
                "pairable_rate=%s"
                % (
                    group["raw_denominator"],
                    group["paired_count"],
                    group["unpaired_count"],
                    _value_text(group["pairable_rate"]),
                ),
                "  - unpaired_by_reason: phone_only=%d desktop_only=%d"
                % (
                    group["unpaired_by_reason"]["phone_only"],
                    group["unpaired_by_reason"]["desktop_only"],
                ),
                "  - stats_ms: %s" % _stats_text(group["stats_ms"]),
                "  - error_ms=%s; error_bounds_complete=%s; "
                "timing_resolution_ms=%s"
                % (
                    _value_text(group["error_ms"]),
                    _value_text(group["error_bounds_complete"]),
                    _value_text(group["timing_resolution_ms"]),
                ),
                "  - negative_difference_count=%d; review_required=%s"
                % (
                    group["negative_difference_count"],
                    _value_text(group["review_required"]),
                ),
                "  - grade: %s %s (%s)"
                % (
                    grade["status"],
                    grade["level"] or "none",
                    grade["label"],
                ),
            ])
            if grade["reasons"]:
                lines.append("    - reasons: %s" % ", ".join(grade["reasons"]))
            if grade["exceeded"]:
                lines.append(
                    "    - exceeded: %s"
                    % ", ".join(
                        "%s=%s>%s"
                        % (
                            item["metric"],
                            _value_text(item["value"]),
                            _value_text(item["limit"]),
                        )
                        for item in grade["exceeded"]
                    )
                )
            lines.append("")
    lines.extend(["## Notes", ""])
    lines.extend("- %s" % note for note in report["notes"])
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=(
            "Pair first-visible source frames across phone and desktop screens "
            "and apply proposed LAT-05 dual-screen targets per group."
        )
    )
    parser.add_argument(
        "input", type=Path, help="touchweave.dual_screen.v1 JSON recording file"
    )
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
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
