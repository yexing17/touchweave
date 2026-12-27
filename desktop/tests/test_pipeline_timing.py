"""Regression tests for offline pipe, same-event alignment and rendering timestamps."""

import io
import struct
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import presentation_probe as render
import stream_timing as stream
import usb_screen_probe as screen
from test_usb_screen_probe import sample


def paired():
    data = sample()
    rows = []
    for i, (pts, _, at, _) in enumerate(data["packets"]):
        t = at // 1000 + 8000000
        rows.append([pts, t + 200, t + 5400, t + 5401, i + 1])
    data["rust_stream"] = {"rows": rows, "clock": [[8000000000, 2000], [8000000000, 2000]]}
    return data


class StreamTest(unittest.TestCase):
    def test_event_to_published_uses_only_same_frame_and_exposes_pipe(self):
        res = screen.summarize(paired())["rust_stream"]
        self.assertEqual(res["matched"], 40)
        for field, value in [
            ("receipt_to_decoder", 0.2),
            ("decode", 5.2),
            ("ready_to_publish", 0.001),
            ("receipt_to_publish", 5.401),
            ("pts_to_publish", 21.401),
            ("raf_to_publish", 81.401),
        ]:
            self.assertEqual(res["ms"][field]["p95"], value)
        self.assertEqual(res["all_decode_ms"]["n"], 40)

    def test_decode_shift_is_not_silently_matched_by_pts_or_index(self):
        for column, reason in [(0, "pts_or_marker"), (4, "pts_or_marker"), (2, "order")]:
            data = paired()
            data["rust_stream"]["rows"][2][column] = 0
            result = screen.summarize(data)
            self.assertEqual(result["rust_stream"]["reason"], reason)
            self.assertIn("stream_not_paired", result["reasons"])
            self.assertNotIn("ms", result["rust_stream"])
        data = paired()
        data["rust_stream"]["rows"].pop()
        self.assertEqual(screen.summarize(data)["rust_stream"]["reason"], "count")

    def test_qpc_drift_causality_and_unbracketed_observations(self):
        data = paired()
        data["rust_stream"]["clock"][1][0] += 80000
        self.assertEqual(screen.summarize(data)["rust_stream"]["reason"], "qpc_drift")
        data = paired()
        data["rust_stream"]["rows"][5][1] -= 10000
        self.assertEqual(screen.summarize(data)["rust_stream"]["reason"], "qpc_causality")
        data = paired()
        clock = Mock()
        clock.host.return_value = None
        report = stream.correlate(data, {1: 0}, clock, clock, [])
        self.assertEqual(report["reason"], "outside_calibration")

    def test_short_trial_can_pair_but_is_never_graded(self):
        data = paired()
        data["count"] = 12
        for key in ("trace", "events", "ids", "packets"):
            del data[key][12:]
        del data["rust_stream"]["rows"][12:]
        d = screen.summarize(data)
        self.assertEqual(d["reasons"], ["short_run"])
        self.assertEqual(d["rust_stream"]["matched"], 12)
        self.assertFalse(d["eligible_for_default"])

    def test_pipe_backlog_never_blocks_the_capture_thread(self):
        d = stream.Decoder(Path("fake"), False)
        for _ in range(64):
            d.send(b"x")
        with self.assertRaisesRegex(ValueError, "decoder_backlog"):
            d.send(b"x")
        d.failure = "read"
        with self.assertRaisesRegex(ValueError, "decoder_failed"):
            d.send(b"x")

    def test_decode_footer_must_be_unique_and_final(self):
        for bad in [b"end,1\nend,1\n", b"bad\n", b"end,1\n1,2,3,4,5\n"]:
            d = stream.Decoder(Path("fake"), True)
            d.proc = Mock(stdout=io.BytesIO(bad))
            d.read()
            self.assertEqual(d.failure, "read")
        d = stream.Decoder(Path("fake"), True)
        d.proc = Mock(stdout=io.BytesIO(b"1000,2,3,4,9\nend,1\n"))
        d.read()
        self.assertIsNone(d.failure)
        self.assertEqual(d.end, 1)
        self.assertEqual(d.rows, [[1000, 2, 3, 4, 9]])

    def test_fixture_packet_bounds_and_rotation(self):
        config = struct.pack(">QI", 1 << 62, 2) + b"ab"
        key = struct.pack(">QI", 1 << 61, 3) + b"abc"
        good = stream.HEADER + config + key
        self.assertEqual(stream.access_units(good), [(config, 1 << 61, b"abc")])
        for bad in [
            good[:-1],
            good + stream.END,
            good + config,
            stream.HEADER + key,
            stream.HEADER + config,
            b"",
        ]:
            with self.assertRaises(ValueError):
                stream.access_units(bad)

    def test_full_distribution_not_rolling_window(self):
        rows = [
            [
                i * 10000,
                i * 10000 + 1000,
                i * 10000 + 1100 + (800 if i < 300 else 0),
                i * 10000 + 2000,
                -1,
            ]
            for i in range(400)
        ]
        d = stream.segment(rows, 0)
        self.assertEqual(d["decode_ms"]["n"], 400)
        self.assertEqual(d["decode_ms"]["p50"], 0.9)
        self.assertEqual(d["publish_gap_ms"]["n"], 399)
        self.assertEqual(d["schedule_to_publish_ms"]["p95"], 2)


def trace(late=False):
    stamps = (
        [39000, 39100, 8100, 38000, 39700, 39800, 39900, 40000, 41000, 30000]
        if late
        else [8000, 8100, 8200, 38000, 38100, 39000, 39900, 40000, 41000, 0]
    )
    return "\n".join(
        [f"tw-profile,{int(late)},0"]
        + [f"tw-frame,{i}," + ",".join(map(str, stamps)) for i in range(1, 61)]
        + ["tw-end,60,0,0"]
    )


class RenderTest(unittest.TestCase):
    def test_age_uses_actually_selected_frame(self):
        a = render.analyze(trace())
        b = render.analyze(trace(True))
        self.assertEqual(a["ms"]["age_at_present"]["p50"], 40)
        self.assertEqual(b["ms"]["age_at_present"]["p50"], 10)
        self.assertEqual(b["ms"]["age_after_present"]["p50"], 11)
        self.assertEqual(b["advanced_frames"], 50)
        self.assertEqual(b["skipped_between"], 0)
        self.assertEqual(a["displayed"], "not_measured")

    def test_invalid_render_samples_block_a_run(self):
        good = trace()
        for bad in (
            good.replace("tw-end,60", "tw-end,62"),
            good.replace("tw-end,60,0,0", "tw-end,60,0,1"),
            good.replace("tw-end,60,0,0", "tw-end,60,1,0"),
            good.replace("tw-frame,31,", "tw-frame,30,"),
            good.replace("tw-profile,0", "tw-profile,1"),
            good.replace("8100,8200", "8100,7000"),
            good.replace("tw-profile,0,0", "tw-profile,0,18"),
            good.split("tw-end")[0],
        ):
            with self.assertRaises(ValueError):
                render.analyze(bad)
