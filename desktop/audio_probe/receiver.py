"""AUD-01. No recording. CAP1 requires the signed, user-approved test app. GEN1 only checks transport."""

import argparse
import ctypes as c
import hashlib
import json
import math
import re
import secrets
import socket
import struct
import subprocess
import sys
import time
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import usb_encoder_probe as usb
from usb_screen_probe import Phone
from usb_timing import require

PACKAGE = "dev.touchweave.audiocheck"
GEN_SHA = "4296522845894146ba75fc100dbb4aec1ff2398f95d0ce01f34745a324c02677"
RATE, BLOCK, COUNT = 48000, 960, 180
FREQ = (900, 1500, 1100)


class Header(c.Structure):
    _fields_ = [
        ("buffer", c.c_void_p),
        ("size", c.c_uint32),
        ("used", c.c_uint32),
        ("user", c.c_size_t),
        ("flags", c.c_uint32),
        ("loops", c.c_uint32),
        ("next", c.c_void_p),
        ("reserved", c.c_size_t),
    ]


class Output:
    """Small diagnostic sink. Keep submitted memory until WHDR_DONE or reset."""

    def __init__(self):
        self.api = c.WinDLL("winmm")
        self.handle = c.c_void_p()
        self.pending = []
        self.completed = 0
        fmt = struct.pack("<HHIIHHH", 1, 2, RATE, RATE * 4, 4, 16, 0)
        code = self.api.waveOutOpen(c.byref(self.handle), -1, fmt, 0, 0, 0)
        require(code == 0, "audio_output_unavailable_" + str(code))

    def reap(self):
        while self.pending and self.pending[0][0].flags & 1:
            h, _ = self.pending[0]
            require(
                self.api.waveOutUnprepareHeader(self.handle, c.byref(h), c.sizeof(h))
                == 0,
                "unprepare",
            )
            self.pending.pop(0)
            self.completed += 1

    def write(self, pcm):
        self.reap()
        require(len(self.pending) < 10, "output_backlog")
        buf = c.create_string_buffer(bytes(pcm))
        h = Header(c.addressof(buf), len(pcm))
        require(
            self.api.waveOutPrepareHeader(self.handle, c.byref(h), c.sizeof(h)) == 0,
            "prepare",
        )
        self.pending.append((h, buf))
        require(
            self.api.waveOutWrite(self.handle, c.byref(h), c.sizeof(h)) == 0,
            "playback_failed",
        )

    def drain(self, count=COUNT):
        until = time.monotonic() + 1
        while self.pending and time.monotonic() < until:
            time.sleep(0.01)
            self.reap()
        require(self.completed == count, "output_incomplete")

    def close(self):
        self.api.waveOutReset(self.handle)
        for h, _ in self.pending:
            self.api.waveOutUnprepareHeader(self.handle, c.byref(h), c.sizeof(h))
        self.api.waveOutClose(self.handle)


def power(samples, freq):
    # Goertzel amplitude over an integer number of periods.
    coef = 2 * math.cos(2 * math.pi * freq / RATE)
    a = b = 0.0
    for value in samples:
        a, b = value + coef * a - b, a
    return 2 * math.sqrt(max(0, a * a + b * b - coef * a * b)) / len(samples)


def analyze(levels, capture):
    require(len(levels) == COUNT, "block_count")
    result = []
    for channel in range(2):
        left, blocked, right = [[x[channel][i] for x in levels] for i in range(3)]
        floor = max(5, min(max(left), max(right)) * 0.15)
        for start, values in [(20, left), (120, right)] + (
            [] if capture else [(70, blocked)]
        ):
            seen = [i for i, v in enumerate(values) if v >= floor]
            require(
                13 <= len(seen) <= 26
                and seen[0] >= start - 12
                and seen[-1] <= start + 36,
                "missing_or_mistimed_pulse",
            )
        if capture:
            require(max(blocked) < floor, "blocked_pulse_leaked")
            require(
                all(x[channel][3] < floor for x in levels[77:86]),
                "unexpected_middle_audio",
            )
        result.append([round(max(col), 1) for col in (left, blocked, right)])
    return result


def receive(reader, capture, sink):
    require(bytes(reader.take(4)) == (b"CAP1" if capture else b"GEN1"), "wrong_source")
    require(
        struct.unpack(">III", reader.take(12)) == (RATE, BLOCK, COUNT), "wrong_format"
    )
    stamps, arrivals, levels = [], [], []
    for n in range(COUNT):
        seq, stamp = struct.unpack(">Iq", reader.take(12))
        require(seq == n and (not stamps or stamp > stamps[-1]), "out_of_order")
        stamps.append(stamp)
        pcm = reader.take(BLOCK * 4)
        arrivals.append(reader.last)
        if sink:
            sink.write(pcm)
        samples = array("h", pcm)
        if sys.byteorder != "little":
            samples.byteswap()
        levels.append(
            [
                [power(ch, f) for f in FREQ] + [max(map(abs, ch))]
                for ch in (samples[::2], samples[1::2])
            ]
        )
    require(
        struct.unpack(">I", reader.take(4))[0] == (7 if capture else 0),
        "source_playback_incomplete",
    )
    if sink:
        sink.drain()
    peaks = analyze(levels, capture)
    return {
        "source": "playback_capture" if capture else "generator_only",
        "blocks": COUNT,
        "pcm_bytes": COUNT * BLOCK * 4,
        "rate": RATE,
        "channels": 2,
        "peaks": peaks,
        "source_span_ms": round((stamps[-1] - stamps[0]) / 1e6, 2),
        "arrival_span_ms": round((arrivals[-1] - arrivals[0]) / 1e6, 2),
        "max_arrival_gap_ms": round(
            max(arrivals[i] - arrivals[i - 1] for i in range(1, COUNT)) / 1e6, 2
        ),
        "playback_blocks": sink.completed if sink else None,
    }


def connect(port, ticket, proc, capture, sink):
    end = time.monotonic() + (90 if capture else 7)
    while time.monotonic() < end:
        if proc and proc.poll() is not None:
            raise ValueError("generator_exited")
        with socket.socket() as sock:
            sock.settimeout(2)
            try:
                sock.connect(("127.0.0.1", port))
                sock.sendall(ticket.encode("ascii"))
                if not sock.recv(1, socket.MSG_PEEK):
                    raise EOFError
            except (EOFError, ConnectionError, socket.timeout):  # noqa: UP041 - Python 3.8
                time.sleep(0.2)
                continue
            return receive(usb.Reader(sock), capture, sink)
    raise ValueError("no_source_or_consent")


def probe(args, sink):
    adb = str(args.adb.resolve())
    target = [adb, "-t", str(args.transport)]
    serial = usb.bind(adb, args.transport)

    def call(*cmd):
        return usb.command([*target, *cmd]).strip()

    def forwards():
        return [s.split() for s in call("forward", "--list").splitlines() if s.strip()]

    require(
        call("shell", "getprop ro.build.version.sdk") == "29", "android_10_required"
    )
    capture = args.apk is not None
    if capture:
        phone = Phone(args)
        require(phone.serial == serial, "device_changed")
        path = call("shell", "pm path " + PACKAGE)
        require(
            re.fullmatch(r"package:/data/app/[\w./=+-]+/base.apk", path),
            "install_check_app_first",
        )
        require(
            call("shell", "sha256sum " + path[8:]).split()[0]
            == hashlib.sha256(args.apk.read_bytes()).hexdigest(),
            "installed_apk_mismatch",
        )
    else:
        require(
            hashlib.sha256(args.generator.read_bytes()).hexdigest() == GEN_SHA,
            "generator_hash",
        )
    before = forwards()
    ticket = secrets.token_hex(16)
    name = "tw_audio_" + ticket
    endpoint = "localabstract:" + name
    remote = "/data/local/tmp/" + name + ".jar"
    proc = None
    pushed = False
    try:
        require(usb.bind(adb, args.transport) == serial, "device_changed")
        port = int(call("forward", "tcp:0", endpoint))
        require([serial, "tcp:" + str(port), endpoint] in forwards(), "wrong_forward")
        if capture:
            phone.check()
            require(phone.foreground() == phone.home, "launcher_required")
            require(
                "Error"
                not in call(
                    "shell",
                    "am start -n " + PACKAGE + "/.CheckActivity --es ticket " + ticket,
                ),
                "failed_to_start",
            )
            print("Waiting for Android self-test and permission (90 s)", flush=True)
        else:
            call("shell", "test ! -e " + remote)
            pushed = True
            call("push", str(args.generator.resolve()), remote)
            require(
                call("shell", "sha256sum " + remote).split()[0] == GEN_SHA,
                "copy_mismatch",
            )
            proc = subprocess.Popen(
                [
                    *target,
                    "shell",
                    "CLASSPATH=" + remote,
                    "app_process",
                    "/",
                    PACKAGE + ".Signal",
                    ticket,
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        result = connect(port, ticket, proc, capture, sink)
        if proc:
            require(proc.wait(timeout=3) == 0, "generator_failed")
    finally:
        usb.finish_process(proc)
        require(usb.bind(adb, args.transport) == serial, "cleanup_device_changed")
        for row in forwards():
            if (
                len(row) == 3
                and row[0] == serial
                and row[2] == endpoint
                and re.fullmatch(r"tcp:\d+", row[1])
            ):
                call("forward", "--remove", row[1])
        if pushed:
            call("shell", "rm -f " + remote)
            call("shell", "test ! -e " + remote)
        require(forwards() == before, "check_forward_cleanup")
    return result


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--adb", type=Path, required=True)
    cli.add_argument("--transport", type=int, required=True)
    source = cli.add_mutually_exclusive_group(required=True)
    source.add_argument("--generator", type=Path)
    source.add_argument("--apk", type=Path)
    cli.add_argument("--play", action="store_true")
    cli.add_argument("--out", type=Path, required=True)
    cli.set_defaults(allow_concurrent=False)
    args = cli.parse_args()
    player = None
    try:
        require(not args.out.exists(), "choose_new_output")
        player = Output() if args.play else None
        report = probe(args, player)
        with args.out.open("x", encoding="utf8") as stream:
            json.dump(report, stream, indent=2)
        print(report)
    except (ValueError, OSError, EOFError, subprocess.SubprocessError) as exc:
        sys.exit(
            str(exc) if isinstance(exc, (ValueError, EOFError)) else type(exc).__name__
        )
    finally:
        if player:
            player.close()
