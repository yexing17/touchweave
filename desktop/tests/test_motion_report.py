"""Motion frame-number sequence analysis tests for T58/T59 supporting evidence."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

DESKTOP = Path(__file__).resolve().parent.parent
if str(DESKTOP) not in sys.path:
    sys.path.insert(0, str(DESKTOP))

import motion_report


def frame_time(index, hz=60.0, start_ms=0.0):
    return round(start_ms + index * 1000.0 / hz, 3)


def sequence(frames, hz=60.0, start_ms=0.0):
    return [
        {"t_ms": frame_time(frame, hz, start_ms), "frame": frame}
        for frame in frames
    ]


def doc(samples, *, source_hz=60.0, evidence="external_presentation", **extra):
    payload = {
        "schema": "touchweave.motion.v1",
        "source_hz": source_hz,
        "evidence": evidence,
        "samples": samples,
    }
    payload.update(extra)
    return payload


class NormalSequenceTest(unittest.TestCase):
    def test_normal_60hz_sequence_metrics_and_evidence_boundaries(self):
        report = motion_report.analyze(doc(sequence(range(120))))
        self.assertEqual(report["schema"], "touchweave.motion.report.v1")
        self.assertEqual(report["thresholds_applied"], False)
        self.assertEqual(report["evidence"], "external_presentation")
        self.assertEqual(report["presentation_evidence"], True)
        self.assertAlmostEqual(report["duration_s"], 1.983, places=3)
        self.assertEqual(report["raw_sample_count"], 120)
        self.assertEqual(report["sample_count"], 120)
        self.assertEqual(report["distinct_frames"], 120)
        self.assertEqual(report["exact_duplicate_samples"], 0)
        self.assertEqual(report["repeat_observations"], 0)
        self.assertEqual(report["repeat_rate"], 0.0)
        self.assertAlmostEqual(report["independent_frame_rate_fps"], 60.0, places=2)
        self.assertAlmostEqual(report["frame_intervals_ms"]["p50"], 16.667, places=2)
        self.assertAlmostEqual(report["frame_intervals_ms"]["p95"], 16.667, places=2)
        self.assertAlmostEqual(report["frame_intervals_ms"]["p99"], 16.667, places=2)
        self.assertAlmostEqual(report["max_stall_ms"], 16.667, places=2)
        self.assertEqual(report["missing_frames"], 0)
        self.assertEqual(report["missing_frame_rate"], 0.0)
        self.assertEqual(report["gap_count"], 0)
        self.assertEqual(report["max_consecutive_missing"], 0)
        self.assertEqual(report["worst_1s_distinct_frames"], 60)
        self.assertEqual(report["quality"]["sampling_adequate"], True)
        self.assertEqual(report["quality"]["duration_sufficient_for_1s_window"], True)
        self.assertEqual(report["quality"]["issues"], [])

        raf = motion_report.analyze(doc(sequence(range(120)), evidence="source_raf"))
        self.assertEqual(raf["presentation_evidence"], False)
        self.assertIn("requestAnimationFrame", raf["evidence_note"])
        simulated = motion_report.analyze(doc(sequence(range(120)), evidence="simulated"))
        self.assertEqual(simulated["presentation_evidence"], False)


class BatchDropTest(unittest.TestCase):
    def test_batch_missing_frames_are_quantified_and_source_basis_is_respected(self):
        frames = [f for f in range(120) if not 30 <= f <= 35]
        report = motion_report.analyze(doc(sequence(frames)))
        self.assertEqual(report["raw_sample_count"], 114)
        self.assertEqual(report["distinct_frames"], 114)
        self.assertEqual(report["first_frame"], 0)
        self.assertEqual(report["last_frame"], 119)
        self.assertEqual(report["expected_source_frames"], 120)
        self.assertEqual(report["expected_basis"], "frame_number_range")
        self.assertEqual(report["missing_frames"], 6)
        self.assertAlmostEqual(report["missing_frame_rate"], 0.05, places=6)
        self.assertEqual(report["gap_count"], 1)
        self.assertEqual(report["max_consecutive_missing"], 6)
        self.assertAlmostEqual(report["max_stall_ms"], 116.667, places=2)
        self.assertAlmostEqual(report["frame_intervals_ms"]["p99"], 16.667, places=2)
        self.assertEqual(report["worst_1s_distinct_frames"], 54)
        self.assertAlmostEqual(report["independent_frame_rate_fps"], 56.976, places=2)

        source_frames = list(frames)
        basis = motion_report.analyze(doc(sequence(frames), source_frames=source_frames))
        self.assertEqual(basis["expected_basis"], "source_frames")
        self.assertEqual(basis["expected_source_frames"], 114)
        self.assertEqual(basis["missing_frames"], 0)
        self.assertEqual(basis["missing_frame_rate"], 0.0)
        self.assertEqual(basis["gap_count"], 0)
        self.assertEqual(basis["max_consecutive_missing"], 0)
        # The 7-frame spacing is observable even when the source itself skipped it.
        self.assertAlmostEqual(basis["max_stall_ms"], 116.667, places=2)
        self.assertEqual(basis["worst_1s_distinct_frames"], 54)


class RepeatedStutterTest(unittest.TestCase):
    def test_repeated_frame_stutter_keeps_raw_and_independent_intervals_separate(self):
        samples = []
        for frame in range(120):
            shown = 20 if 21 <= frame <= 25 else frame
            samples.append({"t_ms": frame_time(frame), "frame": shown})
        report = motion_report.analyze(doc(samples))
        self.assertEqual(report["raw_sample_count"], 120)
        self.assertEqual(report["sample_count"], 120)
        self.assertEqual(report["distinct_frames"], 115)
        self.assertEqual(report["repeat_observations"], 5)
        self.assertAlmostEqual(report["repeat_rate"], 5.0 / 119.0, places=6)
        self.assertEqual(report["repeat_rate_denominator"],
                         "adjacent_sample_pairs_after_exact_duplicate_collapse")
        self.assertAlmostEqual(report["raw_sample_intervals_ms"]["max"], 16.667, places=2)
        self.assertAlmostEqual(report["frame_intervals_ms"]["p50"], 16.667, places=2)
        self.assertAlmostEqual(report["frame_intervals_ms"]["p95"], 16.667, places=2)
        self.assertAlmostEqual(report["frame_intervals_ms"]["p99"], 16.667, places=2)
        self.assertAlmostEqual(report["max_stall_ms"], 100.0, places=2)
        self.assertAlmostEqual(report["independent_frame_rate_fps"], 57.479, places=2)
        self.assertEqual(report["missing_frames"], 5)
        self.assertEqual(report["gap_count"], 1)
        self.assertEqual(report["max_consecutive_missing"], 5)
        self.assertEqual(report["worst_1s_distinct_frames"], 55)
        self.assertEqual(report["quality"]["sampling_adequate"], True)

    def test_oversampled_repeats_do_not_inflate_independent_frame_rate(self):
        samples = []
        for frame in range(120):
            t0 = frame_time(frame)
            samples.append({"t_ms": t0, "frame": frame})
            samples.append({"t_ms": round(t0 + 1000.0 / 120.0, 3), "frame": frame})
        report = motion_report.analyze(doc(samples))
        self.assertEqual(report["raw_sample_count"], 240)
        self.assertEqual(report["sample_count"], 240)
        self.assertEqual(report["distinct_frames"], 120)
        self.assertEqual(report["repeat_observations"], 120)
        self.assertAlmostEqual(report["repeat_rate"], 120.0 / 239.0, places=6)
        self.assertAlmostEqual(report["raw_sample_intervals_ms"]["p50"], 8.333, places=2)
        self.assertAlmostEqual(report["independent_frame_rate_fps"], 60.0, places=2)
        self.assertAlmostEqual(report["max_stall_ms"], 16.667, places=2)
        self.assertEqual(report["missing_frames"], 0)
        self.assertEqual(report["worst_1s_distinct_frames"], 60)

    def test_exact_duplicate_samples_are_counted_and_collapsed(self):
        samples = [
            {"t_ms": 0.0, "frame": 0},
            {"t_ms": 0.0, "frame": 0},
            {"t_ms": 16.667, "frame": 1},
            {"t_ms": 33.333, "frame": 2},
        ]
        report = motion_report.analyze(doc(samples))
        self.assertEqual(report["raw_sample_count"], 4)
        self.assertEqual(report["sample_count"], 3)
        self.assertEqual(report["exact_duplicate_samples"], 1)
        self.assertEqual(report["distinct_frames"], 3)
        self.assertEqual(report["repeat_observations"], 0)
        self.assertEqual(report["repeat_rate"], 0.0)
        self.assertEqual(report["quality"]["duration_sufficient_for_1s_window"], False)
        self.assertIn("duration_lt_1s_window", report["quality"]["issues"])
        self.assertIsNone(report["worst_1s_distinct_frames"])


class StaticAndQualityTest(unittest.TestCase):
    def test_static_sequence_is_recognized_with_eventless_windows_preserved(self):
        static_samples = [
            {"t_ms": frame_time(index), "frame": 7} for index in range(120)
        ]
        report = motion_report.analyze(doc(static_samples))
        self.assertEqual(report["distinct_frames"], 1)
        self.assertEqual(report["first_frame"], 7)
        self.assertEqual(report["last_frame"], 7)
        self.assertEqual(report["independent_frame_rate_fps"], 0.0)
        self.assertIsNone(report["frame_intervals_ms"])
        self.assertIsNone(report["max_stall_ms"])
        self.assertEqual(report["repeat_observations"], 119)
        self.assertEqual(report["repeat_rate"], 1.0)
        self.assertEqual(report["missing_frames"], 0)
        self.assertEqual(report["missing_frame_rate"], 0.0)
        self.assertEqual(report["gap_count"], 0)
        self.assertEqual(report["max_consecutive_missing"], 0)
        self.assertEqual(report["worst_1s_distinct_frames"], 0)
        self.assertEqual(report["quality"]["sampling_adequate"], True)
        self.assertEqual(report["quality"]["has_independent_intervals"], False)
        self.assertEqual(report["quality"]["issues"], [])

    def test_short_and_sparse_observations_report_insufficiency_explicitly(self):
        short = motion_report.analyze(doc(sequence(range(30))))
        self.assertAlmostEqual(short["duration_s"], 0.483, places=3)
        self.assertIsNone(short["worst_1s_distinct_frames"])
        self.assertEqual(short["quality"]["duration_sufficient_for_1s_window"], False)
        self.assertIn("duration_lt_1s_window", short["quality"]["issues"])
        self.assertAlmostEqual(short["independent_frame_rate_fps"], 60.0, places=2)

        sparse_samples = [
            {"t_ms": round(index * 1000.0 / 30.0, 3), "frame": 7}
            for index in range(60)
        ]
        sparse = motion_report.analyze(doc(sparse_samples))
        self.assertAlmostEqual(sparse["duration_s"], 1.967, places=3)
        self.assertEqual(sparse["quality"]["sampling_adequate"], False)
        self.assertIn("sampling_slower_than_source", sparse["quality"]["sampling_issues"])
        self.assertIn("sampling_slower_than_source", sparse["quality"]["issues"])
        self.assertEqual(sparse["worst_1s_distinct_frames"], 0)

    def test_empty_and_single_sample_inputs_are_explicit(self):
        empty = motion_report.analyze(doc([]))
        self.assertEqual(empty["raw_sample_count"], 0)
        self.assertEqual(empty["duration_s"], 0.0)
        self.assertIsNone(empty["independent_frame_rate_fps"])
        self.assertIsNone(empty["worst_1s_distinct_frames"])
        self.assertEqual(empty["quality"]["sampling_adequate"], False)
        self.assertIn("too_few_samples", empty["quality"]["issues"])

        single = motion_report.analyze(doc([{"t_ms": 0.0, "frame": 0}]))
        self.assertEqual(single["sample_count"], 1)
        self.assertEqual(single["distinct_frames"], 1)
        self.assertIsNone(single["independent_frame_rate_fps"])
        self.assertIsNone(single["repeat_rate"])
        self.assertIsNone(single["frame_intervals_ms"])
        self.assertEqual(single["quality"]["sampling_adequate"], False)
        self.assertIn("too_few_samples", single["quality"]["issues"])

    def test_invalid_inputs_are_rejected(self):
        good = sequence(range(4))
        cases = [
            [],
            {"schema": "wrong", "source_hz": 60, "evidence": "simulated", "samples": good},
            doc(good, source_hz=0),
            doc(good, source_hz=-1),
            doc(good, source_hz=True),
            doc(good, evidence="camera"),
            {"schema": "touchweave.motion.v1", "source_hz": 60, "evidence": "simulated"},
            doc("not-a-list"),
            doc([1]),
            doc([{"t_ms": -1, "frame": 0}]),
            doc([{"t_ms": True, "frame": 0}]),
            doc([{"t_ms": 0, "frame": -1}]),
            doc([{"t_ms": 0, "frame": 1.5}]),
            doc([{"t_ms": 0, "frame": True}]),
            doc([{"t_ms": 10, "frame": 1}, {"t_ms": 9, "frame": 2}]),
            doc([{"t_ms": 0, "frame": 1}, {"t_ms": 10, "frame": 0}]),
            doc([{"t_ms": 0, "frame": 0}, {"t_ms": 0, "frame": 1}]),
            doc(good, source_frames="nope"),
            doc(good, source_frames=[0, -1]),
            doc(good, source_frames=[0, 2, 2, 3]),
            doc(good, source_frames=[0, 2]),
        ]
        for payload in cases:
            with self.subTest(payload=payload):
                with self.assertRaises(ValueError):
                    motion_report.analyze(payload)


class CliAndFixtureShapeTest(unittest.TestCase):
    def test_cli_json_markdown_out_and_invalid_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "samples.json"
            source.write_text(json.dumps(doc(sequence(range(120)))), encoding="utf8")
            cli = [sys.executable, "-I", str(DESKTOP / "motion_report.py")]

            json_run = subprocess.run(
                cli + [str(source), "--format", "json"],
                capture_output=True, text=True, encoding="utf8",
            )
            self.assertEqual(json_run.returncode, 0, json_run.stderr)
            parsed = json.loads(json_run.stdout)
            self.assertEqual(parsed["schema"], "touchweave.motion.report.v1")
            self.assertEqual(parsed["worst_1s_distinct_frames"], 60)

            md_run = subprocess.run(
                cli + [str(source), "--format", "markdown"],
                capture_output=True, text=True, encoding="utf8",
            )
            self.assertEqual(md_run.returncode, 0, md_run.stderr)
            for token in (
                "TouchWeave motion sequence report",
                "duration_s",
                "independent_frame_rate_fps",
                "frame_intervals_ms",
                "max_stall_ms",
                "worst_1s_distinct_frames",
                "sampling_adequate",
                "repeat_rate",
                "thresholds_applied: false",
            ):
                self.assertIn(token, md_run.stdout)

            out_path = root / "report.json"
            out_run = subprocess.run(
                cli + [str(source), "--format", "json", "--out", str(out_path)],
                capture_output=True, text=True, encoding="utf8",
            )
            self.assertEqual(out_run.returncode, 0, out_run.stderr)
            self.assertEqual(
                json.loads(out_path.read_text(encoding="utf8"))["schema"],
                "touchweave.motion.report.v1",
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
            bad_schema.write_text(json.dumps({"schema": "other", "samples": []}), encoding="utf8")
            run = subprocess.run(
                cli + [str(bad_schema), "--format", "json"],
                capture_output=True, text=True, encoding="utf8",
            )
            self.assertEqual(run.returncode, 2)

    def test_page_export_shape_is_accepted_but_keeps_source_raf_boundary(self):
        page_like = {
            "schema": "touchweave.motion.v1",
            "source_hz": 60,
            "evidence": "source_raf",
            "note": "Source requestAnimationFrame timing only; not actual presentation.",
            "phase_schedule": [{"id": "static", "frames": 120}],
            "run_id": 2,
            "started_raf_ms": 1000.0,
            "source_frames": [0, 1, 2, 3],
            "samples": [
                {"raf_ms": 1000.0 + i * 16.667, "t_ms": round(i * 16.667, 3),
                 "frame": i, "changed": True, "phase": "static"}
                for i in range(4)
            ],
        }
        report = motion_report.analyze(page_like)
        self.assertEqual(report["evidence"], "source_raf")
        self.assertEqual(report["presentation_evidence"], False)
        self.assertIn("requestAnimationFrame", report["evidence_note"])
        self.assertEqual(report["expected_basis"], "source_frames")
        self.assertEqual(report["missing_frames"], 0)
        self.assertEqual(report["thresholds_applied"], False)


if __name__ == "__main__":
    unittest.main()
