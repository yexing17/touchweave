"""Synthetic software evidence only. No handset or desktop required."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import usb_timing as u


def burst(t, offset=1000, delay=1):
    return [
        (
            t + i * 5,
            t + i * 5 + offset + delay,
            t + i * 5 + offset + delay + 1,
            t + i * 5 + 2 * delay + 1,
        )
        for i in range(10)
    ]


def fixture(n=40):
    events, decoded, packets = [], [], []
    for i in range(n + 1):
        if i:
            events.append(
                {"seq": i, "color": i % 2, "after_style_ms": 240 * i - 5, "raf_ts_ms": 240 * i}
            )
        decoded.append({"i": i, "offline": True, "luma_center": 255 * (i % 2)})
        end = (1000 + 240 * i + 60) * 10**6
        packets.append(
            {
                "i": i,
                "first_chunk_seq": 2 * i,
                "last_chunk_seq": 2 * i + 1,
                "pts_us": 240000 * i + 700000,
                "byte_first_recv_ns": end - 2 * 10**6,
                "last_byte_recv_ns": end,
            }
        )
    return {
        "total": n,
        "events": events,
        "rafs": [x.copy() for x in events],
        "decoded": decoded,
        "packets": packets,
        "clock": u.Clock(burst(0), burst(11000), 0.1),
        "interval": 240,
    }


class TimingTest(unittest.TestCase):
    def test_independent_clocks_and_no_cross_epoch_absolute_pts(self):
        data = fixture()
        report = u.pair_events(**data)
        self.assertEqual(report["matched"], 40)
        self.assertEqual(report["flags"], [])
        self.assertEqual(report["raf_to_first_ms"]["p50"], 58)
        self.assertEqual(report["raf_to_complete_ms"]["p95"], 60)
        for p in data["packets"]:
            p["pts_us"] += 6000000000
        self.assertEqual(report, u.pair_events(**data))
        self.assertEqual(report["abs_change_raf_to_pts_ms"]["n"], 39)

    def test_missing_edge_does_not_shift_later_flashes(self):
        data = fixture()
        data["decoded"][2]["luma_center"] = 255
        report = u.pair_events(**data)
        self.assertEqual(report["matched"], 38)
        self.assertEqual(report["failures"], {"no_edge_in_window": 2})
        self.assertEqual(report["raf_to_complete_ms"]["max"], 60)
        self.assertIn("insufficient_events", report["flags"])
        self.assertEqual(report["abs_change_pts_to_complete_ms"]["n"], 36)

    def test_unknown_luma_and_duplicate_source_keep_denominator(self):
        data = fixture()
        data["decoded"][3]["luma_center"] = 100
        data["events"].append(data["events"][6])
        del data["rafs"][11]
        result = u.pair_events(**data)
        self.assertEqual(result["events"], 40)
        self.assertEqual(result["matched"], 36)
        self.assertEqual(result["unpaired_transitions"], 2)

    def test_late_by_a_full_colour_cycle_does_not_use_the_next_white(self):
        data = fixture()
        for j in (1, 2, 3):
            p = data["packets"][j]
            p["byte_first_recv_ns"] = p["last_byte_recv_ns"] = (1823 + j) * 10**6
            p["first_chunk_seq"] = 2 * j
        report = u.pair_events(**data)
        self.assertEqual(report["matched"], 38)
        self.assertEqual(report["failures"], {"no_edge_in_window": 1, "ambiguous_edge": 1})
        self.assertGreater(report["packet_timing"]["arrival_gap_ms"]["max"], 600)
        self.assertIn("insufficient_events", report["flags"])
        self.assertEqual(report["events"], 40)

    def test_batched_arrivals_not_masked_by_slow_samples(self):
        data = fixture()
        p, q = data["packets"][4:6]
        p["last_chunk_seq"] = q["first_chunk_seq"] = q["last_chunk_seq"]
        p["last_byte_recv_ns"] = q["byte_first_recv_ns"] = q["last_byte_recv_ns"]
        result = u.pair_events(**data)
        self.assertEqual(result["packet_timing"]["max_batch"], 2)
        self.assertEqual(result["packet_timing"]["completion_batches"], 1)
        self.assertIn("batched_completions", result["flags"])
        self.assertEqual(result["raf_to_complete_ms"]["max"], 300)
        self.assertEqual(result["abs_change_pts_to_complete_ms"]["max"], 240)

    def test_inconsistent_and_unbracketed_clocks_disable_attribution(self):
        for after, code in [
            ([], "clock_missing"),
            (burst(11000, 1010), "clock_drift"),
            (burst(0), "clock_order"),
            (burst(11000, 1000, 8), "clock_uncertain"),
        ]:
            data = fixture()
            data["clock"] = u.Clock(burst(0), after, 0.1)
            result = u.pair_events(**data)
            self.assertEqual(result["failures"], {code: 40})
            self.assertIsNone(result["raf_to_complete_ms"]["p50"])
            self.assertEqual(result["packet_timing"]["packets"], 41)
        self.assertIsNone(u.Clock(burst(500), burst(11000), 0.1).host(240))

    def test_unordered_pts_or_frame_mismatch_rejected(self):
        for field in ("i", "pts_us", "last_byte_recv_ns", "first_chunk_seq"):
            data = fixture()
            data["packets"][3][field] = 0
            with self.assertRaises(ValueError):
                u.pair_events(**data)
        data = fixture()
        data["decoded"].pop()
        with self.assertRaisesRegex(ValueError, "frame_count"):
            u.pair_events(**data)

    def test_overlapping_windows_are_not_greedy(self):
        data = fixture()
        data["rafs"][2]["raf_ts_ms"] -= 10
        result = u.pair_events(**data)
        self.assertEqual(result["matched"], 40)
        data["rafs"][2]["raf_ts_ms"] -= 60
        data["rafs"][2]["after_style_ms"] = data["events"][2]["after_style_ms"] = 646
        result = u.pair_events(**data)
        self.assertEqual(result["raf_to_complete_ms"]["max"], 130)
        data["packets"][1]["last_byte_recv_ns"] = 1651000000
        data["packets"][2]["byte_first_recv_ns"] = 1652000000
        data["packets"][2]["last_byte_recv_ns"] = 1653000000
        result = u.pair_events(**data)
        self.assertEqual(result["failures"]["ambiguous_edge"], 2)

    def test_review_uses_original_rows_and_whitelists_output(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)

            def save(file, data):
                file.write_text(
                    json.dumps(data)
                    if isinstance(data, dict)
                    else "\n".join(json.dumps(x) for x in data),
                    encoding="utf8",
                )

            data = fixture()
            raw, events = [], []
            summary = {
                "schema": "touchweave.echo-baseline-summary.v1",
                "run_id": "PRIVATE",
                "capture_mode": "memory-offline",
                "clock": {"perf_resolution_ms": 0.1},
                "run": {
                    "html_sha256": u.ECHO_PAGE,
                    "server_jar_sha256": u.OFFICIAL,
                    "bitrate_target_bps": 24000000,
                    "max_fps": 60,
                    "flips_per_group": 40,
                    "interval_ms": 240,
                },
            }
            save(root / "summary.json", summary)
            for group in ("static", "motion"):
                d = root / group
                d.mkdir()
                for tag, t0 in [("before_", 0), ("after_", 11000)]:
                    raw.extend(
                        {
                            "tag": tag + group,
                            "t0_ms": a,
                            "t1_ns": b * 1e6,
                            "t2_ns": c * 1e6,
                            "t3_ms": e,
                        }
                        for a, b, c, e in burst(t0)
                    )
                events.extend(
                    dict(x, group=group, runId="PRIVATE", time_origin_ms=1000)
                    for x in data["events"]
                )
                meta = {
                    "group": group,
                    "session": {"width": 2400, "height": 1080},
                    "control_writes": 0,
                    "server_sha256": u.OFFICIAL,
                    "codec_tag": "h264",
                    "max_fps": 60,
                    "bitrate_target_bps": 24000000,
                    "capture_mode": "memory-offline",
                    "offline_decode": True,
                    "packets": 41,
                    "decoded_frames": 41,
                }
                save(d / "capture.meta.json", meta)
                save(d / "capture.packets.jsonl", data["packets"])
                save(d / "capture.decoded.jsonl", data["decoded"])
                (d / "capture.server.log").write_text(
                    "Using video encoder: 'PRIVATE'", encoding="utf8"
                )
            save(root / "clock-sync.jsonl", raw)
            for name in ("auto-events", "auto-raf"):
                save(root / (name + ".jsonl"), events)
            result = u.review(root)
            self.assertEqual(result["motion"]["matched"], 40)
            self.assertNotIn("PRIVATE", json.dumps(result))
            meta["control_writes"] = 1
            save(d / "capture.meta.json", meta)
            with self.assertRaisesRegex(ValueError, "configuration_mismatch"):
                u.review(root)
            events[0]["runId"] = "OTHER"
            save(root / "auto-raf.jsonl", events)
            with self.assertRaisesRegex(ValueError, "mixed_sources"):
                u.review(root)
