"""Offline timing and lifecycle regressions for the Android screen sampler."""

import sys
import time
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import usb_screen_probe as probe
import usb_screen_report as report


class ScreenProbeTests(unittest.TestCase):
    def test_previous_end_does_not_close_on_new_config(self):
        page = probe.Page()
        page.ended.set()
        page.fresh = lambda: True
        self.assertFalse(page.can_end(0))
        page.schedule("motion", 40, 240)
        self.assertFalse(page.can_end(1))
        page.started.set()
        self.assertFalse(page.can_end(1))
        page.ended.set()
        self.assertTrue(page.can_end(1))
        self.assertFalse(page.can_end(0))

    def test_marker_checksum_rejects_overwritten_bits(self):
        def pixels(i):
            word = (11 << 21) | (i << 4) | ((~i) & 15)
            row = bytearray(2400)
            for j in range(25):
                x = round(2400 * (0.12 + 0.76 * (j + 0.5) / 25))
                row[x - 9 : x + 9] = bytes([255 * ((word >> (24 - j)) & 1)]) * 18
            return row

        for i in (0, 1, 40, 131071):
            self.assertEqual(probe.marker(pixels(i)), i)
        row = pixels(32)
        row[315:335] = bytes(20)
        self.assertIsNone(probe.marker(row))
        self.assertIsNone(probe.marker(bytes(2400)))
        self.assertIsNone(probe.marker(bytes([120]) * 2400))

    def test_lock_and_app_switch_never_trigger_navigation(self):
        page = probe.Page()
        page.update("state", {"ready": True, "active": True})
        phone = Mock()
        phone.foreground.side_effect = [ValueError("locked_or_off"), "other", None]
        for _ in range(3):
            probe.return_if_active(phone, page)
        phone.call.assert_not_called()

    def test_lost_page_and_stale_events_do_not_renew_capture(self):
        p = probe.Page()
        p.update("state", {"ready": True, "active": True})
        p.schedule("static", 40, 240)
        p.update("ready", {"generation": 1})
        p.update("ended", {"generation": 1})
        p.schedule("motion", 40, 240)
        p.update("ready", {"generation": 2})
        p.update("ended", {"generation": 1})
        p.update("done", {"generation": 1})
        self.assertFalse(p.can_end(1))
        self.assertIsNone(p.result)
        p.last = time.monotonic() - 1
        self.assertFalse(p.fresh())
        p.update("stop", {})
        p.update("state", {"active": True, "ready": True})
        self.assertFalse(p.fresh())


def sample():
    def sync(t):
        return [[t + i, t + i + 1000.4, t + i + 1000.6, t + i + 1] for i in range(20)]

    stamps = {
        "before": sync(0),
        "browser_before": sync(0),
        "after": sync(11000),
        "browser_after": sync(11000),
        "events": [],
        "trace": [],
        "packets": [],
        "ids": [],
        "count": 40,
        "interval": 240,
        "other_mirror": True,
        "encoder": 1,
        "api": 2,
        "scene": "motion",
    }
    for i in range(1, 41):
        a = 240 * i
        stamps["events"].append([i, a - 7, a - 6, a, a + 1])
        pts = 1000 * (a + 60)
        t = 1000000 * (a + 74)
        stamps["ids"].append(i)
        stamps["trace"].append([pts, 2048, t, t + 50000, t + 1300000])
        stamps["packets"].append([pts, 2048, t + 1002000000, i])
    return stamps


def gfx(stamps):
    rows = []

    def event(t, tag, tid=12):
        rows.append(
            f" surfaceflinger-{tid} ( 12) [003] .... {t // 1000000}.{t % 1000000:06d}: tracing_mark_write: {tag}"
        )

    for pts, *_ in stamps["trace"]:
        event(pts - 4500, "B|12|handlePageFlip")
        event(pts - 4400, "B|12|latchBuffer")
        event(pts - 4050, "E")
        event(pts - 4000, "E")
        event(pts - 3500, "B|12|handleMessageRefresh")
        event(pts - 2400, "B|12|doComposition")
        event(pts - 8, "B|12|queueBuffer", 13)
        event(pts - 6, "B|12|queueBuffer")
        event(pts + 70, "E")
        event(pts + 100, "E")
        event(pts + 800, "B|12|doComposition")
        event(pts + 2000, "B|12|queueBuffer")
        event(pts + 2100, "E")
        event(pts + 2300, "E")
        event(pts + 4300, "E")
        event(pts + 4500, "B|12|queueBuffer")
        event(pts + 4600, "E")
    return [f"# entries-in-buffer/entries-written: {len(rows)}/{len(rows)}", *rows]


class ScreenReportTests(unittest.TestCase):
    def test_same_frame_only_first_occurrence(self):
        s = sample()
        for key in ("packets", "trace", "ids"):
            s[key].pop(5)
        result = probe.summarize(s)
        self.assertEqual(result["matched"], 39)
        self.assertIn("missing_events", result["reasons"])
        self.assertEqual(result["ms"]["raf_to_packet"]["p50"], 76)
        self.assertEqual(result["ms"]["raf_to_dequeue"]["p95"], 74)
        self.assertAlmostEqual(result["ms"]["write_to_receipt"]["p50"], 1.95)
        self.assertFalse(result["eligible_for_default"])
        s["ids"][7] = None
        self.assertIn("unreadable_marker", probe.summarize(s)["reasons"])

    def test_malformed_source_time_and_packet_rejected(self):
        for key, column in [("events", 1), ("trace", 0), ("packets", 1)]:
            s = sample()
            s[key][5][column] = -1
            with self.assertRaises(ValueError):
                probe.summarize(s)
        s = sample()
        s["ids"][5] = 1
        with self.assertRaisesRegex(ValueError, "invalid_id_sequence"):
            probe.summarize(s)
        s = sample()
        s["trace"][4][0] += 10
        with self.assertRaisesRegex(ValueError, "packet_trace"):
            probe.summarize(s)

    def test_wrong_clock_domain_does_not_claim_queue_time(self):
        s = sample()
        for group in ("trace", "packets"):
            for row in s[group]:
                row[0] += 50000000
        result = probe.summarize(s)
        self.assertIn("pts_unverified", result["reasons"])
        self.assertIsNone(result["ms"]["video_pts_to_dequeue"]["p50"])
        self.assertEqual(result["ms"]["raf_to_dequeue"]["p50"], 74)

    def test_clock_drift_or_unknown_scene(self):
        s = sample()
        s["after"] = [[a, b + 9, c + 9, d] for a, b, c, d in s["after"]]
        result = probe.summarize(s)
        self.assertIsNone(result["ms"]["raf_to_dequeue"]["p50"])
        self.assertEqual(result["ms"]["raf_to_packet"]["p50"], 76)
        s["scene"] = "private data"
        with self.assertRaisesRegex(ValueError, "configuration"):
            probe.summarize(s)

    def test_unique_queue_inside_the_same_composition_only(self):
        s = sample()
        s["boot"] = [[-111, 150], [-93, 93]]
        r = report.system_report(s, gfx(s), "boot")
        self.assertEqual(r["queue_intervals"], 80)
        self.assertEqual(r["matched_events"], 40)
        self.assertEqual(r["matched_packets"], 40)
        self.assertEqual(r["pts_minus_queue_start_us"]["p50"], 6)
        self.assertAlmostEqual(r["ms"]["flip_to_queue"]["p50"], 4.494)
        self.assertEqual(r["physical_display"], "not_measured")
        self.assertEqual(r["application_submit"], "not_measured")

    def test_ambiguity_and_multiple_frames_on_one_queue_are_rejected(self):
        intervals = [(100, 120), (121, 180), (200, 320), (500, 600)]
        valid, issues = report.match_queues([10, 121, 206, 214, 290, 505], intervals, 0, 0)
        self.assertEqual(valid, {5: intervals[3]})
        self.assertEqual(
            issues,
            {"outside_trace": 1, "ambiguous": 1, "no_valid_interval": 1, "reused_interval": 2},
        )

    def test_incomplete_trace_and_suspended_clock_are_rejected(self):
        s = sample()
        rows = gfx(s)
        with self.assertRaisesRegex(ValueError, "incomplete_system_trace"):
            report.queue_intervals(rows[:-1])
        with self.assertRaisesRegex(ValueError, "trace_overflow"):
            report.queue_intervals(["# entries-in-buffer/entries-written: 10/12"])
        s["boot"] = [[0, 10], [100000, 100100]]
        with self.assertRaisesRegex(ValueError, "discontinuous_boot_clock"):
            report.clock_adjustment(s, "boot")
        with self.assertRaisesRegex(ValueError, "unknown_trace_clock"):
            report.clock_adjustment(s, "local")
