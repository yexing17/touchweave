"""T67 synthetic-only USB H.264 probe. Explicit transport, no phone display or input."""

import argparse
import hashlib
import json
import secrets
import socket
import struct
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from usb_timing import Clock, require, stats

PROBE = "08e3ee899a7a67b4c4c415bdbd51e0362f80b646b70fee557a8417181b899982"
SCENES = ("static", "fast", "detail")
ENCODERS = ("software", "omx_qcom_avc", "c2_qti_avc", "other_hw")
WARM = 30


class Reader:
    def __init__(self, conn):
        self.conn = conn
        self.chunk = 0
        self.last = 0
        self.pending = bytearray()

    def take(self, n):
        while len(self.pending) < n:
            block = self.conn.recv(256 * 1024)
            self.last = time.perf_counter_ns()
            self.chunk += 1
            if not block:
                raise EOFError("probe_disconnected")
            self.pending.extend(block)
        result = self.pending[:n]
        del self.pending[:n]
        return result

    def unpack(self, fmt):
        return struct.unpack(">" + fmt, self.take(struct.calcsize(">" + fmt)))

    def sync(self):
        values = []
        for _ in range(64):
            (t0,) = self.unpack("Q")
            t1 = self.last
            t2 = time.perf_counter_ns()
            self.conn.sendall(b"\x01")
            (t3,) = self.unpack("Q")
            values.append([x / 1e6 for x in (t0, t1, t2, t3)])
        return values

    def capture(self):
        before = self.sync()
        require(self.take(4) == b"h264", "codec")
        flags, height = self.unpack("QI")
        require(flags == (1 << 63) + 2400 and height == 1080, "downsize_or_rotation")
        packets, data = [], bytearray()
        while True:
            flags, n = self.unpack("QI")
            if flags == n == 0:
                break
            require(
                flags < 1 << 63 and 0 < n <= 16 << 20 and len(data) + n <= 48 << 20,
                "oversize_or_new_session",
            )
            data.extend(self.take(n))
            if not flags & (1 << 62):
                require(len(packets) < 244, "too_many_packets")
                packets.append([flags & ((1 << 61) - 1), n, self.last, self.chunk])
        after = self.sync()
        encoder, reported, n, m = self.unpack("iiii")
        require(0 <= encoder < len(ENCODERS) and n == 180 and m == len(packets), "trace_header")
        source = [self.unpack("3Q") for _ in range(n)]
        output = [self.unpack("5Q") for _ in range(m)]
        return {
            "before": before,
            "after": after,
            "encoder": encoder,
            "reported": reported,
            "packets": packets,
            "source": source,
            "output": output,
        }, data


def frame_ids(data, count):
    # Offline only. Read the 17-bit identifier from the middle of the strip,
    # never infer frame identity from packet order alone.
    proc = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-threads",
            "4",
            "-f",
            "h264",
            "-i",
            "pipe:0",
            "-vf",
            "crop=1700:8:640:116,format=gray",
            "-fps_mode",
            "passthrough",
            "-f",
            "rawvideo",
            "pipe:1",
        ],
        input=data,
        capture_output=True,
        check=False,
        timeout=20,
    )
    require(proc.returncode == 0 and len(proc.stdout) == count * 1700 * 8, "decode_failed")
    result = []
    for i in range(count):
        row = proc.stdout[(i * 8 + 4) * 1700 :][:1700]
        value = 0
        for bit in range(17):
            center = bit * 100 + 44
            luma = sum(row[center - 8 : center + 8]) / 16
            if 70 < luma < 185:
                value = None
                break
            value = value * 2 + int(luma >= 185)
        result.append(value)
    return result


def verdict(mode, encoder, reported, valid):
    if not valid:
        return "reject"
    if mode == "baseline":
        return "baseline"
    if mode != "qti" or encoder not in (1, 2) or reported not in (-1, 1):
        return "reject"
    return "unknown" if reported == -1 else "reported_only"


def analyze(trace):
    from collections import Counter

    source, output, packets = trace["source"], trace["output"], trace["packets"]
    require(
        len(source) == 180 and 0 < len(output) == len(packets) == len(trace["ids"]) <= 244, "counts"
    )
    for rows, width in ((source, 3), (output, 5), (packets, 4)):
        require(
            all(
                len(row) == width and all(type(x) is int and 0 <= x < 1 << 63 for x in row)
                for row in rows
            ),
            "invalid_timestamps",
        )
    require(
        type(trace["other_mirror"]) is bool
        and type(trace["encoder"]) is int
        and type(trace["reported"]) is int,
        "invalid_metadata",
    )
    clock = Clock(trace["before"], trace["after"], 0.001)
    for i, (draw, pts, submitted) in enumerate(source):
        require(
            draw // 1000 <= pts <= submitted // 1000
            and (i == 0 or (source[i - 1][2] <= draw and source[i - 1][1] < pts)),
            "source_order",
        )
    start, end = source[WARM][0], source[-1][2]
    ids = set()
    faults = Counter()
    timings = {
        k: []
        for k in (
            "draw_to_swap",
            "swap_call",
            "before_swap_to_dequeue",
            "dequeue_to_write",
            "write",
            "write_start_to_receipt",
            "write_end_to_receipt",
            "before_swap_to_receipt",
        )
    }
    last_id = -1
    last_recv = 0
    last_written = 0
    size = 0
    chunks = Counter()
    for i, (row, packet, fid) in enumerate(zip(output, packets, trace["ids"])):
        pts, n, deq, write, done = row
        require(
            [pts, n] == list(packet[:2])
            and 0 < n <= 16 << 20
            and last_written <= deq <= write <= done,
            "wire_trace_mismatch",
        )
        arrival, chunk = packet[2:]
        require(
            arrival >= last_recv
            and (
                not i
                or chunk > packets[i - 1][3]
                or (chunk == packets[i - 1][3] and arrival == last_recv)
            ),
            "receive_order",
        )
        last_recv, last_written = arrival, done
        chunks[chunk] += 1
        if type(fid) is not int or not 0 <= fid < len(source):
            faults["unreadable"] += 1
            continue
        if fid <= last_id:
            faults["duplicate_or_reordered"] += 1
            continue
        last_id = fid
        draw, tag, submitted = source[fid]
        if tag != pts or deq < tag * 1000:
            faults["pts_mismatch"] += 1
            continue
        ids.add(fid)
        if fid < WARM:
            continue
        size += n
        # PTS was explicitly stamped by the generator just before swapping.
        # There is no claim that the GPU had completed its render at that time.
        timings["draw_to_swap"].append((tag * 1000 - draw) / 1e6)
        timings["swap_call"].append((submitted - tag * 1000) / 1e6)
        timings["before_swap_to_dequeue"].append((deq - tag * 1000) / 1e6)
        timings["dequeue_to_write"].append((write - deq) / 1e6)
        timings["write"].append((done - write) / 1e6)
        host_tag, host_write, host_done = (
            clock.host(tag / 1000),
            clock.host(write / 1e6),
            clock.host(done / 1e6),
        )
        if None in (host_tag, host_write, host_done):
            faults[clock.reason or "outside_clock_window"] += 1
        else:
            timings["write_start_to_receipt"].append(arrival / 1e6 - host_write)
            timings["write_end_to_receipt"].append(arrival / 1e6 - host_done)
            timings["before_swap_to_receipt"].append(arrival / 1e6 - host_tag)
    count = len(timings["before_swap_to_dequeue"])
    missing = len(source) - WARM - count
    if missing:
        faults["missing_measured_ids"] = missing
    # A write can reach the host before the Android thread resumes after the syscall.
    # The causal lower bound is the start of the write. Keep signed return deltas.
    if any(x < -clock.bound for x in timings["write_start_to_receipt"]):
        faults["clock_conflict"] += 1
    if faults["clock_conflict"] or faults["outside_clock_window"]:
        for key in ("write_start_to_receipt", "write_end_to_receipt", "before_swap_to_receipt"):
            timings[key].clear()
    mode, encoder, scene = trace["mode"], trace["encoder"], trace["scene"]
    require(
        mode in ("baseline", "qti") and scene in SCENES and 0 <= encoder < len(ENCODERS),
        "bad_request",
    )
    require(mode != "qti" or not trace["other_mirror"], "other_mirror_active")
    return {
        "schema": "touchweave.encoder_probe.v1",
        "scope": "synthetic_surface",
        "scene": scene,
        "other_mirror": bool(trace["other_mirror"]),
        "encoder": ENCODERS[encoder],
        "mode": mode,
        "codec_evidence": verdict(mode, encoder, trace["reported"], not faults),
        "requested": {
            "width": 2400,
            "height": 1080,
            "bitrate_mbps": 24,
            "max_fps": 60,
            "priority": 0,
            "latency": 1,
        },
        "physical_display": "not_measured",
        "input": "not_measured",
        "source": len(source),
        "warmup": WARM,
        "packets": len(packets),
        "matched": count,
        "faults": dict(faults),
        "warmup_missing": WARM - len([x for x in ids if x < WARM]),
        "max_completion_batch": max(chunks.values()),
        "batched_packets": sum(n for n in chunks.values() if n > 1),
        "source_hz": round(1e9 * (len(source) - WARM - 1) / (source[-1][0] - start), 3),
        "video_payload_bytes": size,
        "source_span_ms": round((end - start) / 1e6, 4),
        "clock": clock.report(),
        "ms": {k: stats(v) for k, v in timings.items()},
    }


def command(args, timeout=10):
    return subprocess.run(args, capture_output=True, check=True, timeout=timeout).stdout.decode(
        "utf8", "replace"
    )


def bind(adb, transport):
    require(type(transport) is int and transport > 0, "transport")
    rows = [
        r.split()
        for r in command([adb, "devices", "-l"]).splitlines()
        if "transport_id:" + str(transport) in r.split()
    ]
    require(len(rows) == 1 and rows[0][1] == "device", "select_usb_device")
    serial = rows[0][0]
    require(command([adb, "-d", "get-serialno"]).strip() == serial, "unique_usb_required")
    return serial


def receive(proc, port):
    deadline = time.monotonic() + 6
    while time.monotonic() < deadline and proc.poll() is None:
        try:
            conn = socket.create_connection(("127.0.0.1", port), timeout=2)
        except (ConnectionError, socket.timeout):
            time.sleep(0.08)
            continue
        with conn:
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            reader = Reader(conn)
            try:
                magic = reader.take(4)
            except (ConnectionError, EOFError, socket.timeout):
                time.sleep(0.08)
                continue
            require(magic == b"TWB1", "wrong_protocol")
            conn.settimeout(6)
            return reader.capture()
    raise ValueError("probe_start_failed")


def finish_process(proc):
    if proc is None:
        return
    try:
        proc.communicate(timeout=3)
    except subprocess.TimeoutExpired:
        proc.terminate()
        proc.communicate(timeout=3)


def remove_owned(call, forwards, serial, remote, endpoint):
    # Look up even a forward whose allocation timed out before returning its port.
    try:
        for row in forwards():
            if (
                len(row) == 3
                and row[0] == serial
                and row[2] == endpoint
                and row[1].startswith("tcp:")
                and row[1][4:].isdigit()
            ):
                call("forward", "--remove", row[1])
    finally:
        call("shell", "rm", "-f", remote)
    call("shell", "test", "!", "-e", remote)


def run(args, scene, mode, selected):
    require(scene in SCENES and mode in ("baseline", "qti"), "bad_preset")
    require(mode == "baseline" or args.qti_experiment, "vendor_opt_in_required")
    adb = str(args.adb.resolve())
    jar = args.probe.resolve()
    require(hashlib.sha256(jar.read_bytes()).hexdigest() == PROBE, "unverified_probe")
    serial = bind(adb, args.transport)
    require(serial == selected, "device_changed")
    target = [adb, "-t", str(args.transport)]

    def call(*cmd):
        return command(target + list(cmd))

    def forwards():
        return [row.split() for row in call("forward", "--list").splitlines() if row.strip()]

    def mirrors():
        return [
            r.split()[0]
            for r in call("shell", "ps -A -o PID,ARGS").splitlines()
            if "com.genymobile.scrcpy.Server" in r and "app_process" in r and "sh -c" not in r
        ]

    before = forwards()
    active = mirrors()
    require(not active or (args.allow_concurrent and mode == "baseline"), "other_mirror_active")
    require(int(call("shell", "getprop ro.build.version.sdk").strip()) >= 29, "android_version")
    nonce = secrets.token_hex(12)
    name = "twbench_" + nonce
    remote = "/data/local/tmp/" + name + ".jar"
    endpoint = "localabstract:" + name
    port = None
    proc = None
    require(bind(adb, args.transport) == serial, "device_changed")
    call("shell", "test", "!", "-e", remote)
    try:
        call("push", str(jar), remote)
        require(call("shell", "sha256sum", remote).split()[0] == PROBE, "probe_copy_mismatch")
        port = int(call("forward", "tcp:0", endpoint).strip())
        require([serial, "tcp:" + str(port), endpoint] in forwards(), "forward_mismatch")
        proc = subprocess.Popen(
            target
            + [
                "shell",
                "CLASSPATH=" + remote,
                "app_process",
                "/",
                "com.genymobile.scrcpy.video.UsbProbe",
                name,
                str(SCENES.index(scene)),
                mode,
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        trace, data = receive(proc, port)
        require(proc.wait(timeout=4) == 0, "probe_error")
        trace.update(scene=scene, mode=mode, other_mirror=bool(active))
    finally:
        try:
            finish_process(proc)
        finally:
            try:
                require(bind(adb, args.transport) == serial, "device_changed")
                remove_owned(call, forwards, serial, remote, endpoint)
                after = forwards()
                require(not any(endpoint in row for row in after), "forward_remaining")
            except (ValueError, OSError, subprocess.SubprocessError) as exc:
                raise ValueError("verify_probe_cleanup_on_original_device") from exc
            require(
                all(row in after for row in before) and mirrors() == active, "other_session_changed"
            )
    trace["ids"] = frame_ids(data, len(trace["packets"]))
    return trace


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--replay", type=Path, nargs="+", help="recompute trace files offline with no device access"
    )
    p.add_argument("--adb", type=Path)
    p.add_argument("--transport", type=int)
    p.add_argument("--probe", type=Path)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--scene", choices=SCENES + ("series",))
    p.add_argument(
        "--allow-concurrent",
        action="store_true",
        help="mark as a separate concurrent synthetic run",
    )
    p.add_argument(
        "--qti-experiment", action="store_true", help="explicit opt-in, exclusive USB only"
    )
    args = p.parse_args()
    live = (args.adb, args.transport, args.probe, args.scene)
    if args.replay:
        if any(v is not None for v in live) or args.qti_experiment or args.allow_concurrent:
            p.error("replay only accepts --out and trace file names")
        results = [analyze(json.loads(path.read_text(encoding="utf8"))) for path in args.replay]
        with args.out.open("x", encoding="utf8") as out:
            json.dump(results, out, indent=2, allow_nan=False)
        return
    if None in live:
        p.error("capture requires --adb --transport --probe --scene")
    if args.qti_experiment and (args.allow_concurrent or args.scene == "series"):
        p.error("vendor comparison needs a single scene and no other mirror")
    require(hashlib.sha256(args.probe.read_bytes()).hexdigest() == PROBE, "unverified_probe")
    selected = bind(str(args.adb.resolve()), args.transport)
    args.out.mkdir(parents=True, exist_ok=False)
    scenes = (
        ["static", "fast", "detail", "detail", "fast", "detail", "fast", "fast", "detail", "static"]
        if args.scene == "series"
        else [args.scene]
    )

    def sample(i, scene, mode):
        trace = run(args, scene, mode, selected)
        out = args.out / f"{i:02d}-{scene}-{mode}"
        out.with_suffix(".trace.json").write_text(json.dumps(trace), encoding="utf8")
        report = analyze(trace)
        out.with_suffix(".json").write_text(json.dumps(report, indent=2), encoding="utf8")
        print(
            scene,
            mode,
            report["encoder"],
            "matched",
            report["matched"],
            "faults",
            report["faults"],
            "pre_swap_to_receipt_ms",
            report["ms"]["before_swap_to_receipt"],
            flush=True,
        )
        return report

    for i, scene in enumerate(scenes):
        original = sample(i, scene, "baseline")
        if args.qti_experiment:
            require(
                original["encoder"] in ENCODERS[1:3] and not original["faults"], "unconfirmed_qcom"
            )
            candidate = sample(i, scene, "qti")
            require(
                candidate["encoder"] == original["encoder"]
                and candidate["codec_evidence"] != "reject",
                "vendor_rejected",
            )


if __name__ == "__main__":
    try:
        main()
    except (
        OSError,
        EOFError,
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        ArithmeticError,
        subprocess.SubprocessError,
    ) as exc:
        reason = str(exc)
        safe = (
            reason.isascii()
            and reason.replace("_", "").isalpha()
            and reason.islower()
            and len(reason) < 60
        )
        print(reason if safe else type(exc).__name__, file=sys.stderr)
        sys.exit(1)
