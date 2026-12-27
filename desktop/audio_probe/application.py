"""AUD-01: stream just one user-confirmed app to the local output for 12 seconds."""

import argparse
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

sys.path.insert(0, str(Path(__file__).resolve().parent))
import receiver as audio
from receiver import BLOCK, RATE, require, usb

PACKAGE = "dev.touchweave.audiometer"
COUNT = 600


def foreground(text, target):
    return (
        "isStatusBarKeyguard=false" in text
        and "mDreamingLockscreen=false" in text
        and bool(
            re.search(
                r"mCurrentFocus=Window\{[^\n}]*?\bu0 " + re.escape(target) + "/", text
            )
        )
    )


def verify_header(reader, uid):
    require(bytes(reader.take(4)) == b"APP1", "wrong_source")
    require(
        struct.unpack(">IIII", reader.take(16)) == (RATE, BLOCK, COUNT, uid),
        "wrong_format_or_target",
    )


def receive(reader, sink):
    stamps, arrivals = [], []
    active = streak = longest = 0
    sums = [0, 0]
    for i in range(COUNT):
        seq, stamp = struct.unpack(">Iq", reader.take(12))
        require(seq == i and (not stamps or stamp > stamps[-1]), "sequence_or_clock")
        stamps.append(stamp)
        pcm = reader.take(BLOCK * 4)
        arrivals.append(reader.last)
        sink.write(pcm)
        samples = array("h", pcm)
        if sys.byteorder != "little":
            samples.byteswap()
        energy = []
        for channel in range(2):
            values = samples[channel::2]
            mean = sum(values) / BLOCK
            value = max(0, sum(v * v for v in values) / BLOCK - mean * mean)
            energy.append(value)
            sums[channel] += value
        # AC RMS above -60 dBFS in at least one channel. Reject DC and isolated clicks.
        if max(energy) > 32.768**2:
            active += 1
            streak += 1
            longest = max(streak, longest)
        else:
            streak = 0
    require(bytes(reader.take(4)) == b"END1", "missing_end")
    sink.drain(COUNT)
    return {
        "source": "single_app",
        "blocks": COUNT,
        "playback_blocks": sink.completed,
        "active_blocks": active,
        "longest_active_ms": longest * 20,
        "ac_rms": [round(math.sqrt(v / COUNT), 1) for v in sums],
        "signal_detected": active >= 50 and longest >= 15,
        "arrival_ms": round((arrivals[-1] - arrivals[0]) / 1e6, 2),
        "max_arrival_gap_ms": round(
            max(arrivals[i] - arrivals[i - 1] for i in range(1, COUNT)) / 1e6, 2
        ),
    }


def run(args):
    require(
        re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]*(?:\.[a-zA-Z0-9_]+)+", args.target),
        "invalid_package",
    )
    adb = str(args.adb.resolve())
    serial = usb.bind(adb, args.transport)

    def call(*cmd):
        return usb.command([adb, "-t", str(args.transport), *cmd]).strip()

    def forwards():
        return [s.split() for s in call("forward", "--list").splitlines() if s.strip()]

    def focused():
        return foreground(
            call("shell", "dumpsys window"), args.target
        ) and "Display Power: state=ON" in call("shell", "dumpsys power")

    require(call("shell", "getprop ro.build.version.sdk") == "29", "wrong_api")
    require(focused(), "target_not_focused")
    require(
        "ServiceRecord{" not in call("shell", "dumpsys activity services " + PACKAGE),
        "already_active",
    )
    path = call("shell", "pm path " + PACKAGE)
    require(
        re.fullmatch(r"package:/data/app/[\w./=+-]+/base.apk", path), "install_helper"
    )
    require(
        call("shell", "sha256sum " + path[8:]).split()[0]
        == hashlib.sha256(args.apk.read_bytes()).hexdigest(),
        "apk_mismatch",
    )
    match = re.search(
        r"\buserId=(\d+)", call("shell", "dumpsys package " + args.target)
    )
    require(match and int(match[1]) >= 10000, "no_app_uid")
    uid = int(match[1])
    ticket = secrets.token_hex(16)
    endpoint = "localabstract:tw_app_" + ticket[:16]
    before = forwards()
    sink = audio.Output()
    try:
        require(usb.bind(adb, args.transport) == serial, "device_changed")
        port = int(call("forward", "tcp:0", endpoint))
        require([serial, "tcp:" + str(port), endpoint] in forwards(), "wrong_forward")
        require(focused(), "target_changed")
        reply = call(
            "shell",
            f"am start -n {PACKAGE}/.Consent --es target {args.target} --es ticket {ticket} --ei seconds 12",
        )
        require("Error" not in reply, "consent_not_started")
        print("Waiting for phone confirmation", flush=True)
        end = time.monotonic() + 100
        while time.monotonic() < end:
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
                reader = usb.Reader(sock)
                verify_header(reader, uid)
                sock.sendall(b"\x01")
                print(
                    "Selected UID verified, streaming to default output for 12 seconds",
                    flush=True,
                )
                result = receive(reader, sink)
                result["target_returned"] = focused()
                return result
        raise ValueError("consent_or_connection_timeout")
    finally:
        sink.close()
        require(usb.bind(adb, args.transport) == serial, "cleanup_device_changed")
        for row in forwards():
            if (
                len(row) == 3
                and row[0] == serial
                and row[2] == endpoint
                and re.fullmatch(r"tcp:\d+", row[1])
            ):
                call("forward", "--remove", row[1])
        require(forwards() == before, "check_forwards")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("adb", "apk", "out"):
        cli.add_argument("--" + name, required=True, type=Path)
    cli.add_argument("--transport", required=True, type=int)
    cli.add_argument("--target", required=True)
    params = cli.parse_args()
    try:
        require(not params.out.exists(), "choose_new_report")
        report = run(params)
        with params.out.open("x", encoding="utf8") as f:
            json.dump(report, f, indent=2)
        print(report)
    except (OSError, ValueError, EOFError, subprocess.SubprocessError) as error:
        sys.exit(
            str(error)
            if isinstance(error, (ValueError, EOFError))
            else type(error).__name__
        )
