"""T70 rule checks. All readings are synthetic, including tests for declared provenance."""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import usb_compare
from test_dual_screen_latency import base_doc, fixed_rate_observations, session


def docs(candidate=5):
    return [
        base_doc(
            [
                session(
                    i,
                    1,
                    "private-test-device",
                    fixed_rate_observations(
                        list(range(44)), desktop_lag=12 if role == "A" else candidate
                    ),
                )
            ]
        )
        for i, role in enumerate(usb_compare.ORDER)
    ]


class CompareTest(unittest.TestCase):
    def test_simulated_improvement_is_never_adoption_evidence(self):
        report = usb_compare.screen(docs(), quality="pass", controls="pass", comparable=True)
        self.assertEqual(report["reasons"], ["no_physical_evidence"])
        self.assertEqual(report["decision"], "keep_default")
        self.assertNotIn("private-test-device", json.dumps(report))
        self.assertEqual(len(report["comparisons"]), 4)
        self.assertTrue(all(x["p50_gain_ms"] > 25 for x in report["comparisons"]))

    def test_declared_camera_still_requires_quality_controls_and_long_run(self):
        items = docs()
        for item in items:
            item["evidence"] = "external_camera"
        pending = usb_compare.screen(items)
        self.assertIn("quality_unknown", pending["reasons"])
        self.assertIn("controls_unknown", pending["reasons"])
        self.assertIn("conditions_not_confirmed", pending["reasons"])
        failed = usb_compare.screen(items, quality="fail", controls="fail", comparable=True)
        self.assertEqual(failed["decision"], "keep_default")
        review = usb_compare.screen(items, quality="pass", controls="pass", comparable=True)
        self.assertEqual(review["decision"], "review_for_long_run")
        self.assertFalse(review["change_default"])

    def test_gain_at_or_inside_measurement_error_is_inconclusive(self):
        for delay in [10, 11, 12]:
            result = usb_compare.screen(docs(delay))
            self.assertIn("no_clear_gain", result["reasons"])

    def test_opposite_order_can_veto_and_bad_tail_cannot_be_averaged_away(self):
        rows = docs()
        rows[-1]["sessions"][0]["observations"] = fixed_rate_observations(
            list(range(44)), desktop_lag=13
        )
        self.assertIn("no_clear_gain", usb_compare.screen(rows)["reasons"])
        # Last four events arrive much later. The median still improves.
        readings = fixed_rate_observations(list(range(44)), desktop_lag=5)
        slow = fixed_rate_observations(list(range(44)), desktop_lag=18)
        for i in range(165, len(slow)):
            if i < 178:
                slow[i]["desktop"] = readings[164]["desktop"]
        rows[-1]["sessions"][0]["observations"] = readings[:165] + slow[165:]
        result = usb_compare.screen(rows)
        self.assertIn("tail_regression", result["reasons"])
        self.assertNotIn("no_clear_gain", result["reasons"])
        self.assertGreater(result["comparisons"][-1]["p95_penalty_ms"], 20)

    def test_shifted_scene_and_changed_frame_time_are_not_comparable(self):
        items = docs()
        items[1]["sessions"][0]["observations"] = fixed_rate_observations(list(range(1, 45)))
        self.assertIn("different_groups", usb_compare.screen(items)["reasons"])
        items = docs()
        for i, item in enumerate(items):
            item["camera"] = {"timebase": "unified_ms", "timing": "per_frame"}
            for row in item["sessions"][0]["observations"]:
                row["t_ms"] = row["camera_frame"] * (5 if i == 3 else 4)
        self.assertIn("different_groups", usb_compare.screen(items)["reasons"])

    def test_mixed_sessions_insufficient_events_and_missing_orders_block(self):
        items = docs()
        items[2]["sessions"][0]["observations"] = fixed_rate_observations(list(range(39)))
        self.assertIn("ungraded_or_ambiguous", usb_compare.screen(items)["reasons"])
        items[2] = items[1]
        self.assertIn("reused_run", usb_compare.screen(items)["reasons"])
        items[5]["sessions"][0]["device_id"] = "different"
        self.assertIn("different_groups", usb_compare.screen(items)["reasons"])
        with self.assertRaises(ValueError):
            usb_compare.screen(items[:4])
