"""AUD-01 offline receiver tests. No ADB or audio devices."""

import math
import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from audio_probe import receiver as r


class Fragmented:
    def __init__(self, data):
        self.data = memoryview(data)

    def recv(self, size):
        chunk = self.data[: min(733, size)]
        self.data = self.data[len(chunk) :]
        return chunk


def frame(freq):
    return b"".join(
        struct.pack(
            "<hh", *([int(1000 * math.sin(2 * math.pi * freq * k / r.RATE))] * 2)
        )
        for k in range(r.BLOCK)
    )


def stream(leak=False, silent=False, played=7):
    buf = bytearray(struct.pack(">4sIII", b"CAP1", r.RATE, r.BLOCK, r.COUNT))
    tones = [frame(hz) for hz in r.FREQ]
    empty = bytes(r.BLOCK * 4)
    for k in range(r.COUNT):
        buf.extend(struct.pack(">Iq", k, 1 + k * 20000000))
        slot = k // 50
        audible = not silent and 20 <= k % 50 < 40 and slot < 3 and (slot != 1 or leak)
        buf.extend(tones[slot] if audible else empty)
    return buf + struct.pack(">I", played)


def check(data):
    return r.receive(r.usb.Reader(Fragmented(data)), True, None)


class AudioCheck(unittest.TestCase):
    def test_fragmented(self):
        result = check(stream())
        self.assertEqual(result["pcm_bytes"], 691200)
        self.assertIsNone(result["playback_blocks"])
        self.assertEqual(result["source"], "playback_capture")

    def test_generator_cannot_pass_capture(self):
        with self.assertRaisesRegex(ValueError, "wrong_source"):
            check(b"GEN1")

    def test_missing_signal(self):
        with self.assertRaisesRegex(ValueError, "missing_or_mistimed"):
            check(stream(silent=True))

    def test_capture_policy_ignored(self):
        with self.assertRaisesRegex(ValueError, "blocked_pulse_leaked"):
            check(stream(leak=True))

    def test_denied_player_never_ran(self):
        with self.assertRaisesRegex(ValueError, "source_playback_incomplete"):
            check(stream(played=5))

    def test_truncated(self):
        with self.assertRaises(EOFError):
            check(stream()[:300])

    def test_order(self):
        bad = stream()
        bad[19] = 1
        with self.assertRaisesRegex(ValueError, "out_of_order"):
            check(bad)

    def test_bad_rate(self):
        bad = stream()
        bad[7] = 1
        with self.assertRaisesRegex(ValueError, "wrong_format"):
            check(bad)
