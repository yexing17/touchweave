"""Synthetic traces and fake USB. These tests never start a real encoder or ADB."""

import json
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import usb_encoder_probe as probe


def trace():
    def burst(t):
        return [[t + i, t + i + 1000.2, t + i + 1000.3, t + i + 0.5] for i in range(64)]

    rows = {
        "source": [],
        "packets": [],
        "output": [],
        "ids": list(range(180)),
        "scene": "fast",
        "mode": "baseline",
        "encoder": 1,
        "reported": -1,
        "other_mirror": False,
        "before": burst(0),
        "after": burst(4000),
    }
    for i in range(180):
        t = (200 + i * 17) * 10**6
        pts = t // 1000
        rows["source"].append([t - 100000, pts, t + 1000000])
        rows["output"].append([pts, 2048, t + 12000000, t + 12100000, t + 12500000])
        rows["packets"].append([pts, 2048, t + 1014000000, i])
    return rows


class ProbeTest(unittest.TestCase):
    def test_usb_clock_and_exclusive_segments(self):
        result = probe.analyze(trace())
        self.assertEqual(result["matched"], 150)
        self.assertEqual(result["faults"], {})
        self.assertEqual(result["warmup_missing"], 0)
        self.assertEqual(result["ms"]["before_swap_to_dequeue"]["p50"], 12)
        self.assertEqual(result["ms"]["write_start_to_receipt"]["p50"], 1.9)
        self.assertEqual(result["ms"]["before_swap_to_receipt"]["p50"], 14)
        self.assertEqual(result["physical_display"], "not_measured")

    def test_write_can_return_after_delivery(self):
        raw = trace()
        raw["output"][83][4] += 4000000
        result = probe.analyze(raw)
        self.assertEqual(result["ms"]["write_end_to_receipt"]["min"], -2.5)
        self.assertEqual(result["ms"]["write_start_to_receipt"]["n"], 150)
        self.assertEqual(result["faults"], {})

    def test_clock_conflict_preserves_phone_observations_only(self):
        for mode in ("reversed", "drift", "no_sync"):
            raw = trace()
            if mode == "reversed":
                raw["packets"][44][2] -= 4000000
            elif mode == "drift":
                raw["after"] = [[t0, t1 + 7, t2 + 7, t3] for t0, t1, t2, t3 in raw["after"]]
            else:
                raw["before"] = []
            result = probe.analyze(raw)
            self.assertTrue(result["faults"])
            self.assertIsNone(result["ms"]["before_swap_to_receipt"]["p50"])
            self.assertIsNone(result["ms"]["write_start_to_receipt"]["p95"])
            self.assertEqual(result["ms"]["before_swap_to_dequeue"]["n"], 150)

    def test_unpaired_ids_and_warmup_have_separate_denominators(self):
        raw = trace()
        for k in ("packets", "output", "ids"):
            del raw[k][100]
            del raw[k][1]
        raw["ids"][45] = raw["ids"][44]
        raw["ids"][50] = None
        raw["output"][70][0] += 1
        raw["packets"][70][0] += 1
        result = probe.analyze(raw)
        self.assertEqual(result["matched"], 146)
        self.assertEqual(result["warmup_missing"], 1)
        self.assertEqual(
            result["faults"],
            {
                "duplicate_or_reordered": 1,
                "unreadable": 1,
                "pts_mismatch": 1,
                "missing_measured_ids": 4,
            },
        )
        self.assertEqual(result["codec_evidence"], "reject")

    def test_batches_retained_and_wrong_wire_record_rejected(self):
        raw = trace()
        raw["packets"][68][2:] = raw["packets"][69][2:]
        report = probe.analyze(raw)
        self.assertEqual(report["batched_packets"], 2)
        self.assertEqual(report["max_completion_batch"], 2)
        self.assertEqual(report["ms"]["before_swap_to_receipt"]["max"], 31)
        for field in [0, 1]:
            bad = trace()
            bad["packets"][71][field] += 1
            with self.assertRaisesRegex(ValueError, "wire_trace_mismatch"):
                probe.analyze(bad)

    def test_trace_corruption_and_mixed_vendor_runs_are_rejected(self):
        for key, index, value in [
            ("source", 1, -1000),
            ("packets", 3, True),
            ("output", 4, float("nan")),
        ]:
            data = trace()
            data[key][10][index] = value
            with self.assertRaisesRegex(ValueError, "invalid_timestamps"):
                probe.analyze(data)
        data = trace()
        data.update(mode="qti", other_mirror=True)
        with self.assertRaisesRegex(ValueError, "other_mirror_active"):
            probe.analyze(data)

    def test_qti_unverified_ignored_rejected_and_unsupported(self):
        for kind in [1, 2]:
            for reported, status in [
                (-1, "unknown"),
                (0, "reject"),
                (1, "reported_only"),
                (9, "reject"),
            ]:
                self.assertEqual(probe.verdict("qti", kind, reported, True), status)
        for kind in [0, 3]:
            self.assertEqual(probe.verdict("qti", kind, 1, True), "reject")
        self.assertEqual(probe.verdict("qti", 1, 1, False), "reject")
        self.assertEqual(probe.verdict("priority=0", 1, 1, True), "reject")
        args = Mock(qti_experiment=False)
        with self.assertRaisesRegex(ValueError, "vendor_opt_in_required"):
            probe.run(args, "fast", "qti", "device")
        with self.assertRaisesRegex(ValueError, "bad_preset"):
            probe.run(args, "fast", "vendor.arbitrary=1", "device")

    def test_only_owned_forward_and_file_are_removed(self):
        call = Mock()
        entries = [
            ["other", "tcp:8", "localabstract:mine"],
            ["serial", "tcp:5", "localabstract:theirs"],
            ["serial", "tcp:9", "localabstract:mine"],
            ["serial", "tcp:junk", "localabstract:mine"],
        ]
        probe.remove_owned(call, lambda: entries, "serial", "/owned", "localabstract:mine")
        self.assertEqual(
            [a.args for a in call.call_args_list],
            [
                ("forward", "--remove", "tcp:9"),
                ("shell", "rm", "-f", "/owned"),
                ("shell", "test", "!", "-e", "/owned"),
            ],
        )
        call.reset_mock()
        with self.assertRaises(OSError):
            probe.remove_owned(
                call, Mock(side_effect=OSError), "serial", "/owned", "localabstract:mine"
            )
        call.assert_called_once_with("shell", "rm", "-f", "/owned")

    def test_loopback_timeout_and_bad_header_close_socket(self):
        for first in (b"NOPE", socket.timeout()):
            proc = Mock()
            proc.poll.side_effect = [None, 1]
            s = Mock()
            s.__enter__ = Mock(return_value=s)
            s.__exit__ = Mock(return_value=False)
            s.recv.side_effect = [first]
            with patch.object(probe.socket, "create_connection", return_value=s), self.assertRaises(
                ValueError
            ):
                probe.receive(proc, 12345)
            s.__exit__.assert_called_once()

    def test_unknown_build_device_change_and_busy_target_never_start(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "fake.jar"
            path.write_bytes(b"not a probe")
            args = Mock(adb=path, probe=path, transport=1, allow_concurrent=False)
            with patch.object(probe, "command") as cmd, self.assertRaisesRegex(
                ValueError, "unverified_probe"
            ):
                probe.run(args, "fast", "baseline", "A")
            cmd.assert_not_called()
            with patch.object(
                probe, "PROBE", probe.hashlib.sha256(path.read_bytes()).hexdigest()
            ), patch.object(probe, "bind", return_value="B"), patch.object(probe, "command") as cmd:
                with self.assertRaisesRegex(ValueError, "device_changed"):
                    probe.run(args, "fast", "baseline", "A")
                cmd.assert_not_called()
                cmd.side_effect = ["", "1 app_process / com.genymobile.scrcpy.Server"]
                with self.assertRaisesRegex(ValueError, "other_mirror_active"):
                    probe.run(args, "fast", "baseline", "B")
                self.assertEqual(cmd.call_count, 2)

    def test_replay_is_local_exclusive_and_redacted(self):
        with tempfile.TemporaryDirectory() as temp:
            src = Path(temp) / "private-device.trace.json"
            out = Path(temp) / "report.json"
            raw = trace()
            raw["untrusted"] = "PRIVATE"
            src.write_text(json.dumps(raw), encoding="utf8")
            cli = [
                sys.executable,
                "-B",
                "-I",
                probe.__file__,
                "--replay",
                str(src),
                "--out",
                str(out),
            ]
            subprocess.run(cli, check=True, timeout=10)
            saved = out.read_text("utf8")
            self.assertEqual(json.loads(saved)[0]["matched"], 150)
            self.assertNotIn("PRIVATE", saved)
            self.assertNotIn("private-device", saved)
            self.assertNotEqual(
                subprocess.run(cli, capture_output=True, check=False, timeout=10).returncode, 0
            )
            self.assertEqual(out.read_text("utf8"), saved)
