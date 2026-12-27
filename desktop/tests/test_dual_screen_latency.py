"""Offline dual-screen same-frame pairing tests for T60 / LAT-02..LAT-05."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

DESKTOP = Path(__file__).resolve().parent.parent
if str(DESKTOP) not in sys.path:
    sys.path.insert(0, str(DESKTOP))

import dual_screen_latency

MOD = 1 << 17


def frame_reading(frame, *, direction="dark_to_light", edge=0, **extra):
    reading = {
        "state": "frame",
        "frame": frame % MOD,
        "direction": direction,
        "event_edge": edge,
    }
    reading.update(extra)
    return reading


def absent_reading():
    return {"state": "absent"}


def base_doc(sessions, *, timing="fixed_rate", fps=240.0, start_ms=0.0,
             evidence="simulated", known_frames=None, source_hz=60.0):
    camera = {"timebase": "unified_ms", "timing": timing}
    if timing == "fixed_rate":
        camera["fps"] = fps
        camera["start_ms"] = start_ms
    source = {
        "source_hz": source_hz,
        "frame_bar": {
            "bits": 17,
            "modulo": MOD,
            "msb_first": True,
            "white_is_one": True,
        },
    }
    if known_frames is not None:
        source["known_frames"] = known_frames
    return {
        "schema": "touchweave.dual_screen.v1",
        "evidence": evidence,
        "source": source,
        "camera": camera,
        "sessions": sessions,
    }


def session(run_id, generation, device, observations, **extra):
    item = {
        "run_id": run_id,
        "session_generation": generation,
        "device_id": device,
        "observations": observations,
    }
    item.update(extra)
    return item


def fixed_rate_observations(frame_values, *, phone_lag=0, desktop_lag=4,
                            direction="dark_to_light", edge=0,
                            rows_per_frame=4):
    """Each logical source frame is held for rows_per_frame camera frames."""
    total_camera_frames = rows_per_frame * len(frame_values) + max(phone_lag, desktop_lag) + 3
    observations = []
    for camera_frame in range(total_camera_frames):
        def reading_for(lag):
            shown = camera_frame - lag
            if shown < 0:
                return absent_reading()
            index = shown // rows_per_frame
            if index >= len(frame_values):
                return absent_reading()
            return frame_reading(
                frame_values[index], direction=direction, edge=edge
            )

        observations.append({
            "camera_frame": camera_frame,
            "phone": reading_for(phone_lag),
            "desktop": reading_for(desktop_lag),
        })
    return observations


class BasicPairingTest(unittest.TestCase):
    def test_four_camera_frames_at_240fps_is_about_16_67ms(self):
        frames = list(range(48))
        doc = base_doc([
            session(0, 0, "synthetic-phone-a",
                    fixed_rate_observations(frames, desktop_lag=4))
        ])
        report = dual_screen_latency.analyze(doc)
        self.assertEqual(report["schema"], "touchweave.dual_screen.report.v1")
        self.assertEqual(len(report["sessions"]), 1)
        groups = report["sessions"][0]["pairing_groups"]
        self.assertEqual(len(groups), 1)
        group = groups[0]
        self.assertEqual(group["direction"], "dark_to_light")
        self.assertEqual(group["event_edge"], 0)
        self.assertEqual(group["phase"], "static")
        self.assertEqual(group["raw_denominator"], 48)
        self.assertEqual(group["paired_count"], 48)
        self.assertEqual(group["unpaired_count"], 0)
        self.assertEqual(group["pairable_rate"], 1.0)
        self.assertAlmostEqual(group["stats_ms"]["p50"], 16.666667, places=5)
        self.assertAlmostEqual(group["stats_ms"]["p95"], 16.666667, places=5)
        self.assertAlmostEqual(group["stats_ms"]["max"], 16.666667, places=5)
        self.assertAlmostEqual(group["error_ms"], 4.166667, places=5)
        self.assertEqual(group["error_bounds_complete"], True)
        self.assertAlmostEqual(group["timing_resolution_ms"], 4.166667, places=5)
        self.assertEqual(group["negative_difference_count"], 0)
        self.assertEqual(group["grade"]["status"], "graded")
        self.assertEqual(group["grade"]["level"], "excellent")
        self.assertEqual(group["grade"]["label"], "优秀")
        self.assertEqual(len(group["pairs"]), 48)
        pair = group["pairs"][0]
        self.assertEqual(pair["source_seq"], 0)
        self.assertAlmostEqual(pair["difference_ms"], 16.666667, places=5)
        self.assertAlmostEqual(pair["error_bound_ms"], 4.166667, places=5)
        self.assertEqual(pair["needs_review"], False)


class TimestampAndSignTest(unittest.TestCase):
    def test_per_frame_timestamps_define_difference_and_resolution(self):
        frames = list(range(4))
        rows = fixed_rate_observations(frames, desktop_lag=4)
        for index, row in enumerate(rows):
            row["t_ms"] = index * 5.0
        doc = base_doc([
            session(0, 0, "synthetic-phone-a", rows)
        ], timing="per_frame")
        report = dual_screen_latency.analyze(doc)
        group = report["sessions"][0]["pairing_groups"][0]
        self.assertEqual(group["paired_count"], 4)
        self.assertAlmostEqual(group["timing_resolution_ms"], 5.0, places=6)
        self.assertAlmostEqual(group["stats_ms"]["p50"], 20.0, places=6)
        self.assertAlmostEqual(group["error_ms"], 5.0, places=6)
        self.assertAlmostEqual(group["pairs"][0]["difference_ms"], 20.0, places=6)
        self.assertEqual(group["pairs"][0]["phone_lower_bound_basis"],
                         "nominal_interval_estimate")
        self.assertEqual(group["pairs"][1]["phone_lower_bound_basis"],
                         "previous_sample")

    def test_negative_difference_is_preserved_and_flagged_for_review(self):
        frames = [0, 1, 2]
        doc = base_doc([
            session(0, 0, "synthetic-phone-a",
                    fixed_rate_observations(frames, phone_lag=4, desktop_lag=0))
        ])
        report = dual_screen_latency.analyze(doc)
        group = report["sessions"][0]["pairing_groups"][0]
        self.assertEqual(group["paired_count"], 3)
        self.assertEqual(group["negative_difference_count"], 3)
        self.assertEqual(group["review_required"], True)
        self.assertAlmostEqual(group["stats_ms"]["max"], -16.666667, places=5)
        self.assertEqual(group["pairs"][0]["needs_review"], True)
        self.assertIn("negative", group["pairs"][0]["review_hint"])
        self.assertEqual(group["grade"]["status"], "ungraded")
        self.assertIn("insufficient_samples", group["grade"]["reasons"])
        self.assertEqual(report["summary"]["negative_difference_count"], 3)
        self.assertEqual(report["summary"]["review_required"], True)

    def test_scan_offsets_and_explicit_error_bounds_change_timestamps(self):
        rows = [
            {"camera_frame": 0, "t_ms": 0.0,
             "phone": absent_reading(), "desktop": absent_reading()},
            {"camera_frame": 1, "t_ms": 10.0,
             "phone": frame_reading(0, scan_offset_ms=1.0, error_bound_ms=0.5),
             "desktop": absent_reading()},
            {"camera_frame": 2, "t_ms": 20.0,
             "phone": frame_reading(0, scan_offset_ms=1.0, error_bound_ms=0.5),
             "desktop": frame_reading(0, scan_offset_ms=-2.0, error_bound_ms=1.5)},
        ]
        doc = base_doc([
            session(0, 0, "synthetic-phone-a", rows)
        ], timing="per_frame")
        doc["camera"]["scan_readout_ms"] = 5.0
        report = dual_screen_latency.analyze(doc)
        pair = report["sessions"][0]["pairing_groups"][0]["pairs"][0]
        # phone effective 11 ms, desktop effective 18 ms -> 7 ms.
        self.assertAlmostEqual(pair["difference_ms"], 7.0, places=6)
        # desktop interval [previous desktop 10-0, 18+1.5] = [10, 19.5]
        # phone interval [previous phone 0, 11+0.5] = [0, 11.5]
        self.assertAlmostEqual(pair["difference_lower_ms"], 10.0 - 11.5, places=6)
        self.assertAlmostEqual(pair["difference_upper_ms"], 19.5 - 0.0, places=6)
        self.assertAlmostEqual(pair["error_bound_ms"], 12.5, places=6)


class AnomalyDispositionTest(unittest.TestCase):
    def test_repeats_reappearance_and_out_of_order_use_first_visible_only(self):
        rows = [
            {"camera_frame": 0, "phone": absent_reading(), "desktop": absent_reading()},
            {"camera_frame": 1, "phone": frame_reading(10), "desktop": absent_reading()},
            {"camera_frame": 2, "phone": frame_reading(10), "desktop": frame_reading(10)},
            {"camera_frame": 3, "phone": frame_reading(11), "desktop": frame_reading(10)},
            {"camera_frame": 4, "phone": frame_reading(10), "desktop": frame_reading(11)},
            {"camera_frame": 5, "phone": frame_reading(9), "desktop": frame_reading(11)},
            {"camera_frame": 6, "phone": frame_reading(12), "desktop": frame_reading(11)},
            {"camera_frame": 7, "phone": frame_reading(12), "desktop": frame_reading(12)},
        ]
        doc = base_doc([session(0, 0, "synthetic-phone-a", rows)])
        report = dual_screen_latency.analyze(doc)
        session_report = report["sessions"][0]
        group = session_report["pairing_groups"][0]
        self.assertEqual(group["raw_denominator"], 3)
        self.assertEqual(group["paired_count"], 3)
        self.assertEqual(group["pairable_rate"], 1.0)
        self.assertEqual(
            [pair["source_seq"] for pair in group["pairs"]], [10, 11, 12]
        )
        for pair in group["pairs"]:
            self.assertAlmostEqual(pair["difference_ms"], 4.166667, places=5)
            self.assertEqual(pair["phone_camera_frame"] + 1,
                             pair["desktop_camera_frame"])
        phone = session_report["dispositions"]["phone"]
        desktop = session_report["dispositions"]["desktop"]
        self.assertEqual(phone["first_visible"], 3)
        self.assertEqual(phone["repeat_hold"], 2)
        self.assertEqual(phone["repeat_reappearance"], 1)
        self.assertEqual(phone["out_of_order"], 1)
        self.assertEqual(phone["absent"], 1)
        self.assertEqual(desktop["first_visible"], 3)
        self.assertEqual(desktop["repeat_hold"], 3)
        self.assertEqual(desktop["absent"], 2)

    def test_wrap_is_unwrapped_and_not_mistaken_for_reverse_order(self):
        frames = [131070, 131071, 0, 1, 2, 3]
        doc = base_doc([
            session(0, 0, "synthetic-phone-a",
                    fixed_rate_observations(
                        frames, desktop_lag=4,
                        direction="light_to_dark", edge=1,
                    ))
        ])
        report = dual_screen_latency.analyze(doc)
        session_report = report["sessions"][0]
        group = session_report["pairing_groups"][0]
        self.assertEqual(group["paired_count"], 6)
        self.assertEqual(group["raw_denominator"], 6)
        self.assertEqual(
            [pair["source_seq"] for pair in group["pairs"]],
            [131070, 131071, 131072, 131073, 131074, 131075],
        )
        for pair in group["pairs"]:
            self.assertAlmostEqual(pair["difference_ms"], 16.666667, places=5)
        self.assertEqual(session_report["dispositions"]["phone"]["out_of_order"], 0)
        self.assertEqual(session_report["dispositions"]["desktop"]["out_of_order"], 0)
        self.assertEqual(session_report["wrap_transitions"]["phone"], 1)
        self.assertEqual(session_report["wrap_transitions"]["desktop"], 1)
        self.assertEqual(session_report["wrap_transitions"]["total"], 2)
        self.assertEqual(group["phase"], "stop")
        self.assertEqual(group["grade"]["status"], "ungraded")
        self.assertIn("insufficient_samples", group["grade"]["reasons"])

    def test_sessions_directions_and_edges_never_pair_across_boundaries(self):
        rows_a = [
            {"camera_frame": 0, "phone": absent_reading(), "desktop": absent_reading()},
            {"camera_frame": 1, "phone": frame_reading(5), "desktop": absent_reading()},
            {"camera_frame": 2,
             "phone": frame_reading(6, edge=0),
             "desktop": frame_reading(6, direction="light_to_dark", edge=1)},
            {"camera_frame": 3,
             "phone": frame_reading(7, edge=0),
             "desktop": frame_reading(7, edge=2)},
        ]
        rows_b = [
            {"camera_frame": 0, "phone": absent_reading(), "desktop": absent_reading()},
            {"camera_frame": 1, "phone": absent_reading(), "desktop": frame_reading(5)},
        ]
        doc = base_doc([
            session(0, 0, "synthetic-phone-a", rows_a),
            session(0, 1, "synthetic-phone-a", rows_b),
        ])
        report = dual_screen_latency.analyze(doc)
        self.assertEqual(report["summary"]["paired_count"], 0)
        self.assertEqual(report["summary"]["raw_denominator"], 6)
        self.assertEqual(report["summary"]["pairable_rate"], 0.0)
        session_zero = report["sessions"][0]
        session_one = report["sessions"][1]
        self.assertEqual(session_zero["session_generation"], 0)
        self.assertEqual(session_one["session_generation"], 1)
        # Same session, phone and desktop disagree on direction/edge identity.
        self.assertEqual(session_zero["identity_mismatch_frames"], 2)
        self.assertEqual(
            [item["source_seq"]
             for item in session_zero["identity_mismatch_details"]],
            [6, 7],
        )
        # Generation 1 desktop-only frame 5 must not pair with generation 0 phone.
        self.assertEqual(session_one["pairing_groups"][0]["unpaired_by_reason"],
                         {"phone_only": 0, "desktop_only": 1})
        gen0_groups = session_zero["pairing_groups"]
        self.assertEqual(sum(group["paired_count"] for group in gen0_groups), 0)
        self.assertEqual(sum(group["unpaired_by_reason"]["phone_only"]
                             for group in gen0_groups), 3)


class CoverageAndFailureTest(unittest.TestCase):
    def test_occlusion_unreadable_absent_unknown_and_gaps_are_classified(self):
        rows = [
            {"camera_frame": 0, "phone": absent_reading(), "desktop": absent_reading()},
            {"camera_frame": 1, "phone": frame_reading(0),
             "desktop": {"state": "occluded"}},
            {"camera_frame": 2, "phone": frame_reading(0),
             "desktop": {"state": "occluded"}},
            {"camera_frame": 3, "phone": {"state": "unreadable"},
             "desktop": frame_reading(1)},
            {"camera_frame": 5, "phone": absent_reading(),
             "desktop": frame_reading(1)},
            {"camera_frame": 6, "phone": frame_reading(4),
             "desktop": absent_reading()},
            {"camera_frame": 7, "phone": frame_reading(4),
             "desktop": frame_reading(4)},
            {"camera_frame": 8, "phone": frame_reading(5),
             "desktop": frame_reading(4)},
            {"camera_frame": 9, "phone": frame_reading(5),
             "desktop": frame_reading(5)},
            {"camera_frame": 10, "phone": frame_reading(9999),
             "desktop": frame_reading(5)},
            {"camera_frame": 11, "phone": frame_reading(5),
             "desktop": frame_reading(5), "camera_duplicate": True},
            {"camera_frame": 12, "phone": frame_reading(5),
             "desktop": frame_reading(5)},
        ]
        # Input rows may be out of order; processing sorts by camera_frame.
        rows = [rows[1], rows[0]] + rows[2:]
        doc = base_doc(
            [session(0, 0, "synthetic-phone-a", rows)],
            known_frames=[0, 1, 4, 5],
        )
        report = dual_screen_latency.analyze(doc)
        session_report = report["sessions"][0]
        group = session_report["pairing_groups"][0]
        self.assertEqual(group["raw_denominator"], 4)
        self.assertEqual(group["paired_count"], 2)
        self.assertEqual(group["unpaired_by_reason"],
                         {"phone_only": 1, "desktop_only": 1})
        self.assertEqual(group["pairable_rate"], 0.5)
        self.assertEqual([pair["source_seq"] for pair in group["pairs"]], [4, 5])
        for pair in group["pairs"]:
            self.assertAlmostEqual(pair["difference_ms"], 4.166667, places=5)
        self.assertEqual(group["missing_source_frames_in_gaps"], 2)
        self.assertEqual(group["source_gap_count"], 1)
        self.assertEqual(session_report["capture_gap_frames"], 1)
        self.assertEqual(session_report["capture_gap_runs"], 1)
        self.assertEqual(session_report["input_rows_reordered"], 1)
        self.assertEqual(session_report["camera_duplicate_frames"], 1)
        self.assertEqual(session_report["identity_mismatch_frames"], 0)
        phone = session_report["dispositions"]["phone"]
        desktop = session_report["dispositions"]["desktop"]
        self.assertEqual(phone["unknown_frame"], 1)
        self.assertEqual(phone["unreadable"], 1)
        self.assertEqual(phone["absent"], 2)
        self.assertEqual(desktop["occluded"], 2)
        self.assertEqual(desktop["absent"], 2)
        self.assertEqual(phone["first_visible"], 3)
        self.assertEqual(desktop["first_visible"], 3)
        # A skipped source number is reported as a gap, never as a zero sample.
        self.assertNotIn(0.0, [pair["difference_ms"] for pair in group["pairs"]])

    def test_unknown_frame_is_excluded_when_manifest_is_supplied(self):
        rows = [
            {"camera_frame": 0, "phone": absent_reading(), "desktop": absent_reading()},
            {"camera_frame": 1, "phone": frame_reading(7),
             "desktop": absent_reading()},
            {"camera_frame": 2, "phone": frame_reading(7),
             "desktop": frame_reading(7)},
            {"camera_frame": 3, "phone": frame_reading(7),
             "desktop": frame_reading(77)},
        ]
        doc = base_doc(
            [session(0, 0, "synthetic-phone-a", rows)],
            known_frames=[7],
        )
        report = dual_screen_latency.analyze(doc)
        session_report = report["sessions"][0]
        group = session_report["pairing_groups"][0]
        self.assertEqual(group["paired_count"], 1)
        self.assertEqual(group["raw_denominator"], 1)
        self.assertEqual(group["pairs"][0]["desktop_camera_frame"], 2)
        self.assertEqual(session_report["dispositions"]["desktop"]["unknown_frame"], 1)
        self.assertEqual(report["source"]["known_frame_count"], 1)
        self.assertTrue(report["source"]["known_frames_supplied"])


def variable_lag_observations(lags_frames, *, direction="dark_to_light",
                              edge=0, step=4):
    """Fixed-rate 200 fps timeline with one source frame per pair.

    Phone first shows source frame i at camera frame step*i; desktop first
    shows it lags_frames[i] camera frames later (5 ms per camera frame).
    lags_frames must be non-decreasing so desktop frames stay ordered.
    """
    count = len(lags_frames)
    phone_start = [step * index for index in range(count)]
    desktop_start = [
        phone_start[index] + lags_frames[index] for index in range(count)
    ]
    total = desktop_start[-1] + 4
    observations = []
    for camera_frame in range(total):
        phone_index = min(count - 1, camera_frame // step)
        desktop_index = None
        for index in range(count):
            if desktop_start[index] <= camera_frame:
                desktop_index = index
            else:
                break
        if desktop_index is None:
            desktop_reading = absent_reading()
        else:
            desktop_reading = frame_reading(
                desktop_index, direction=direction, edge=edge
            )
        observations.append({
            "camera_frame": camera_frame,
            "phone": frame_reading(
                phone_index, direction=direction, edge=edge
            ),
            "desktop": desktop_reading,
        })
    return observations


def grading_doc(lags_frames, *, fps=200.0):
    return base_doc([
        session(0, 0, "synthetic-phone-a",
                variable_lag_observations(lags_frames))
    ], fps=fps)


class GradingTest(unittest.TestCase):
    def test_minimum_40_paired_samples_is_required_for_a_grade(self):
        enough = dual_screen_latency.analyze(grading_doc([5] * 40))
        group = enough["sessions"][0]["pairing_groups"][0]
        self.assertEqual(group["paired_count"], 40)
        self.assertAlmostEqual(group["stats_ms"]["p50"], 25.0, places=6)
        self.assertEqual(group["grade"]["status"], "graded")
        self.assertEqual(group["grade"]["level"], "excellent")
        self.assertEqual(group["grade"]["label"], "优秀")

        short = dual_screen_latency.analyze(grading_doc([5] * 39))
        group = short["sessions"][0]["pairing_groups"][0]
        self.assertEqual(group["paired_count"], 39)
        self.assertAlmostEqual(group["stats_ms"]["p50"], 25.0, places=6)
        self.assertEqual(group["grade"]["status"], "ungraded")
        self.assertIsNone(group["grade"]["level"])
        self.assertEqual(group["grade"]["label"], "证据不足")
        self.assertEqual(group["grade"]["reasons"], ["insufficient_samples"])
        self.assertEqual(short["summary"]["graded_group_count"], 0)
        self.assertEqual(short["summary"]["ungraded_group_count"], 1)

    def test_lat05_thresholds_choose_highest_simultaneous_level(self):
        cases = [
            # p50=25, p95=40 -> excellent boundary is inclusive.
            ([5] * 20 + [8] * 20, "excellent", "优秀", []),
            # p50=20 <=25, p95=45 >40 -> good (p50<=40, p95<=60).
            ([4] * 20 + [9] * 20, "good", "良好", []),
            # p50=30 >25, p95=50 <=60 -> good.
            ([6] * 20 + [10] * 18 + [12] * 2, "good", "良好", []),
            # p50=50 >40, p95=70 <=80 -> acceptable.
            ([10] * 20 + [14] * 18 + [16] * 2, "acceptable", "可接受", []),
            # p50=60 >55 -> needs_optimization, report p50 exceeded.
            ([12] * 40, "needs_optimization", "需优化", ["p50_ms"]),
            # p50=50 <=55, p95=85 >80 -> needs_optimization, p95 exceeded.
            ([10] * 36 + [17] * 4, "needs_optimization", "需优化", ["p95_ms"]),
        ]
        for lags, level, label, exceeded in cases:
            with self.subTest(level=level, lags=lags[-1]):
                report = dual_screen_latency.analyze(grading_doc(lags))
                group = report["sessions"][0]["pairing_groups"][0]
                self.assertEqual(group["paired_count"], 40)
                self.assertEqual(group["grade"]["status"], "graded")
                self.assertEqual(group["grade"]["level"], level)
                self.assertEqual(group["grade"]["label"], label)
                self.assertEqual(
                    [item["metric"] for item in group["grade"]["exceeded"]],
                    exceeded,
                )

    def test_camera_duplicate_rows_are_reported_with_reading_reconciliation(self):
        rows = [
            {"camera_frame": 0, "phone": absent_reading(), "desktop": absent_reading()},
            {"camera_frame": 1, "phone": frame_reading(0),
             "desktop": absent_reading()},
            {"camera_frame": 2, "phone": frame_reading(0),
             "desktop": frame_reading(0), "camera_duplicate": True},
            {"camera_frame": 3, "phone": frame_reading(0),
             "desktop": frame_reading(0)},
        ]
        report = dual_screen_latency.analyze(
            base_doc([session(0, 0, "synthetic-phone-a", rows)])
        )
        session_report = report["sessions"][0]
        self.assertEqual(session_report["camera_duplicate_frames"], 1)
        self.assertEqual(session_report["camera_duplicate_readings_skipped"], 2)
        total = (
            sum(session_report["dispositions"]["phone"].values())
            + sum(session_report["dispositions"]["desktop"].values())
        )
        self.assertEqual(
            total + session_report["camera_duplicate_readings_skipped"],
            session_report["reading_count"],
        )

    def test_wrap_alignment_when_second_screen_starts_after_wrap(self):
        values = [131071, 0, 1]
        rows = []
        for cf in range(16):
            phone_index = min(2, cf // 4)
            phone = frame_reading(values[phone_index], direction="light_to_dark",
                                  edge=3)
            if cf < 8:
                desktop = absent_reading()
            elif cf < 12:
                desktop = frame_reading(0, direction="light_to_dark", edge=3)
            else:
                desktop = frame_reading(1, direction="light_to_dark", edge=3)
            rows.append({"camera_frame": cf, "phone": phone, "desktop": desktop})
        report = dual_screen_latency.analyze(
            base_doc([session(0, 0, "synthetic-phone-a", rows)])
        )
        group = report["sessions"][0]["pairing_groups"][0]
        self.assertEqual([pair["source_seq"] for pair in group["pairs"]],
                         [131072, 131073])
        for pair in group["pairs"]:
            self.assertAlmostEqual(pair["difference_ms"], 16.666667, places=5)
        self.assertEqual(report["sessions"][0]["wrap_transitions"]["phone"], 1)
        self.assertEqual(report["sessions"][0]["wrap_transitions"]["desktop"], 0)

    def test_low_camera_rate_and_incomplete_bounds_are_ungraded(self):
        low_rate = dual_screen_latency.analyze(base_doc([
            session(0, 0, "synthetic-phone-a",
                    fixed_rate_observations(list(range(48)), desktop_lag=4))
        ], fps=60.0))
        group = low_rate["sessions"][0]["pairing_groups"][0]
        self.assertEqual(group["grade"]["status"], "ungraded")
        self.assertIsNone(group["grade"]["level"])
        self.assertEqual(group["grade"]["label"], "证据不足")
        self.assertIn("camera_rate_below_120fps", group["grade"]["reasons"])

        at_minimum = dual_screen_latency.analyze(grading_doc([2] * 40, fps=120.0))
        group = at_minimum["sessions"][0]["pairing_groups"][0]
        self.assertAlmostEqual(group["timing_resolution_ms"], 8.333333, places=5)
        self.assertAlmostEqual(group["stats_ms"]["p50"], 16.666667, places=5)
        self.assertEqual(group["grade"]["status"], "graded")
        self.assertEqual(group["grade"]["level"], "excellent")
        below = dual_screen_latency.analyze(grading_doc([2] * 40, fps=119.0))
        group = below["sessions"][0]["pairing_groups"][0]
        self.assertEqual(group["grade"]["status"], "ungraded")
        self.assertIn("camera_rate_below_120fps", group["grade"]["reasons"])

        one_row = base_doc([
            session(0, 0, "synthetic-phone-a", [
                {"camera_frame": 0, "t_ms": 0.0,
                 "phone": frame_reading(7), "desktop": frame_reading(7)},
            ])
        ], timing="per_frame")
        report = dual_screen_latency.analyze(one_row)
        group = report["sessions"][0]["pairing_groups"][0]
        self.assertEqual(group["paired_count"], 1)
        self.assertEqual(group["error_bounds_complete"], False)
        self.assertIsNone(group["error_ms"])
        pair = group["pairs"][0]
        self.assertEqual(pair["bounded"], False)
        self.assertIsNone(pair["difference_lower_ms"])
        self.assertIsNone(pair["difference_upper_ms"])
        self.assertEqual(group["grade"]["status"], "ungraded")
        self.assertIn("incomplete_timing_bounds", group["grade"]["reasons"])
        self.assertEqual(report["camera"]["timing"], "per_frame")


class ValidationAndDeterminismTest(unittest.TestCase):
    def valid_doc(self):
        rows = [
            {"camera_frame": 0, "phone": absent_reading(), "desktop": absent_reading()},
            {"camera_frame": 1, "phone": frame_reading(0),
             "desktop": frame_reading(0),
             "camera_duplicate": False},
        ]
        return base_doc([session(0, 0, "synthetic-phone-a", rows)])

    def test_invalid_inputs_are_rejected_strictly(self):
        cases = []
        doc = self.valid_doc()
        doc["schema"] = "wrong"
        cases.append(doc)
        doc = self.valid_doc()
        doc["evidence"] = "camera"
        cases.append(doc)
        doc = self.valid_doc()
        doc["extra"] = 1
        cases.append(doc)
        doc = self.valid_doc()
        doc["source"]["source_hz"] = 0
        cases.append(doc)
        doc = self.valid_doc()
        doc["source"]["source_hz"] = True
        cases.append(doc)
        doc = self.valid_doc()
        doc["source"]["frame_bar"]["bits"] = 16
        cases.append(doc)
        doc = self.valid_doc()
        doc["source"]["frame_bar"]["modulo"] = 65536
        cases.append(doc)
        doc = self.valid_doc()
        doc["source"]["frame_bar"]["msb_first"] = False
        cases.append(doc)
        doc = self.valid_doc()
        doc["source"]["frame_bar"]["white_is_one"] = False
        cases.append(doc)
        doc = self.valid_doc()
        doc["source"]["known_frames"] = [0, 0]
        cases.append(doc)
        doc = self.valid_doc()
        doc["source"]["known_frames"] = [MOD]
        cases.append(doc)
        doc = self.valid_doc()
        doc["source"]["known_frames"] = "nope"
        cases.append(doc)
        doc = self.valid_doc()
        doc["camera"]["timebase"] = "seconds"
        cases.append(doc)
        doc = self.valid_doc()
        doc["camera"]["timing"] = "unknown"
        cases.append(doc)
        doc = self.valid_doc()
        doc["camera"]["fps"] = 0
        cases.append(doc)
        doc = self.valid_doc()
        doc["camera"]["fps"] = True
        cases.append(doc)
        doc = self.valid_doc()
        del doc["camera"]["fps"]
        cases.append(doc)
        doc = self.valid_doc()
        doc["camera"]["start_ms"] = -1
        cases.append(doc)
        doc = self.valid_doc()
        doc["camera"]["fps"] = 240
        doc["camera"]["timing"] = "per_frame"
        cases.append(doc)
        doc = self.valid_doc()
        doc["camera"]["scan_readout_ms"] = -1
        cases.append(doc)
        doc = self.valid_doc()
        doc["sessions"] = "nope"
        cases.append(doc)
        doc = self.valid_doc()
        doc["sessions"][0]["observations"] = "nope"
        cases.append(doc)
        doc = self.valid_doc()
        doc["sessions"][0]["observations"][1]["t_ms"] = 1.0
        cases.append(doc)
        doc = self.valid_doc()
        doc["sessions"][0]["observations"][1]["camera_frame"] = 0
        cases.append(doc)
        doc = self.valid_doc()
        doc["sessions"][0]["observations"][1]["camera_frame"] = True
        cases.append(doc)
        doc = self.valid_doc()
        doc["sessions"][0]["observations"][1]["camera_duplicate"] = 1
        cases.append(doc)
        doc = self.valid_doc()
        doc["sessions"][0]["observations"][1]["phone"] = 1
        cases.append(doc)
        doc = self.valid_doc()
        doc["sessions"][0]["observations"][1]["phone"] = {"state": "blur"}
        cases.append(doc)
        doc = self.valid_doc()
        doc["sessions"][0]["observations"][1]["phone"] = {
            "state": "unreadable", "frame": 1,
        }
        cases.append(doc)
        doc = self.valid_doc()
        doc["sessions"][0]["observations"][1]["phone"] = {
            "state": "frame", "frame": 0, "direction": "dark_to_light",
            "event_edge": 0, "t_ms": 0.0,
        }
        cases.append(doc)
        doc = self.valid_doc()
        doc["sessions"][0]["observations"][1]["phone"] = {
            "state": "frame", "frame": MOD, "direction": "dark_to_light",
            "event_edge": 0,
        }
        cases.append(doc)
        doc = self.valid_doc()
        doc["sessions"][0]["observations"][1]["phone"] = {
            "state": "frame", "frame": True, "direction": "dark_to_light",
            "event_edge": 0,
        }
        cases.append(doc)
        doc = self.valid_doc()
        doc["sessions"][0]["observations"][1]["phone"] = {
            "state": "frame", "frame": 0, "direction": "left",
            "event_edge": 0,
        }
        cases.append(doc)
        doc = self.valid_doc()
        doc["sessions"][0]["observations"][1]["phone"] = {
            "state": "frame", "frame": 0, "direction": "dark_to_light",
            "event_edge": -1,
        }
        cases.append(doc)
        doc = self.valid_doc()
        doc["sessions"][0]["observations"][1]["phone"] = {
            "state": "frame", "frame": 0, "direction": "dark_to_light",
            "event_edge": 0, "scan_offset_ms": True,
        }
        cases.append(doc)
        doc = self.valid_doc()
        doc["sessions"][0]["observations"][1]["phone"] = {
            "state": "frame", "frame": 0, "direction": "dark_to_light",
            "event_edge": 0, "error_bound_ms": -0.1,
        }
        cases.append(doc)
        doc = self.valid_doc()
        doc["camera"]["scan_readout_ms"] = 2.0
        doc["sessions"][0]["observations"][1]["phone"]["scan_offset_ms"] = 2.5
        cases.append(doc)
        doc = self.valid_doc()
        doc["sessions"][0]["run_id"] = -1
        cases.append(doc)
        doc = self.valid_doc()
        doc["sessions"][0]["session_generation"] = True
        cases.append(doc)
        doc = self.valid_doc()
        doc["sessions"][0]["device_id"] = " "
        cases.append(doc)
        doc = self.valid_doc()
        doc["sessions"][0]["unknown"] = 1
        cases.append(doc)
        doc = self.valid_doc()
        doc["sessions"].append(copy.deepcopy(doc["sessions"][0]))
        cases.append(doc)
        doc = self.valid_doc()
        doc["sessions"][0]["source_sequence_offset"] = -1
        cases.append(doc)
        doc = self.valid_doc()
        doc["sessions"][0]["observations"][1]["desktop"] = {
            "state": "frame", "frame": 1, "direction": "light_to_dark",
            "event_edge": 0,
        }
        doc["sessions"][0]["observations"].append({
            "camera_frame": 2,
            "phone": frame_reading(1),
            "desktop": absent_reading(),
        })
        cases.append(doc)
        # per-frame strict timing checks
        doc = base_doc([session(0, 0, "synthetic-phone-a", [
            {"camera_frame": 0, "phone": frame_reading(0), "desktop": absent_reading()},
        ])], timing="per_frame")
        cases.append(doc)  # missing t_ms
        doc = base_doc([session(0, 0, "synthetic-phone-a", [
            {"camera_frame": 0, "t_ms": 0.0,
             "phone": frame_reading(0), "desktop": absent_reading()},
            {"camera_frame": 1, "t_ms": 0.0,
             "phone": frame_reading(1), "desktop": absent_reading()},
        ])], timing="per_frame")
        cases.append(doc)  # non-increasing t_ms
        doc = base_doc([session(0, 0, "synthetic-phone-a", [
            {"camera_frame": 0, "t_ms": -1.0,
             "phone": frame_reading(0), "desktop": absent_reading()},
        ])], timing="per_frame")
        cases.append(doc)
        doc = base_doc([session(0, 0, "synthetic-phone-a", [
            {"camera_frame": 0, "t_ms": "0.0",
             "phone": frame_reading(0), "desktop": absent_reading()},
        ])], timing="per_frame")
        cases.append(doc)

        for index, payload in enumerate(cases):
            with self.subTest(case=index):
                with self.assertRaises(ValueError):
                    dual_screen_latency.analyze(payload)

    def test_analysis_is_deterministic_and_does_not_mutate_input(self):
        payload = grading_doc([5] * 40)
        original = copy.deepcopy(payload)
        first = dual_screen_latency.analyze(payload)
        second = dual_screen_latency.analyze(payload)
        self.assertEqual(payload, original)
        self.assertEqual(
            json.dumps(first, sort_keys=True),
            json.dumps(second, sort_keys=True),
        )
        self.assertIn("no phone", " ".join(first["notes"]).lower())
        self.assertTrue(any("never filled" in note for note in first["notes"]))
        self.assertFalse(any("p50" in first["summary"] for _ in [0]))


FIXTURE = DESKTOP / "tests" / "fixtures" / "dual-screen-synthetic.json"
MOTION_HTML = DESKTOP / "fixtures" / "motion.html"


class FixtureAndCliTest(unittest.TestCase):
    def test_synthetic_fixture_covers_t60_dual_screen_scenarios(self):
        payload = json.loads(FIXTURE.read_text(encoding="utf8"))
        self.assertEqual(payload["schema"], "touchweave.dual_screen.v1")
        self.assertEqual(payload["evidence"], "simulated")
        report = dual_screen_latency.analyze(payload)
        self.assertEqual(report["schema"], "touchweave.dual_screen.report.v1")
        self.assertEqual(report["synthetic"], True)
        self.assertEqual(report["camera_evidence_declared"], False)
        self.assertEqual(report["thresholds_applied"], True)
        self.assertEqual(report["min_paired_samples_per_group"], 40)
        self.assertTrue(any("Synthetic/simulated" in note
                            for note in report["notes"]))
        summary = report["summary"]
        self.assertEqual(summary["session_count"], 3)
        self.assertEqual(summary["raw_denominator"], 59)
        self.assertEqual(summary["paired_count"], 56)
        self.assertEqual(summary["unpaired_count"], 3)
        self.assertAlmostEqual(summary["pairable_rate"], 56.0 / 59.0, places=6)
        self.assertEqual(summary["negative_difference_count"], 4)
        self.assertEqual(summary["review_required"], True)
        self.assertEqual(summary["camera_duplicate_frames"], 1)
        self.assertEqual(summary["capture_gap_frames"], 1)
        self.assertEqual(summary["input_rows_reordered"], 1)
        self.assertEqual(summary["wrap_transitions"], 2)
        self.assertEqual(summary["missing_source_frames_in_gaps"], 1)
        self.assertEqual(summary["graded_group_count"], 0)
        self.assertEqual(summary["ungraded_group_count"], 3)
        self.assertEqual(summary["zero_crossing_count"], 5)
        self.assertEqual(summary["dispositions"]["unknown_frame"], 1)
        self.assertEqual(summary["dispositions"]["out_of_order"], 1)
        self.assertEqual(summary["dispositions"]["repeat_reappearance"], 1)
        self.assertEqual(summary["dispositions"]["unreadable"], 4)
        self.assertEqual(summary["dispositions"]["occluded"], 8)

        session_a, session_w, session_n = report["sessions"]
        self.assertEqual(
            (session_a["run_id"], session_w["run_id"], session_n["run_id"]),
            (1, 2, 3),
        )
        group = session_a["pairing_groups"][0]
        self.assertEqual(group["phase"], "static")
        self.assertEqual(group["raw_denominator"], 47)
        self.assertEqual(group["paired_count"], 44)
        self.assertAlmostEqual(group["pairable_rate"], 44.0 / 47.0, places=6)
        self.assertEqual(group["unpaired_by_reason"],
                         {"phone_only": 1, "desktop_only": 2})
        self.assertEqual(group["missing_source_frames_in_gaps"], 1)
        self.assertAlmostEqual(group["stats_ms"]["p50"], 16.666667, places=5)
        self.assertAlmostEqual(group["stats_ms"]["p95"], 16.666667, places=5)
        self.assertAlmostEqual(group["stats_ms"]["max"], 16.666667, places=5)
        # Occluded/unreadable rows no longer tighten lower bounds: the
        # synthetic occlusion gap widens error_ms and one pair crosses zero,
        # so the conservative rule leaves this group ungraded.
        self.assertAlmostEqual(group["error_ms"], 20.833333, places=5)
        self.assertEqual(group["error_bounds_complete"], True)
        self.assertEqual(group["negative_difference_count"], 0)
        self.assertEqual(group["zero_crossing_count"], 1)
        self.assertEqual(group["grade"]["status"], "ungraded")
        self.assertIsNone(group["grade"]["level"])
        self.assertEqual(group["grade"]["label"], "证据不足")
        self.assertEqual(group["grade"]["reasons"], ["interval_crosses_zero"])
        self.assertEqual(group["grade"]["exceeded"], [])

        wrap_group = session_w["pairing_groups"][0]
        self.assertEqual(wrap_group["phase"], "stop")
        self.assertEqual(wrap_group["paired_count"], 8)
        self.assertEqual(
            [pair["source_seq"] for pair in wrap_group["pairs"]],
            list(range(131070, 131078)),
        )
        self.assertEqual(session_w["wrap_transitions"]["total"], 2)
        self.assertEqual(session_w["dispositions"]["phone"]["out_of_order"], 0)
        self.assertEqual(wrap_group["grade"]["status"], "ungraded")
        self.assertEqual(wrap_group["grade"]["reasons"], ["insufficient_samples"])

        neg_group = session_n["pairing_groups"][0]
        self.assertEqual(neg_group["phase"], "fast")
        self.assertEqual(neg_group["paired_count"], 4)
        self.assertEqual(neg_group["negative_difference_count"], 4)
        self.assertEqual(neg_group["review_required"], True)
        self.assertAlmostEqual(neg_group["stats_ms"]["min"], -16.666667, places=5)
        self.assertEqual(neg_group["grade"]["status"], "ungraded")
        self.assertIsNone(neg_group["grade"]["level"])
        self.assertEqual(neg_group["grade"]["label"], "证据不足")

        external = copy.deepcopy(payload)
        external["evidence"] = "external_camera"
        external_report = dual_screen_latency.analyze(external)
        self.assertEqual(external_report["synthetic"], False)
        self.assertEqual(external_report["camera_evidence_declared"], True)
        self.assertTrue(any("external camera" in note
                            for note in external_report["notes"]))

    def test_cli_json_markdown_out_and_invalid_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cli = [sys.executable, "-I", str(DESKTOP / "dual_screen_latency.py")]
            json_run = subprocess.run(
                cli + [str(FIXTURE), "--format", "json"],
                capture_output=True, text=True, encoding="utf8",
            )
            self.assertEqual(json_run.returncode, 0, json_run.stderr)
            parsed = json.loads(json_run.stdout)
            self.assertEqual(parsed["schema"], "touchweave.dual_screen.report.v1")
            self.assertEqual(parsed["summary"]["paired_count"], 56)

            md_run = subprocess.run(
                cli + [str(FIXTURE), "--format", "markdown"],
                capture_output=True, text=True, encoding="utf8",
            )
            self.assertEqual(md_run.returncode, 0, md_run.stderr)
            for token in (
                "TouchWeave dual-screen same-frame latency report",
                "thresholds_applied: true",
                "raw_denominator",
                "pairable_rate",
                "error_ms",
                "grade: ungraded none",
                "interval_crosses_zero",
                "unexplained_negative_difference",
                "证据不足",
                "negative_difference_count",
                "never filled",
            ):
                self.assertIn(token, md_run.stdout)

            out_path = root / "report.json"
            out_run = subprocess.run(
                cli + [str(FIXTURE), "--format", "json", "--out", str(out_path)],
                capture_output=True, text=True, encoding="utf8",
            )
            self.assertEqual(out_run.returncode, 0, out_run.stderr)
            self.assertEqual(
                json.loads(out_path.read_text(encoding="utf8"))["schema"],
                "touchweave.dual_screen.report.v1",
            )

            bad_json = root / "bad.json"
            bad_json.write_text("{", encoding="utf8")
            for bad in (bad_json, root / "missing.json"):
                run = subprocess.run(
                    cli + [str(bad), "--format", "json"],
                    capture_output=True, text=True, encoding="utf8",
                )
                self.assertEqual(run.returncode, 2)
                self.assertIn("error", run.stderr.lower())

            bad_schema = root / "bad-schema.json"
            bad_schema.write_text(
                json.dumps({"schema": "other", "sessions": []}), encoding="utf8"
            )
            run = subprocess.run(
                cli + [str(bad_schema), "--format", "json"],
                capture_output=True, text=True, encoding="utf8",
            )
            self.assertEqual(run.returncode, 2)

    def test_frame_bar_and_phase_schedule_reuse_motion_html(self):
        html = MOTION_HTML.read_text(encoding="utf8")
        self.assertEqual(dual_screen_latency.FRAME_BAR_BITS, 17)
        self.assertEqual(dual_screen_latency.FRAME_BAR_MODULO, 1 << 17)
        self.assertIn("var BAR_BITS = 17;", html)
        self.assertIn("var BAR_MODULO = 1 << BAR_BITS;", html)
        self.assertIn("msb_first: true", html)
        self.assertIn("white_is_one: true", html)
        self.assertEqual(dual_screen_latency.MOTION_CYCLE_FRAMES, 900)
        self.assertEqual(
            [(phase[0], phase[2], phase[3])
             for phase in dual_screen_latency.MOTION_PHASES],
            [
                ("static", 120, 0),
                ("uniform", 180, 240),
                ("fast", 180, 960),
                ("stop", 120, 0),
                ("resume", 180, 240),
                ("settle", 120, 0),
            ],
        )
        for phase_id, _label, frames, velocity in dual_screen_latency.MOTION_PHASES:
            snippet = 'id: "%s"' % phase_id
            self.assertIn(snippet, html)
            self.assertIn("frames: %d" % frames, html)
            self.assertIn("velocity_px_per_s: %d" % velocity, html)


    def test_device_switch_does_not_pair(self):
        phone_rows = [
            {"camera_frame": 0, "phone": absent_reading(), "desktop": absent_reading()},
            {"camera_frame": 1, "phone": frame_reading(5), "desktop": absent_reading()},
        ]
        desktop_rows = [
            {"camera_frame": 0, "phone": absent_reading(), "desktop": absent_reading()},
            {"camera_frame": 1, "phone": absent_reading(), "desktop": frame_reading(5)},
        ]
        doc = base_doc([
            session(0, 0, "synthetic-phone-a", phone_rows),
            session(0, 0, "synthetic-phone-b", desktop_rows),
        ])
        report = dual_screen_latency.analyze(doc)
        self.assertEqual(report["summary"]["session_count"], 2)
        self.assertEqual(report["summary"]["paired_count"], 0)
        self.assertEqual(report["summary"]["raw_denominator"], 2)
        for session_report in report["sessions"]:
            group = session_report["pairing_groups"][0]
            self.assertEqual(group["paired_count"], 0)
            self.assertEqual(group["raw_denominator"], 1)


class TimingInvariantAndReviewRuleTest(unittest.TestCase):
    def test_per_frame_scan_offset_backward_effective_time_is_rejected(self):
        rows = [
            {"camera_frame": 0, "t_ms": 0.0,
             "phone": absent_reading(), "desktop": absent_reading()},
            {"camera_frame": 1, "t_ms": 10.0,
             "phone": frame_reading(0, scan_offset_ms=2.0),
             "desktop": absent_reading()},
            {"camera_frame": 2, "t_ms": 11.0,
             "phone": frame_reading(1, scan_offset_ms=-2.0),
             "desktop": absent_reading()},
        ]
        doc = base_doc(
            [session(0, 0, "synthetic-phone-a", rows)], timing="per_frame"
        )
        with self.assertRaises(ValueError):
            dual_screen_latency.analyze(doc)

    def test_fixed_rate_scan_offset_backward_effective_time_is_rejected(self):
        rows = [
            {"camera_frame": 0,
             "phone": absent_reading(),
             "desktop": frame_reading(0, scan_offset_ms=0.0)},
            {"camera_frame": 1,
             "phone": absent_reading(),
             "desktop": frame_reading(1, scan_offset_ms=-10.0)},
        ]
        doc = base_doc([session(0, 0, "synthetic-phone-a", rows)])
        with self.assertRaises(ValueError):
            dual_screen_latency.analyze(doc)

    def test_bounded_pairs_always_keep_order_and_non_negative_error(self):
        payload = json.loads(FIXTURE.read_text(encoding="utf8"))
        report = dual_screen_latency.analyze(payload)
        checked = 0
        for session_report in report["sessions"]:
            for group in session_report["pairing_groups"]:
                for pair in group["pairs"]:
                    if pair["bounded"]:
                        checked += 1
                        self.assertLessEqual(
                            pair["difference_lower_ms"],
                            pair["difference_upper_ms"],
                        )
                        self.assertGreaterEqual(pair["error_bound_ms"], 0.0)
        self.assertGreater(checked, 0)

    def test_occluded_and_unreadable_rows_do_not_tighten_lower_bound(self):
        for state in ("occluded", "unreadable"):
            with self.subTest(state=state):
                rows = [
                    {"camera_frame": 0, "t_ms": 0.0,
                     "phone": absent_reading(), "desktop": absent_reading()},
                    {"camera_frame": 1, "t_ms": 10.0,
                     "phone": frame_reading(0), "desktop": frame_reading(0)},
                    {"camera_frame": 2, "t_ms": 100.0,
                     "phone": {"state": state}, "desktop": {"state": state}},
                    {"camera_frame": 3, "t_ms": 200.0,
                     "phone": frame_reading(1), "desktop": frame_reading(1)},
                ]
                doc = base_doc(
                    [session(0, 0, "synthetic-phone-a", rows)],
                    timing="per_frame",
                )
                group = dual_screen_latency.analyze(doc)["sessions"][0][
                    "pairing_groups"
                ][0]
                pair = [
                    item for item in group["pairs"]
                    if item["source_seq"] == 1
                ][0]
                self.assertAlmostEqual(
                    pair["difference_lower_ms"], -190.0, places=6
                )
                self.assertAlmostEqual(
                    pair["difference_upper_ms"], 190.0, places=6
                )
                self.assertAlmostEqual(pair["error_bound_ms"], 190.0, places=6)

    def test_unknown_frame_does_not_tighten_lower_bound(self):
        rows = [
            {"camera_frame": 0, "t_ms": 0.0,
             "phone": absent_reading(), "desktop": absent_reading()},
            {"camera_frame": 1, "t_ms": 10.0,
             "phone": frame_reading(0), "desktop": frame_reading(0)},
            {"camera_frame": 2, "t_ms": 100.0,
             "phone": frame_reading(5), "desktop": frame_reading(5)},
            {"camera_frame": 3, "t_ms": 200.0,
             "phone": frame_reading(1), "desktop": frame_reading(1)},
        ]
        doc = base_doc(
            [session(0, 0, "synthetic-phone-a", rows)],
            timing="per_frame",
            known_frames=[0, 1],
        )
        session_report = dual_screen_latency.analyze(doc)["sessions"][0]
        self.assertEqual(session_report["dispositions"]["phone"]["unknown_frame"], 1)
        group = session_report["pairing_groups"][0]
        pair = [item for item in group["pairs"] if item["source_seq"] == 1][0]
        self.assertAlmostEqual(pair["difference_lower_ms"], -190.0, places=6)
        self.assertAlmostEqual(pair["difference_upper_ms"], 190.0, places=6)
        self.assertAlmostEqual(pair["error_bound_ms"], 190.0, places=6)

    def test_absent_and_different_known_frame_tighten_lower_bound(self):
        cases = [
            ("absent", absent_reading(), 1),
            ("known_frame", frame_reading(2), 3),
        ]
        for label, middle, target in cases:
            with self.subTest(middle=label):
                rows = [
                    {"camera_frame": 0, "t_ms": 0.0,
                     "phone": absent_reading(), "desktop": absent_reading()},
                    {"camera_frame": 1, "t_ms": 10.0,
                     "phone": frame_reading(0), "desktop": frame_reading(0)},
                    {"camera_frame": 2, "t_ms": 100.0,
                     "phone": middle, "desktop": middle},
                    {"camera_frame": 3, "t_ms": 200.0,
                     "phone": frame_reading(target),
                     "desktop": frame_reading(target)},
                ]
                doc = base_doc(
                    [session(0, 0, "synthetic-phone-a", rows)],
                    timing="per_frame",
                )
                group = dual_screen_latency.analyze(doc)["sessions"][0][
                    "pairing_groups"
                ][0]
                pair = [
                    item for item in group["pairs"]
                    if item["source_seq"] == target
                ][0]
                self.assertAlmostEqual(
                    pair["difference_lower_ms"], -100.0, places=6
                )
                self.assertAlmostEqual(
                    pair["difference_upper_ms"], 100.0, places=6
                )
                self.assertAlmostEqual(pair["error_bound_ms"], 100.0, places=6)

    def test_exact_unrounded_values_control_grade_thresholds(self):
        offset = 0.0000004
        p50_case = grading_doc_with_desktop_offset([5] * 40, offset)
        p50_group = dual_screen_latency.analyze(p50_case)["sessions"][0][
            "pairing_groups"
        ][0]
        self.assertEqual(p50_group["paired_count"], 40)
        self.assertEqual(p50_group["stats_ms"]["p50"], 25.0)
        self.assertEqual(p50_group["grade"]["status"], "graded")
        self.assertEqual(p50_group["grade"]["level"], "good")
        self.assertEqual(p50_group["grade"]["label"], "良好")

        p95_case = grading_doc_with_desktop_offset([5] * 20 + [8] * 20, offset)
        p95_group = dual_screen_latency.analyze(p95_case)["sessions"][0][
            "pairing_groups"
        ][0]
        self.assertEqual(p95_group["stats_ms"]["p50"], 25.0)
        self.assertEqual(p95_group["stats_ms"]["p95"], 40.0)
        self.assertEqual(p95_group["grade"]["status"], "graded")
        self.assertEqual(p95_group["grade"]["level"], "good")
        self.assertEqual(p95_group["grade"]["label"], "良好")

    def test_negative_differences_remain_in_stats_but_never_grade(self):
        doc = base_doc([
            session(
                0, 0, "synthetic-phone-a",
                fixed_rate_observations(
                    list(range(48)), phone_lag=4, desktop_lag=0
                ),
            )
        ])
        group = dual_screen_latency.analyze(doc)["sessions"][0][
            "pairing_groups"
        ][0]
        self.assertEqual(group["raw_denominator"], 48)
        self.assertEqual(group["paired_count"], 48)
        self.assertEqual(group["negative_difference_count"], 48)
        self.assertEqual(group["review_required"], True)
        self.assertEqual(group["stats_ms"]["p50"], -16.666667)
        self.assertEqual(group["stats_ms"]["p95"], -16.666667)
        self.assertEqual(group["grade"]["status"], "ungraded")
        self.assertIsNone(group["grade"]["level"])
        self.assertEqual(group["grade"]["label"], "证据不足")
        self.assertIn(
            "unexplained_negative_difference", group["grade"]["reasons"]
        )
        self.assertEqual(
            group["pairs"][0]["negative_class"], "outside_uncertainty"
        )

    def test_cross_zero_interval_blocks_grading_with_reason(self):
        doc = grading_doc_with_desktop_offset([1] * 40, -0.5)
        group = dual_screen_latency.analyze(doc)["sessions"][0][
            "pairing_groups"
        ][0]
        self.assertEqual(group["paired_count"], 40)
        self.assertGreater(group["stats_ms"]["p50"], 0.0)
        self.assertEqual(group["grade"]["status"], "ungraded")
        self.assertIsNone(group["grade"]["level"])
        self.assertIn("interval_crosses_zero", group["grade"]["reasons"])
        self.assertGreater(group["zero_crossing_count"], 0)
        self.assertTrue(any(pair["crosses_zero"] for pair in group["pairs"]))

    def test_slight_negative_within_uncertainty_is_explicit_and_ungraded(self):
        doc = grading_doc_with_desktop_offset([0] * 40, -0.0001)
        group = dual_screen_latency.analyze(doc)["sessions"][0][
            "pairing_groups"
        ][0]
        self.assertEqual(group["paired_count"], 40)
        self.assertEqual(group["negative_difference_count"], 40)
        self.assertEqual(group["stats_ms"]["p50"], -0.0001)
        self.assertEqual(
            group["negative_within_uncertainty_count"], 40
        )
        self.assertEqual(
            group["negative_outside_uncertainty_count"], 0
        )
        self.assertTrue(
            all(
                pair["negative_class"] == "scan_boundary_within_uncertainty"
                for pair in group["pairs"]
            )
        )
        self.assertEqual(group["grade"]["status"], "ungraded")
        self.assertIn(
            "negative_within_scan_uncertainty", group["grade"]["reasons"]
        )


def grading_doc_with_desktop_offset(lags_frames, offset, *, fps=200.0):
    rows = variable_lag_observations(lags_frames)
    for row in rows:
        if row["desktop"].get("state") == "frame":
            row["desktop"]["scan_offset_ms"] = float(offset)
    return base_doc(
        [session(0, 0, "synthetic-phone-a", rows)], fps=fps
    )


if __name__ == "__main__":
    unittest.main()