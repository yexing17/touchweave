"""Tests for the tracked diagnostics sampler and PresentMon report tool.

All data is synthetic. No GUI, ADB, phone, PresentMon install or network is
touched by these tests.
"""
import csv
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

DESKTOP = Path(__file__).resolve().parent.parent
if str(DESKTOP) not in sys.path:
    sys.path.insert(0, str(DESKTOP))

import diag_report

INSTANCE = {
    "pid": 4321,
    "process_name": "touchweave-m0.exe",
    "started_at_ms": 1_700_000_000_000,
    "start_id": "4321-1700000000000000",
}

SEGMENT_NAMES = [
    "decode_call",
    "decoded_to_publish",
    "publish_to_prepare",
    "prepare_to_paint",
    "publish_to_paint",
    "armed_input_to_control_write",
    "oldest_mapped_message_to_dispatch",
]

WINDOW_QPC_START_US = 1_000_000
WINDOW_QPC_STOP_US = 2_000_000
WINDOW_START_MS = 1_700_000_001_000
WINDOW_END_MS = 1_700_000_002_000


def make_latency():
    segments = {}
    for index, name in enumerate(SEGMENT_NAMES):
        if name == "armed_input_to_control_write":
            segments[name] = {
                "samples": 0,
                "p50_us": None,
                "p95_us": None,
                "max_us": None,
            }
        else:
            value = 100 * (index + 1)
            segments[name] = {
                "samples": index + 1,
                "p50_us": value,
                "p95_us": value * 2,
                "max_us": value * 3,
            }
    return {"window_samples": 240, **segments}


def make_environment(**overrides):
    env = {
        "backend": "vulkan",
        "gpu_class": "discrete_gpu",
        "refresh_hz": 60,
        "window_size": [1110, 680],
        "display_size": [1920, 1080],
        "scale": "1.000",
        "native_scale": "1.000",
        "focused": True,
        "minimized": False,
        "fullscreen": False,
        "remote_session": False,
        "session_class": "local",
    }
    env.update(overrides)
    return env


def make_requested(**overrides):
    requested = {
        "bitrate_mbps": 8,
        "max_size": 0,
        "renderer": "wgpu",
        "backend": "auto",
        "present_mode": "auto_vsync",
        "max_frame_latency": 2,
    }
    requested.update(overrides)
    return requested


def make_status(**overrides):
    data = {
        "state": "preview",
        "offline": True,
        "generation": 2,
        "current_device": {
            "transport_id": "demo",
            "connection": "demo",
            "status": "device",
            "offline": True,
            "selectable": True,
        },
        "bitrate_mbps": 8,
        "max_size": 0,
        "video": {
            "active": True,
            "epoch": 1,
            "width": 960,
            "height": 432,
            "frame_seq": 10,
            "decoded_frames": 10,
            "painted_frames": 9,
            "skipped_frames": 1,
            "paint_independent_of_decode": True,
            "displayed_frame_ready": True,
            "frame_shown": True,
            "frozen": False,
        },
        "input_armed": False,
        "error": None,
        "trace": {},
        "instance": dict(INSTANCE),
        "requested": make_requested(),
        "environment": make_environment(),
        "qpc_us": WINDOW_QPC_START_US,
    }
    data.update(overrides)
    return data


def make_metrics(**overrides):
    data = {
        "state": "preview",
        "generation": 2,
        "session_active": True,
        "video_epoch": 1,
        "decoded_frames": 10,
        "painted_frames": 9,
        "skipped_frames": 1,
        "paint_independent_of_decode": True,
        "displayed_frame_ready": True,
        "input_armed": False,
        "trace_active": False,
        "error": None,
        "latency": make_latency(),
        "instance": dict(INSTANCE),
        "qpc_us": WINDOW_QPC_START_US,
    }
    data.update(overrides)
    return data


def make_trace_start(**overrides):
    data = {
        "active": True,
        "interval_ms": 250,
        "max_samples": 240,
        "started_at_ms": WINDOW_START_MS,
        "sample_count": 1,
        "generation": 2,
        "state": "preview",
        "instance": dict(INSTANCE),
        "started_qpc_us": WINDOW_QPC_START_US,
    }
    data.update(overrides)
    return data


def make_trace_stop(**overrides):
    data = {
        "active": False,
        "stopped_reason": "requested",
        "interval_ms": 250,
        "max_samples": 240,
        "started_at_ms": WINDOW_START_MS,
        "stopped_at_ms": WINDOW_END_MS,
        "duration_ms": 1000,
        "sample_count": 3,
        "latency": make_latency(),
        "samples": [
            {
                "t_ms": 0,
                "generation": 2,
                "state": "preview",
                "video_epoch": 1,
                "decoded_frames": 5,
                "painted_frames": 5,
                "skipped_frames": 0,
                "displayed_frame_ready": True,
                "error": False,
                "instance_id": INSTANCE["start_id"],
                "focused": True,
                "minimized": False,
                "remote_session": False,
            },
            {
                "t_ms": 500,
                "generation": 2,
                "state": "preview",
                "video_epoch": 1,
                "decoded_frames": 8,
                "painted_frames": 7,
                "skipped_frames": 1,
                "displayed_frame_ready": True,
                "error": False,
                "instance_id": INSTANCE["start_id"],
                "focused": True,
                "minimized": False,
                "remote_session": False,
            },
        ],
        "instance": dict(INSTANCE),
        "started_qpc_us": WINDOW_QPC_START_US,
        "stopped_qpc_us": WINDOW_QPC_STOP_US,
    }
    data.update(overrides)
    return data


def make_collection(**overrides):
    collection = {
        "schema": "touchweave.diag.collection.v1",
        "session": "t38-test",
        "generated_at_ms": WINDOW_END_MS,
        "window": {
            "started_at_ms": WINDOW_START_MS,
            "ended_at_ms": WINDOW_END_MS,
            "qpc_started_us": WINDOW_QPC_START_US,
            "qpc_stopped_us": WINDOW_QPC_STOP_US,
        },
        "instance": dict(INSTANCE),
        "instance_consistent": True,
        "status_before": make_status(),
        "status_after": make_status(),
        "metrics_polls": [
            {
                "at_ms": WINDOW_START_MS + 500,
                "ok": True,
                "command": "metrics",
                "data": make_metrics(),
            }
        ],
        "trace": {
            "started": make_trace_start(),
            "stopped": make_trace_stop(),
            "error": None,
        },
        "errors": [],
        "presentmon": {
            "requested": False,
            "state": "not_requested",
            "started_at_ms": None,
            "started_qpc_us": None,
            "exit_code": None,
            "incomplete": False,
        },
    }
    collection.update(overrides)
    return collection


PM_HEADERS = [
    "Application",
    "ProcessID",
    "SwapChainAddress",
    "PresentRuntime",
    "SyncInterval",
    "PresentFlags",
    "AllowsTearing",
    "PresentMode",
    "CPUStartQPCTime",
    "MsBetweenPresents",
    "MsInPresentAPI",
    "MsBetweenDisplayChange",
    "MsUntilDisplayed",
    "MsRenderPresentLatency",
    "DisplayLatency",
    "DisplayedTime",
    "FrameType",
]


def pm_row(
    *,
    application="touchweave-m0.exe",
    pid="4321",
    swapchain="0xAAA",
    runtime="Vulkan",
    present_mode="Hardware: Independent Flip",
    qpc_ms="1100",
    between_presents="16.6",
    in_present_api="1.2",
    between_display_change="16.7",
    until_displayed="8.0",
    render_present_latency="2.5",
    display_latency="20.0",
    displayed_time="16.6",
    **extra,
):
    row = {
        "Application": application,
        "ProcessID": pid,
        "SwapChainAddress": swapchain,
        "PresentRuntime": runtime,
        "SyncInterval": "1",
        "PresentFlags": "0",
        "AllowsTearing": "0",
        "PresentMode": present_mode,
        "CPUStartQPCTime": qpc_ms,
        "MsBetweenPresents": between_presents,
        "MsInPresentAPI": in_present_api,
        "MsBetweenDisplayChange": between_display_change,
        "MsUntilDisplayed": until_displayed,
        "MsRenderPresentLatency": render_present_latency,
        "DisplayLatency": display_latency,
        "DisplayedTime": displayed_time,
        "FrameType": "Application",
    }
    row.update(extra)
    return row


def encode_csv(rows, *, bom=True, headers=None, repeated_header_after=None):
    headers = headers or PM_HEADERS
    buffer = io.StringIO()
    writer = csv.DictWriter(
        buffer, fieldnames=headers, lineterminator="\r\n", extrasaction="ignore"
    )
    writer.writeheader()
    for index, row in enumerate(rows):
        if repeated_header_after is not None and index == repeated_header_after:
            buffer.write("\ufeff" + ",".join(headers) + "\r\n")
        writer.writerow(row)
    data = buffer.getvalue().encode("utf-8")
    if bom:
        data = b"\xef\xbb\xbf" + data
    return data


class PresentMonImportTest(unittest.TestCase):
    def test_filters_actual_gui_process_window_and_reports_segments(self):
        rows = [
            pm_row(),
            pm_row(
                qpc_ms="1200",
                until_displayed="12,5",
                displayed_time="16,7",
                between_display_change="16,6",
                in_present_api="1.0",
                render_present_latency="2.0",
                display_latency="21.0",
                between_presents="16.5",
            ),
            pm_row(
                qpc_ms="1300",
                present_mode="Composed: Flip",
                runtime="Other",
                until_displayed="NA",
                displayed_time="NA",
                between_display_change="",
                in_present_api="0.8",
                render_present_latency="NA",
                display_latency="NA",
                between_presents="50.0",
            ),
            pm_row(
                qpc_ms="1400",
                until_displayed="",
                displayed_time="16.7",
                render_present_latency="3.0",
                display_latency="22.0",
            ),
            pm_row(),  # exact duplicate of the first target row
            pm_row(
                application="TouchWeave-M0-13fa13d-Windows-x64.exe",
                pid="9999",
                qpc_ms="1150",
                until_displayed="99",
            ),
            pm_row(pid="1111", qpc_ms="1150", until_displayed="98"),
            pm_row(application="other.exe", pid="4321", qpc_ms="1150"),
            pm_row(qpc_ms="2500", until_displayed="9.0"),
        ]
        data = encode_csv(rows, bom=True, repeated_header_after=1)

        section = diag_report.analyze_presentmon(
            data,
            target_instance=INSTANCE,
            window={
                "qpc_started_us": WINDOW_QPC_START_US,
                "qpc_stopped_us": WINDOW_QPC_STOP_US,
                "started_at_ms": WINDOW_START_MS,
                "ended_at_ms": WINDOW_END_MS,
            },
        )

        self.assertEqual(section["status"], "measured")
        self.assertEqual(section["rows"]["records"], 10)
        self.assertEqual(section["rows"]["repeated_header"], 1)
        self.assertEqual(section["rows"]["duplicate"], 1)
        self.assertEqual(section["rows"]["other_process"], 2)
        self.assertEqual(section["rows"]["wrong_application"], 1)
        self.assertEqual(section["rows"]["outside_window"], 1)
        self.assertEqual(section["rows"]["matched"], 4)
        self.assertTrue(section["file"]["complete"])
        self.assertEqual(section["file"]["encoding"], "utf-8-sig")

        self.assertEqual(section["window"]["timebase"], "shared_qpc")
        self.assertTrue(section["window"]["applied"])
        self.assertEqual(section["window"]["unit"], "qpc_us")
        self.assertEqual(
            section["window"]["bounds"], [WINDOW_QPC_START_US, WINDOW_QPC_STOP_US]
        )
        self.assertEqual(section["window_selection"]["status"], "single")
        self.assertNotIn("0xAAA", json.dumps(section))

        sections = section["sections"]
        until = sections["submit_to_display_wait"]
        self.assertEqual(until["column"], "MsUntilDisplayed")
        self.assertEqual(until["samples"], 2)
        self.assertEqual(until["p50_ms"], 8.0)
        self.assertEqual(until["p95_ms"], 12.5)
        self.assertEqual(until["max_ms"], 12.5)
        self.assertEqual(until["min_ms"], 8.0)
        self.assertEqual(until["missing"]["not_displayed"], 1)
        self.assertEqual(until["missing"]["empty"], 1)
        self.assertEqual(until["missing_total"], 2)

        displayed = sections["display_duration"]
        self.assertEqual(displayed["column"], "DisplayedTime")
        self.assertEqual(displayed["samples"], 3)
        self.assertEqual(displayed["p50_ms"], 16.7)
        self.assertEqual(displayed["p95_ms"], 16.7)
        self.assertEqual(displayed["max_ms"], 16.7)
        self.assertEqual(displayed["missing"]["not_displayed"], 1)

        interval = sections["display_change_interval"]
        self.assertEqual(interval["column"], "MsBetweenDisplayChange")
        self.assertEqual(interval["samples"], 3)
        self.assertEqual(interval["p50_ms"], 16.7)
        self.assertEqual(interval["missing"]["not_displayed"], 1)

        render = sections["gpu_completion_wait"]
        self.assertEqual(render["column"], "MsRenderPresentLatency")
        self.assertEqual(render["samples"], 3)
        self.assertEqual(render["missing"]["not_displayed"], 1)

        undisplayed = sections["undisplayed"]
        self.assertEqual(undisplayed["status"], "measured")
        self.assertEqual(undisplayed["rows"], 1)
        self.assertEqual(undisplayed["denominator_rows"], 4)
        self.assertEqual(undisplayed["ratio"], 0.25)

        modes = sections["present_mode"]
        self.assertEqual(modes["status"], "measured")
        self.assertEqual(modes["counts"]["Hardware: Independent Flip"], 3)
        self.assertEqual(modes["counts"]["Composed: Flip"], 1)
        runtimes = sections["present_runtime"]
        self.assertEqual(runtimes["counts"]["Vulkan"], 3)
        self.assertEqual(runtimes["counts"]["Other"], 1)

    def test_missing_columns_header_only_and_skewed_rows_are_explicit(self):
        headers = [c for c in PM_HEADERS if c != "MsUntilDisplayed"]
        row = pm_row()
        row.pop("MsUntilDisplayed")
        section = diag_report.analyze_presentmon(
            encode_csv([row], headers=headers),
            target_instance=INSTANCE,
            window={
                "qpc_started_us": WINDOW_QPC_START_US,
                "qpc_stopped_us": WINDOW_QPC_STOP_US,
            },
        )
        self.assertEqual(section["status"], "partial")
        self.assertEqual(
            section["sections"]["submit_to_display_wait"]["status"], "not_measured"
        )
        self.assertEqual(
            section["sections"]["submit_to_display_wait"]["reason"],
            "missing_column:MsUntilDisplayed",
        )
        self.assertEqual(
            section["sections"]["display_duration"]["status"], "measured"
        )

        empty = diag_report.analyze_presentmon(
            encode_csv([]),
            target_instance=INSTANCE,
            window={
                "qpc_started_us": WINDOW_QPC_START_US,
                "qpc_stopped_us": WINDOW_QPC_STOP_US,
            },
        )
        self.assertEqual(empty["status"], "not_measured")
        self.assertEqual(empty["rows"]["matched"], 0)

        skewed_rows = [
            pm_row(qpc_ms="9000"),
            pm_row(qpc_ms="1100"),
            pm_row(qpc_ms="1050"),
        ]
        out_of_window = diag_report.analyze_presentmon(
            encode_csv(skewed_rows),
            target_instance=INSTANCE,
            window={
                "qpc_started_us": WINDOW_QPC_START_US,
                "qpc_stopped_us": WINDOW_QPC_STOP_US,
            },
        )
        self.assertEqual(out_of_window["rows"]["outside_window"], 1)
        self.assertEqual(out_of_window["rows"]["matched"], 1)
        self.assertEqual(out_of_window["window"]["non_monotonic_rows"], 1)
        self.assertTrue(out_of_window["window"]["applied"])
        self.assertEqual(
            out_of_window["sections"]["submit_to_display_wait"]["samples"], 1
        )
        self.assertEqual(
            out_of_window["sections"]["submit_to_display_wait"]["max_ms"], 8.0
        )

        all_skewed = diag_report.analyze_presentmon(
            encode_csv([pm_row(qpc_ms="9000"), pm_row(qpc_ms="9500")]),
            target_instance=INSTANCE,
            window={
                "qpc_started_us": WINDOW_QPC_START_US,
                "qpc_stopped_us": WINDOW_QPC_STOP_US,
            },
        )
        self.assertEqual(all_skewed["status"], "not_measured")
        self.assertEqual(all_skewed["reason"], "no_rows_in_window")
        self.assertEqual(all_skewed["rows"]["outside_window"], 2)


class ReportTest(unittest.TestCase):
    def _csv(self):
        rows = [
            pm_row(qpc_ms="1100"),
            pm_row(
                qpc_ms="1200",
                until_displayed="12,5",
                displayed_time="16,7",
                between_display_change="16,6",
            ),
            pm_row(
                qpc_ms="1300",
                until_displayed="NA",
                displayed_time="NA",
                between_display_change="",
            ),
        ]
        return encode_csv(rows, bom=True)

    def test_builds_segmented_report_aggregate_only_without_private_fields(self):
        collection = make_collection()
        report = diag_report.build_report(
            collection, presentmon_csv=self._csv()
        )
        self.assertEqual(report["schema"], "touchweave.diag.report.v1")
        self.assertEqual(report["session"], "t38-test")
        self.assertEqual(report["instance"]["pid"], 4321)
        self.assertEqual(report["instance"]["start_id"], INSTANCE["start_id"])
        self.assertEqual(report["generation"], 2)
        self.assertTrue(report["instance_tracking"]["consistent"])
        self.assertEqual(
            report["requested"]["max_frame_latency"], 2
        )
        self.assertEqual(report["requested"]["renderer"], "wgpu")
        self.assertEqual(report["environment"]["backend"], "vulkan")
        self.assertEqual(report["environment"]["refresh_hz"], 60)
        self.assertEqual(report["environment"]["session_class"], "local")
        self.assertEqual(
            report["observation_window"]["qpc_started_us"], WINDOW_QPC_START_US
        )
        self.assertEqual(
            report["observation_window"]["qpc_stopped_us"], WINDOW_QPC_STOP_US
        )

        program = report["program"]
        self.assertEqual(program["status"], "measured")
        self.assertEqual(program["latency_source"], "trace_window")
        segments = program["segments"]
        for name in SEGMENT_NAMES:
            self.assertIn(name, segments)
        paint = segments["publish_to_paint"]
        self.assertEqual(paint["samples"], 5)
        self.assertEqual(paint["p50_us"], 500)
        self.assertEqual(paint["status"], "measured")
        input_segment = segments["armed_input_to_control_write"]
        self.assertEqual(input_segment["status"], "not_measured")
        self.assertEqual(input_segment["missing_reason"], "no_samples_in_window")
        self.assertFalse(program["evidence"]["physical_display"])
        self.assertEqual(program["evidence"]["layer"], "program_callback")

        presentmon = report["presentmon"]
        self.assertEqual(presentmon["status"], "measured")
        self.assertEqual(presentmon["rows"]["matched"], 3)
        self.assertEqual(
            presentmon["sections"]["submit_to_display_wait"]["samples"], 2
        )
        self.assertEqual(
            presentmon["sections"]["undisplayed"]["rows"], 1
        )
        self.assertEqual(presentmon["window"]["timebase"], "shared_qpc")

        correlation = report["correlation"]
        self.assertEqual(correlation["mode"], "aggregate_same_window_only")
        self.assertIs(correlation["per_frame_pairing"], False)
        self.assertEqual(correlation["paired_samples"], 0)
        self.assertIs(correlation["same_window_aggregate"], True)
        self.assertIsNone(correlation["reason"])
        self.assertTrue(correlation["conditions_for_frame_attribution"])

        layers = report["layers"]
        self.assertTrue(layers["program_paint_callback"]["measured"])
        self.assertTrue(layers["system_reported_display"]["measured"])
        self.assertFalse(layers["physical_display"]["measured"])
        self.assertFalse(report["physical_display"]["measured"])

        text = json.dumps(report, sort_keys=True)
        self.assertNotIn("0xAAA", text)
        self.assertNotIn("C:\\", text)
        self.assertNotIn("/tmp/", text)
        markdown = diag_report.render_markdown(report)
        self.assertIn("touchweave.diag.report.v1", markdown)
        self.assertIn("aggregate_same_window_only", markdown)
        self.assertIn("not_measured", markdown)
        self.assertIn("physical", markdown.lower())

    def test_unknown_environment_and_missing_program_are_explicit(self):
        collection = make_collection()
        collection["status_before"] = make_status(
            environment={"backend": "unknown", "refresh_hz": "unknown"}
        )
        collection["status_after"] = collection["status_before"]
        collection.pop("metrics_polls")
        collection.pop("trace")
        report = diag_report.build_report(collection)
        env = report["environment"]
        for key in diag_report.ENVIRONMENT_KEYS:
            self.assertIn(key, env)
        self.assertEqual(env["backend"], "unknown")
        self.assertEqual(env["refresh_hz"], "unknown")
        self.assertEqual(env["gpu_class"], "unknown")
        self.assertEqual(env["window_size"], "unknown")
        self.assertEqual(env["session_class"], "unknown")
        self.assertEqual(report["program"]["status"], "not_measured")
        self.assertEqual(
            report["program"]["segments"]["publish_to_paint"]["status"],
            "not_measured",
        )
        self.assertEqual(report["presentmon"]["status"], "not_measured")
        self.assertEqual(report["presentmon"]["reason"], "not_requested")
        self.assertFalse(report["correlation"]["same_window_aggregate"])
        self.assertEqual(report["correlation"]["reason"], "presentmon_not_measured")

    def test_refuses_attribution_on_instance_generation_timebase_and_swapchain(self):
        # Instance/startup identity changed between observations.
        collection = make_collection()
        changed = dict(INSTANCE, pid=5555, start_id="5555-1700000000999999")
        collection["status_after"] = make_status(instance=changed)
        report = diag_report.build_report(collection)
        self.assertFalse(report["instance_tracking"]["consistent"])
        self.assertFalse(report["correlation"]["same_window_aggregate"])
        self.assertEqual(report["correlation"]["reason"], "instance_mismatch")

        # Generation changed in the timeline.
        collection = make_collection()
        bad_sample = dict(collection["trace"]["stopped"]["samples"][1], generation=3)
        collection["trace"]["stopped"]["samples"][1] = bad_sample
        report = diag_report.build_report(collection, presentmon_csv=self._csv())
        self.assertFalse(report["instance_tracking"]["generation_consistent"])
        self.assertFalse(report["correlation"]["same_window_aggregate"])
        self.assertEqual(report["correlation"]["reason"], "generation_changed")

        # Relative-time CSV without a trusted capture start anchor.
        relative_headers = PM_HEADERS[:]
        relative_headers[relative_headers.index("CPUStartQPCTime")] = "CPUStartTime"
        relative_rows = []
        for relative_ms in ("100", "500"):
            row = pm_row()
            row.pop("CPUStartQPCTime")
            row["CPUStartTime"] = relative_ms
            relative_rows.append(row)
        relative_csv = encode_csv(
            relative_rows, headers=relative_headers, bom=True
        )
        collection = make_collection()
        report = diag_report.build_report(collection, presentmon_csv=relative_csv)
        self.assertEqual(report["presentmon"]["window"]["timebase"], "unknown")
        self.assertFalse(report["presentmon"]["window"]["applied"])
        self.assertFalse(report["correlation"]["same_window_aggregate"])
        self.assertEqual(report["correlation"]["reason"], "timebase_unknown")

        # Multiple swap chains are ambiguous without an explicit selector.
        rows = [
            pm_row(swapchain="0xAAA", qpc_ms="1100"),
            pm_row(swapchain="0xBBB", qpc_ms="1200"),
        ]
        multi_csv = encode_csv(rows, bom=True)
        collection = make_collection()
        report = diag_report.build_report(collection, presentmon_csv=multi_csv)
        self.assertEqual(report["presentmon"]["status"], "not_measured")
        self.assertEqual(report["presentmon"]["reason"], "ambiguous_swapchain")
        self.assertEqual(
            report["presentmon"]["window_selection"]["status"], "ambiguous"
        )
        self.assertNotIn("0xAAA", json.dumps(report))
        self.assertNotIn("0xBBB", json.dumps(report))
        selected = diag_report.build_report(
            collection, presentmon_csv=multi_csv, swapchain="0xBBB"
        )
        self.assertEqual(selected["presentmon"]["status"], "measured")
        self.assertEqual(selected["presentmon"]["rows"]["matched"], 1)
        self.assertNotIn("0xBBB", json.dumps(selected))

        # Relative CSV with a trusted capture anchor and window is usable.
        relative_headers = PM_HEADERS[:]
        relative_headers[relative_headers.index("CPUStartQPCTime")] = "CPUStartTime"
        relative_rows = []
        for relative_ms, until in [("100", "8.0"), ("500", "9.0")]:
            row = pm_row(until_displayed=until)
            row.pop("CPUStartQPCTime")
            row["CPUStartTime"] = relative_ms
            relative_rows.append(row)
        relative_csv = encode_csv(
            relative_rows, headers=relative_headers, bom=True
        )
        collection = make_collection()
        report = diag_report.build_report(
            collection,
            presentmon_csv=relative_csv,
            presentmon_start_qpc_us=WINDOW_QPC_START_US,
        )
        self.assertEqual(
            report["presentmon"]["window"]["timebase"],
            "relative_to_capture_start",
        )
        self.assertTrue(report["presentmon"]["window"]["applied"])
        self.assertEqual(report["presentmon"]["rows"]["matched"], 2)
        self.assertTrue(report["correlation"]["same_window_aggregate"])

    def test_public_report_sanitizes_whitelisted_values_and_keeps_safe_future_tokens(self):
        collection = make_collection()
        status = make_status()
        status["environment"] = make_environment(
            backend="C:\\Users\\private_user\\PRIVATE_ENV",
            gpu_class="PRIVATE_GPU_CLASS",
            refresh_hz="PRIVATE_REFRESH",
            window_size=["PRIVATE", 680],
            display_size=[1920, "PRIVATE"],
            scale="C:\\PRIVATE\\SCALE",
            native_scale="PRIVATE_SCALE",
            focused="PRIVATE_FOCUS",
            minimized=0,
            fullscreen="yes",
            remote_session="no",
            session_class="PRIVATE SESSION CLASS",
        )
        status["requested"] = make_requested(
            bitrate_mbps="PRIVATE_BITRATE",
            max_size="PRIVATE_SIZE",
            renderer="PRIVATE_RENDERER",
            backend="C:\\PRIVATE\\BACKEND",
            present_mode="PRIVATE MODE",
            max_frame_latency="PRIVATE_LATENCY",
            max_frame_latency_source="PRIVATE_SOURCE",
        )
        collection["session"] = "PRIVATE SESSION/path"
        bad_instance = {
            "pid": 4321,
            "process_name": "C:\\Users\\private_user\\secret\\touchweave-m0.exe",
            "started_at_ms": "PRIVATE_START",
            "start_id": "PRIVATE-START-ID",
            "private_cwd": "PRIVATE_CWD",
        }
        status["instance"] = bad_instance
        collection["status_before"] = status
        collection["status_after"] = status
        collection["metrics_polls"][0]["data"]["instance"] = bad_instance
        collection["trace"]["started"]["instance"] = bad_instance
        collection["trace"]["stopped"]["instance"] = bad_instance
        collection["instance"] = bad_instance
        collection["metrics_polls"][0]["data"]["state"] = "PRIVATE_STATE"
        collection["trace"]["stopped"]["stopped_reason"] = "PRIVATE_REASON"
        report = diag_report.build_report(collection)
        text = json.dumps(report) + diag_report.render_markdown(report)
        for marker in (
            "private_user",
            "PRIVATE_ENV",
            "PRIVATE_GPU_CLASS",
            "PRIVATE_REFRESH",
            "PRIVATE_SIZE",
            "PRIVATE_RENDERER",
            "PRIVATE_LATENCY",
            "PRIVATE_SOURCE",
            "PRIVATE_START",
            "PRIVATE-START-ID",
            "PRIVATE_CWD",
            "PRIVATE_STATE",
            "PRIVATE_REASON",
            "PRIVATE SESSION",
        ):
            self.assertNotIn(marker, text)
        self.assertEqual(report["session"], "unknown")
        self.assertEqual(
            report["instance"],
            {
                "pid": 4321,
                "process_name": "touchweave-m0.exe",
                "started_at_ms": "unknown",
                "start_id": "unknown",
            },
        )
        env = report["environment"]
        for key in diag_report.ENVIRONMENT_KEYS:
            if key not in ("window_size", "display_size"):
                self.assertEqual(env[key], "unknown", key)
        self.assertEqual(env["window_size"], "unknown")
        self.assertEqual(env["display_size"], "unknown")
        requested = report["requested"]
        for key in diag_report.REQUESTED_KEYS:
            self.assertEqual(requested[key], "unknown", key)
        self.assertEqual(report["program"]["counters"]["state"], "unknown")
        self.assertEqual(report["program"]["trace"]["stopped_reason"], "unknown")

        future = make_collection()
        future_status = make_status()
        future_status["environment"] = make_environment(
            backend="webgpu_next",
            gpu_class="npu",
            session_class="remote_locked",
        )
        future_status["requested"] = make_requested(
            renderer="wgpu_next", present_mode="auto_no_vsync"
        )
        future_status["instance"] = dict(
            INSTANCE,
            process_name="C:\\Program Files\\TouchWeave\\touchweave-m0-v2.exe",
        )
        future["status_before"] = future_status
        future["status_after"] = future_status
        future["instance"] = future_status["instance"]
        future["metrics_polls"][0]["data"]["instance"] = future_status["instance"]
        future["trace"]["started"]["instance"] = future_status["instance"]
        future["trace"]["stopped"]["instance"] = future_status["instance"]
        future["trace"]["stopped"]["stopped_reason"] = "session_lost"
        future["status_before"]["video"]["state"] = "preview"
        report = diag_report.build_report(future)
        self.assertEqual(report["environment"]["backend"], "webgpu_next")
        self.assertEqual(report["environment"]["gpu_class"], "npu")
        self.assertEqual(report["environment"]["session_class"], "remote_locked")
        self.assertEqual(report["requested"]["renderer"], "wgpu_next")
        self.assertEqual(report["requested"]["present_mode"], "auto_no_vsync")
        self.assertEqual(
            report["instance"]["process_name"], "touchweave-m0-v2.exe"
        )
        self.assertEqual(report["program"]["trace"]["stopped_reason"], "session_lost")

    def test_presentmon_raw_cells_and_unknown_enum_markers_never_echo(self):
        rows = [
            pm_row(
                application="C:\\Users\\private_user\\Secret\\touchweave-m0.exe",
                swapchain="0xPRIVATEADDR",
                present_mode="PRIVATE_MODE",
                runtime="PRIVATE_RUNTIME",
                qpc_ms="1100",
                until_displayed="8.0",
            ),
            pm_row(
                qpc_ms="1200",
                until_displayed="9.0",
                swapchain="0xPRIVATEADDR",
                present_mode="PRIVATE_MODE",
                runtime="PRIVATE_RUNTIME",
            ),
        ]
        report = diag_report.build_report(
            make_collection(), presentmon_csv=encode_csv(rows)
        )
        text = json.dumps(report) + diag_report.render_markdown(report)
        for marker in (
            "private_user",
            "0xPRIVATEADDR",
            "PRIVATE_MODE",
            "PRIVATE_RUNTIME",
        ):
            self.assertNotIn(marker, text)
        self.assertEqual(
            report["presentmon"]["sections"]["present_mode"]["counts"],
            {"other": 2},
        )
        self.assertEqual(
            report["presentmon"]["sections"]["present_runtime"]["counts"],
            {"Other": 2},
        )

    def test_trace_limit_early_stop_and_recent_metrics_do_not_claim_full_run(self):
        collection = make_collection()
        stopped = collection["trace"]["stopped"]
        stopped["stopped_reason"] = "limit_reached"
        stopped["sample_count"] = 240
        stopped["duration_ms"] = 60000
        stopped["stopped_at_ms"] = WINDOW_START_MS + 60000
        stopped["stopped_qpc_us"] = WINDOW_QPC_START_US + 60000000
        stopped["latency"] = make_latency_with(240)
        collection["window"]["ended_at_ms"] = WINDOW_START_MS + 60000
        collection["window"]["qpc_stopped_us"] = WINDOW_QPC_START_US + 60000000
        collection["metrics_polls"].append(
            {
                "at_ms": WINDOW_START_MS + 90000,
                "ok": True,
                "command": "metrics",
                "data": make_metrics(latency=make_latency_with(240, value=900)),
            }
        )
        report = diag_report.build_report(collection)
        self.assertEqual(report["observation_window"]["duration_ms"], 60000)
        self.assertEqual(report["program"]["latency_source"], "trace_window")
        self.assertEqual(report["program"]["latency_window_samples"], 240)
        bounds = report["program"]["sampling_bounds"]
        self.assertEqual(bounds["scope"], "trace_window")
        self.assertEqual(bounds["max_samples_per_segment"], 240)
        self.assertFalse(bounds["drops_tracked"])
        self.assertFalse(bounds["cross_window_p95_averaged"])
        self.assertFalse(bounds["long_run_aggregate"])
        markdown = diag_report.render_markdown(report)
        self.assertIn("sampling_bounds", markdown)
        self.assertIn("never averaged", markdown)

        recent = make_collection()
        recent.pop("trace")
        recent["metrics_polls"] = [
            {
                "at_ms": WINDOW_START_MS + 500,
                "ok": True,
                "command": "metrics",
                "data": make_metrics(latency=make_latency_with(240)),
            }
        ]
        recent_report = diag_report.build_report(recent)
        self.assertEqual(
            recent_report["program"]["latency_source"], "recent_metrics"
        )
        bounds = recent_report["program"]["sampling_bounds"]
        self.assertEqual(bounds["scope"], "recent_session_ring")
        self.assertFalse(bounds["long_run_aggregate"])
        self.assertFalse(bounds["cross_window_p95_averaged"])
        self.assertIn(
            "recent", " ".join(recent_report["limitations"]).lower()
        )

        early = make_collection()
        stopped = early["trace"]["stopped"]
        stopped["stopped_reason"] = "requested"
        stopped["sample_count"] = 2
        stopped["duration_ms"] = 500
        stopped["stopped_at_ms"] = WINDOW_START_MS + 500
        stopped["latency"] = make_latency_with(2)
        early["window"]["ended_at_ms"] = WINDOW_START_MS + 500
        early_report = diag_report.build_report(early)
        self.assertEqual(early_report["observation_window"]["duration_ms"], 500)
        self.assertEqual(
            early_report["program"]["latency_source"], "trace_window"
        )
        self.assertEqual(
            early_report["program"]["sampling_bounds"]["scope"], "trace_window"
        )
        self.assertEqual(
            early_report["program"]["segments"]["decode_call"]["samples"], 2
        )

    def test_old_cli_json_fixture_keeps_old_fields_and_marks_missing_explicit(self):
        # Direct report from the legacy envelopes written by an older --cli.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            paths = {}
            for name, value in [
                ("status", make_old_status()),
                ("metrics", make_old_metrics()),
                ("trace", make_old_trace_stop()),
            ]:
                paths[name] = root / (name + ".json")
                paths[name].write_text(
                    json.dumps(envelope(name if name != "trace" else "trace-stop", value)),
                    encoding="utf-8",
                )
            out = root / "report.json"
            code = diag_report.main(
                [
                    "report",
                    "--status",
                    str(paths["status"]),
                    "--metrics",
                    str(paths["metrics"]),
                    "--trace-stop",
                    str(paths["trace"]),
                    "--out",
                    str(out),
                ]
            )
            self.assertEqual(code, 0)
            report = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(report["instance"]["pid"], "unknown")
            self.assertEqual(report["environment"]["backend"], "unknown")
            self.assertEqual(report["requested"]["bitrate_mbps"], 8)
            self.assertEqual(report["requested"]["max_size"], 0)
            self.assertEqual(report["requested"]["renderer"], "unknown")
            self.assertEqual(report["generation"], 2)
            self.assertEqual(report["program"]["status"], "measured")
            self.assertEqual(report["program"]["latency_source"], "trace_window")
            self.assertFalse(report["instance_tracking"]["consistent"])
            self.assertEqual(
                report["instance_tracking"]["reason"], "instance_missing"
            )
            self.assertEqual(
                report["program"]["segments"]["publish_to_paint"]["samples"], 5
            )
            self.assertEqual(report["observation_window"]["duration_ms"], 1000)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            clock = FakeClock()
            runner = OldFakeRunner()
            collection = diag_report.collect(
                "TouchWeave-M0-test.exe",
                session="oldcli",
                attach=True,
                duration=0.2,
                poll_interval=0.1,
                wait_ready=1.0,
                startup_timeout=1.0,
                out_path=root / "collection.json",
                report_out=root / "report.json",
                runner=runner,
                sleep=clock.sleep,
                clock=clock.monotonic,
                wall_ms=lambda: WINDOW_START_MS
                + int((clock.t - 1000.0) * 1000),
            )
            self.assertTrue(collection["endpoint_reachable"])
            self.assertNotIn("future_field", collection["status_before"])
            self.assertNotIn("future_trace_field", collection["trace"]["stopped"])
            written = json.loads(
                (root / "collection.json").read_text(encoding="utf-8")
            )
            self.assertEqual(written["status_before"]["state"], "preview")
            self.assertEqual(
                written["status_before"]["video"]["decoded_frames"], 10
            )
            report = json.loads(
                (root / "report.json").read_text(encoding="utf-8")
            )
            self.assertEqual(report["schema"], "touchweave.diag.report.v1")
            self.assertEqual(report["instance"]["pid"], "unknown")
            self.assertEqual(report["requested"]["bitrate_mbps"], 8)
            self.assertEqual(report["program"]["status"], "measured")
            for forbidden in ("select", "capture", "stop", "back", "close"):
                self.assertNotIn(forbidden, runner.calls)

    def test_missing_tool_permission_and_incomplete_csv_are_not_fatal(self):
        collection = make_collection()
        for state, reason in [
            ("missing", "tool_missing"),
            ("permission_denied", "tool_permission_denied"),
        ]:
            c = make_collection(
                presentmon={
                    "requested": True,
                    "state": state,
                    "started_at_ms": None,
                    "started_qpc_us": None,
                    "exit_code": None,
                    "incomplete": False,
                }
            )
            report = diag_report.build_report(c)
            self.assertEqual(report["presentmon"]["status"], "not_measured")
            self.assertEqual(report["presentmon"]["reason"], reason)
            self.assertEqual(report["program"]["status"], "measured")
            self.assertFalse(report["correlation"]["same_window_aggregate"])

        with tempfile.TemporaryDirectory() as directory:
            missing_path = Path(directory) / "missing.csv"
            report = diag_report.build_report(
                collection, presentmon_path=missing_path
            )
            self.assertEqual(report["presentmon"]["reason"], "file_missing")
            self.assertEqual(report["program"]["status"], "measured")

        with mock.patch("builtins.open", side_effect=PermissionError("denied")):
            report = diag_report.build_report(
                collection, presentmon_path="ignored.csv"
            )
            self.assertEqual(report["presentmon"]["reason"], "permission_denied")

        # Incomplete CSV: malformed trailing row plus reported capture disconnect.
        text = encode_csv([pm_row(qpc_ms="1100")], bom=True).decode("utf-8-sig")
        broken = ("\ufeff" + text + "touchweave-m0.exe,4321,broken\r\n").encode("utf-8")
        c = make_collection(
            presentmon={
                "requested": True,
                "state": "incomplete",
                "started_at_ms": WINDOW_START_MS,
                "started_qpc_us": WINDOW_QPC_START_US,
                "exit_code": 3,
                "incomplete": True,
            }
        )
        report = diag_report.build_report(c, presentmon_csv=broken)
        self.assertEqual(report["presentmon"]["status"], "partial")
        self.assertIn(
            report["presentmon"]["reason"],
            ("incomplete_csv", "malformed_rows"),
        )
        self.assertEqual(report["presentmon"]["rows"]["matched"], 1)
        self.assertEqual(report["presentmon"]["rows"]["malformed"], 1)
        self.assertFalse(report["presentmon"]["file"]["complete"])
        self.assertEqual(
            report["presentmon"]["sections"]["submit_to_display_wait"]["samples"], 1
        )
        self.assertFalse(report["correlation"]["same_window_aggregate"])

        # Negative/anomalous values are preserved and excluded from percentiles.
        anomaly_csv = encode_csv(
            [
                pm_row(qpc_ms="1100", until_displayed="-3.5"),
                pm_row(qpc_ms="1200", until_displayed="8.0"),
            ],
            bom=True,
        )
        report = diag_report.build_report(collection, presentmon_csv=anomaly_csv)
        self.assertEqual(report["presentmon"]["status"], "partial")
        self.assertEqual(
            report["presentmon"]["sections"]["submit_to_display_wait"]["samples"], 1
        )
        self.assertEqual(
            report["presentmon"]["sections"]["submit_to_display_wait"]["missing"]["negative"],
            1,
        )
        anomalies = report["presentmon"]["sections"]["anomalies"]
        self.assertEqual(anomalies["count"], 1)
        self.assertEqual(anomalies["items"][0]["value"], -3.5)

        # CLI report entry point exits 0 for missing/unreadable PresentMon data.
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            collection_path = directory / "collection.json"
            collection_path.write_text(json.dumps(collection), encoding="utf-8")
            out_path = directory / "report.json"
            code = diag_report.main(
                [
                    "report",
                    "--collection",
                    str(collection_path),
                    "--presentmon-csv",
                    str(directory / "absent.csv"),
                    "--out",
                    str(out_path),
                ]
            )
            self.assertEqual(code, 0)
            written = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(written["schema"], "touchweave.diag.report.v1")
            self.assertEqual(written["presentmon"]["reason"], "file_missing")


def make_latency_with(samples, *, value=100):
    latency = {"window_samples": 240}
    for index, name in enumerate(SEGMENT_NAMES):
        if samples <= 0:
            latency[name] = {
                "samples": 0,
                "p50_us": None,
                "p95_us": None,
                "max_us": None,
            }
        else:
            base = value * (index + 1)
            latency[name] = {
                "samples": samples,
                "p50_us": base,
                "p95_us": base * 2,
                "max_us": base * 3,
            }
    return latency


def make_old_status():
    """Pre-instance/environment CLI status fixture (old --cli JSON)."""
    data = make_status()
    for key in ("instance", "requested", "environment", "qpc_us"):
        data.pop(key, None)
    data["future_field"] = "ignored-by-consumers"
    return data


def make_old_metrics():
    data = make_metrics()
    for key in ("instance", "qpc_us"):
        data.pop(key, None)
    data["latency"]["future_metric"] = {"samples": 1}
    return data


def make_old_trace_start():
    data = make_trace_start()
    for key in ("instance", "started_qpc_us"):
        data.pop(key, None)
    return data


def make_old_trace_stop():
    data = make_trace_stop()
    for key in ("instance", "started_qpc_us", "stopped_qpc_us", "stopped_at_ms"):
        data.pop(key, None)
    for sample in data["samples"]:
        for key in (
            "instance_id",
            "focused",
            "minimized",
            "remote_session",
        ):
            sample.pop(key, None)
    data["future_trace_field"] = {"raw": "ignored"}
    return data


class OldFakeRunner:
    def __init__(self):
        self.calls = []

    def __call__(self, session, command, args, timeout_ms):
        self.calls.append(command)
        if command == "status":
            return envelope(command, make_old_status(), session)
        if command == "metrics":
            return envelope(command, make_old_metrics(), session)
        if command == "trace-start":
            return envelope(command, make_old_trace_start(), session)
        if command == "trace-stop":
            return envelope(command, make_old_trace_stop(), session)
        raise AssertionError("unexpected CLI command %s" % command)


class FakeClock:
    def __init__(self, start=1000.0):
        self.t = start

    def monotonic(self):
        return self.t

    def sleep(self, seconds):
        self.t += max(0.0, float(seconds))


def envelope(command, data, session="sess"):
    return {
        "schema": "touchweave.diag.v1",
        "ok": True,
        "command": command,
        "session": session,
        "data": data,
        "error": None,
    }


def error_envelope(command, code, session="sess"):
    return {
        "schema": "touchweave.diag.v1",
        "ok": False,
        "command": command,
        "session": session,
        "data": None,
        "error": {"code": code, "message": "ignored private detail"},
    }


class FakeRunner:
    def __init__(self, *, fail_metrics=None, trace_start_error=None, change_instance=None):
        self.calls = []
        self.fail_metrics = fail_metrics or {}
        self.trace_start_error = trace_start_error
        self.change_instance = change_instance
        self.metrics_count = 0

    def __call__(self, session, command, args, timeout_ms):
        self.calls.append(command)
        if command == "status":
            data = make_status()
            if self.change_instance and self.metrics_count >= 1:
                changed = dict(INSTANCE, pid=5555, start_id="5555-1700000000999999")
                data = make_status(instance=changed)
            return envelope(command, data, session)
        if command == "metrics":
            self.metrics_count += 1
            if self.metrics_count in self.fail_metrics:
                return error_envelope(command, self.fail_metrics[self.metrics_count], session)
            data = make_metrics()
            if self.change_instance and self.metrics_count >= 2:
                changed = dict(INSTANCE, pid=5555, start_id="5555-1700000000999999")
                data = make_metrics(instance=changed)
            return envelope(command, data, session)
        if command == "trace-start":
            if self.trace_start_error:
                return error_envelope(command, self.trace_start_error, session)
            return envelope(command, make_trace_start(), session)
        if command == "trace-stop":
            return envelope(command, make_trace_stop(), session)
        raise AssertionError("unexpected CLI command %s" % command)


class FakeProcess:
    def __init__(self, argv, write_csv=None, exit_code=0):
        self.argv = list(argv)
        self.exit_code = exit_code
        self.terminated = False
        self.killed = False
        self.write_csv = write_csv

    def wait(self, timeout=None):
        if "--output_file" in self.argv:
            target = Path(self.argv[self.argv.index("--output_file") + 1])
            if self.write_csv is not None:
                target.write_bytes(self.write_csv)
        return self.exit_code

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.killed = True


class SamplerTest(unittest.TestCase):
    def test_launches_once_samples_in_background_and_exports_collection_and_report(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            out = root / "collection.json"
            report_out = root / "report.json"
            clock = FakeClock()
            runner = FakeRunner()
            launched = []

            def fake_popen(argv, **kwargs):
                launched.append((list(argv), kwargs))
                return FakeProcess(argv)

            collection = diag_report.collect(
                "TouchWeave-M0-test.exe",
                session="sess",
                offline=True,
                duration=0.3,
                poll_interval=0.1,
                wait_ready=1.0,
                startup_timeout=1.0,
                presentmon_exe=str(root / "missing-PresentMon.exe"),
                out_path=out,
                report_out=report_out,
                runner=runner,
                popen=fake_popen,
                sleep=clock.sleep,
                clock=clock.monotonic,
                wall_ms=lambda: WINDOW_START_MS + int((clock.t - 1000.0) * 1000),
            )
            self.assertEqual(len(launched), 1)
            argv, kwargs = launched[0]
            self.assertEqual(
                argv, ["TouchWeave-M0-test.exe", "--diagnostics", "sess", "--offline"]
            )
            self.assertNotIn("shell", kwargs)
            for forbidden in ("select", "capture", "stop", "back", "close"):
                self.assertNotIn(forbidden, runner.calls)
            self.assertIn("trace-start", runner.calls)
            self.assertIn("trace-stop", runner.calls)
            self.assertGreaterEqual(runner.calls.count("metrics"), 2)
            self.assertGreaterEqual(runner.calls.count("status"), 2)

            self.assertEqual(collection["schema"], "touchweave.diag.collection.v1")
            self.assertTrue(collection["endpoint_reachable"])
            self.assertEqual(collection["instance"]["pid"], 4321)
            self.assertTrue(collection["instance_consistent"])
            self.assertEqual(collection["trace"]["started"]["state"], "preview")
            self.assertEqual(collection["trace"]["stopped"]["sample_count"], 3)
            self.assertEqual(
                collection["window"]["qpc_started_us"], WINDOW_QPC_START_US
            )
            self.assertEqual(
                collection["window"]["qpc_stopped_us"], WINDOW_QPC_STOP_US
            )
            self.assertEqual(collection["presentmon"]["state"], "missing")
            self.assertGreaterEqual(len(collection["metrics_polls"]), 2)
            self.assertTrue(all(p["data"] is not None for p in collection["metrics_polls"]))

            text = out.read_text(encoding="utf-8")
            self.assertNotIn(str(root), text)
            self.assertNotIn("missing-PresentMon", text)
            written = json.loads(text)
            self.assertEqual(written["schema"], "touchweave.diag.collection.v1")
            report = json.loads(report_out.read_text(encoding="utf-8"))
            self.assertEqual(report["schema"], "touchweave.diag.report.v1")
            self.assertEqual(report["program"]["status"], "measured")
            self.assertEqual(report["presentmon"]["status"], "not_measured")
            self.assertEqual(report["presentmon"]["reason"], "tool_missing")
            self.assertFalse(report["correlation"]["same_window_aggregate"])
            report_text = report_out.read_text(encoding="utf-8")
            self.assertNotIn(str(root), report_text)
            self.assertNotIn("missing-PresentMon", report_text)

    def test_attaches_captures_presentmon_for_gui_pid_and_builds_report(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pm_exe = root / "PresentMon.exe"
            pm_exe.write_bytes(b"not a real executable")
            clock = FakeClock()
            runner = FakeRunner()
            pm_launches = []

            csv_data = encode_csv(
                [
                    pm_row(qpc_ms=str(WINDOW_QPC_START_US // 1000 + 100)),
                    pm_row(
                        qpc_ms=str(WINDOW_QPC_START_US // 1000 + 200),
                        until_displayed="12,5",
                        displayed_time="16,7",
                    ),
                    pm_row(
                        qpc_ms=str(WINDOW_QPC_START_US // 1000 + 300),
                        until_displayed="NA",
                        displayed_time="NA",
                        between_display_change="",
                    ),
                ],
                bom=True,
            )

            def fake_popen(argv, **kwargs):
                if "--process_id" in argv:
                    pm_launches.append((list(argv), kwargs))
                    return FakeProcess(argv, write_csv=csv_data, exit_code=0)
                raise AssertionError("attach mode must not launch the GUI")

            out = root / "collection.json"
            report_out = root / "report.json"
            collection = diag_report.collect(
                "TouchWeave-M0-test.exe",
                session="sess",
                attach=True,
                duration=0.3,
                poll_interval=0.1,
                wait_ready=1.0,
                startup_timeout=1.0,
                presentmon_exe=str(pm_exe),
                presentmon_dir=root,
                out_path=out,
                report_out=report_out,
                runner=runner,
                popen=fake_popen,
                sleep=clock.sleep,
                clock=clock.monotonic,
                wall_ms=lambda: WINDOW_START_MS + int((clock.t - 1000.0) * 1000),
            )
            self.assertEqual(len(pm_launches), 1)
            argv, kwargs = pm_launches[0]
            self.assertEqual(argv[argv.index("--process_id") + 1], "4321")
            self.assertIn("--terminate_after_timed", argv)
            self.assertIn("--qpc_time_ms", argv)
            self.assertIn("--no_console_stats", argv)
            self.assertIn("--session_name", argv)
            self.assertNotIn("--stop_existing_session", argv)
            self.assertNotIn("--terminate_existing_session", argv)
            self.assertIn("--timed", argv)
            self.assertEqual(collection["presentmon"]["state"], "captured")
            self.assertFalse(collection["presentmon"]["incomplete"])
            self.assertNotIn(str(root), out.read_text(encoding="utf-8"))
            self.assertNotIn("PresentMon.exe", out.read_text(encoding="utf-8"))
            report = json.loads(report_out.read_text(encoding="utf-8"))
            self.assertEqual(report["presentmon"]["status"], "measured")
            self.assertEqual(report["presentmon"]["rows"]["matched"], 3)
            self.assertEqual(
                report["presentmon"]["sections"]["undisplayed"]["rows"], 1
            )
            self.assertTrue(report["correlation"]["same_window_aggregate"])
            self.assertIsNone(report["correlation"]["reason"])
            report_text = report_out.read_text(encoding="utf-8")
            self.assertNotIn(str(root), report_text)
            self.assertNotIn("0xAAA", report_text)

    def test_cli_errors_trace_active_and_presentmon_permission_do_not_block_export(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pm_exe = root / "PresentMon.exe"
            pm_exe.write_bytes(b"x")
            clock = FakeClock()
            runner = FakeRunner(fail_metrics={2: "timeout"}, trace_start_error="trace_active")

            def denied_popen(argv, **kwargs):
                raise PermissionError("denied")

            out = root / "collection.json"
            report_out = root / "report.md"
            collection = diag_report.collect(
                "TouchWeave-M0-test.exe",
                session="sess",
                attach=True,
                duration=0.3,
                poll_interval=0.1,
                wait_ready=1.0,
                startup_timeout=1.0,
                presentmon_exe=str(pm_exe),
                presentmon_dir=root,
                out_path=out,
                report_out=report_out,
                report_format="markdown",
                runner=runner,
                popen=denied_popen,
                sleep=clock.sleep,
                clock=clock.monotonic,
                wall_ms=lambda: WINDOW_START_MS + int((clock.t - 1000.0) * 1000),
            )
            self.assertTrue(collection["endpoint_reachable"])
            self.assertEqual(collection["presentmon"]["state"], "permission_denied")
            codes = {(e["stage"], e["code"]) for e in collection["errors"]}
            self.assertIn(("metrics", "timeout"), codes)
            self.assertIn(("trace_start", "trace_active"), codes)
            self.assertIn(("presentmon", "permission_denied"), codes)
            self.assertNotIn("trace-stop", runner.calls)
            collection_text = out.read_text(encoding="utf-8")
            self.assertNotIn("ignored private detail", collection_text)
            self.assertNotIn('"message":', collection_text)
            self.assertTrue(any(not p["ok"] for p in collection["metrics_polls"]))
            markdown = report_out.read_text(encoding="utf-8")
            self.assertIn("TouchWeave diagnostics report", markdown)
            self.assertIn("not_measured", markdown)
            self.assertNotIn("ignored private detail", markdown)
            self.assertNotIn(str(root), markdown)

    def test_recent_metrics_is_not_labeled_full_run_and_bounds_are_explicit(self):
        collection = make_collection()
        collection.pop("trace")
        recent = collection["metrics_polls"][-1]["data"]
        recent["latency"] = make_latency_with(240)
        report = diag_report.build_report(collection)
        self.assertEqual(report["program"]["latency_source"], "recent_metrics")
        bounds = report["program"]["sampling_bounds"]
        self.assertEqual(bounds["scope"], "recent_session_ring")
        self.assertEqual(bounds["max_samples_per_segment"], 240)
        self.assertFalse(bounds["long_run_aggregate"])
        self.assertFalse(bounds["cross_window_p95_averaged"])
        self.assertFalse(bounds["drops_tracked"])
        markdown = diag_report.render_markdown(report)
        self.assertIn("recent_session_ring", markdown)

    def test_instance_change_is_tracked_and_report_refuses_attribution(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            clock = FakeClock()
            runner = FakeRunner(change_instance=True)
            out = root / "collection.json"
            report_out = root / "report.json"
            collection = diag_report.collect(
                "TouchWeave-M0-test.exe",
                session="sess",
                attach=True,
                duration=0.2,
                poll_interval=0.1,
                wait_ready=1.0,
                startup_timeout=1.0,
                out_path=out,
                report_out=report_out,
                runner=runner,
                sleep=clock.sleep,
                clock=clock.monotonic,
                wall_ms=lambda: WINDOW_START_MS + int((clock.t - 1000.0) * 1000),
            )
            self.assertFalse(collection["instance_consistent"])
            self.assertIn(
                ("instance", "instance_changed"),
                {(e["stage"], e["code"]) for e in collection["errors"]},
            )
            report = json.loads(report_out.read_text(encoding="utf-8"))
            self.assertFalse(report["instance_tracking"]["consistent"])
            self.assertFalse(report["correlation"]["same_window_aggregate"])
            self.assertEqual(report["correlation"]["reason"], "instance_mismatch")

    def test_sample_collection_and_report_drop_private_markers_from_cli_data(self):
        class PrivateFakeRunner(FakeRunner):
            def __call__(self, session, command, args, timeout_ms):
                self.calls.append(command)
                if command == "status":
                    data = make_status()
                    data["current_device"] = dict(
                        data["current_device"],
                        serial="PRIVATE_SERIAL",
                        device_name="PRIVATE_DEVICE_NAME",
                    )
                    data["private_path"] = "C:\\Users\\private_user\\PRIVATE_PATH"
                    data["environment"].update(
                        backend="C:\\Users\\private_user\\PRIVATE_ENV",
                        private_note="PRIVATE_ENV_NOTE",
                    )
                    data["requested"]["private_request"] = "PRIVATE_REQUEST"
                    data["instance"] = dict(
                        INSTANCE, private_cwd="PRIVATE_CWD"
                    )
                    return envelope(command, data, session)
                if command == "metrics":
                    data = make_metrics()
                    data["key_log"] = "PRIVATE_KEYS"
                    data["instance"] = dict(
                        INSTANCE, private_cwd="PRIVATE_CWD"
                    )
                    for segment in data["latency"].values():
                        if isinstance(segment, dict):
                            segment["raw_cell"] = "PRIVATE_SEGMENT"
                    return envelope(command, data, session)
                if command == "trace-start":
                    data = make_trace_start()
                    data["private_trace"] = "PRIVATE_TRACE"
                    return envelope(command, data, session)
                if command == "trace-stop":
                    data = make_trace_stop()
                    data["private_trace"] = "PRIVATE_TRACE"
                    for sample in data["samples"]:
                        sample["key_value"] = "PRIVATE_KEY_SAMPLE"
                    return envelope(command, data, session)
                raise AssertionError("unexpected CLI command %s" % command)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            clock = FakeClock()
            runner = PrivateFakeRunner()
            collection = diag_report.collect(
                "TouchWeave-M0-test.exe",
                session="sess",
                attach=True,
                duration=0.2,
                poll_interval=0.1,
                wait_ready=1.0,
                startup_timeout=1.0,
                out_path=root / "collection.json",
                report_out=root / "report.json",
                runner=runner,
                sleep=clock.sleep,
                clock=clock.monotonic,
                wall_ms=lambda: WINDOW_START_MS
                + int((clock.t - 1000.0) * 1000),
            )
            collection_text = (root / "collection.json").read_text(encoding="utf-8")
            report_text = (root / "report.json").read_text(encoding="utf-8")
            for marker in (
                "private_user",
                "PRIVATE_SERIAL",
                "PRIVATE_DEVICE_NAME",
                "PRIVATE_PATH",
                "PRIVATE_ENV",
                "PRIVATE_ENV_NOTE",
                "PRIVATE_REQUEST",
                "PRIVATE_CWD",
                "PRIVATE_KEYS",
                "PRIVATE_SEGMENT",
                "PRIVATE_TRACE",
                "PRIVATE_KEY_SAMPLE",
            ):
                self.assertNotIn(marker, collection_text)
                self.assertNotIn(marker, report_text)
            status = collection["status_before"]
            self.assertEqual(status["state"], "preview")
            self.assertEqual(status["instance"]["pid"], 4321)
            self.assertEqual(status["environment"]["backend"], "unknown")
            self.assertEqual(status["requested"]["renderer"], "wgpu")
            self.assertNotIn("serial", status["current_device"])
            self.assertEqual(
                collection["metrics_polls"][0]["data"]["latency"][
                    "decode_call"
                ]["samples"],
                1,
            )
            self.assertEqual(
                collection["trace"]["stopped"]["sample_count"], 3
            )
            report = json.loads(report_text)
            self.assertEqual(report["environment"]["backend"], "unknown")
            self.assertEqual(report["requested"]["renderer"], "wgpu")
            self.assertEqual(report["program"]["status"], "measured")
            self.assertIn("sampling_bounds", report["program"])

    def test_cli_subprocess_wrapper_uses_no_shell_and_sanitizes_errors(self):
        completed = subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout=b'{"schema":"touchweave.diag.v1","ok":true,"command":"status","session":"s","data":{"state":"home"},"error":null}\n',
            stderr=b"",
        )
        with mock.patch("diag_report.subprocess.run", return_value=completed) as run:
            result = diag_report.invoke_cli(
                "TouchWeave.exe", "s", "status", timeout_ms=1500
            )
        self.assertTrue(result["ok"])
        argv = run.call_args.args[0]
        self.assertEqual(
            argv,
            ["TouchWeave.exe", "--cli", "s", "--timeout-ms", "1500", "status"],
        )
        self.assertNotIn("shell", run.call_args.kwargs)

        rejected = subprocess.CompletedProcess(
            args=[],
            returncode=5,
            stdout=b'{"schema":"touchweave.diag.v1","ok":false,"command":"status","session":"s","data":null,"error":{"code":"unknown_target","message":"private C:\\\\secret"}}',
            stderr=b"",
        )
        with mock.patch("diag_report.subprocess.run", return_value=rejected):
            result = diag_report.invoke_cli(
                "TouchWeave.exe", "s", "status", timeout_ms=1500
            )
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "unknown_target")
        self.assertNotIn("private", json.dumps(result))

        with mock.patch("diag_report.subprocess.run", side_effect=subprocess.TimeoutExpired("x", 1)):
            result = diag_report.invoke_cli(
                "TouchWeave.exe", "s", "metrics", timeout_ms=1500
            )
        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "timeout")

        # Usage errors for the sample entry point.
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            self.assertEqual(
                diag_report.main(
                    [
                        "sample",
                        "--exe",
                        "x.exe",
                        "--attach",
                        "--out",
                        str(directory / "c.json"),
                    ]
                ),
                2,
            )
            self.assertEqual(
                diag_report.main(
                    [
                        "sample",
                        "--exe",
                        "x.exe",
                        "--session",
                        "s",
                        "--duration",
                        "0",
                        "--out",
                        str(directory / "c.json"),
                    ]
                ),
                2,
            )


class ReviewBoundaryFixTest(unittest.TestCase):
    def _measured_csv(self):
        return encode_csv(
            [
                pm_row(qpc_ms="1100", until_displayed="8.0"),
                pm_row(qpc_ms="1200", until_displayed="9.0"),
            ],
            bom=True,
        )

    def test_same_window_aggregate_requires_trace_window_program_samples(self):
        # Only the recent 240-sample session ring exists: not the trace window.
        recent_only = make_collection()
        recent_only.pop("trace")
        report = diag_report.build_report(
            recent_only, presentmon_csv=self._measured_csv()
        )
        self.assertEqual(report["program"]["latency_source"], "recent_metrics")
        self.assertEqual(report["program"]["status"], "measured")
        self.assertFalse(report["correlation"]["same_window_aggregate"])
        self.assertEqual(
            report["correlation"]["reason"], "program_recent_ring_only"
        )
        self.assertFalse(report["correlation"]["per_frame_pairing"])

        # No program-side latency samples at all.
        no_program = make_collection()
        no_program.pop("trace")
        no_program["metrics_polls"] = []
        report = diag_report.build_report(
            no_program, presentmon_csv=self._measured_csv()
        )
        self.assertEqual(report["program"]["status"], "not_measured")
        self.assertFalse(report["correlation"]["same_window_aggregate"])
        self.assertEqual(report["correlation"]["reason"], "program_not_measured")

        # A trace window whose latency block has zero samples cannot borrow
        # samples from the recent ring.
        empty_trace = make_collection()
        empty_trace["trace"]["stopped"]["latency"] = make_latency_with(0)
        empty_trace["trace"]["started"]["latency"] = make_latency_with(0)
        empty_trace["metrics_polls"][0]["data"]["latency"] = make_latency_with(240)
        report = diag_report.build_report(
            empty_trace, presentmon_csv=self._measured_csv()
        )
        self.assertEqual(report["program"]["latency_source"], "trace_window")
        self.assertEqual(report["program"]["status"], "not_measured")
        self.assertFalse(report["correlation"]["same_window_aggregate"])
        self.assertEqual(report["correlation"]["reason"], "program_not_measured")

    def test_non_monotonic_time_rows_are_counted_and_excluded_from_quantiles(self):
        rows = [
            pm_row(qpc_ms="1100", until_displayed="8.0"),
            pm_row(qpc_ms="1050", until_displayed="99.0"),
            pm_row(qpc_ms="1200", until_displayed="10.0"),
        ]
        section = diag_report.analyze_presentmon(
            encode_csv(rows),
            target_instance=INSTANCE,
            window={
                "qpc_started_us": WINDOW_QPC_START_US,
                "qpc_stopped_us": WINDOW_QPC_STOP_US,
            },
        )
        self.assertEqual(section["window"]["non_monotonic_rows"], 1)
        self.assertEqual(section["rows"]["matched"], 2)
        self.assertEqual(section["rows"]["outside_window"], 0)
        wait = section["sections"]["submit_to_display_wait"]
        self.assertEqual(wait["samples"], 2)
        self.assertEqual(wait["min_ms"], 8.0)
        self.assertEqual(wait["max_ms"], 10.0)
        self.assertNotIn(99.0, [wait["min_ms"], wait["p50_ms"], wait["p95_ms"], wait["max_ms"]])

        # An outside-window row does not make an in-window row look backward.
        skewed = [
            pm_row(qpc_ms="9000", until_displayed="77.0"),
            pm_row(qpc_ms="1100", until_displayed="8.0"),
            pm_row(qpc_ms="1050", until_displayed="99.0"),
        ]
        section = diag_report.analyze_presentmon(
            encode_csv(skewed),
            target_instance=INSTANCE,
            window={
                "qpc_started_us": WINDOW_QPC_START_US,
                "qpc_stopped_us": WINDOW_QPC_STOP_US,
            },
        )
        self.assertEqual(section["rows"]["outside_window"], 1)
        self.assertEqual(section["window"]["non_monotonic_rows"], 1)
        self.assertEqual(section["rows"]["matched"], 1)
        wait = section["sections"]["submit_to_display_wait"]
        self.assertEqual(wait["samples"], 1)
        self.assertEqual(wait["max_ms"], 8.0)

        all_backward = diag_report.analyze_presentmon(
            encode_csv([
                pm_row(qpc_ms="1100", until_displayed="8.0"),
                pm_row(qpc_ms="1050", until_displayed="9.0"),
            ]),
            target_instance=INSTANCE,
            window={
                "qpc_started_us": WINDOW_QPC_START_US,
                "qpc_stopped_us": WINDOW_QPC_STOP_US,
            },
        )
        self.assertEqual(all_backward["status"], "measured")
        self.assertEqual(all_backward["window"]["non_monotonic_rows"], 1)
        self.assertEqual(all_backward["rows"]["matched"], 1)
        self.assertEqual(
            all_backward["sections"]["submit_to_display_wait"]["samples"], 1
        )
        self.assertEqual(
            all_backward["sections"]["submit_to_display_wait"]["max_ms"], 8.0
        )

    def test_undisplayed_rows_are_excluded_from_display_metrics_only(self):
        rows = [
            pm_row(
                qpc_ms="1100",
                until_displayed="8.0",
                displayed_time="16.6",
                between_display_change="16.7",
                display_latency="20.0",
                in_present_api="1.2",
                between_presents="16.6",
                render_present_latency="2.5",
            ),
            pm_row(
                qpc_ms="1200",
                until_displayed="99.0",
                displayed_time="NA",
                between_display_change="88.0",
                display_latency="77.0",
                in_present_api="0.8",
                between_presents="50.0",
                render_present_latency="2.0",
            ),
            pm_row(
                qpc_ms="1300",
                until_displayed="10.0",
                displayed_time="16.8",
                between_display_change="16.9",
                display_latency="21.0",
                in_present_api="1.0",
                between_presents="16.8",
                render_present_latency="2.2",
            ),
        ]
        section = diag_report.analyze_presentmon(
            encode_csv(rows),
            target_instance=INSTANCE,
            window={
                "qpc_started_us": WINDOW_QPC_START_US,
                "qpc_stopped_us": WINDOW_QPC_STOP_US,
            },
        )
        self.assertEqual(section["rows"]["matched"], 3)
        sections = section["sections"]
        for name in (
            "submit_to_display_wait",
            "display_duration",
            "display_change_interval",
            "display_latency",
        ):
            metric = sections[name]
            self.assertEqual(metric["samples"], 2, name)
            self.assertEqual(metric["missing"]["not_displayed"], 1, name)
            values = [metric["min_ms"], metric["p50_ms"], metric["p95_ms"], metric["max_ms"]]
            for forbidden in (77.0, 88.0, 99.0):
                self.assertNotIn(forbidden, values, name)
        self.assertEqual(sections["submit_to_display_wait"]["max_ms"], 10.0)
        self.assertEqual(sections["display_latency"]["max_ms"], 21.0)
        self.assertEqual(sections["present_api_duration"]["samples"], 3)
        self.assertEqual(sections["present_api_duration"]["min_ms"], 0.8)
        self.assertEqual(sections["between_presents"]["samples"], 3)
        self.assertEqual(sections["between_presents"]["max_ms"], 50.0)
        self.assertEqual(sections["gpu_completion_wait"]["samples"], 3)
        self.assertEqual(sections["gpu_completion_wait"]["min_ms"], 2.0)
        self.assertEqual(sections["undisplayed"]["status"], "measured")
        self.assertEqual(sections["undisplayed"]["rows"], 1)
        self.assertEqual(sections["undisplayed"]["denominator_rows"], 3)
        self.assertAlmostEqual(sections["undisplayed"]["ratio"], 1.0 / 3.0, places=6)

    def test_all_missing_displayed_time_leaves_undisplayed_unmeasured(self):
        rows = [
            pm_row(qpc_ms="1100", displayed_time="", until_displayed="99.0"),
            pm_row(qpc_ms="1200", displayed_time="bogus", until_displayed="98.0"),
        ]
        section = diag_report.analyze_presentmon(
            encode_csv(rows),
            target_instance=INSTANCE,
            window={
                "qpc_started_us": WINDOW_QPC_START_US,
                "qpc_stopped_us": WINDOW_QPC_STOP_US,
            },
        )
        sections = section["sections"]
        undisplayed = sections["undisplayed"]
        self.assertNotEqual(undisplayed["status"], "measured")
        self.assertEqual(undisplayed["status"], "not_measured")
        self.assertIsNone(undisplayed["ratio"])
        self.assertEqual(undisplayed["denominator_rows"], 0)
        self.assertEqual(undisplayed["reason"], "no_valid_displayed_time")
        wait = sections["submit_to_display_wait"]
        self.assertEqual(wait["samples"], 0)
        self.assertEqual(wait["missing"]["not_displayed"], 2)
        self.assertEqual(wait["status"], "not_measured")
        self.assertEqual(sections["present_api_duration"]["samples"], 2)

    def test_all_not_displayed_is_measured_as_full_ratio(self):
        rows = [
            pm_row(qpc_ms="1100", displayed_time="NA", until_displayed="NA"),
            pm_row(qpc_ms="1200", displayed_time="N/A", until_displayed="NA"),
        ]
        section = diag_report.analyze_presentmon(
            encode_csv(rows),
            target_instance=INSTANCE,
            window={
                "qpc_started_us": WINDOW_QPC_START_US,
                "qpc_stopped_us": WINDOW_QPC_STOP_US,
            },
        )
        undisplayed = section["sections"]["undisplayed"]
        self.assertEqual(undisplayed["status"], "measured")
        self.assertEqual(undisplayed["rows"], 2)
        self.assertEqual(undisplayed["denominator_rows"], 2)
        self.assertEqual(undisplayed["ratio"], 1.0)
        self.assertEqual(section["sections"]["submit_to_display_wait"]["samples"], 0)
        self.assertEqual(
            section["sections"]["submit_to_display_wait"]["missing"]["not_displayed"], 2
        )

    def test_sample_presentmon_csv_path_is_owned_unique_and_never_unlinks(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pm_exe = root / "PresentMon.exe"
            pm_exe.write_bytes(b"x")
            session = "sess0123456789abcdefghij-1"
            self.assertGreater(len(session), 24)
            legacy_name = "presentmon-%s.csv" % session[:24]
            sentinel = root / legacy_name
            sentinel.write_text("USER-FILE-SENTINEL", encoding="utf-8")
            launched = []
            csv_data = encode_csv([pm_row(qpc_ms="1100")], bom=True)

            def fake_popen(argv, **kwargs):
                if "--process_id" in argv:
                    launched.append(list(argv))
                    return FakeProcess(argv, write_csv=csv_data, exit_code=0)
                raise AssertionError("attach mode must not launch the GUI")

            clock = FakeClock()
            runner = FakeRunner()
            collection = diag_report.collect(
                "TouchWeave-M0-test.exe",
                session=session,
                attach=True,
                duration=0.2,
                poll_interval=0.1,
                wait_ready=1.0,
                startup_timeout=1.0,
                presentmon_exe=str(pm_exe),
                presentmon_dir=str(root),
                out_path=root / "collection.json",
                runner=runner,
                popen=fake_popen,
                sleep=clock.sleep,
                clock=clock.monotonic,
                wall_ms=lambda: WINDOW_START_MS + int((clock.t - 1000.0) * 1000),
            )
            self.assertEqual(len(launched), 1)
            argv = launched[0]
            output_file = Path(argv[argv.index("--output_file") + 1])
            self.assertNotEqual(output_file, sentinel)
            self.assertEqual(sentinel.read_text(encoding="utf-8"), "USER-FILE-SENTINEL")
            self.assertTrue(output_file.exists())
            self.assertEqual(collection["presentmon"]["state"], "captured")
            self.assertNotIn(str(root), (root / "collection.json").read_text(encoding="utf-8"))

            # Two sessions sharing the old 24-character prefix must not collide
            # or delete the first run's CSV.
            records = []
            outputs = []
            for suffix, qpc_ms, until in (("2", "1200", "9.0"), ("3", "1300", "10.0")):
                sess = "sess0123456789abcdefghij-" + suffix
                data = encode_csv(
                    [pm_row(qpc_ms=qpc_ms, until_displayed=until)], bom=True
                )

                def popen(argv, _data=data, **kwargs):
                    if "--process_id" in argv:
                        records.append(list(argv))
                        return FakeProcess(argv, write_csv=_data, exit_code=0)
                    raise AssertionError("attach mode must not launch the GUI")

                clock = FakeClock()
                diag_report.collect(
                    "TouchWeave-M0-test.exe",
                    session=sess,
                    attach=True,
                    duration=0.2,
                    poll_interval=0.1,
                    wait_ready=1.0,
                    startup_timeout=1.0,
                    presentmon_exe=str(pm_exe),
                    presentmon_dir=str(root),
                    out_path=root / ("collection-" + suffix + ".json"),
                    runner=FakeRunner(),
                    popen=popen,
                    sleep=clock.sleep,
                    clock=clock.monotonic,
                    wall_ms=lambda: WINDOW_START_MS
                    + int((clock.t - 1000.0) * 1000),
                )
                out_arg = records[-1][records[-1].index("--output_file") + 1]
                outputs.append(Path(out_arg))
            self.assertNotEqual(outputs[0], outputs[1])
            self.assertNotEqual(outputs[0], sentinel)
            self.assertNotEqual(outputs[1], sentinel)
            self.assertIn("9.0", outputs[0].read_text(encoding="utf-8"))
            self.assertIn("10.0", outputs[1].read_text(encoding="utf-8"))
            self.assertEqual(sentinel.read_text(encoding="utf-8"), "USER-FILE-SENTINEL")

    def test_instance_consistency_requires_valid_matching_start_id(self):
        missing_start = dict(INSTANCE)
        missing_start.pop("start_id")
        collection = make_collection(instance=dict(missing_start))
        status = make_status(instance=dict(missing_start))
        collection["status_before"] = status
        collection["status_after"] = status
        collection["metrics_polls"][0]["data"]["instance"] = dict(missing_start)
        collection["trace"]["started"]["instance"] = dict(missing_start)
        collection["trace"]["stopped"]["instance"] = dict(missing_start)
        for sample in collection["trace"]["stopped"]["samples"]:
            sample.pop("instance_id", None)
        report = diag_report.build_report(
            collection, presentmon_csv=self._measured_csv()
        )
        self.assertEqual(report["instance"]["pid"], 4321)
        self.assertEqual(report["instance"]["start_id"], "unknown")
        self.assertFalse(report["instance_tracking"]["consistent"])
        self.assertEqual(
            report["instance_tracking"]["reason"], "instance_start_id_unknown"
        )
        self.assertFalse(report["correlation"]["same_window_aggregate"])
        self.assertEqual(
            report["correlation"]["reason"], "instance_start_id_unknown"
        )

        # A single unknown side (metrics instance or trace sample) is enough.
        for mutation in ("metrics", "trace_sample"):
            collection = make_collection()
            if mutation == "metrics":
                collection["metrics_polls"][0]["data"]["instance"] = dict(
                    INSTANCE, start_id="unknown"
                )
            else:
                collection["trace"]["stopped"]["samples"][0].pop("instance_id")
            report = diag_report.build_report(
                collection, presentmon_csv=self._measured_csv()
            )
            self.assertFalse(report["instance_tracking"]["consistent"], mutation)
            self.assertEqual(
                report["instance_tracking"]["reason"],
                "instance_start_id_unknown",
                mutation,
            )
            self.assertFalse(report["correlation"]["same_window_aggregate"])

        # Same PID/name with a different valid start_id is a real mismatch.
        collection = make_collection()
        reused = dict(INSTANCE, start_id="4321-1700000000000001")
        collection["status_after"] = make_status(instance=reused)
        report = diag_report.build_report(collection)
        self.assertFalse(report["instance_tracking"]["consistent"])
        self.assertEqual(report["instance_tracking"]["reason"], "instance_mismatch")
        self.assertFalse(report["correlation"]["same_window_aggregate"])
        self.assertEqual(report["correlation"]["reason"], "instance_mismatch")

        # A lone expected instance with no observed side cannot confirm itself.
        lone = diag_report.build_report({"instance": dict(INSTANCE)})
        self.assertFalse(lone["instance_tracking"]["consistent"])
        self.assertEqual(
            lone["instance_tracking"]["reason"], "instance_start_id_unknown"
        )

    def _both_time_headers(self):
        return PM_HEADERS + ["CPUStartDateTime"]

    def _datetime_text(self, ms):
        from datetime import datetime

        return datetime.fromtimestamp(ms / 1000.0).isoformat(sep=" ")

    def _both_time_rows(self, rows):
        headers = self._both_time_headers()
        for row, offset in zip(rows, (100, 500)):
            row["CPUStartDateTime"] = self._datetime_text(
                WINDOW_START_MS + offset
            )
        return encode_csv(rows, bom=True, headers=headers)

    def _no_qpc_collection(self):
        collection = make_collection()
        collection["window"]["qpc_started_us"] = None
        collection["window"]["qpc_stopped_us"] = None
        del collection["trace"]["started"]["started_qpc_us"]
        del collection["trace"]["stopped"]["started_qpc_us"]
        del collection["trace"]["stopped"]["stopped_qpc_us"]
        return collection

    def test_both_time_columns_fall_back_to_datetime_when_qpc_bounds_missing(self):
        collection = self._no_qpc_collection()
        csv_bytes = self._both_time_rows(
            [
                pm_row(qpc_ms="999999", until_displayed="8.0"),
                pm_row(qpc_ms="999999", until_displayed="9.0"),
            ]
        )
        report = diag_report.build_report(collection, presentmon_csv=csv_bytes)
        presentmon = report["presentmon"]
        self.assertEqual(presentmon["status"], "measured")
        self.assertEqual(presentmon["rows"]["matched"], 2)
        window = presentmon["window"]
        self.assertEqual(window["column"], "CPUStartDateTime")
        self.assertEqual(window["timebase"], "absolute_datetime")
        self.assertTrue(window["applied"])
        self.assertEqual(window["bounds"], [WINDOW_START_MS, WINDOW_END_MS])
        self.assertEqual(
            window.get("fallback_reason"), "window_qpc_bounds_unknown"
        )
        self.assertTrue(report["correlation"]["same_window_aggregate"])
        self.assertIsNone(report["correlation"]["reason"])

        # With valid QPC bounds, shared QPC remains the explicit priority.
        qpc_report = diag_report.build_report(
            make_collection(), presentmon_csv=csv_bytes
        )
        self.assertEqual(qpc_report["presentmon"]["window"]["column"], "CPUStartQPCTime")
        self.assertEqual(qpc_report["presentmon"]["window"]["timebase"], "shared_qpc")
        self.assertTrue(qpc_report["presentmon"]["window"]["applied"])

    def test_both_time_columns_without_any_bounds_are_explicitly_unscoped(self):
        collection = self._no_qpc_collection()
        collection["window"]["started_at_ms"] = None
        collection["window"]["ended_at_ms"] = None
        for container in (
            collection["trace"]["started"],
            collection["trace"]["stopped"],
        ):
            for key in ("started_at_ms", "stopped_at_ms", "duration_ms"):
                container.pop(key, None)
        csv_bytes = self._both_time_rows([pm_row(qpc_ms="1100")])
        report = diag_report.build_report(collection, presentmon_csv=csv_bytes)
        window = report["presentmon"]["window"]
        self.assertFalse(window["applied"])
        self.assertTrue(window["reason"])
        self.assertIn("bounds_unknown", window["reason"])
        self.assertFalse(report["correlation"]["same_window_aggregate"])
        self.assertEqual(report["correlation"]["reason"], "timebase_unknown")

    def test_explicit_start_ms_overrides_collection_meta_for_relative_csv(self):
        heads = PM_HEADERS[:]
        heads[heads.index("CPUStartQPCTime")] = "CPUStartTime"
        rows = []
        for relative_ms, until in (("100", "8.0"), ("500", "9.0")):
            row = pm_row(qpc_ms="0", until_displayed=until)
            row.pop("CPUStartQPCTime")
            row["CPUStartTime"] = relative_ms
            rows.append(row)
        csv_bytes = encode_csv(rows, bom=True, headers=heads)
        override_ms = WINDOW_START_MS + 800
        report = diag_report.build_report(
            make_collection(),
            presentmon_csv=csv_bytes,
            presentmon_start_ms=override_ms,
        )
        presentmon = report["presentmon"]
        self.assertEqual(presentmon["status"], "measured")
        self.assertEqual(presentmon["window"]["timebase"], "relative_to_capture_start")
        self.assertEqual(presentmon["window"]["unit"], "wall_ms")
        self.assertTrue(presentmon["window"]["applied"])
        self.assertEqual(presentmon["window"]["bounds"], [WINDOW_START_MS, WINDOW_END_MS])
        self.assertEqual(presentmon["rows"]["outside_window"], 1)
        self.assertEqual(presentmon["rows"]["matched"], 1)

    def test_explicit_start_override_conflicts_are_reported_not_ignored(self):
        # Both explicit anchors supplied together.
        heads = PM_HEADERS[:]
        heads[heads.index("CPUStartQPCTime")] = "CPUStartTime"
        row = pm_row(qpc_ms="0")
        row.pop("CPUStartQPCTime")
        row["CPUStartTime"] = "100"
        csv_bytes = encode_csv([row], bom=True, headers=heads)
        report = diag_report.build_report(
            make_collection(),
            presentmon_csv=csv_bytes,
            presentmon_start_ms=WINDOW_START_MS,
            presentmon_start_qpc_us=WINDOW_QPC_START_US,
        )
        self.assertEqual(report["presentmon"]["status"], "not_measured")
        self.assertEqual(
            report["presentmon"]["reason"], "conflicting_start_overrides"
        )
        self.assertFalse(report["correlation"]["same_window_aggregate"])

        # Explicit start-ms cannot be silently ignored for an absolute column.
        collection = self._no_qpc_collection()
        datetime_csv = self._both_time_rows([pm_row(qpc_ms="1100")])
        report = diag_report.build_report(
            collection,
            presentmon_csv=datetime_csv,
            presentmon_start_ms=WINDOW_START_MS,
        )
        self.assertEqual(report["presentmon"]["status"], "not_measured")
        self.assertEqual(
            report["presentmon"]["reason"],
            "presentmon_start_ms_conflicts_with_time_column",
        )
        self.assertFalse(report["correlation"]["same_window_aggregate"])


if __name__ == "__main__":
    unittest.main()
