"""TouchWeave diagnostics sampler and present-record report tool (T62).

This tracked module is the reusable sampling/report entry point for M0.3
diagnostics. It reads the local diagnostics CLI envelopes, imports an
optional PresentMon CSV, and produces a bounded JSON/Markdown report with
explicit unknown/missing/not-measured values. It never opens a network
listener, never selects a device, never arms input, and never captures a
screenshot.
"""
from pathlib import Path
import argparse
import codecs
import csv
import io
import json
import math
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time

SCHEMA = "touchweave.diag.report.v1"
COLLECTION_SCHEMA = "touchweave.diag.collection.v1"
UNKNOWN = "unknown"
MAX_ANOMALY_ITEMS = 200
LATENCY_RING_SAMPLES = 240

SAFE_TOKEN_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
SAFE_PROCESS_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._()+-]{0,127}$")
SAFE_START_ID_RE = re.compile(r"^[0-9]{1,10}-[0-9]{1,20}$")
SAFE_SCALE_RE = re.compile(r"^[0-9]{1,4}(?:\.[0-9]{1,6})?$")
STATES = ("home", "preview", "frozen", "armed", "error")
DEVICE_CONNECTIONS = ("usb", "wireless", "demo")
DEVICE_STATUSES = (
    "device",
    "unauthorized",
    "offline",
    "authorizing",
    "connecting",
    "recovery",
    "sideload",
    "bootloader",
    "other",
)

# Official PresentMon console CSV column names (matched case-insensitively).
OFFICIAL_COLUMNS = {
    "application": "Application",
    "process_id": "ProcessID",
    "swapchain_address": "SwapChainAddress",
    "present_runtime": "PresentRuntime",
    "sync_interval": "SyncInterval",
    "present_flags": "PresentFlags",
    "allows_tearing": "AllowsTearing",
    "present_mode": "PresentMode",
    "frame_type": "FrameType",
    "cpu_start_time": "CPUStartTime",
    "cpu_start_qpc": "CPUStartQPC",
    "cpu_start_qpc_time": "CPUStartQPCTime",
    "cpu_start_date_time": "CPUStartDateTime",
    "time_in_seconds": "TimeInSeconds",
    "displayed_time": "DisplayedTime",
    "display_latency": "DisplayLatency",
    "ms_between_presents": "MsBetweenPresents",
    "ms_in_present_api": "MsInPresentAPI",
    "ms_between_display_change": "MsBetweenDisplayChange",
    "ms_until_displayed": "MsUntilDisplayed",
    "ms_render_present_latency": "MsRenderPresentLatency",
    "present_id": "PresentId",
    "vidpn_source_id": "VidPnSourceId",
    "layer_index": "LayerIndex",
}

COLUMN_ALIASES = {
    "application": ("application",),
    "process_id": ("processid", "process_id"),
    "swapchain_address": ("swapchainaddress", "swapchain_address"),
    "present_runtime": ("presentruntime", "runtime"),
    "sync_interval": ("syncinterval",),
    "present_flags": ("presentflags",),
    "allows_tearing": ("allowstearing",),
    "present_mode": ("presentmode",),
    "frame_type": ("frametype",),
    "cpu_start_time": ("cpustarttime",),
    "cpu_start_qpc": ("cpustartqpc",),
    "cpu_start_qpc_time": ("cpustartqpctime",),
    "cpu_start_date_time": ("cpustartdatetime",),
    "time_in_seconds": ("timeinseconds",),
    "displayed_time": ("displayedtime",),
    "display_latency": ("displaylatency",),
    "ms_between_presents": ("msbetweenpresents",),
    "ms_in_present_api": ("msinpresentapi",),
    "ms_between_display_change": ("msbetweendisplaychange",),
    "ms_until_displayed": ("msuntildisplayed",),
    "ms_render_present_latency": ("msrenderpresentlatency",),
    "present_id": ("presentid",),
    "vidpn_source_id": ("vidpnsourceid",),
    "layer_index": ("layerindex",),
}

PRESENT_MODES = (
    "Hardware: Legacy Flip",
    "Hardware: Legacy Copy to front buffer",
    "Hardware: Independent Flip",
    "Composed: Flip",
    "Hardware Composed: Independent Flip",
    "Composed: Copy with GPU GDI",
    "Composed: Copy with CPU GDI",
)
_PRESENT_MODE_LOOKUP = {name.lower(): name for name in PRESENT_MODES}

PRESENT_RUNTIMES = ("D3D9", "D3D10", "D3D11", "D3D12", "Vulkan", "OpenGL", "Other")
_RUNTIME_LOOKUP = {name.lower(): name for name in PRESENT_RUNTIMES}

ENVIRONMENT_KEYS = (
    "backend",
    "gpu_class",
    "refresh_hz",
    "window_size",
    "display_size",
    "scale",
    "native_scale",
    "focused",
    "minimized",
    "fullscreen",
    "remote_session",
    "session_class",
)

REQUESTED_KEYS = (
    "bitrate_mbps",
    "max_size",
    "renderer",
    "backend",
    "present_mode",
    "max_frame_latency",
    "max_frame_latency_source",
)

SEGMENT_NAMES = (
    "decode_call",
    "decoded_to_publish",
    "publish_to_prepare",
    "prepare_to_paint",
    "publish_to_paint",
    "armed_input_to_control_write",
    "oldest_mapped_message_to_dispatch",
)

LATENCY_DESCRIPTIONS = {
    "decode_call": "video packet read -> FFmpeg decode call returned (includes plane copy)",
    "decoded_to_publish": "decoded frame ready -> published as latest session frame",
    "publish_to_prepare": "published frame -> first wgpu prepare callback for that frame",
    "prepare_to_paint": "prepare callback start -> paint callback start",
    "publish_to_paint": "published frame -> paint callback start (not GPU completion or display)",
    "armed_input_to_control_write": "armed input dispatch start -> control socket write_all returned",
    "oldest_mapped_message_to_dispatch": "oldest mapped key message -> armed egui dispatch start",
}

NUMERIC_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")


def _mean(values):
    return sum(values) / len(values) if values else None


def _nearest_rank(sorted_values, percent):
    if not sorted_values:
        return None
    rank = max(1, int(math.ceil(percent * len(sorted_values))))
    return float(sorted_values[min(rank - 1, len(sorted_values) - 1)])


def _round(value, digits=6):
    if value is None:
        return None
    rounded = round(float(value), digits)
    return 0.0 if rounded == 0 else rounded


def parse_number(raw):
    """Return (value, missing_reason). Empty and NA are kept distinct."""
    if raw is None:
        return None, "empty"
    text = str(raw).strip()
    if text == "":
        return None, "empty"
    upper = text.upper()
    if upper in ("NA", "N/A"):
        return None, "na"
    if not text:
        return None, "empty"
    candidate = text
    if "," in candidate:
        if "." in candidate:
            if not re.match(r"^[+-]?\d{1,3}(?:,\d{3})+(?:\.\d*)?$", candidate):
                return None, "invalid"
            candidate = candidate.replace(",", "")
        elif candidate.count(",") == 1 and re.match(r"^[+-]?\d+,\d+$", candidate):
            candidate = candidate.replace(",", ".")
        elif re.match(r"^[+-]?\d{1,3}(?:,\d{3})+$", candidate):
            candidate = candidate.replace(",", "")
        else:
            return None, "invalid"
    if not NUMERIC_RE.match(candidate):
        return None, "invalid"
    try:
        value = float(candidate)
    except (TypeError, ValueError):
        return None, "invalid"
    if not math.isfinite(value):
        return None, "invalid"
    return value, None


def _decode_csv_bytes(data):
    raw = bytes(data)
    if raw.startswith(codecs.BOM_UTF8):
        return raw.decode("utf-8-sig"), "utf-8-sig", True
    if raw.startswith(codecs.BOM_UTF16_LE) or raw.startswith(codecs.BOM_UTF16_BE):
        return raw.decode("utf-16"), "utf-16", True
    try:
        return raw.decode("utf-8"), "utf-8", True
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace"), "cp1252", False


def _normalize_header(cell):
    return str(cell).lstrip("\ufeff").strip().lower()


def _map_header(header_cells):
    normalized = [_normalize_header(cell) for cell in header_cells]
    mapping = {}
    present = set(normalized)
    for canonical, aliases in COLUMN_ALIASES.items():
        for alias in aliases:
            if alias in present:
                mapping[canonical] = normalized.index(alias)
                break
    return mapping, normalized


def _basename_app(value):
    text = str(value).strip().strip('"')
    if not text:
        return ""
    # PresentMon normally writes a bare executable name; never expose a path.
    text = text.replace("\\", "/")
    return text.rsplit("/", 1)[-1].lower()


def _empty_missing():
    return {
        "not_displayed": 0,
        "empty": 0,
        "na": 0,
        "invalid": 0,
        "negative": 0,
    }


def _metric_from_values(values, missing, column, description, *, missing_column=False, anomalies=None):
    values = sorted(values)
    samples = len(values)
    missing_total = sum(missing.values())
    if missing_column:
        status = "not_measured"
        reason = "missing_column:" + column
    elif samples == 0:
        status = "not_measured"
        reason = "no_valid_samples"
    elif missing_total > 0:
        status = "partial"
        reason = "some_values_missing"
    else:
        status = "measured"
        reason = None
    metric = {
        "column": column,
        "description": description,
        "unit": "ms",
        "status": status,
        "reason": reason,
        "missing_column": bool(missing_column),
        "samples": samples,
        "min_ms": _round(values[0]) if values else None,
        "p50_ms": _round(_nearest_rank(values, 0.50)),
        "p95_ms": _round(_nearest_rank(values, 0.95)),
        "max_ms": _round(values[-1]) if values else None,
        "missing": missing,
        "missing_total": missing_total,
    }
    if anomalies:
        metric["anomalies"] = len(anomalies)
    return metric


def _metric_section(
    rows, columns, key, undisplayed_flags, anomalies, *, exclude_flags=None
):
    official = OFFICIAL_COLUMNS[key]
    descriptions = {
        "ms_until_displayed": "Present() call -> frame reported displayed (submit-to-display wait)",
        "displayed_time": "time frame was reported on screen; NA means not displayed",
        "ms_between_display_change": "time between displayed frame changes",
        "ms_in_present_api": "time spent inside the Present() call",
        "ms_between_presents": "interval between consecutive Present() calls",
        "ms_render_present_latency": "Present() call -> GPU work for the frame completed",
        "display_latency": "CPU frame start -> displayed (frame-start based; not MsUntilDisplayed)",
    }
    missing = _empty_missing()
    if key not in columns:
        return _metric_from_values(
            [], missing, official, descriptions.get(key, ""), missing_column=True
        )
    values = []
    if exclude_flags is not None:
        # Display-result metrics (MsUntilDisplayed, DisplayedTime,
        # MsBetweenDisplayChange, DisplayLatency): only frames confirmed
        # displayed by DisplayedTime contribute; all others are counted once
        # as missing.not_displayed and excluded from every quantile.
        for row_index, (row, excluded, is_undisplayed) in enumerate(
            zip(rows, exclude_flags, undisplayed_flags)
        ):
            if excluded:
                missing["not_displayed"] += 1
                continue
            value, reason = parse_number(row.get(key))
            if value is None:
                if is_undisplayed:
                    missing["not_displayed"] += 1
                elif reason in missing:
                    missing[reason] += 1
                else:
                    missing["invalid"] += 1
                continue
            if value < 0:
                missing["negative"] += 1
                anomalies.append(
                    {
                        "row": row_index + 1,
                        "metric": key,
                        "column": official,
                        "value": _round(value),
                        "reason": "negative",
                    }
                )
                continue
            values.append(value)
    else:
        # Non-display CPU/API intervals remain valid even when a frame is not
        # displayed; missing cells on confirmed undisplayed rows are counted
        # as not_displayed.
        for row_index, (row, is_undisplayed) in enumerate(
            zip(rows, undisplayed_flags)
        ):
            value, reason = parse_number(row.get(key))
            if value is None:
                if is_undisplayed:
                    missing["not_displayed"] += 1
                else:
                    if reason in missing:
                        missing[reason] += 1
                    else:
                        missing["invalid"] += 1
                continue
            if value < 0:
                missing["negative"] += 1
                anomalies.append(
                    {
                        "row": row_index + 1,
                        "metric": key,
                        "column": official,
                        "value": _round(value),
                        "reason": "negative",
                    }
                )
                continue
            values.append(value)
    return _metric_from_values(
        values, missing, official, descriptions.get(key, "")
    )


def _distribution_section(rows, columns, key, lookup, missing_key_label):
    official = OFFICIAL_COLUMNS[key]
    counts = {}
    missing = {"empty": 0, "na": 0}
    if key not in columns:
        return {
            "column": official,
            "status": "not_measured",
            "reason": "missing_column:" + official,
            "samples": 0,
            "counts": counts,
            "missing": missing,
            "missing_total": 0,
            "missing_column": True,
        }
    samples = 0
    for row in rows:
        raw = (row.get(key) or "").strip()
        if raw == "":
            missing["empty"] += 1
            continue
        if raw.upper() in ("NA", "N/A"):
            missing["na"] += 1
            continue
        canonical = lookup.get(raw.lower())
        if canonical is None:
            canonical = missing_key_label
        counts[canonical] = counts.get(canonical, 0) + 1
        samples += 1
    missing_total = missing["empty"] + missing["na"]
    return {
        "column": official,
        "status": "measured" if samples else "not_measured",
        "reason": None if samples else "no_valid_samples",
        "samples": samples,
        "counts": dict(sorted(counts.items())),
        "missing": missing,
        "missing_total": missing_total,
        "missing_column": False,
    }


def _empty_rows():
    return {
        "records": 0,
        "repeated_header": 0,
        "malformed": 0,
        "duplicate": 0,
        "invalid_pid": 0,
        "other_process": 0,
        "wrong_application": 0,
        "missing_swapchain": 0,
        "other_swapchain": 0,
        "invalid_time": 0,
        "outside_window": 0,
        "matched": 0,
    }


def _empty_window():
    return {
        "timebase": "unscoped",
        "applied": False,
        "unit": None,
        "column": None,
        "bounds": None,
        "reason": None,
        "fallback_reason": None,
        "rows_with_time": 0,
        "rows_without_time": 0,
        "non_monotonic_rows": 0,
    }


def _not_measured_sections(columns):
    missing = _empty_missing()
    sections = {
        "present_mode": _distribution_section(
            [], columns, "present_mode", _PRESENT_MODE_LOOKUP, "other"
        ),
        "present_runtime": _distribution_section(
            [], columns, "present_runtime", _RUNTIME_LOOKUP, "Other"
        ),
        "submit_to_display_wait": _metric_from_values(
            [], dict(missing), "MsUntilDisplayed", "Present() call -> frame reported displayed"
        ),
        "display_duration": _metric_from_values(
            [], dict(missing), "DisplayedTime", "time frame was reported on screen; NA means not displayed"
        ),
        "display_change_interval": _metric_from_values(
            [], dict(missing), "MsBetweenDisplayChange", "time between displayed frame changes"
        ),
        "present_api_duration": _metric_from_values(
            [], dict(missing), "MsInPresentAPI", "time spent inside the Present() call"
        ),
        "between_presents": _metric_from_values(
            [], dict(missing), "MsBetweenPresents", "interval between consecutive Present() calls"
        ),
        "gpu_completion_wait": _metric_from_values(
            [], dict(missing), "MsRenderPresentLatency", "Present() call -> GPU work completed"
        ),
        "display_latency": _metric_from_values(
            [], dict(missing), "DisplayLatency", "CPU frame start -> displayed"
        ),
        "undisplayed": {
            "status": "not_measured",
            "reason": "not_measured",
            "rows": 0,
            "denominator_rows": 0,
            "ratio": None,
            "missing_column": "displayed_time" not in columns,
        },
        "anomalies": {"count": 0, "items": []},
    }
    for name in (
        "present_mode",
        "present_runtime",
        "submit_to_display_wait",
        "display_duration",
        "display_change_interval",
        "present_api_duration",
        "between_presents",
        "gpu_completion_wait",
        "display_latency",
    ):
        sections[name]["status"] = "not_measured"
        sections[name]["reason"] = sections[name].get("reason") or "not_measured"
    return sections


def _select_time_channel(columns, window, meta, *, presentmon_start_qpc_us=None, presentmon_start_ms=None):
    """Return descriptor for mapping a row to a comparable window time.

    Column priority: CPUStartQPCTime with shared QPC window bounds, then
    CPUStartDateTime with wall window bounds, then relative
    CPUStartTime/TimeInSeconds anchored to a trusted capture start.  Explicit
    capture-start overrides are never silently ignored: start-ms + start-qpc
    together conflict, and an explicit start-ms with an absolute time column
    is reported as a conflict instead of being dropped.
    """
    window = window or {}
    meta = meta or {}
    meta_window = meta.get("window") if isinstance(meta.get("window"), dict) else {}
    qpc_start = window.get("qpc_started_us", window.get("started_qpc_us"))
    qpc_stop = window.get("qpc_stopped_us", window.get("stopped_qpc_us"))
    wall_start = window.get("started_at_ms")
    wall_stop = window.get("ended_at_ms")
    qpc_bounds_ok = isinstance(qpc_start, (int, float)) and isinstance(
        qpc_stop, (int, float)
    )
    wall_bounds_ok = isinstance(wall_start, (int, float)) and isinstance(
        wall_stop, (int, float)
    )
    explicit_ms = presentmon_start_ms is not None
    explicit_qpc = presentmon_start_qpc_us is not None
    if explicit_ms and explicit_qpc:
        return {"error": "conflicting_start_overrides"}
    if explicit_ms and (
        "cpu_start_qpc_time" in columns or "cpu_start_date_time" in columns
    ):
        return {"error": "presentmon_start_ms_conflicts_with_time_column"}

    if "cpu_start_qpc_time" in columns:
        if qpc_bounds_ok:
            return {
                "column": "CPUStartQPCTime",
                "timebase": "shared_qpc",
                "unit": "qpc_us",
                "scale": 1000.0,
                "bounds": [qpc_start, qpc_stop],
                "applied": True,
                "parse": "number",
            }
        fallback_reason = "window_qpc_bounds_unknown"
        if "cpu_start_date_time" in columns:
            if wall_bounds_ok:
                return {
                    "column": "CPUStartDateTime",
                    "timebase": "absolute_datetime",
                    "unit": "wall_ms",
                    "scale": 1.0,
                    "bounds": [wall_start, wall_stop],
                    "applied": True,
                    "parse": "datetime_ms",
                    "fallback_reason": fallback_reason,
                }
            return {
                "column": "CPUStartQPCTime",
                "timebase": "shared_qpc",
                "unit": "qpc_us",
                "scale": 1000.0,
                "bounds": None,
                "applied": False,
                "reason": "window_qpc_and_datetime_bounds_unknown",
                "parse": "number",
            }
        return {
            "column": "CPUStartQPCTime",
            "timebase": "shared_qpc",
            "unit": "qpc_us",
            "scale": 1000.0,
            "bounds": None,
            "applied": False,
            "reason": "window_qpc_bounds_unknown",
            "parse": "number",
        }
    if "cpu_start_date_time" in columns:
        if wall_bounds_ok:
            return {
                "column": "CPUStartDateTime",
                "timebase": "absolute_datetime",
                "unit": "wall_ms",
                "scale": 1.0,
                "bounds": [wall_start, wall_stop],
                "applied": True,
                "parse": "datetime_ms",
            }
        return {
            "column": "CPUStartDateTime",
            "timebase": "absolute_datetime",
            "unit": "wall_ms",
            "scale": 1.0,
            "bounds": None,
            "applied": False,
            "reason": "window_wall_bounds_unknown",
            "parse": "datetime_ms",
        }
    relative_key = None
    relative_column = None
    relative_scale = 1.0
    if "cpu_start_time" in columns:
        relative_key = "cpu_start_time"
        relative_column = "CPUStartTime"
        relative_scale = 1.0
    elif "time_in_seconds" in columns:
        relative_key = "time_in_seconds"
        relative_column = "TimeInSeconds"
        relative_scale = 1000.0
    if relative_key is not None:
        if explicit_ms:
            if wall_bounds_ok:
                return {
                    "column": relative_column,
                    "timebase": "relative_to_capture_start",
                    "unit": "wall_ms",
                    "scale": relative_scale,
                    "relative": True,
                    "anchor": float(presentmon_start_ms),
                    "bounds": [wall_start, wall_stop],
                    "applied": True,
                    "parse": "number",
                }
            return {
                "column": relative_column,
                "timebase": "unknown",
                "unit": "ms",
                "scale": 1.0,
                "bounds": None,
                "applied": False,
                "reason": "window_wall_bounds_unknown_for_start_ms",
                "parse": "number",
            }
        if explicit_qpc:
            if qpc_bounds_ok:
                return {
                    "column": relative_column,
                    "timebase": "relative_to_capture_start",
                    "unit": "qpc_us",
                    "scale": relative_scale * 1000.0,
                    "relative": True,
                    "anchor": float(presentmon_start_qpc_us),
                    "bounds": [qpc_start, qpc_stop],
                    "applied": True,
                    "parse": "number",
                }
            return {
                "column": relative_column,
                "timebase": "unknown",
                "unit": "ms",
                "scale": 1.0,
                "bounds": None,
                "applied": False,
                "reason": "window_qpc_bounds_unknown_for_start_qpc",
                "parse": "number",
            }
        anchor_qpc = meta.get("started_qpc_us")
        anchor_ms = meta.get("started_at_ms")
        if anchor_ms is None:
            anchor_ms = (
                meta_window.get("started_at_ms")
                if isinstance(meta_window, dict)
                else None
            )
        if (
            isinstance(anchor_qpc, (int, float))
            and qpc_bounds_ok
        ):
            return {
                "column": relative_column,
                "timebase": "relative_to_capture_start",
                "unit": "qpc_us",
                "scale": relative_scale * 1000.0,
                "relative": True,
                "anchor": float(anchor_qpc),
                "bounds": [qpc_start, qpc_stop],
                "applied": True,
                "parse": "number",
            }
        if (
            isinstance(anchor_ms, (int, float))
            and wall_bounds_ok
        ):
            return {
                "column": relative_column,
                "timebase": "relative_to_capture_start",
                "unit": "wall_ms",
                "scale": relative_scale,
                "relative": True,
                "anchor": float(anchor_ms),
                "bounds": [wall_start, wall_stop],
                "applied": True,
                "parse": "number",
            }
        return {
            "column": relative_column,
            "timebase": "unknown",
            "unit": "ms",
            "scale": 1.0,
            "bounds": None,
            "applied": False,
            "reason": "trusted_capture_start_unknown",
            "parse": "number",
        }
    return {
        "column": None,
        "timebase": "unknown",
        "unit": None,
        "scale": 1.0,
        "bounds": None,
        "applied": False,
        "reason": "time_column_missing",
        "parse": "none",
    }


def _parse_row_time(row, channel):
    """Return (row_units_value, missing_reason)."""
    parse = channel.get("parse")
    if parse == "number":
        key = {
            "CPUStartQPCTime": "cpu_start_qpc_time",
            "CPUStartTime": "cpu_start_time",
            "TimeInSeconds": "time_in_seconds",
        }.get(channel.get("column"))
        if key is None:
            return None, "invalid"
        value, reason = parse_number(row.get(key))
        if value is None:
            return None, reason
        if value < 0:
            return None, "negative"
        return value, None
    if parse == "datetime_ms":
        raw = (row.get("cpu_start_date_time") or "").strip()
        if raw == "":
            return None, "empty"
        if raw.upper() in ("NA", "N/A"):
            return None, "na"
        text = raw.replace("Z", "+00:00")
        # PresentMon writes local date/time with 7 fractional digits; trim to
        # what Python 3.8's fromisoformat supports (6 fractional digits).
        text = re.sub(r"(\.\d{6})\d+", r"\1", text)
        try:
            from datetime import datetime

            parsed = datetime.fromisoformat(text)
            if parsed.tzinfo is None:
                return parsed.timestamp() * 1000.0, None
            return parsed.timestamp() * 1000.0, None
        except ValueError:
            return None, "invalid"
    return None, "missing_time"


def analyze_presentmon(
    data,
    *,
    target_instance=None,
    window=None,
    presentmon_meta=None,
    swapchain=None,
    presentmon_start_qpc_us=None,
    presentmon_start_ms=None,
):
    """Analyze optional PresentMon CSV bytes against the tracked GUI instance."""
    meta = presentmon_meta if isinstance(presentmon_meta, dict) else {}
    rows_counts = _empty_rows()
    window_info = _empty_window()
    file_info = {
        "available": True,
        "encoding": UNKNOWN,
        "complete": True,
        "header_present": False,
        "columns": [],
        "malformed_rows": 0,
        "decode_complete": True,
    }
    target_instance = target_instance if isinstance(target_instance, dict) else {}

    def make_result(status, reason, *, columns=None, rows=None, sections=None, selection=None):
        return {
            "status": status,
            "reason": reason,
            "tool": _tool_state(meta),
            "file": file_info,
            "rows": rows_counts,
            "window": window_info,
            "window_selection": selection
            or {"status": "not_measured", "reason": reason, "selected": None, "windows": []},
            "sections": sections or _not_measured_sections(columns or set()),
        }

    if isinstance(data, str):
        raw_bytes = data.encode("utf-8")
    elif isinstance(data, (bytes, bytearray)):
        raw_bytes = bytes(data)
    else:
        return make_result(
            "not_measured",
            "invalid_csv_input",
        )
    if not raw_bytes.strip():
        return make_result("not_measured", "empty_csv")

    try:
        text, encoding, decode_ok = _decode_csv_bytes(raw_bytes)
    except UnicodeError:
        file_info["encoding"] = UNKNOWN
        file_info["complete"] = False
        file_info["decode_complete"] = False
        return make_result("not_measured", "decode_error")
    file_info["encoding"] = encoding
    file_info["decode_complete"] = decode_ok
    if not decode_ok:
        file_info["complete"] = False

    reader = csv.reader(io.StringIO(text, newline=""))
    try:
        raw_rows = list(reader)
    except csv.Error:
        file_info["complete"] = False
        return make_result("not_measured", "csv_parse_error")

    header = None
    data_start = 0
    for index, raw in enumerate(raw_rows):
        if not raw or all(str(cell).strip() == "" for cell in raw):
            continue
        header = raw
        data_start = index + 1
        break
    if header is None:
        file_info["complete"] = False
        return make_result("not_measured", "missing_header")
    file_info["header_present"] = True
    columns_map, normalized_header = _map_header(header)
    columns = set(columns_map)
    file_info["columns"] = sorted(OFFICIAL_COLUMNS[key] for key in columns_map)

    parsed_rows = []
    seen_rows = set()
    for raw in raw_rows[data_start:]:
        if not raw or all(str(cell).strip() == "" for cell in raw):
            continue
        cells = list(raw)
        if cells:
            cells[0] = str(cells[0]).lstrip("\ufeff")
        rows_counts["records"] += 1
        normalized_cells = [_normalize_header(cell) for cell in cells]
        if normalized_cells == normalized_header:
            rows_counts["repeated_header"] += 1
            continue
        if len(cells) != len(header):
            rows_counts["malformed"] += 1
            file_info["malformed_rows"] += 1
            file_info["complete"] = False
            continue
        key_tuple = tuple(cells)
        if key_tuple in seen_rows:
            rows_counts["duplicate"] += 1
            continue
        seen_rows.add(key_tuple)
        row = {
            canonical: cells[index]
            for canonical, index in columns_map.items()
            if index < len(cells)
        }
        parsed_rows.append((rows_counts["records"], row))

    if meta.get("incomplete"):
        file_info["complete"] = False

    if "process_id" not in columns or "application" not in columns:
        return make_result("not_measured", "missing_identity_columns", columns=columns)

    target_pid = target_instance.get("pid")
    if isinstance(target_pid, bool) or not isinstance(target_pid, int):
        return make_result("not_measured", "missing_instance_pid", columns=columns)
    target_application = _basename_app(target_instance.get("process_name", ""))
    if not target_application:
        return make_result("not_measured", "missing_instance_application", columns=columns)

    identity_rows = []
    for _, row in parsed_rows:
        pid_text = (row.get("process_id") or "").strip()
        try:
            pid = int(pid_text, 10)
        except (TypeError, ValueError):
            rows_counts["invalid_pid"] += 1
            continue
        if pid != target_pid:
            rows_counts["other_process"] += 1
            continue
        if _basename_app(row.get("application", "")) != target_application:
            rows_counts["wrong_application"] += 1
            continue
        identity_rows.append(row)

    if not identity_rows:
        return make_result(
            "not_measured",
            "no_matching_rows",
            columns=columns,
            selection={
                "status": "no_rows",
                "reason": "no_matching_rows",
                "selected": None,
                "windows": [],
            },
        )

    if "swapchain_address" not in columns:
        window_selection = {
            "status": "column_missing",
            "reason": "missing_column:SwapChainAddress",
            "selected": None,
            "windows": [],
        }
        selected_rows = identity_rows
    else:
        groups = {}
        order = []
        for row in identity_rows:
            address = (row.get("swapchain_address") or "").strip()
            if not address:
                rows_counts["missing_swapchain"] += 1
                continue
            key = address.lower()
            if key not in groups:
                groups[key] = []
                order.append(key)
            groups[key].append(row)
        aliases = {key: "swapchain_%d" % (idx + 1) for idx, key in enumerate(order)}
        windows = [
            {"ref": aliases[key], "rows": len(groups[key])} for key in order
        ]
        selector = str(swapchain).strip().lower() if swapchain not in (None, "") else None
        chosen_key = None
        if selector is not None:
            if selector in groups:
                chosen_key = selector
            else:
                for key in order:
                    if selector == aliases[key]:
                        chosen_key = key
                        break
        if selector is None and len(order) == 1:
            chosen_key = order[0]
            window_selection = {
                "status": "single",
                "reason": None,
                "selected": aliases[chosen_key],
                "windows": windows,
            }
        elif selector is not None and chosen_key is not None:
            window_selection = {
                "status": "selected",
                "reason": None,
                "selected": aliases[chosen_key],
                "windows": windows,
            }
        elif len(order) > 1:
            window_selection = {
                "status": "ambiguous",
                "reason": "multiple_swapchains",
                "selected": None,
                "windows": windows,
            }
            selected_rows = []
            rows_counts["other_swapchain"] = sum(
                len(rows) for rows in groups.values()
            )
        else:
            window_selection = {
                "status": "not_found" if selector is not None else "no_rows",
                "reason": "swapchain_not_found" if selector is not None else "no_swapchain_rows",
                "selected": None,
                "windows": windows,
            }
            selected_rows = []
        if window_selection["status"] in ("single", "selected"):
            selected_rows = groups[chosen_key]
            rows_counts["other_swapchain"] = sum(
                len(rows) for key, rows in groups.items() if key != chosen_key
            )
    if window_selection["status"] == "ambiguous":
        return make_result(
            "not_measured",
            "ambiguous_swapchain",
            columns=columns,
            selection=window_selection,
        )
    if window_selection["status"] == "not_found":
        return make_result(
            "not_measured",
            "swapchain_not_found",
            columns=columns,
            selection=window_selection,
        )

    channel = _select_time_channel(
        columns,
        window,
        meta,
        presentmon_start_qpc_us=presentmon_start_qpc_us,
        presentmon_start_ms=presentmon_start_ms,
    )
    if channel.get("error"):
        return make_result(
            "not_measured",
            channel["error"],
            columns=columns,
            selection=window_selection,
        )
    window_info = {
        "timebase": channel["timebase"],
        "applied": bool(channel.get("applied")),
        "unit": channel.get("unit"),
        "column": channel.get("column"),
        "bounds": channel.get("bounds"),
        "reason": channel.get("reason"),
        "fallback_reason": channel.get("fallback_reason"),
        "rows_with_time": 0,
        "rows_without_time": 0,
        "non_monotonic_rows": 0,
    }

    values_with_time = []
    used_rows = []
    last_time = None
    for row in selected_rows:
        row_time, time_reason = _parse_row_time(row, channel)
        if row_time is None:
            rows_counts["invalid_time"] += 1
            window_info["rows_without_time"] += 1
            continue
        mapped = row_time
        if channel.get("scale") not in (None, 1.0):
            mapped = row_time * float(channel["scale"])
        if channel.get("relative"):
            mapped = float(channel["anchor"]) + mapped
        window_info["rows_with_time"] += 1
        if channel.get("applied") and channel.get("bounds") is not None:
            low, high = channel["bounds"]
            if mapped < low or mapped > high:
                rows_counts["outside_window"] += 1
                continue
        if last_time is not None and mapped < last_time:
            # Keep row order detection visible: a backward timestamp within
            # the selected window is a real anomaly and is excluded from all
            # statistics instead of being sorted or silently included.
            window_info["non_monotonic_rows"] += 1
            continue
        last_time = mapped
        used_rows.append(row)
        values_with_time.append(mapped)

    rows_counts["matched"] = len(used_rows)
    if not used_rows:
        if (
            window_info["non_monotonic_rows"] > 0
            and rows_counts["outside_window"] == 0
            and rows_counts["invalid_time"] == 0
        ):
            reason = "no_monotonic_rows"
        elif channel.get("applied"):
            reason = "no_rows_in_window"
        elif not selected_rows:
            reason = "no_matching_rows"
        else:
            reason = "no_rows_with_time"
        return make_result(
            "not_measured",
            reason,
            columns=columns,
            selection=window_selection,
        )

    # DisplayedTime classifies whether a row is a confirmed displayed frame:
    # NA/N/A is not displayed, a valid non-negative duration is displayed,
    # empty/invalid/negative or a missing column leaves display status unknown.
    has_displayed_column = "displayed_time" in columns
    undisplayed_flags = []
    display_excluded_flags = []
    undisplayed_rows = 0
    displayed_known_rows = 0
    unknown_display_rows = 0
    if has_displayed_column:
        for row in used_rows:
            raw = (row.get("displayed_time") or "").strip()
            if raw.upper() in ("NA", "N/A"):
                display_status = "not_displayed"
                undisplayed_rows += 1
            else:
                value, _reason = parse_number(row.get("displayed_time"))
                if value is not None and value >= 0:
                    display_status = "displayed"
                    displayed_known_rows += 1
                else:
                    display_status = "unknown"
                    unknown_display_rows += 1
            undisplayed_flags.append(display_status == "not_displayed")
            display_excluded_flags.append(display_status != "displayed")
    else:
        undisplayed_flags = [False] * len(used_rows)
        display_excluded_flags = [True] * len(used_rows)
        unknown_display_rows = len(used_rows)

    anomalies = []
    sections = {
        "present_mode": _distribution_section(
            used_rows, columns, "present_mode", _PRESENT_MODE_LOOKUP, "other"
        ),
        "present_runtime": _distribution_section(
            used_rows, columns, "present_runtime", _RUNTIME_LOOKUP, "Other"
        ),
        "submit_to_display_wait": _metric_section(
            used_rows,
            columns,
            "ms_until_displayed",
            undisplayed_flags,
            anomalies,
            exclude_flags=display_excluded_flags,
        ),
        "display_duration": _metric_section(
            used_rows,
            columns,
            "displayed_time",
            undisplayed_flags,
            anomalies,
            exclude_flags=display_excluded_flags,
        ),
        "display_change_interval": _metric_section(
            used_rows,
            columns,
            "ms_between_display_change",
            undisplayed_flags,
            anomalies,
            exclude_flags=display_excluded_flags,
        ),
        "present_api_duration": _metric_section(
            used_rows, columns, "ms_in_present_api", undisplayed_flags, anomalies
        ),
        "between_presents": _metric_section(
            used_rows, columns, "ms_between_presents", undisplayed_flags, anomalies
        ),
        "gpu_completion_wait": _metric_section(
            used_rows, columns, "ms_render_present_latency", undisplayed_flags, anomalies
        ),
        "display_latency": _metric_section(
            used_rows,
            columns,
            "display_latency",
            undisplayed_flags,
            anomalies,
            exclude_flags=display_excluded_flags,
        ),
    }
    if not has_displayed_column:
        undisplayed_section = {
            "status": "not_measured",
            "reason": "missing_column:DisplayedTime",
            "rows": 0,
            "denominator_rows": 0,
            "ratio": None,
            "missing_column": True,
            "unknown_rows": len(used_rows),
        }
    else:
        known_display_rows = displayed_known_rows + undisplayed_rows
        if known_display_rows == 0:
            undisplayed_section = {
                "status": "not_measured",
                "reason": "no_valid_displayed_time",
                "rows": 0,
                "denominator_rows": 0,
                "ratio": None,
                "missing_column": False,
                "unknown_rows": unknown_display_rows,
            }
        else:
            undisplayed_section = {
                "status": "measured" if unknown_display_rows == 0 else "partial",
                "reason": (
                    None
                    if unknown_display_rows == 0
                    else "some_displayed_time_missing"
                ),
                "rows": undisplayed_rows,
                "denominator_rows": known_display_rows,
                "ratio": _round(undisplayed_rows / known_display_rows),
                "missing_column": False,
                "unknown_rows": unknown_display_rows,
            }
    sections["undisplayed"] = undisplayed_section
    sections["anomalies"] = {
        "count": len(anomalies),
        "items": anomalies[:MAX_ANOMALY_ITEMS],
    }

    core_missing = [
        name
        for name in (
            "present_mode",
            "submit_to_display_wait",
            "display_duration",
            "display_change_interval",
        )
        if sections[name]["status"] == "not_measured"
    ]
    if not file_info["complete"] or sections["anomalies"]["count"] > 0 or core_missing:
        status = "partial"
        if not file_info["complete"]:
            reason = "incomplete_csv"
        elif core_missing:
            if any(
                sections[name].get("missing_column")
                for name in core_missing
            ):
                reason = "missing_columns:" + ",".join(core_missing)
            else:
                reason = "no_valid_display_samples"
        else:
            reason = "anomalous_samples"
    else:
        status = "measured"
        reason = None
    return make_result(
        status,
        reason,
        columns=columns,
        sections=sections,
        selection=window_selection,
    )


def _tool_state(meta):
    state = meta.get("state") if isinstance(meta, dict) else None
    if state not in (
        "not_requested",
        "missing",
        "permission_denied",
        "started",
        "captured",
        "incomplete",
        "failed",
    ):
        state = "not_requested"
    out = {
        "state": state,
        "incomplete": bool(meta.get("incomplete", False)) if isinstance(meta, dict) else False,
        "exit": None,
    }
    if isinstance(meta, dict):
        exit_code = meta.get("exit_code")
        if isinstance(exit_code, int) and not isinstance(exit_code, bool):
            out["exit"] = exit_code
    return out


def _as_dict(value):
    return value if isinstance(value, dict) else {}


def _unwrap_data(value):
    value = _as_dict(value)
    if (
        "data" in value
        and ("ok" in value or "schema" in value)
        and "instance" not in value
    ):
        return _as_dict(value.get("data"))
    return value


def _int_value(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def _safe_token(value):
    """Lowercase identifier/enum token; paths, private marker text and raw
    error strings fall back to the explicit unknown value."""
    if isinstance(value, str) and SAFE_TOKEN_RE.fullmatch(value):
        return value
    return UNKNOWN


def _safe_bool(value):
    return value if isinstance(value, bool) else UNKNOWN


def _sanitize_uint(value):
    number = _int_value(value)
    if number is None or number < 0:
        return UNKNOWN
    return number


def _sanitize_nullable_uint(value):
    if value is None:
        return None
    return _sanitize_uint(value)


def _sanitize_size(value):
    if (
        isinstance(value, (list, tuple))
        and len(value) == 2
        and all(
            _int_value(part) is not None
            and 0 < _int_value(part) <= 1_000_000
            for part in value
        )
    ):
        return [_int_value(value[0]), _int_value(value[1])]
    return UNKNOWN


def _sanitize_scale(value):
    if isinstance(value, bool):
        return UNKNOWN
    number = value if isinstance(value, (int, float)) else None
    if number is not None:
        if not math.isfinite(float(number)) or number <= 0:
            return UNKNOWN
        return "%.3f" % float(number)
    if isinstance(value, str):
        text = value.strip()
        if SAFE_SCALE_RE.fullmatch(text) and float(text) > 0:
            return "%.3f" % float(text)
    return UNKNOWN


def _sanitize_process_name(value):
    if not isinstance(value, str):
        return UNKNOWN
    text = value.strip().strip('"')
    if not text or "\x00" in text:
        return UNKNOWN
    # Keep only the executable file name, never a directory path.
    text = text.replace("\\", "/").rsplit("/", 1)[-1].strip()
    if not text or not SAFE_PROCESS_NAME_RE.fullmatch(text):
        return UNKNOWN
    return text


def _sanitize_start_id(value):
    if isinstance(value, str) and SAFE_START_ID_RE.fullmatch(value):
        return value
    return UNKNOWN


def _sanitize_session(value):
    text = value if isinstance(value, str) else ""
    return text if SESSION_RE.fullmatch(text) else UNKNOWN


def _sanitize_environment_value(key, value):
    if value in (None, ""):
        return UNKNOWN
    if key in ("backend", "gpu_class", "session_class"):
        return _safe_token(value)
    if key == "refresh_hz":
        number = _int_value(value)
        if number is None or not (0 < number <= 1_000_000):
            return UNKNOWN
        return number
    if key in ("window_size", "display_size"):
        return _sanitize_size(value)
    if key in ("scale", "native_scale"):
        return _sanitize_scale(value)
    if key in ("focused", "minimized", "fullscreen", "remote_session"):
        return _safe_bool(value)
    return UNKNOWN


def _sanitize_environment_obj(value):
    src = _as_dict(value)
    result = {}
    for key in ENVIRONMENT_KEYS:
        if key in src:
            result[key] = _sanitize_environment_value(key, src[key])
    return result


def _sanitize_requested_value(key, value):
    if key in ("bitrate_mbps", "max_size"):
        if value is None:
            return None
        return _sanitize_uint(value)
    if key == "max_frame_latency":
        return _sanitize_uint(value)
    if key == "renderer" or key == "backend" or key == "present_mode" or key == "max_frame_latency_source":
        return _safe_token(value)
    return UNKNOWN


def _sanitize_requested_obj(value):
    src = _as_dict(value)
    result = {}
    for key in REQUESTED_KEYS:
        if key in src:
            result[key] = _sanitize_requested_value(key, src[key])
    return result


def _sanitize_reason(value):
    if value is None:
        return UNKNOWN
    return _safe_token(value)


def _sanitize_error(value):
    if value is None:
        return None
    if isinstance(value, dict):
        return {"code": _sanitize_code(value.get("code"))}
    return {"code": "error"}


def _first_int(*values):
    for value in values:
        number = _int_value(value)
        if number is not None:
            return number
    return None


def _normalize_instance(value, fallback=None):
    src = _as_dict(value)
    fb = _as_dict(fallback)

    def pick(key):
        if key in src and src[key] not in (None, ""):
            return src[key]
        if key in fb and fb[key] not in (None, ""):
            return fb[key]
        return None

    return {
        "pid": _sanitize_uint(pick("pid")),
        "process_name": _sanitize_process_name(pick("process_name")),
        "started_at_ms": _sanitize_uint(pick("started_at_ms")),
        "start_id": _sanitize_start_id(pick("start_id")),
    }


def _instance_present(value):
    if not isinstance(value, dict):
        return False
    instance = _normalize_instance(value)
    return instance["pid"] != UNKNOWN or instance["start_id"] != UNKNOWN


def _instance_diff(expected, observed):
    if not isinstance(expected, dict) or not isinstance(observed, dict):
        return []
    diffs = []
    for key in ("pid", "start_id", "process_name", "started_at_ms"):
        a = expected.get(key)
        b = observed.get(key)
        if a in (None, "", UNKNOWN) or b in (None, "", UNKNOWN):
            continue
        if a != b:
            diffs.append(key)
    return diffs


def _collect_observations(collection):
    observations = []

    def add(source, value, at_ms=None):
        data = _unwrap_data(value)
        if not data:
            return
        raw_instance = data.get("instance")
        instance = (
            _normalize_instance(raw_instance)
            if _instance_present(raw_instance)
            else None
        )
        observations.append(
            {
                "source": source,
                "instance": instance,
                "generation": _int_value(data.get("generation")),
                "at_ms": _int_value(at_ms),
            }
        )

    add("status_before", collection.get("status_before"))
    add("status_after", collection.get("status_after"))
    polls = collection.get("metrics_polls")
    if isinstance(polls, list):
        for index, poll in enumerate(polls):
            if not isinstance(poll, dict) or poll.get("ok") is False:
                continue
            data = poll.get("data") if isinstance(poll.get("data"), dict) else poll
            add("metrics_poll_%d" % (index + 1), data, poll.get("at_ms"))
    trace = _as_dict(collection.get("trace"))
    add("trace_started", trace.get("started"))
    add("trace_stopped", trace.get("stopped"))
    return observations


def _valid_start_id(value):
    normalized = _sanitize_start_id(value)
    return normalized if normalized != UNKNOWN else None


def _instance_tracking(collection, raw_expected, observations):
    mismatches = []
    unknown_start_ids = []
    confirmed_start_id = False
    generations = set()
    expected_is_dict = isinstance(raw_expected, dict)
    expected_id = (
        _valid_start_id(raw_expected.get("start_id"))
        if expected_is_dict
        else None
    )
    for observation in observations:
        if observation["generation"] is not None:
            generations.add(observation["generation"])
        instance = observation["instance"]
        if expected_is_dict:
            if not isinstance(instance, dict):
                unknown_start_ids.append(observation["source"])
            else:
                observed_id = _valid_start_id(instance.get("start_id"))
                if observed_id is None:
                    unknown_start_ids.append(observation["source"])
                elif expected_id is not None and observed_id == expected_id:
                    confirmed_start_id = True
                diffs = _instance_diff(raw_expected, instance)
                if diffs:
                    mismatches.append(
                        {"source": observation["source"], "fields": diffs}
                    )
    trace = _as_dict(collection.get("trace"))
    for label in ("started", "stopped"):
        data = _unwrap_data(trace.get(label))
        samples = data.get("samples") if isinstance(data, dict) else None
        if not isinstance(samples, list):
            continue
        for index, sample in enumerate(samples):
            if not isinstance(sample, dict):
                continue
            generation = _int_value(sample.get("generation"))
            if generation is not None:
                generations.add(generation)
            source = "trace_%s_sample_%d" % (label, index + 1)
            if not expected_is_dict:
                continue
            sample_id = _valid_start_id(sample.get("instance_id"))
            if sample_id is None:
                # Missing/unknown trace identity cannot confirm the same GUI.
                unknown_start_ids.append(source)
                continue
            if expected_id is not None and sample_id == expected_id:
                confirmed_start_id = True
            if expected_id is not None and sample_id != expected_id:
                mismatches.append({"source": source, "fields": ["start_id"]})
    generation_changes = 0
    previous = None
    samples = _unwrap_data(trace.get("stopped")).get("samples")
    if isinstance(samples, list):
        for sample in samples:
            if not isinstance(sample, dict):
                continue
            generation = _int_value(sample.get("generation"))
            if generation is None:
                continue
            if previous is not None and generation != previous:
                generation_changes += 1
            previous = generation
    reported_inconsistent = collection.get("instance_consistent") is False
    has_instance = _instance_present(raw_expected) if expected_is_dict else False
    if not has_instance:
        instance_reason = "instance_missing"
    elif expected_id is None:
        instance_reason = "instance_start_id_unknown"
    elif mismatches:
        instance_reason = "instance_mismatch"
    elif unknown_start_ids or not confirmed_start_id:
        instance_reason = "instance_start_id_unknown"
    elif reported_inconsistent:
        instance_reason = "instance_inconsistent"
    else:
        instance_reason = None
    consistent = instance_reason is None
    generation_consistent = bool(generations) and (
        len(generations) == 1 and generation_changes == 0
    )
    return {
        "consistent": consistent,
        "reason": instance_reason,
        "observations": len(observations),
        "mismatches": mismatches,
        "unknown_start_id_sources": sorted(set(unknown_start_ids)),
        "start_id_consistent": expected_id is not None
        and not unknown_start_ids
        and confirmed_start_id
        and consistent,
        "generation_consistent": generation_consistent,
        "generation_changes": generation_changes,
        "observed_generations": sorted(generations),
    }


def _derive_window(collection, window_start_ms=None, window_end_ms=None):
    trace = _as_dict(collection.get("trace"))
    started = _unwrap_data(trace.get("started"))
    stopped = _unwrap_data(trace.get("stopped"))
    collection_window = _as_dict(collection.get("window"))
    qpc_started = _first_int(
        stopped.get("started_qpc_us"),
        started.get("started_qpc_us"),
        collection_window.get("qpc_started_us"),
        collection_window.get("started_qpc_us"),
    )
    qpc_stopped = _first_int(
        stopped.get("stopped_qpc_us"),
        collection_window.get("qpc_stopped_us"),
        collection_window.get("stopped_qpc_us"),
    )
    wall_started = _first_int(
        started.get("started_at_ms"),
        stopped.get("started_at_ms"),
        collection_window.get("started_at_ms"),
    )
    wall_stopped = _first_int(
        stopped.get("stopped_at_ms"),
        collection_window.get("ended_at_ms"),
    )
    duration = _first_int(stopped.get("duration_ms"))
    if wall_stopped is None and wall_started is not None and duration is not None:
        wall_stopped = wall_started + duration
    if window_start_ms is not None:
        wall_started = _int_value(window_start_ms)
    if window_end_ms is not None:
        wall_stopped = _int_value(window_end_ms)
    if (
        qpc_started is not None
        and qpc_stopped is not None
        and qpc_stopped < qpc_started
    ):
        qpc_started = qpc_stopped = None
    if (
        wall_started is not None
        and wall_stopped is not None
        and wall_stopped < wall_started
    ):
        wall_started = wall_stopped = None
    trace_values_present = any(
        value is not None
        for value in (
            stopped.get("started_qpc_us"),
            stopped.get("stopped_qpc_us"),
            stopped.get("started_at_ms"),
            stopped.get("stopped_at_ms"),
            started.get("started_qpc_us"),
            started.get("started_at_ms"),
        )
    )
    if trace_values_present:
        basis = "trace_window"
    elif collection_window:
        basis = "collection_window"
    else:
        basis = "unknown"
    if wall_started is not None and wall_stopped is not None:
        duration = wall_stopped - wall_started
    report_window = {
        "started_at_ms": wall_started if wall_started is not None else UNKNOWN,
        "ended_at_ms": wall_stopped if wall_stopped is not None else UNKNOWN,
        "duration_ms": duration if duration is not None else UNKNOWN,
        "qpc_started_us": qpc_started if qpc_started is not None else UNKNOWN,
        "qpc_stopped_us": qpc_stopped if qpc_stopped is not None else UNKNOWN,
        "basis": basis,
    }
    analysis_window = {
        "started_at_ms": wall_started,
        "ended_at_ms": wall_stopped,
        "qpc_started_us": qpc_started,
        "qpc_stopped_us": qpc_stopped,
    }
    return report_window, analysis_window


def _build_latency_block(latency, unavailable_reason):
    segments = {}
    if not isinstance(latency, dict):
        for name in SEGMENT_NAMES:
            segments[name] = {
                "samples": 0,
                "p50_us": None,
                "p95_us": None,
                "max_us": None,
                "status": "not_measured",
                "missing_reason": unavailable_reason,
            }
        return {
            "available": False,
            "measured": False,
            "window_samples": UNKNOWN,
            "segments": segments,
        }
    measured_any = False
    for name in SEGMENT_NAMES:
        raw = latency.get(name)
        if not isinstance(raw, dict):
            segments[name] = {
                "samples": 0,
                "p50_us": None,
                "p95_us": None,
                "max_us": None,
                "status": "not_measured",
                "missing_reason": "missing_segment",
            }
            continue
        samples = _int_value(raw.get("samples"))
        if samples is None or samples < 0:
            samples = 0

        def nonnegative(key):
            number = _int_value(raw.get(key))
            return number if number is not None and number >= 0 else None

        p50 = nonnegative("p50_us")
        p95 = nonnegative("p95_us")
        max_us = nonnegative("max_us")
        if samples > 0:
            measured_any = True
            if p50 is None or p95 is None or max_us is None:
                status = "partial"
                reason = "incomplete_segment"
            else:
                status = "measured"
                reason = None
        else:
            status = "not_measured"
            reason = "no_samples_in_window"
        segments[name] = {
            "samples": samples,
            "p50_us": p50,
            "p95_us": p95,
            "max_us": max_us,
            "status": status,
            "missing_reason": reason,
        }
    window_samples = _int_value(latency.get("window_samples"))
    if window_samples is not None and window_samples < 0:
        window_samples = None
    return {
        "available": True,
        "measured": measured_any,
        "window_samples": window_samples if window_samples is not None else UNKNOWN,
        "segments": segments,
    }


def _last_metrics(collection):
    polls = collection.get("metrics_polls")
    if not isinstance(polls, list):
        return None
    for poll in reversed(polls):
        if isinstance(poll, dict) and poll.get("ok") is not False:
            data = poll.get("data") if isinstance(poll.get("data"), dict) else poll
            if isinstance(data, dict) and data:
                return data
    return None


def _build_program(collection):
    trace = _as_dict(collection.get("trace"))
    started = _unwrap_data(trace.get("started"))
    stopped = _unwrap_data(trace.get("stopped"))
    last_metrics = _last_metrics(collection)
    latency = None
    source = None
    if isinstance(stopped, dict) and isinstance(stopped.get("latency"), dict):
        latency = stopped["latency"]
        source = "trace_window"
    elif isinstance(started, dict) and isinstance(started.get("latency"), dict):
        latency = started["latency"]
        source = "trace_window"
    elif isinstance(last_metrics, dict) and isinstance(last_metrics.get("latency"), dict):
        latency = last_metrics["latency"]
        source = "recent_metrics"
    block = _build_latency_block(latency, "latency_unavailable")
    if block["available"] and block["measured"]:
        status = "measured"
        reason = None
    elif block["available"]:
        status = "not_measured"
        reason = "no_samples_in_window"
    else:
        status = "not_measured"
        reason = "no_latency_data"
    counters = {}
    for candidate in (
        _as_dict(last_metrics),
        _as_dict(_unwrap_data(collection.get("status_after")).get("video")),
        _as_dict(_unwrap_data(collection.get("status_before")).get("video")),
    ):
        for key in (
            "decoded_frames",
            "painted_frames",
            "skipped_frames",
            "video_epoch",
            "session_active",
            "displayed_frame_ready",
            "input_armed",
            "state",
            "generation",
        ):
            if key in candidate and key not in counters:
                if key == "state":
                    counters[key] = _safe_token(candidate[key])
                elif key in (
                    "session_active",
                    "displayed_frame_ready",
                    "input_armed",
                ):
                    counters[key] = _safe_bool(candidate[key])
                else:
                    counters[key] = _sanitize_uint(candidate[key])
    trace_meta = {
        "active": (
            stopped.get("active")
            if isinstance(stopped, dict) and isinstance(stopped.get("active"), bool)
            else UNKNOWN
        ),
        "stopped_reason": _sanitize_reason(
            stopped.get("stopped_reason") if isinstance(stopped, dict) else None
        ),
        "started_at_ms": _first_int(
            stopped.get("started_at_ms") if isinstance(stopped, dict) else None,
            started.get("started_at_ms") if isinstance(started, dict) else None,
        )
        or UNKNOWN,
        "stopped_at_ms": _first_int(
            stopped.get("stopped_at_ms") if isinstance(stopped, dict) else None
        )
        or UNKNOWN,
        "duration_ms": _first_int(
            stopped.get("duration_ms") if isinstance(stopped, dict) else None
        )
        or UNKNOWN,
        "sample_count": _first_int(
            stopped.get("sample_count") if isinstance(stopped, dict) else None,
            started.get("sample_count") if isinstance(started, dict) else None,
        )
        if _first_int(
            stopped.get("sample_count") if isinstance(stopped, dict) else None,
            started.get("sample_count") if isinstance(started, dict) else None,
        )
        is not None
        else UNKNOWN,
    }
    scope = {
        "trace_window": "trace_window",
        "recent_metrics": "recent_session_ring",
    }.get(source, "none")
    program = {
        "status": status,
        "reason": reason,
        "latency_source": source,
        "latency_window_samples": block["window_samples"]
        if block["available"]
        else UNKNOWN,
        "sampling_bounds": {
            "scope": scope,
            "max_samples_per_segment": LATENCY_RING_SAMPLES,
            "drops_tracked": False,
            "cross_window_p95_averaged": False,
            "long_run_aggregate": False,
            "note": (
                "Percentiles cover one bounded window only (the trace window or "
                "the most recent session ring of at most 240 samples per segment). "
                "Samples overwritten before the window, cleared on freeze/reset/"
                "epoch/generation changes, or collected after an auto-stopped "
                "trace are not counted; drop counts are not tracked and P95 "
                "values from separate windows are never averaged."
            ),
        },
        "segments": block["segments"],
        "counters": counters,
        "trace": trace_meta,
        "evidence": {
            "layer": "program_callback",
            "paint_callback_kind": "callback_begin_only",
            "physical_display": False,
            "note": (
                "prepare/paint segments end when the wgpu callback starts; "
                "they are not GPU completion, swap-chain queue wait or physical display."
            ),
        },
    }
    if source == "trace_window" and isinstance(last_metrics, dict) and isinstance(
        last_metrics.get("latency"), dict
    ):
        recent = _build_latency_block(last_metrics.get("latency"), "latency_unavailable")
        program["recent_segments"] = recent["segments"]
    return program


def _extract_environment(*statuses):
    combined = {}
    for status in statuses:
        env = _as_dict(_unwrap_data(status).get("environment"))
        for key in ENVIRONMENT_KEYS:
            if key in combined:
                continue
            if key in env and env[key] not in (None, ""):
                combined[key] = _sanitize_environment_value(key, env[key])
    return {key: combined.get(key, UNKNOWN) for key in ENVIRONMENT_KEYS}


def _extract_requested(*statuses):
    combined = {}
    for status in statuses:
        data = _unwrap_data(status)
        request = _as_dict(data.get("requested"))
        for key in REQUESTED_KEYS:
            if key in combined:
                continue
            if key in request:
                value = request[key]
                if value is None and key not in ("bitrate_mbps", "max_size"):
                    value = UNKNOWN
                combined[key] = _sanitize_requested_value(key, value)
            elif key in ("bitrate_mbps", "max_size") and key in data:
                combined[key] = _sanitize_requested_value(key, data[key])
    return {key: combined.get(key, UNKNOWN) for key in REQUESTED_KEYS}


def _presentmon_unavailable(reason, meta):
    sections = _not_measured_sections(set())
    return {
        "status": "not_measured",
        "reason": reason,
        "tool": _tool_state(meta),
        "file": {
            "available": False,
            "encoding": UNKNOWN,
            "complete": False,
            "header_present": False,
            "columns": [],
            "malformed_rows": 0,
            "decode_complete": False,
        },
        "rows": _empty_rows(),
        "window": _empty_window(),
        "window_selection": {
            "status": "not_measured",
            "reason": reason,
            "selected": None,
            "windows": [],
        },
        "sections": sections,
    }


def _tool_reason(meta):
    state = _tool_state(meta)["state"]
    return {
        "missing": "tool_missing",
        "permission_denied": "tool_permission_denied",
        "failed": "tool_failed",
        "incomplete": "capture_incomplete",
        "started": "csv_not_provided",
        "captured": "csv_not_provided",
        "not_requested": "not_requested",
    }.get(state, "not_requested")


def _section_measured(sections, name):
    section = sections.get(name)
    if not isinstance(section, dict):
        return False
    return section.get("status") in ("measured", "partial") and (
        _int_value(section.get("samples")) or 0
    ) > 0


def build_report(
    collection,
    *,
    presentmon_csv=None,
    presentmon_path=None,
    swapchain=None,
    presentmon_start_qpc_us=None,
    presentmon_start_ms=None,
    window_start_ms=None,
    window_end_ms=None,
):
    """Build the whitelisted diagnostics report from a collection and CSV."""
    collection = _as_dict(collection)
    observations = _collect_observations(collection)
    raw_expected = collection.get("instance")
    if not _instance_present(raw_expected):
        raw_expected = None
        for observation in observations:
            instance = observation.get("instance")
            if _instance_present(instance):
                raw_expected = instance
                break
    instance = _normalize_instance(raw_expected)
    expected_instance = instance if _instance_present(instance) else None
    tracking = _instance_tracking(collection, expected_instance, observations)
    generations = tracking["observed_generations"]
    generation = generations[0] if generations else UNKNOWN

    report_window, analysis_window = _derive_window(
        collection, window_start_ms=window_start_ms, window_end_ms=window_end_ms
    )
    status_before = collection.get("status_before")
    status_after = collection.get("status_after")
    environment = _extract_environment(status_before, status_after)
    requested = _extract_requested(status_before, status_after)

    program = _build_program(collection)
    meta = collection.get("presentmon") if isinstance(collection.get("presentmon"), dict) else {}
    presentmon = None
    if presentmon_csv is None and presentmon_path is None:
        presentmon = _presentmon_unavailable(_tool_reason(meta), meta)
    else:
        data = None
        if presentmon_csv is not None:
            if isinstance(presentmon_csv, str):
                data = presentmon_csv.encode("utf-8")
            elif isinstance(presentmon_csv, (bytes, bytearray)):
                data = bytes(presentmon_csv)
            else:
                presentmon = _presentmon_unavailable("unreadable", meta)
        else:
            try:
                with open(str(presentmon_path), "rb") as handle:
                    data = handle.read()
            except FileNotFoundError:
                presentmon = _presentmon_unavailable("file_missing", meta)
            except PermissionError:
                presentmon = _presentmon_unavailable("permission_denied", meta)
            except OSError:
                presentmon = _presentmon_unavailable("unreadable", meta)
        if presentmon is None:
            presentmon = analyze_presentmon(
                data,
                target_instance=expected_instance,
                window=analysis_window,
                presentmon_meta=meta,
                swapchain=swapchain,
                presentmon_start_qpc_us=presentmon_start_qpc_us,
                presentmon_start_ms=presentmon_start_ms,
            )
    presentmon["tool"] = _tool_state(meta)
    presentmon["evidence"] = {
        "layer": "system_present_reported",
        "physical_display": False,
        "note": (
            "PresentMon rows are OS/driver reported present and display timing, "
            "not independent physical screen emission measurements."
        ),
    }

    sections = presentmon.get("sections", {})
    undisplayed = sections.get("undisplayed", {})
    display_measured = (
        _section_measured(sections, "submit_to_display_wait")
        or _section_measured(sections, "display_duration")
        or _section_measured(sections, "display_change_interval")
        or (
            isinstance(undisplayed, dict)
            and undisplayed.get("status") == "measured"
            and (_int_value(undisplayed.get("denominator_rows")) or 0) > 0
        )
    )
    layers = {
        "program_paint_callback": {
            "measured": program["status"] == "measured",
            "source": "program.segments",
            "note": "wgpu prepare/paint callback start; not GPU completion or display.",
        },
        "system_present_api": {
            "measured": _section_measured(sections, "present_api_duration"),
            "source": "presentmon.present_api_duration",
        },
        "gpu_completion": {
            "measured": _section_measured(sections, "gpu_completion_wait"),
            "source": "presentmon.gpu_completion_wait",
        },
        "system_reported_display": {
            "measured": display_measured,
            "source": "presentmon.submit_to_display_wait/display_duration/display_change_interval/undisplayed",
        },
        "physical_display": {
            "measured": False,
            "reason": "no_independent_physical_measurement",
        },
    }

    selection_status = _as_dict(presentmon.get("window_selection")).get("status")
    presentmon_window = _as_dict(presentmon.get("window"))
    program_segments = _as_dict(program.get("segments"))
    program_measured = program.get("status") == "measured" and any(
        isinstance(segment, dict)
        and (_int_value(segment.get("samples")) or 0) > 0
        for segment in program_segments.values()
    )
    program_scope = _as_dict(program.get("sampling_bounds")).get("scope")
    if not tracking["consistent"]:
        correlation_reason = tracking["reason"] or "instance_mismatch"
    elif not tracking["generation_consistent"]:
        correlation_reason = "generation_changed"
    elif presentmon.get("status") == "partial":
        correlation_reason = "presentmon_partial"
    elif presentmon.get("status") != "measured":
        correlation_reason = "presentmon_not_measured"
    elif selection_status not in ("single", "selected"):
        correlation_reason = "swapchain_unavailable"
    elif not presentmon_window.get("applied") or presentmon_window.get("timebase") in (
        None,
        "unknown",
        "unscoped",
    ):
        correlation_reason = "timebase_unknown"
    elif not program_measured:
        correlation_reason = "program_not_measured"
    elif (
        program.get("latency_source") != "trace_window"
        or program_scope != "trace_window"
    ):
        # A recent 240-sample session ring is a different, unaligned window
        # and can never justify same-window aggregate attribution.
        correlation_reason = "program_recent_ring_only"
    else:
        correlation_reason = None
    correlation = {
        "mode": "aggregate_same_window_only",
        "same_window_aggregate": correlation_reason is None,
        "per_frame_pairing": False,
        "paired_samples": 0,
        "paired_frames": 0,
        "reason": correlation_reason,
        "timebase": presentmon_window.get("timebase", "unscoped"),
        "why_no_frame_pairing": (
            "CLI trace samples and PresentMon rows share no frame/present identity; "
            "timestamp proximity is never used to claim a frame match."
        ),
        "conditions_for_frame_attribution": [
            "both sides emit the same unique frame or present identifier in the same run",
            "both sides use a shared clock domain with stated bounds and skew",
            "that identifier pairs exactly one program frame with one present row",
            "generation and GUI process start identity match for the whole window",
        ],
    }

    presentmon_status = presentmon.get("status", "not_measured")
    presentmon_reason = presentmon.get("reason")
    limitations = [
        "Program paint segments stop at wgpu callback start, not GPU completion or display.",
        "PresentMon rows are OS/driver reported timings, not independent physical screen measurements.",
        "Program frames and PresentMon present rows are summarized over the same time window only; no per-frame attribution is made.",
        "A recent-sample latency window is not a half-hour aggregate.",
        "Program latency uses one bounded window (trace window or recent <=240-sample session ring); no long-run aggregate is computed, drops are not tracked, and P95 values from separate windows are never averaged.",
    ]
    if presentmon_status == "not_measured":
        limitations.append(
            "PresentMon segment is not measured (%s); screen mirroring and diagnostics stay available."
            % (presentmon_reason or "unavailable")
        )

    return {
        "schema": SCHEMA,
        "generated_at_ms": _int_value(collection.get("generated_at_ms"))
        if _int_value(collection.get("generated_at_ms")) is not None
        else int(time.time() * 1000),
        "session": _sanitize_session(collection.get("session", UNKNOWN)),
        "instance": instance,
        "generation": generation,
        "requested": requested,
        "environment": environment,
        "instance_tracking": tracking,
        "observation_window": report_window,
        "program": program,
        "presentmon": presentmon,
        "correlation": correlation,
        "layers": layers,
        "physical_display": {
            "measured": False,
            "claim": "not_physical_display_evidence",
            "reason": (
                "PresentMon reports OS/driver present/display timing; no independent "
                "physical screen emission measurement was collected."
            ),
        },
        "limitations": limitations,
    }


def _fmt(value):
    if value is None:
        return "not_measured"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value)


def _markdown_metric(metric, unit_key):
    if not isinstance(metric, dict):
        return "- not_measured"
    if metric.get("status") == "not_measured":
        reason = metric.get("reason") or metric.get("missing_column") or "not_measured"
        return "- %s: not_measured (%s)" % (metric.get("column", "metric"), _fmt(reason))
    missing = metric.get("missing") or {}
    missing_text = ", ".join(
        "%s=%d" % (key, value) for key, value in missing.items() if value
    )
    return "- %s: samples=%d p50=%s p95=%s max=%s %s missing=%s" % (
        metric.get("column", "metric"),
        metric.get("samples", 0),
        _fmt(metric.get("p50_ms")),
        _fmt(metric.get("p95_ms")),
        _fmt(metric.get("max_ms")),
        unit_key,
        missing_text or "none",
    )


def render_markdown(report):
    lines = ["# TouchWeave diagnostics report", ""]
    lines.append("- schema: %s" % _fmt(report.get("schema")))
    lines.append("- session: %s" % _fmt(report.get("session")))
    instance = report.get("instance") or {}
    lines.append(
        "- instance: pid=%s start_id=%s process=%s started_at_ms=%s"
        % (
            _fmt(instance.get("pid")),
            _fmt(instance.get("start_id")),
            _fmt(instance.get("process_name")),
            _fmt(instance.get("started_at_ms")),
        )
    )
    lines.append("- generation: %s" % _fmt(report.get("generation")))
    window = report.get("observation_window") or {}
    lines.append(
        "- observation_window: basis=%s started_at_ms=%s ended_at_ms=%s duration_ms=%s qpc=%s..%s us"
        % (
            _fmt(window.get("basis")),
            _fmt(window.get("started_at_ms")),
            _fmt(window.get("ended_at_ms")),
            _fmt(window.get("duration_ms")),
            _fmt(window.get("qpc_started_us")),
            _fmt(window.get("qpc_stopped_us")),
        )
    )
    tracking = report.get("instance_tracking") or {}
    lines.append(
        "- instance_tracking: consistent=%s generation_consistent=%s mismatches=%s"
        % (
            _fmt(tracking.get("consistent")),
            _fmt(tracking.get("generation_consistent")),
            len(tracking.get("mismatches") or []),
        )
    )
    lines.extend(["", "## Requested", ""])
    for key, value in (report.get("requested") or {}).items():
        lines.append("- %s: %s" % (key, _fmt(value)))
    lines.extend(["", "## Environment", ""])
    for key, value in (report.get("environment") or {}).items():
        lines.append("- %s: %s" % (key, _fmt(value)))

    program = report.get("program") or {}
    lines.extend(["", "## Program callback layer", ""])
    lines.append(
        "- status: %s (%s); latency_source=%s window_samples=%s"
        % (
            _fmt(program.get("status")),
            _fmt(program.get("reason")),
            _fmt(program.get("latency_source")),
            _fmt(program.get("latency_window_samples")),
        )
    )
    lines.append(
        "- evidence: callback start only; not GPU completion or physical display"
    )
    sampling = program.get("sampling_bounds") or {}
    lines.append(
        "- sampling_bounds: scope=%s max_samples_per_segment=%s drops_tracked=%s "
        "cross_window_p95_averaged=%s long_run_aggregate=%s"
        % (
            _fmt(sampling.get("scope")),
            _fmt(sampling.get("max_samples_per_segment")),
            _fmt(sampling.get("drops_tracked")),
            _fmt(sampling.get("cross_window_p95_averaged")),
            _fmt(sampling.get("long_run_aggregate")),
        )
    )
    if sampling.get("note"):
        lines.append("- sampling_note: %s" % sampling.get("note"))
    for name in SEGMENT_NAMES:
        segment = (program.get("segments") or {}).get(name) or {}
        if segment.get("status") == "not_measured":
            lines.append(
                "- %s: samples=%s not_measured (%s)"
                % (
                    name,
                    _fmt(segment.get("samples")),
                    _fmt(segment.get("missing_reason")),
                )
            )
        else:
            lines.append(
                "- %s: samples=%s p50=%s us p95=%s us max=%s us status=%s"
                % (
                    name,
                    _fmt(segment.get("samples")),
                    _fmt(segment.get("p50_us")),
                    _fmt(segment.get("p95_us")),
                    _fmt(segment.get("max_us")),
                    _fmt(segment.get("status")),
                )
            )

    presentmon = report.get("presentmon") or {}
    lines.extend(["", "## PresentMon reported present/display layer", ""])
    lines.append(
        "- status: %s (%s)" % (_fmt(presentmon.get("status")), _fmt(presentmon.get("reason")))
    )
    tool = presentmon.get("tool") or {}
    lines.append("- tool: state=%s exit=%s" % (_fmt(tool.get("state")), _fmt(tool.get("exit"))))
    rows = presentmon.get("rows") or {}
    lines.append(
        "- rows: records=%s matched=%s duplicate=%s malformed=%s other_process=%s wrong_application=%s outside_window=%s"
        % (
            _fmt(rows.get("records")),
            _fmt(rows.get("matched")),
            _fmt(rows.get("duplicate")),
            _fmt(rows.get("malformed")),
            _fmt(rows.get("other_process")),
            _fmt(rows.get("wrong_application")),
            _fmt(rows.get("outside_window")),
        )
    )
    pwindow = presentmon.get("window") or {}
    lines.append(
        "- window: timebase=%s applied=%s bounds=%s (%s)"
        % (
            _fmt(pwindow.get("timebase")),
            _fmt(pwindow.get("applied")),
            _fmt(pwindow.get("bounds")),
            _fmt(pwindow.get("reason")),
        )
    )
    selection = presentmon.get("window_selection") or {}
    lines.append(
        "- window_selection: status=%s selected=%s reason=%s"
        % (
            _fmt(selection.get("status")),
            _fmt(selection.get("selected")),
            _fmt(selection.get("reason")),
        )
    )
    sections = presentmon.get("sections") or {}
    modes = sections.get("present_mode") or {}
    if modes.get("status") == "not_measured":
        lines.append("- PresentMode: not_measured (%s)" % _fmt(modes.get("reason")))
    else:
        lines.append(
            "- PresentMode: %s"
            % ", ".join(
                "%s=%d" % (key, value)
                for key, value in (modes.get("counts") or {}).items()
            )
        )
    for name, key in (
        ("submit_to_display_wait", "submit_to_display_wait"),
        ("display_duration", "display_duration"),
        ("display_change_interval", "display_change_interval"),
        ("present_api_duration", "present_api_duration"),
        ("between_presents", "between_presents"),
        ("gpu_completion_wait", "gpu_completion_wait"),
        ("display_latency", "display_latency"),
    ):
        lines.append(_markdown_metric(sections.get(name), "ms"))
    undisplayed = sections.get("undisplayed") or {}
    lines.append(
        "- undisplayed: status=%s rows=%s denominator=%s ratio=%s"
        % (
            _fmt(undisplayed.get("status")),
            _fmt(undisplayed.get("rows")),
            _fmt(undisplayed.get("denominator_rows")),
            _fmt(undisplayed.get("ratio")),
        )
    )
    anomalies = sections.get("anomalies") or {}
    lines.append("- anomalies: count=%s" % _fmt(anomalies.get("count")))

    correlation = report.get("correlation") or {}
    lines.extend(["", "## Correlation", ""])
    lines.append("- mode: %s" % _fmt(correlation.get("mode")))
    lines.append(
        "- same_window_aggregate: %s reason=%s"
        % (_fmt(correlation.get("same_window_aggregate")), _fmt(correlation.get("reason")))
    )
    lines.append(
        "- per_frame_pairing: %s paired_samples: %s"
        % (_fmt(correlation.get("per_frame_pairing")), _fmt(correlation.get("paired_samples")))
    )
    lines.append("- note: %s" % _fmt(correlation.get("why_no_frame_pairing")))
    for condition in correlation.get("conditions_for_frame_attribution") or []:
        lines.append("- condition: %s" % condition)

    layers = report.get("layers") or {}
    lines.extend(["", "## Evidence layers", ""])
    for name, layer in layers.items():
        lines.append(
            "- %s: measured=%s%s"
            % (
                name,
                _fmt(layer.get("measured")),
                (" source=%s" % _fmt(layer.get("source")))
                if layer.get("source")
                else "",
            )
        )
    physical = report.get("physical_display") or {}
    lines.extend(["", "## Physical display", ""])
    lines.append(
        "- measured: %s claim=%s" % (_fmt(physical.get("measured")), _fmt(physical.get("claim")))
    )
    lines.append("- reason: %s" % _fmt(physical.get("reason")))
    lines.extend(["", "## Limitations", ""])
    for limitation in report.get("limitations") or []:
        lines.append("- %s" % limitation)
    return "\n".join(lines) + "\n"


def _read_json_file(path):
    with open(str(path), "r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def _collection_from_cli_files(status_path=None, metrics_path=None, trace_stop_path=None):
    collection = {
        "schema": COLLECTION_SCHEMA,
        "session": UNKNOWN,
        "metrics_polls": [],
    }
    if status_path:
        envelope = _read_json_file(status_path)
        data = _unwrap_data(envelope)
        collection["status_before"] = data
        collection["status_after"] = data
        if isinstance(envelope, dict) and envelope.get("session"):
            collection["session"] = envelope["session"]
        if isinstance(data.get("instance"), dict):
            collection["instance"] = data["instance"]
    if metrics_path:
        envelope = _read_json_file(metrics_path)
        data = _unwrap_data(envelope)
        collection["metrics_polls"].append(
            {"ok": True, "command": "metrics", "data": data}
        )
        if isinstance(envelope, dict) and envelope.get("session"):
            collection["session"] = envelope["session"]
        if "instance" not in collection and isinstance(data.get("instance"), dict):
            collection["instance"] = data["instance"]
    if trace_stop_path:
        envelope = _read_json_file(trace_stop_path)
        data = _unwrap_data(envelope)
        collection["trace"] = {"started": {}, "stopped": data, "error": None}
        if isinstance(envelope, dict) and envelope.get("session"):
            collection["session"] = envelope["session"]
        if "instance" not in collection and isinstance(data.get("instance"), dict):
            collection["instance"] = data["instance"]
    return collection


def _write_text(path, text):
    target = Path(path)
    temp = target.with_name(target.name + ".tmp-%d" % os.getpid())
    temp.write_text(text, encoding="utf-8")
    os.replace(str(temp), str(target))


SESSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")
CREATE_NO_WINDOW = 0x08000000


def _now_ms():
    return int(time.time() * 1000)


def _generate_session():
    return "t38-" + time.strftime("%Y%m%d-%H%M%S", time.gmtime()) + "-" + secrets.token_hex(2)


def _sanitize_code(code):
    text = str(code) if code is not None else ""
    return text if re.fullmatch(r"[a-z][a-z0-9_]{0,63}", text) else "error"


def _sanitize_device_entry(value):
    if not isinstance(value, dict):
        return None
    out = {}
    transport = value.get("transport_id")
    if isinstance(transport, str) and (
        transport == "demo" or re.fullmatch(r"[0-9]{1,20}", transport)
    ):
        out["transport_id"] = transport
    else:
        out["transport_id"] = UNKNOWN
    connection = value.get("connection")
    out["connection"] = (
        connection if connection in DEVICE_CONNECTIONS else UNKNOWN
    )
    status = value.get("status")
    out["status"] = status if status in DEVICE_STATUSES else UNKNOWN
    for key in ("offline", "selectable"):
        out[key] = _safe_bool(value.get(key))
    return out


def _sanitize_video_data(value):
    src = _as_dict(value)
    out = {}
    for key in (
        "active",
        "paint_independent_of_decode",
        "displayed_frame_ready",
        "frame_shown",
        "frozen",
    ):
        if key in src:
            out[key] = _safe_bool(src[key])
    for key in (
        "epoch",
        "frame_seq",
        "decoded_frames",
        "painted_frames",
        "skipped_frames",
    ):
        if key in src:
            out[key] = _sanitize_uint(src[key])
    for key in ("width", "height"):
        if key in src:
            out[key] = _sanitize_nullable_uint(src[key])
    return out


def _sanitize_trace_meta(value):
    src = _as_dict(value)
    out = {}
    if "active" in src:
        out["active"] = _safe_bool(src["active"])
    for key in ("interval_ms", "max_samples", "sample_count"):
        if key in src:
            out[key] = _sanitize_uint(src[key])
    if "started_at_ms" in src:
        out["started_at_ms"] = _sanitize_nullable_uint(src["started_at_ms"])
    if "stopped_reason" in src:
        value = src["stopped_reason"]
        out["stopped_reason"] = None if value is None else _sanitize_reason(value)
    return out


def _sanitize_latency_obj(value):
    src = _as_dict(value)
    out = {}
    if "window_samples" in src:
        out["window_samples"] = _sanitize_uint(src["window_samples"])
    for name in SEGMENT_NAMES:
        raw = src.get(name)
        if not isinstance(raw, dict):
            continue
        segment = {}
        for key in ("samples", "p50_us", "p95_us", "max_us"):
            if key not in raw:
                continue
            number = _int_value(raw[key])
            if key == "samples":
                segment[key] = (
                    number if number is not None and number >= 0 else 0
                )
            else:
                segment[key] = (
                    number if number is not None and number >= 0 else None
                )
        out[name] = segment
    return out


def _sanitize_trace_sample(value):
    src = _as_dict(value)
    out = {}
    for key in (
        "t_ms",
        "generation",
        "video_epoch",
        "decoded_frames",
        "painted_frames",
        "skipped_frames",
    ):
        if key in src:
            out[key] = _sanitize_uint(src[key])
    for key in ("displayed_frame_ready", "error"):
        if key in src:
            out[key] = _safe_bool(src[key])
    if "state" in src:
        out["state"] = _safe_token(src["state"])
    if "instance_id" in src:
        out["instance_id"] = _sanitize_start_id(src["instance_id"])
    for key in ("focused", "minimized", "remote_session"):
        if key in src:
            value = src[key]
            out[key] = value if isinstance(value, bool) else UNKNOWN
    return out


def _sanitize_trace_data(value, *, start):
    src = _as_dict(value)
    out = {}
    if "active" in src:
        out["active"] = _safe_bool(src["active"])
    if "stopped_reason" in src:
        value = src["stopped_reason"]
        out["stopped_reason"] = None if value is None else _sanitize_reason(value)
    for key in (
        "interval_ms",
        "max_samples",
        "sample_count",
        "duration_ms",
    ):
        if key in src:
            out[key] = _sanitize_uint(src[key])
    for key in ("started_at_ms", "stopped_at_ms"):
        if key in src:
            out[key] = _sanitize_nullable_uint(src[key])
    for key in ("started_qpc_us", "stopped_qpc_us"):
        if key in src:
            out[key] = _sanitize_nullable_uint(src[key])
    if "generation" in src:
        out["generation"] = _sanitize_uint(src["generation"])
    if "state" in src:
        out["state"] = _safe_token(src["state"])
    if "instance" in src and _instance_present(src["instance"]):
        out["instance"] = _normalize_instance(src["instance"])
    if "latency" in src and isinstance(src["latency"], dict):
        out["latency"] = _sanitize_latency_obj(src["latency"])
    if not start and isinstance(src.get("samples"), list):
        out["samples"] = [
            _sanitize_trace_sample(sample)
            for sample in src["samples"]
            if isinstance(sample, dict)
        ]
    return out


def _sanitize_status_data(value):
    src = _as_dict(value)
    out = {}
    if "state" in src:
        out["state"] = _safe_token(src["state"])
    if "offline" in src:
        out["offline"] = _safe_bool(src["offline"])
    if "generation" in src:
        out["generation"] = _sanitize_uint(src["generation"])
    if "current_device" in src:
        out["current_device"] = _sanitize_device_entry(src["current_device"])
    for key in ("bitrate_mbps", "max_size"):
        if key in src:
            value = src[key]
            out[key] = None if value is None else _sanitize_uint(value)
    if "video" in src:
        out["video"] = _sanitize_video_data(src["video"])
    if "input_armed" in src:
        out["input_armed"] = _safe_bool(src["input_armed"])
    if "error" in src:
        out["error"] = _sanitize_error(src["error"])
    if "trace" in src:
        out["trace"] = _sanitize_trace_meta(src["trace"])
    if "instance" in src and _instance_present(src["instance"]):
        out["instance"] = _normalize_instance(src["instance"])
    if "requested" in src:
        out["requested"] = _sanitize_requested_obj(src["requested"])
    if "environment" in src:
        out["environment"] = _sanitize_environment_obj(src["environment"])
    if "qpc_us" in src:
        out["qpc_us"] = _sanitize_nullable_uint(src["qpc_us"])
    return out


def _sanitize_metrics_data(value):
    src = _as_dict(value)
    out = {}
    if "state" in src:
        out["state"] = _safe_token(src["state"])
    for key in (
        "generation",
        "video_epoch",
        "decoded_frames",
        "painted_frames",
        "skipped_frames",
    ):
        if key in src:
            out[key] = _sanitize_uint(src[key])
    for key in (
        "session_active",
        "paint_independent_of_decode",
        "displayed_frame_ready",
        "input_armed",
        "trace_active",
    ):
        if key in src:
            out[key] = _safe_bool(src[key])
    if "error" in src:
        out["error"] = _sanitize_error(src["error"])
    if "latency" in src and isinstance(src["latency"], dict):
        out["latency"] = _sanitize_latency_obj(src["latency"])
    if "instance" in src and _instance_present(src["instance"]):
        out["instance"] = _normalize_instance(src["instance"])
    if "qpc_us" in src:
        out["qpc_us"] = _sanitize_nullable_uint(src["qpc_us"])
    return out


def _cli_result(ok, session, command, data=None, error_code=None, exit_code=None):
    return {
        "ok": bool(ok),
        "command": command,
        "session": session,
        "data": data if isinstance(data, dict) else None,
        "error_code": _sanitize_code(error_code) if not ok else None,
        "exit_code": exit_code if isinstance(exit_code, int) else None,
    }


def _normalize_envelope(envelope, session, command, exit_code=None):
    if not isinstance(envelope, dict):
        return _cli_result(False, session, command, error_code="protocol_error")
    if "__error__" in envelope:
        return _cli_result(
            False, session, command, error_code=envelope.get("__error__")
        )
    if "schema" in envelope and envelope.get("schema") != "touchweave.diag.v1":
        return _cli_result(False, session, command, error_code="protocol_error")
    if "command" in envelope and envelope.get("command") != command:
        return _cli_result(False, session, command, error_code="protocol_error")
    ok = envelope.get("ok")
    if not isinstance(ok, bool):
        return _cli_result(
            False, session, command, error_code="protocol_error", exit_code=exit_code
        )
    if ok:
        data = envelope.get("data")
        if not isinstance(data, dict):
            return _cli_result(
                False,
                session,
                command,
                error_code="protocol_error",
                exit_code=exit_code,
            )
        return _cli_result(True, session, command, data=data, exit_code=exit_code)
    error = envelope.get("error")
    code = error.get("code") if isinstance(error, dict) else "rejected"
    return _cli_result(
        False,
        session,
        command,
        error_code=code,
        exit_code=exit_code,
    )


def invoke_cli(exe, session, command, args=(), timeout_ms=5000, runner=None):
    """Invoke one --cli command and return a sanitized result dictionary."""
    if runner is not None:
        try:
            envelope = runner(session, command, list(args), timeout_ms)
        except Exception:
            return _cli_result(False, session, command, error_code="runner_error")
        return _normalize_envelope(envelope, session, command)
    argv = [
        str(exe),
        "--cli",
        session,
        "--timeout-ms",
        str(int(timeout_ms)),
        command,
    ]
    argv.extend(str(arg) for arg in args)
    kwargs = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "timeout": max(1.0, timeout_ms / 1000.0 + 3.0),
    }
    if os.name == "nt":
        kwargs["creationflags"] = CREATE_NO_WINDOW
    try:
        completed = subprocess.run(argv, **kwargs)
    except subprocess.TimeoutExpired:
        return _cli_result(False, session, command, error_code="timeout")
    except FileNotFoundError:
        return _cli_result(False, session, command, error_code="cli_missing")
    except PermissionError:
        return _cli_result(False, session, command, error_code="cli_permission_denied")
    except OSError:
        return _cli_result(False, session, command, error_code="cli_io")
    raw = completed.stdout or b""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return _cli_result(
            False, session, command, error_code="protocol_error", exit_code=completed.returncode
        )
    lines = [line for line in text.splitlines() if line.strip()]
    if len(lines) != 1:
        return _cli_result(
            False, session, command, error_code="protocol_error", exit_code=completed.returncode
        )
    try:
        envelope = json.loads(lines[0])
    except ValueError:
        return _cli_result(
            False, session, command, error_code="protocol_error", exit_code=completed.returncode
        )
    return _normalize_envelope(
        envelope, session, command, exit_code=completed.returncode
    )


def _launch_gui(popen, exe, session, offline):
    argv = [str(exe), "--diagnostics", session]
    if offline:
        argv.append("--offline")
    kwargs = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if os.name == "nt":
        kwargs["creationflags"] = CREATE_NO_WINDOW
    try:
        return popen(argv, **kwargs), None
    except FileNotFoundError:
        return None, "exe_missing"
    except PermissionError:
        return None, "exe_permission_denied"
    except OSError:
        return None, "launch_failed"


def _resolve_executable(path):
    if path in (None, ""):
        return None
    candidate = Path(str(path))
    if candidate.exists():
        return str(candidate)
    return shutil.which(str(path))


def _start_presentmon(
    presentmon_exe, popen, session, pid, duration, work_dir, wall_ms, last_status
):
    meta = {
        "requested": bool(presentmon_exe),
        "state": "not_requested",
        "started_at_ms": None,
        "started_qpc_us": None,
        "ended_at_ms": None,
        "exit_code": None,
        "incomplete": False,
        "csv_file": None,
    }
    context = None
    if not presentmon_exe:
        return meta, context
    resolved = _resolve_executable(presentmon_exe)
    if resolved is None:
        meta["state"] = "missing"
        return meta, context
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        meta["state"] = "failed"
        return meta, context
    try:
        if work_dir:
            work = Path(work_dir)
            work.mkdir(parents=True, exist_ok=True)
            # Each capture gets an exclusively created run directory, so an
            # existing user file is never reused, unlinked or overwritten.
            run_dir = Path(
                tempfile.mkdtemp(prefix="touchweave-pm-", dir=str(work))
            )
        else:
            run_dir = Path(tempfile.mkdtemp(prefix="touchweave-pm-"))
        safe_session = re.sub(r"[^A-Za-z0-9_-]", "", session)[:32] or "session"
        csv_name = "presentmon-%s-%s.csv" % (
            safe_session,
            secrets.token_hex(4),
        )
        csv_path = run_dir / csv_name
    except OSError:
        meta["state"] = "failed"
        return meta, context
    timed = max(1, int(math.ceil(float(duration) + 1.0)))
    pm_session = ("TWDiag" + re.sub(r"[^A-Za-z0-9]", "", session))[:40]
    pm_session += str(wall_ms() % 100000)
    argv = [
        resolved,
        "--process_id",
        str(pid),
        "--timed",
        str(timed),
        "--terminate_after_timed",
        "--output_file",
        str(csv_path),
        "--no_console_stats",
        "--qpc_time_ms",
        "--session_name",
        pm_session,
    ]
    qpc = last_status.get("qpc_us") if isinstance(last_status, dict) else None
    meta["started_at_ms"] = wall_ms()
    meta["started_qpc_us"] = qpc if _int_value(qpc) is not None else None
    kwargs = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if os.name == "nt":
        kwargs["creationflags"] = CREATE_NO_WINDOW
    try:
        proc = popen(argv, **kwargs)
    except FileNotFoundError:
        meta["state"] = "missing"
        return meta, context
    except PermissionError:
        meta["state"] = "permission_denied"
        return meta, context
    except OSError:
        meta["state"] = "failed"
        return meta, context
    meta["state"] = "started"
    meta["csv_file"] = csv_name
    context = {"proc": proc, "csv_path": csv_path, "timed": timed}
    return meta, context


def _finish_presentmon(meta, context, wall_ms):
    if not context:
        return
    proc = context.get("proc")
    csv_path = context.get("csv_path")
    timed = context.get("timed", 1)
    if proc is None:
        return
    try:
        exit_code = proc.wait(timeout=max(2.0, float(timed) + 15.0))
    except subprocess.TimeoutExpired:
        for action in ("terminate", "kill"):
            try:
                getattr(proc, action)()
            except Exception:
                pass
        try:
            proc.wait(timeout=2.0)
        except Exception:
            pass
        meta["state"] = "incomplete"
        meta["incomplete"] = True
        meta["ended_at_ms"] = wall_ms()
        return
    except Exception:
        meta["state"] = "incomplete"
        meta["incomplete"] = True
        meta["ended_at_ms"] = wall_ms()
        return
    meta["exit_code"] = exit_code if isinstance(exit_code, int) else None
    meta["ended_at_ms"] = wall_ms()
    exists = False
    try:
        exists = (
            csv_path is not None
            and csv_path.exists()
            and csv_path.stat().st_size > 0
        )
    except OSError:
        exists = False
    if exit_code == 0 and exists:
        meta["state"] = "captured"
    else:
        meta["state"] = "incomplete"
        meta["incomplete"] = True


def collect(
    exe,
    *,
    session=None,
    attach=False,
    offline=False,
    duration=30.0,
    poll_interval=0.5,
    wait_ready=120.0,
    startup_timeout=60.0,
    cli_timeout_ms=5000,
    presentmon_exe=None,
    presentmon_dir=None,
    out_path=None,
    report_out=None,
    report_format="json",
    runner=None,
    popen=None,
    sleep=None,
    clock=None,
    wall_ms=None,
):
    """Sample a running or newly launched diagnosed GUI without focus changes."""
    if duration is None or float(duration) <= 0:
        raise ValueError("duration must be positive")
    duration = float(duration)
    poll_interval = max(0.01, float(poll_interval))
    wait_ready = max(0.0, float(wait_ready))
    startup_timeout = max(0.0, float(startup_timeout))
    popen = popen or subprocess.Popen
    sleep = sleep or time.sleep
    clock = clock or time.monotonic
    wall_ms = wall_ms or _now_ms
    if session is None:
        session = _generate_session()
    if not SESSION_RE.match(session):
        raise ValueError("invalid session name")

    errors = []
    instances = []
    instance_mismatch = False
    expected_instance = None
    error_keys = set()

    def add_error(stage, code):
        code = _sanitize_code(code)
        key = (stage, code)
        if key not in error_keys:
            error_keys.add(key)
            errors.append({"stage": stage, "code": code})

    def observe(source, result, at_ms):
        nonlocal instance_mismatch, expected_instance
        if not result.get("ok") or not isinstance(result.get("data"), dict):
            return
        data = result["data"]
        raw_instance = data.get("instance")
        instance = (
            _normalize_instance(raw_instance)
            if _instance_present(raw_instance)
            else None
        )
        if isinstance(instance, dict):
            if expected_instance is None:
                expected_instance = dict(instance)
            else:
                diffs = _instance_diff(expected_instance, instance)
                if diffs:
                    instance_mismatch = True
                    add_error("instance", "instance_changed")
            instances.append(
                {
                    "source": source,
                    "at_ms": at_ms,
                    "pid": instance.get("pid"),
                    "start_id": instance.get("start_id"),
                    "generation": _int_value(data.get("generation")),
                }
            )

    presentmon_csv_path = None
    launch_error = None
    if not attach:
        _, launch_error = _launch_gui(popen, exe, session, offline)
        if launch_error:
            add_error("launch", launch_error)

    collection = {
        "schema": COLLECTION_SCHEMA,
        "session": session,
        "generated_at_ms": wall_ms(),
        "endpoint_reachable": False,
        "instance": None,
        "instance_consistent": None,
        "instance_observations": instances,
        "window": {
            "started_at_ms": None,
            "ended_at_ms": None,
            "qpc_started_us": None,
            "qpc_stopped_us": None,
        },
        "status_before": None,
        "status_after": None,
        "metrics_polls": [],
        "trace": {"started": None, "stopped": None, "error": None},
        "errors": errors,
        "presentmon": {
            "requested": bool(presentmon_exe),
            "state": "not_requested",
            "started_at_ms": None,
            "started_qpc_us": None,
            "ended_at_ms": None,
            "exit_code": None,
            "incomplete": False,
            "csv_file": None,
        },
    }

    def export():
        collection["instance"] = dict(expected_instance) if expected_instance else None
        collection["instance_consistent"] = (
            bool(instances) and not instance_mismatch if instances else None
        )
        collection["generated_at_ms"] = wall_ms()
        if out_path:
            _write_text(
                out_path, json.dumps(collection, indent=2, ensure_ascii=False) + "\n"
            )
        if report_out:
            csv_path = presentmon_csv_path
            report = build_report(
                collection,
                presentmon_path=csv_path
                if csv_path and Path(csv_path).exists()
                else None,
            )
            if report_format == "markdown":
                text = render_markdown(report)
            else:
                text = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
            _write_text(report_out, text)
        return collection

    if launch_error:
        return export()

    # Wait for the local endpoint (the GUI is launched only once).
    startup_started = clock()
    status_result = None
    while True:
        status_result = invoke_cli(
            exe, session, "status", timeout_ms=cli_timeout_ms, runner=runner
        )
        observe("status_startup", status_result, wall_ms())
        if status_result.get("ok"):
            break
        add_error("status", status_result.get("error_code") or "unavailable")
        if clock() - startup_started >= startup_timeout:
            break
        sleep(min(0.25, max(0.01, startup_timeout - (clock() - startup_started))))

    if not status_result or not status_result.get("ok"):
        add_error("startup", "endpoint_timeout")
        return export()
    collection["endpoint_reachable"] = True
    latest_status = _sanitize_status_data(status_result["data"])

    # Wait for the user's manual selection/preview to produce video frames.
    if wait_ready > 0:
        ready_started = clock()
        while True:
            metrics_result = invoke_cli(
                exe, session, "metrics", timeout_ms=cli_timeout_ms, runner=runner
            )
            data = metrics_result.get("data") if metrics_result.get("ok") else None
            if isinstance(data, dict):
                decoded = _int_value(data.get("decoded_frames")) or 0
                painted = _int_value(data.get("painted_frames")) or 0
                if data.get("session_active") is True and (decoded > 0 or painted > 0):
                    break
            if metrics_result.get("ok") is False:
                add_error("metrics", metrics_result.get("error_code") or "unavailable")
            elapsed = clock() - ready_started
            if elapsed >= wait_ready:
                add_error("wait_ready", "ready_timeout")
                break
            sleep(min(0.2, max(0.01, wait_ready - elapsed)))

    status_before_result = invoke_cli(
        exe, session, "status", timeout_ms=cli_timeout_ms, runner=runner
    )
    observe("status_before", status_before_result, wall_ms())
    if status_before_result.get("ok"):
        latest_status = _sanitize_status_data(status_before_result["data"])
        collection["status_before"] = latest_status
    else:
        collection["status_before"] = latest_status
        add_error("status", status_before_result.get("error_code") or "unavailable")

    # Optional PresentMon capture for the actual GUI PID only.
    pid = None
    if isinstance(expected_instance, dict):
        pid = expected_instance.get("pid")
    presentmon_meta = collection["presentmon"]
    pm_context = None
    if presentmon_exe:
        presentmon_meta, pm_context = _start_presentmon(
            presentmon_exe,
            popen,
            session,
            pid,
            duration,
            presentmon_dir,
            wall_ms,
            latest_status,
        )
        if presentmon_meta["state"] not in ("started", "captured"):
            add_error("presentmon", presentmon_meta["state"])
        presentmon_csv_path = str(pm_context["csv_path"]) if pm_context else None
    collection["presentmon"] = presentmon_meta

    # Trace window and background polling.
    obs_started_wall = wall_ms()
    obs_started_qpc = _int_value(latest_status.get("qpc_us"))
    trace_start_result = invoke_cli(
        exe, session, "trace-start", timeout_ms=cli_timeout_ms, runner=runner
    )
    observe("trace_start", trace_start_result, wall_ms())
    started_by_us = False
    if trace_start_result.get("ok") and isinstance(trace_start_result.get("data"), dict):
        started_by_us = True
        trace_start_data = _sanitize_trace_data(
            trace_start_result["data"], start=True
        )
        collection["trace"]["started"] = trace_start_data
        trace_start_wall = _int_value(trace_start_data.get("started_at_ms"))
        trace_start_qpc = _int_value(trace_start_data.get("started_qpc_us"))
    else:
        code = trace_start_result.get("error_code") or "unavailable"
        collection["trace"]["error"] = _sanitize_code(code)
        collection["trace"]["start_error"] = _sanitize_code(code)
        add_error("trace_start", code)
        trace_start_wall = None
        trace_start_qpc = None
    if trace_start_wall is None:
        trace_start_wall = obs_started_wall
    if trace_start_qpc is None:
        trace_start_qpc = obs_started_qpc

    sampling_started = clock()
    sampling_deadline = sampling_started + duration
    last_metrics_qpc = None
    first_poll = True
    while True:
        remaining = sampling_deadline - clock()
        if not first_poll and remaining <= 1e-6:
            break
        poll_at = wall_ms()
        metrics_result = invoke_cli(
            exe, session, "metrics", timeout_ms=cli_timeout_ms, runner=runner
        )
        poll_data = (
            _sanitize_metrics_data(metrics_result.get("data"))
            if metrics_result.get("ok")
            else None
        )
        poll = {
            "at_ms": poll_at,
            "ok": bool(metrics_result.get("ok")),
            "command": "metrics",
            "data": poll_data,
        }
        if not metrics_result.get("ok"):
            poll["error_code"] = metrics_result.get("error_code") or "unavailable"
            add_error("metrics", poll["error_code"])
        else:
            observe("metrics_poll", metrics_result, poll_at)
            qpc = _int_value(poll_data.get("qpc_us"))
            if qpc is not None:
                last_metrics_qpc = qpc
        collection["metrics_polls"].append(poll)
        first_poll = False
        remaining = sampling_deadline - clock()
        if remaining <= 1e-6:
            break
        sleep_for = min(poll_interval, remaining)
        if sleep_for <= 1e-6:
            break
        sleep(sleep_for)

    obs_stopped_wall = wall_ms()
    trace_stop_result = invoke_cli(
        exe, session, "trace-stop", timeout_ms=cli_timeout_ms, runner=runner
    ) if started_by_us else _cli_result(
        False,
        session,
        "trace-stop",
        error_code=collection["trace"].get("start_error") or "trace_not_started",
    )
    observe("trace_stop", trace_stop_result, wall_ms())
    trace_stop_wall = None
    trace_stop_qpc = None
    if started_by_us:
        if trace_stop_result.get("ok") and isinstance(trace_stop_result.get("data"), dict):
            trace_stop_data = _sanitize_trace_data(
                trace_stop_result["data"], start=False
            )
            collection["trace"]["stopped"] = trace_stop_data
            trace_stop_wall = _int_value(trace_stop_data.get("stopped_at_ms"))
            trace_stop_qpc = _int_value(trace_stop_data.get("stopped_qpc_us"))
            if trace_stop_wall is None:
                started_at = _int_value(trace_stop_data.get("started_at_ms"))
                duration_ms = _int_value(trace_stop_data.get("duration_ms"))
                if started_at is not None and duration_ms is not None:
                    trace_stop_wall = started_at + duration_ms
        else:
            code = trace_stop_result.get("error_code") or "unavailable"
            collection["trace"]["stop_error"] = _sanitize_code(code)
            collection["trace"]["error"] = _sanitize_code(code)
            add_error("trace_stop", code)
    if trace_stop_wall is None:
        trace_stop_wall = obs_stopped_wall
    if trace_stop_qpc is None:
        trace_stop_qpc = last_metrics_qpc
    duration_ms = (
        trace_stop_wall - trace_start_wall
        if isinstance(trace_start_wall, int) and isinstance(trace_stop_wall, int)
        else None
    )
    collection["window"] = {
        "started_at_ms": trace_start_wall,
        "ended_at_ms": trace_stop_wall,
        "qpc_started_us": trace_start_qpc,
        "qpc_stopped_us": trace_stop_qpc,
    }
    collection["trace"].setdefault("error", None)

    if pm_context:
        _finish_presentmon(presentmon_meta, pm_context, wall_ms)
        collection["presentmon"] = presentmon_meta

    status_after_result = invoke_cli(
        exe, session, "status", timeout_ms=cli_timeout_ms, runner=runner
    )
    observe("status_after", status_after_result, wall_ms())
    if status_after_result.get("ok"):
        collection["status_after"] = _sanitize_status_data(
            status_after_result["data"]
        )
    else:
        collection["status_after"] = collection["status_before"]
        add_error("status", status_after_result.get("error_code") or "unavailable")

    if presentmon_csv_path is None and presentmon_meta.get("csv_file"):
        presentmon_csv_path = None
    return export()


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command")
    report_parser = subparsers.add_parser(
        "report", help="build a JSON/Markdown report from CLI data and optional PresentMon CSV"
    )
    report_parser.add_argument("--collection")
    report_parser.add_argument("--status")
    report_parser.add_argument("--metrics")
    report_parser.add_argument("--trace-stop")
    report_parser.add_argument("--presentmon-csv")
    report_parser.add_argument("--swapchain")
    report_parser.add_argument("--presentmon-start-ms", type=int)
    report_parser.add_argument("--presentmon-start-qpc-us", type=int)
    report_parser.add_argument("--window-start-ms", type=int)
    report_parser.add_argument("--window-end-ms", type=int)
    report_parser.add_argument("--format", choices=("json", "markdown"), default="json")
    report_parser.add_argument("--out")
    sample_parser = subparsers.add_parser(
        "sample",
        help="launch or attach to a diagnosed GUI, sample in the background and export",
    )
    sample_parser.add_argument("--exe", required=True)
    sample_parser.add_argument("--session")
    sample_parser.add_argument("--attach", action="store_true")
    sample_parser.add_argument("--offline", action="store_true")
    sample_parser.add_argument("--duration", type=float, default=30.0)
    sample_parser.add_argument("--poll-ms", type=int, default=500)
    sample_parser.add_argument("--wait-ready", type=float, default=120.0)
    sample_parser.add_argument("--startup-timeout", type=float, default=60.0)
    sample_parser.add_argument("--cli-timeout-ms", type=int, default=5000)
    sample_parser.add_argument("--presentmon-exe")
    sample_parser.add_argument("--presentmon-dir")
    sample_parser.add_argument("--out", default="diag-collection.json")
    sample_parser.add_argument("--report-out")
    sample_parser.add_argument(
        "--report-format", choices=("json", "markdown"), default="json"
    )
    args = parser.parse_args(argv)
    if args.command == "sample":
        if args.attach and not args.session:
            print("--attach requires --session", file=sys.stderr)
            return 2
        if args.out is None:
            print("sample requires --out", file=sys.stderr)
            return 2
        try:
            collection = collect(
                args.exe,
                session=args.session,
                attach=args.attach,
                offline=args.offline,
                duration=args.duration,
                poll_interval=args.poll_ms / 1000.0,
                wait_ready=args.wait_ready,
                startup_timeout=args.startup_timeout,
                cli_timeout_ms=args.cli_timeout_ms,
                presentmon_exe=args.presentmon_exe,
                presentmon_dir=args.presentmon_dir,
                out_path=args.out,
                report_out=args.report_out,
                report_format=args.report_format,
            )
        except ValueError as error:
            print("invalid sample arguments: %s" % error, file=sys.stderr)
            return 2
        except OSError:
            print("cannot write sample output", file=sys.stderr)
            return 2
        return 0 if collection.get("endpoint_reachable") else 1
    if args.command == "report":
        try:
            if args.collection:
                collection = _read_json_file(args.collection)
            elif args.status or args.metrics or args.trace_stop:
                collection = _collection_from_cli_files(
                    args.status, args.metrics, args.trace_stop
                )
            else:
                print("report requires --collection or CLI JSON files", file=sys.stderr)
                return 2
        except (OSError, ValueError, json.JSONDecodeError):
            print("cannot read collection input", file=sys.stderr)
            return 2
        report = build_report(
            collection,
            presentmon_path=args.presentmon_csv,
            swapchain=args.swapchain,
            presentmon_start_ms=args.presentmon_start_ms,
            presentmon_start_qpc_us=args.presentmon_start_qpc_us,
            window_start_ms=args.window_start_ms,
            window_end_ms=args.window_end_ms,
        )
        if args.format == "markdown":
            output = render_markdown(report)
        else:
            output = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
        if args.out:
            try:
                _write_text(args.out, output)
            except OSError:
                print("cannot write report output", file=sys.stderr)
                return 2
        else:
            sys.stdout.write(output)
        return 0
    parser.print_help(sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
