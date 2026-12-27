"""Application audio transport checks with generated data, no device access."""

import struct
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "audio_probe"))
import application as app


class FakeSink:
    completed = 0

    def write(self, pcm):
        self.completed += 1

    def drain(self, n):
        assert n == self.completed


class Frames:
    def __init__(self, sample, end=b"END1"):
        self.index = 0
        self.last = 0
        self.sample = sample
        self.end = end

    def take(self, n):
        if n == 12:
            self.last += 20_000_000
            self.index += 1
            return struct.pack(">Iq", self.index - 1, self.last)
        if n == 4:
            return self.end
        assert n == 3840
        return self.sample * 480


class AppStream(unittest.TestCase):
    def test_target_mismatch(self):
        class Header:
            def take(self, n):
                return (
                    b"APP1" if n == 4 else struct.pack(">IIII", 48000, 960, 600, 12345)
                )

        app.verify_header(Header(), 12345)
        with self.assertRaises(ValueError):
            app.verify_header(Header(), 12346)

    def test_focus_must_be_current_unlocked_and_exact(self):
        text = "mCurrentFocus=Window{abcd u0 sample.app/.Main}\nisStatusBarKeyguard=false mDreamingLockscreen=false"
        self.assertTrue(app.foreground(text, "sample.app"))
        for bad in ("sample", "sample.ap", "sampleXapp"):
            self.assertFalse(app.foreground(text, bad))
        self.assertFalse(app.foreground(text.replace("false", "true"), "sample.app"))

    @patch.object(app, "COUNT", 60)
    def test_silence_and_constant_offset_do_not_pass(self):
        for sample in (bytes(8), struct.pack("<hhhh", 300, -800, 300, -800)):
            self.assertFalse(app.receive(Frames(sample), FakeSink())["signal_detected"])

    @patch.object(app, "COUNT", 60)
    def test_detects_ac_without_saving_data(self):
        stream = Frames(struct.pack("<hhhh", 800, 400, -800, -400))
        report = app.receive(stream, FakeSink())
        self.assertTrue(report["signal_detected"])
        self.assertEqual(report["longest_active_ms"], 1200)
        self.assertEqual(report["ac_rms"], [800, 400])
        self.assertFalse(any(isinstance(x, bytes) for x in report.values()))

    @patch.object(app, "COUNT", 2)
    def test_interrupted_stream(self):
        with self.assertRaisesRegex(ValueError, "missing_end"):
            app.receive(Frames(bytes(8), b"bad!"), FakeSink())
