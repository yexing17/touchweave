"""Windows T67/T70: bounded software measurements using the Rust video stream and publication path."""

import argparse
import ctypes
import json
import queue
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from usb_timing import require, stats

HEADER = b"h264" + struct.pack(">III", 1 << 31, 2400, 1080)
END = struct.pack(">III", 1 << 31, 2, 2)
MAX_FRAMES = 120000


def qpc_us():
    counter = ctypes.c_longlong()
    frequency = ctypes.c_longlong()
    require(
        ctypes.windll.kernel32.QueryPerformanceFrequency(ctypes.byref(frequency))
        and ctypes.windll.kernel32.QueryPerformanceCounter(ctypes.byref(counter)),
        "no_clock",
    )
    return counter.value * 1000000 // frequency.value


def clock_bridge():
    # Python 3.8's perf_counter origin can be process-local even on Windows.
    points = []
    for _ in range(32):
        a = time.perf_counter_ns()
        b = qpc_us()
        c = time.perf_counter_ns()
        points.append((c - a, b * 1000 - (a + c) // 2))
    span, offset = min(points)
    return [offset, span // 2 + 1000]


class Decoder:
    def __init__(self, exe, marked):
        self.exe = exe.resolve()
        self.marked = marked
        self.rows = []
        self.work = queue.Queue(maxsize=64)
        self.failure = None
        self.end = None
        self.closed = False

    def __enter__(self):
        self.proc = subprocess.Popen(
            [str(self.exe), "--bench-stream"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=0,
        )
        self.worker = threading.Thread(target=self.write, daemon=True)
        self.reader = threading.Thread(target=self.read, daemon=True)
        self.work.put_nowait((b"BAR1" if self.marked else b"LOAD") + HEADER)
        self.reader.start()
        self.worker.start()
        return self

    def send(self, data):
        require(not self.closed and self.failure is None, "decoder_failed")
        try:
            self.work.put_nowait(data)
        except queue.Full as e:
            raise ValueError("decoder_backlog") from e

    def write(self):
        try:
            with self.proc.stdin as stream:
                while True:
                    data = self.work.get()
                    if data is None:
                        break
                    view = memoryview(data)
                    while view:
                        sent = stream.write(view)
                        require(sent, "pipe_write")
                        view = view[sent:]
        except (OSError, ValueError):
            self.failure = "write"

    def read(self):
        try:
            with self.proc.stdout as stream:
                for line in stream:
                    fields = line.strip().split(b",")
                    if fields[0] == b"end":
                        require(len(fields) == 2 and self.end is None, "decoder_footer")
                        self.end = int(fields[1])
                        continue
                    require(self.end is None, "trailing_decoder_record")
                    require(len(fields) == 5 and len(self.rows) < MAX_FRAMES, "decoder_record")
                    self.rows.append([int(v) for v in fields])
        except (OSError, ValueError, IndexError):
            self.failure = "read"

    def __exit__(self, typ, value, tb):
        try:
            if typ is None:
                self.send(END)
                self.work.put(None, timeout=3)
                self.closed = True
                self.worker.join(5)
                self.reader.join(10)
                require(
                    self.proc.wait(timeout=3) == 0
                    and self.failure is None
                    and self.end == len(self.rows) > 0,
                    "decoder_incomplete",
                )
        finally:
            if self.proc.poll() is None:
                self.proc.kill()
                self.proc.wait(timeout=5)
            if self.worker.is_alive():
                try:
                    self.work.put_nowait(None)
                except queue.Full:
                    pass
            self.worker.join(2)
            self.reader.join(2)


def correlate(sample, first, page, phone, reasons):
    stream = sample["rust_stream"]
    rows = stream["rows"]
    packets = sample["packets"]
    bad = {"status": "unpaired", "packets": len(packets), "published": len(rows), "matched": 0}
    if len(rows) != len(packets) or len(sample["ids"]) != len(rows) or not rows or not first:
        return dict(bad, reason="count")
    if any(
        len(r) != 5
        or any(type(v) is not int for v in r)
        or not 0 < r[1] <= r[2] <= r[3]
        or (i and r[1] < rows[i - 1][3])
        for i, r in enumerate(rows)
    ):
        return dict(bad, reason="order")
    if any(
        r[0] != p[0] or fid is None or r[4] != fid
        for r, p, fid in zip(rows, packets, sample["ids"])
    ):
        return dict(bad, reason="pts_or_marker")
    (start, a), (end, b) = stream["clock"]
    require(all(type(x) is int for x in (start, a, end, b)), "qpc_sample")
    if min(a, b) < 0 or max(a, b) > 50000 or abs(start - end) > a + b + 2000:
        return dict(bad, reason="qpc_drift")
    offset = (start + end) / 2
    error = (max(a, b) + abs(start - end) / 2 + 2000) / 1e6
    if any((row[1] * 1000 - offset - p[2]) / 1e6 < -error for row, p in zip(rows, packets)):
        return dict(bad, reason="qpc_causality")
    if set(reasons) - {"short_run"}:
        return dict(bad, reason="invalid_source")
    result = {
        key: []
        for key in (
            "receipt_to_decoder",
            "decode",
            "ready_to_publish",
            "receipt_to_publish",
            "pts_to_publish",
            "raf_to_publish",
        )
    }
    for fid, i in first.items():
        pts, read, ready, published, _ = rows[i]
        received = packets[i][2] / 1e6
        pub = (published * 1000 - offset) / 1e6
        result["receipt_to_decoder"].append((read * 1000 - offset) / 1e6 - received)
        result["decode"].append((ready - read) / 1000)
        result["ready_to_publish"].append((published - ready) / 1000)
        result["receipt_to_publish"].append(pub - received)
        device_start = phone.host(pts / 1000)
        page_start = page.host(sample["events"][fid - 1][3])
        if device_start is None or page_start is None:
            return dict(bad, reason="outside_calibration")
        result["pts_to_publish"].append(pub - device_start)
        result["raf_to_publish"].append(pub - page_start)
    return {
        "status": "paired",
        "matched": len(first),
        "packets": len(packets),
        "published": len(rows),
        "qpc_error_ms": error,
        "ms": {k: stats(v) for k, v in result.items()},
        "all_decode_ms": stats((r[2] - r[1]) / 1000 for r in rows),
    }


def access_units(data):
    require(data.startswith(HEADER), "source_header")
    i = len(HEADER)
    config = b""
    units = []
    while i < len(data):
        require(i + 12 <= len(data), "source_header")
        flags, n = struct.unpack_from(">QI", data, i)
        i += 12
        require(0 < n <= 16 << 20 and i + n <= len(data) and flags < 1 << 63, "source_packet")
        if flags & (1 << 62):
            config += data[i - 12 : i + n]
        else:
            units.append((config, flags & (1 << 61), data[i : i + n]))
            config = b""
        i += n
    require(not config and units and units[0][0] and units[0][1], "keyframe")
    return units


def segment(rows, origin):
    def distribution(items):
        return stats(v / 1000 for v in items)

    return {
        "frames": len(rows),
        "decode_ms": distribution(r[2] - r[1] for r in rows),
        "decoded_to_publish_ms": distribution(r[3] - r[2] for r in rows),
        "schedule_to_publish_ms": distribution(r[3] - origin - r[0] for r in rows),
        "publish_gap_ms": distribution(b[3] - a[3] for a, b in zip(rows, rows[1:])),
    }


def soak(exe, fixture, seconds, out):
    require(1 <= seconds <= 1800, "duration")
    units = access_units(fixture.read_bytes())
    count = seconds * 60
    out.mkdir(parents=True, exist_ok=False)
    with Decoder(exe, False) as decoder:
        print("decoder_pid", decoder.proc.pid, "frames", count, flush=True)
        origin = qpc_us() + 300000
        for index in range(count):
            config, key, payload = units[index % len(units)]
            pts = round(index * 1_000_000 / 60)
            data = config + struct.pack(">QI", pts | key, len(payload)) + payload
            delay = origin + pts - qpc_us()
            if delay > 0:
                time.sleep(delay / 1e6)
            decoder.send(data)
            if index and index % 3600 == 0:
                print("sent", index, "returned in batches", len(decoder.rows), flush=True)
        delay = origin + seconds * 1_000_000 - qpc_us()
        if delay > 0:
            time.sleep(delay / 1e6)
    rows = decoder.rows
    require(
        len(rows) == count
        and all(
            x[0] == round(i * 1_000_000 / 60) and x[1] <= x[2] <= x[3] and x[4] == -1
            for i, x in enumerate(rows)
        ),
        "incomplete_or_reordered",
    )
    result = {
        "schema": "touchweave.decode_soak.v1",
        "scope": "paced_fixture_no_display",
        "source_hz": 60,
        "source_frames": count,
        "elapsed_ms": (qpc_us() - origin) / 1000,
        "dropped": count - len(rows),
        "all": segment(rows, origin),
        "minutes": [segment(rows[i : i + 3600], origin) for i in range(0, count, 3600)],
        "physical_display": "not_measured",
        "input": "not_measured",
    }
    with (out / "result.json").open("x", encoding="utf8") as fh:
        json.dump(result, fh, indent=2)
    print(json.dumps(result["all"]), flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for flag in ("exe", "fixture", "out"):
        cli.add_argument("--" + flag, type=Path, required=True)
    cli.add_argument("--seconds", type=int, default=10)
    args = cli.parse_args()
    soak(**vars(args))
