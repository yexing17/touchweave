"""Android 10 USB display test. Only the explicitly selected, unlocked test device.

A loopback-only page and a finite video-only sampler. No user pictures are saved.
"""

import argparse
import contextlib
import hashlib
import json
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import struct

import stream_timing
import usb_encoder_probe as usb
from usb_timing import Clock, number, require, stats

SCREEN_SHA = "5378a5e45cb2f0e46ea03442b896f2bd99a722fea5ddcc783eff219fee28c886"
SCENES = ("static", "motion", "transform")

PAGE = HERE / "fixtures" / "usb-screen.html"
LAUNCHERS = ("com.miui.home", "com.mi.android.globallauncher", "com.android.launcher3")
CHROME = "com.android.chrome"


class Phone:
    def __init__(self, args):
        self.adb = str(args.adb.resolve())
        self.transport = args.transport
        self.target = [self.adb, "-t", str(args.transport)]
        self.serial = usb.bind(self.adb, self.transport)
        require(
            self.call("shell", "getprop ro.build.version.sdk").strip() == "29",
            "android_10_required",
        )
        self.original = self.mirrors()
        self.before = self.forwards()
        require(not self.original or args.allow_concurrent, "other_mirror_active")
        self.home = self.foreground()
        require(self.home in LAUNCHERS, "start_from_unlocked_launcher")

    def check(self):
        require(usb.bind(self.adb, self.transport) == self.serial, "device_changed")

    def call(self, *args):
        return usb.command(self.target + list(args))

    def mirrors(self):
        return [
            r.split()[0]
            for r in self.call("shell", "ps -A -o PID,ARGS").splitlines()
            if "com.genymobile.scrcpy.Server" in r and "app_process" in r and "sh -c" not in r
        ]

    def forwards(self):
        return [r.split() for r in self.call("forward", "--list").splitlines() if r.strip()]

    def foreground(self):
        w = self.call("shell", "dumpsys window")
        require(
            "isStatusBarKeyguard=false" in w
            and "mDreamingLockscreen=false" in w
            and "Display Power: state=ON" in self.call("shell", "dumpsys power"),
            "locked_or_off",
        )
        match = re.search(r"mCurrentFocus=Window\{[^\n}]*?\bu\d+ ([\w.]+)/", w)
        return match[1] if match else None

    def layers(self):
        lines = self.call("shell", "dumpsys SurfaceFlinger --list").splitlines()
        return [
            x.strip()
            for x in lines
            if CHROME + "/" in x and re.fullmatch(r"[A-Za-z0-9_ #.:/\[\]()-]+", x.strip())
        ]

    def sf(self, layer):
        require(
            CHROME + "/" in layer and re.fullmatch(r"[A-Za-z0-9_ #.:/\[\]()-]+", layer), "layer"
        )
        text = self.call("shell", "dumpsys SurfaceFlinger --latency '" + layer + "'")
        return [
            [int(y) for y in row.split()]
            for row in text.splitlines()
            if len(row.split()) == 3
            and all(x.isdigit() and 0 < int(x) < 2**62 for x in row.split())
        ]


class Page:
    def __init__(self):
        self.route = "/" + secrets.token_hex(20) + "/"
        self.status = {}
        self.last = 0
        self.task = {"generation": 0}
        self.started = threading.Event()
        self.ended = threading.Event()
        self.lost = threading.Event()
        self.result = None

    def fresh(self, field="ready"):
        return (
            not self.lost.is_set()
            and 0 <= time.monotonic() - self.last < 0.8
            and self.status.get("active") is True
            and self.status.get(field) is True
        )

    def update(self, route, body):
        if route == "state":
            self.status = body
            self.last = time.monotonic()
            return self.task
        if route in ("failure", "stop"):
            self.lost.set()
        elif body.get("generation") == self.task["generation"]:
            if route == "ready":
                self.started.set()
            elif route == "ended" and self.started.is_set():
                self.ended.set()
            elif route == "done" and self.ended.is_set():
                self.result = body
        return {}

    def wait(self, condition, seconds=6):
        deadline = time.monotonic() + seconds
        while not condition():
            require(not self.lost.is_set() and time.monotonic() < deadline, "page_not_confirmed")
            time.sleep(0.025)

    def can_end(self, packets):
        # Configuration packets may arrive before the first video frame launches
        # a new epoch. The preceding epoch's end flag is still set at that point.
        return packets > 0 and self.started.is_set() and self.ended.is_set()

    def schedule(self, scene, count, interval):
        require(self.fresh(), "page_not_active")
        self.started.clear()
        self.ended.clear()
        self.result = None
        self.task = {
            "generation": self.task["generation"] + 1,
            "scene": scene,
            "count": count,
            "interval": interval,
        }

    def handler(self):
        state = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def reply(self, data, mime="application/json"):
                self.send_response(200)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                if self.path != state.route:
                    self.send_error(404)
                    return
                self.reply(PAGE.read_bytes(), "text/html; charset=utf-8")

            def do_POST(self):
                t1 = time.perf_counter_ns() / 1e6
                if not self.path.startswith(state.route):
                    self.send_error(404)
                    return
                route = self.path[len(state.route) :]
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    require(0 < length <= 65536, "length")
                    body = json.loads(self.rfile.read(length))
                    require(isinstance(body, dict), "body")
                except (TypeError, ValueError):
                    self.send_error(400)
                    return
                response = (
                    [t1, time.perf_counter_ns() / 1e6]
                    if route == "clock"
                    else state.update(route, body)
                )
                self.reply(json.dumps(response).encode())

        return Handler


def return_if_active(phone, page):
    # A locked device or an unknown foreground is a stop condition. Do not
    # mask an earlier capture failure or interact with the new foreground.
    if not page.fresh():
        return
    try:
        if phone.foreground() != CHROME or not page.fresh():
            return
    except (ValueError, OSError, subprocess.SubprocessError):
        return
    phone.call(
        "shell",
        "am",
        "start",
        "-W",
        "-a",
        "android.intent.action.MAIN",
        "-c",
        "android.intent.category.HOME",
    )
    time.sleep(3)


@contextlib.contextmanager
def page_session(phone):
    page = Page()
    with ThreadingHTTPServer(("127.0.0.1", 0), page.handler()) as server:
        port = server.server_port
        name = "tcp:" + str(port)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        bound = False
        try:
            phone.check()
            require(phone.foreground() == phone.home, "foreground_changed")
            phone.call("reverse", "--no-rebind", name, name)
            bound = True
            url = "http://127.0.0.1:" + str(port) + page.route
            phone.call(
                "shell", "am", "start", "-W", "-a", "android.intent.action.VIEW", "-d", url, CHROME
            )
            deadline = time.monotonic() + 22
            while time.monotonic() < deadline:
                if page.fresh("setup") and phone.foreground() == CHROME:
                    time.sleep(0.8)
                    if page.fresh("setup") and phone.foreground() == CHROME:
                        break
                time.sleep(0.25)
            else:
                raise ValueError("setup_focus_unavailable")
            size = phone.call("shell", "dumpsys window displays")
            require(
                "cur=1080x2400" in size and phone.foreground() == CHROME and page.fresh("setup"),
                "unverified_setup",
            )
            # One gesture on the confirmed test page for fullscreen. No touches in measurement.
            print("test setup confirmed", flush=True)
            phone.call("shell", "input", "tap", "540", "1200")
            page.wait(page.fresh, 10)
            print("landscape confirmed", flush=True)
            require(
                phone.foreground() == CHROME
                and "cur=2400x1080" in phone.call("shell", "dumpsys window displays")
                and page.fresh(),
                "not_landscape",
            )
            yield page
        finally:
            try:
                if bound:
                    phone.check()
                    try:
                        return_if_active(phone, page)
                    finally:
                        page.task = {"stop": True}
                        if any(
                            r.split()[-2:] == [name, name]
                            for r in phone.call("reverse", "--list").splitlines()
                        ):
                            phone.call("reverse", "--remove", name)
            finally:
                server.shutdown()


def check_layers(phone, page):
    page.schedule("motion", 16, 120)
    page.wait(page.started.is_set)
    layers = phone.layers()
    print("Chrome layer count", len(layers), flush=True)
    previous = {}
    for attempt in range(2):
        for idx, layer in enumerate(layers):
            rows = phone.sf(layer)
            if rows:
                print(
                    "layer",
                    idx,
                    "surfaceview",
                    "SurfaceView" in layer,
                    "rows",
                    len(rows),
                    "advancing",
                    len({x[0] for x in rows} - previous.get(layer, set())),
                    "last_ms",
                    [round(t / 1e6, 2) for t in rows[-1]],
                    flush=True,
                )
                previous[layer] = {x[0] for x in rows}
        time.sleep(0.35)
    page.wait(lambda: page.result is not None)
    print("events", len(page.result["rows"]), "foreground", page.fresh(), flush=True)


def marker(row):
    value = 0
    for index in range(25):
        x = round(2400 * (0.12 + 0.76 * (index + 0.5) / 25))
        y = sum(row[x - 7 : x + 7]) / 14
        if 70 < y < 185:
            return None
        value = (value << 1) | int(y >= 185)
    code = (value >> 4) & 0x1FFFF
    return code if value >> 21 == 11 and (value & 15) == (~code & 15) else None


def identifiers(data, n):
    p = subprocess.run(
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
            "crop=2400:8:0:450,format=gray",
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
    require(p.returncode == 0 and len(p.stdout) == n * 8 * 2400, "decode_count")
    rows = [p.stdout[(8 * i + 4) * 2400 : (8 * i + 5) * 2400] for i in range(n)]
    ids = [marker(row) for row in rows]
    # Check for real texture movement on the left band while the central code
    # remains unchanged. Retain counts only, never pixels or decoded frames.
    active = [(i, ids[i]) for i in range(1, n) if ids[i] and ids[i] == ids[i - 1]]
    changes = [
        fid for i, fid in active if abs(sum(rows[i][76:108]) - sum(rows[i - 1][76:108])) > 12 * 32
    ]
    return ids, {
        "checked_pairs": len(active),
        "edge_changes": len(changes),
        "moving_events": len(set(changes)),
    }


@contextlib.contextmanager
def bridge(phone, probe):
    phone.check()
    require(hashlib.sha256(probe.read_bytes()).hexdigest() == SCREEN_SHA, "screen_probe_hash")
    name = "twdisp_" + secrets.token_hex(12)
    remote = "/data/local/tmp/" + name + ".jar"
    endpoint = "localabstract:" + name
    phone.call("shell", "test", "!", "-e", remote)
    proc = None
    try:
        phone.call("push", str(probe.resolve()), remote)
        require(phone.call("shell", "sha256sum", remote).split()[0] == SCREEN_SHA, "remote_hash")
        port = int(phone.call("forward", "tcp:0", endpoint).strip())
        require([phone.serial, "tcp:" + str(port), endpoint] in phone.forwards(), "endpoint")
        proc = subprocess.Popen(
            phone.target
            + [
                "shell",
                "CLASSPATH=" + remote,
                "app_process",
                "/",
                "com.genymobile.scrcpy.video.ScreenProbe",
                name,
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        deadline = time.monotonic() + 5
        while proc.poll() is None and time.monotonic() < deadline:
            try:
                conn = socket.create_connection(("127.0.0.1", port), timeout=2)
            except (ConnectionError, socket.timeout):
                time.sleep(0.08)
                continue
            with conn:
                conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                reader = usb.Reader(conn)
                try:
                    first = reader.take(4)
                except (ConnectionError, socket.timeout, EOFError):
                    time.sleep(0.08)
                    continue
                require(first == b"TWC1", "wrong_endpoint")
                yield reader
            require(proc.wait(timeout=4) == 0, "probe_exit")
            break
        else:
            raise ValueError("probe_start")
    finally:
        try:
            if proc is not None:
                try:
                    logs = proc.communicate(timeout=3)[0]
                    if proc.returncode:
                        print(
                            "probe status",
                            proc.returncode,
                            re.findall(rb"TW_SCREEN_ABORT (\w+)", logs)[:1],
                        )
                except subprocess.TimeoutExpired:
                    usb.finish_process(proc)
        finally:
            phone.check()
            usb.remove_owned(phone.call, phone.forwards, phone.serial, remote, endpoint)
            require(
                phone.before == phone.forwards() and phone.original == phone.mirrors(),
                "check_sessions",
            )


def collect(phone, page, probe, scene, count, interval, decoder_exe=None):
    require(phone.foreground() == CHROME and page.fresh(), "inactive_page")
    decoder_session = (
        stream_timing.Decoder(decoder_exe, True) if decoder_exe else contextlib.nullcontext()
    )
    start_clock = stream_timing.clock_bridge() if decoder_exe else None
    with decoder_session as decoder, bridge(phone, probe) as video:
        before = video.sync()
        require(phone.foreground() == CHROME and page.fresh(), "page_before_video")
        conn = video.conn
        stop = threading.Event()

        def lease():
            while not stop.wait(0.1):
                if not page.fresh():
                    page.lost.set()
                    with contextlib.suppress(OSError):
                        conn.shutdown(socket.SHUT_RDWR)
                    break
                try:
                    conn.sendall(b"\x02")
                except OSError:
                    break

        conn.sendall(b"\x02")
        keeper = threading.Thread(target=lease, daemon=True)
        keeper.start()
        try:
            require(video.take(4) == b"h264", "video_codec")
            require(video.unpack("QI") == ((1 << 63) + 2400, 1080), "size_changed")
            packet = []
            data = bytearray()
            closing = False
            deadline = time.monotonic() + 16
            while True:
                require(time.monotonic() < deadline and page.fresh(), "page_lost_or_timeout")
                flags, n = video.unpack("QI")
                if flags == 0 and n == 0:
                    require(closing, "unexpected_eos")
                    break
                require(
                    flags < 1 << 63
                    and 0 < n <= 16 << 20
                    and len(data) + n <= 64 << 20
                    and len(packet) < 1050,
                    "video_order",
                )
                payload = video.take(n)
                if decoder is not None:
                    decoder.send(struct.pack(">QI", flags, n) + payload)
                data.extend(payload)
                if not flags & (1 << 62):
                    packet.append([flags & ((1 << 61) - 1), n, video.last, video.chunk])
                    if len(packet) == 1:
                        page.schedule(scene, count, interval)
                if not closing and page.can_end(len(packet)):
                    stop.set()
                    keeper.join()
                    conn.sendall(b"\x03")
                    closing = True
        finally:
            stop.set()
            keeper.join()
        after = video.sync()
        encoder, api, m = video.unpack("iii")
        require(encoder in range(4) and api in (1, 2) and m == len(packet), "trace")
        rows = [video.unpack("5Q") for _ in packet]
    stream = (
        None
        if decoder is None
        else {"clock": [start_clock, stream_timing.clock_bridge()], "rows": decoder.rows}
    )
    page.wait(lambda: page.result is not None, 12)
    require(page.fresh() and phone.foreground() == CHROME, "end_focus")
    ids, movement = identifiers(data, len(packet))
    source = page.result
    require(len(source["rows"]) == count, "incomplete_events")
    return {
        "scene": scene,
        "movement": movement,
        "other_mirror": bool(phone.original),
        "count": count,
        "interval": interval,
        "encoder": encoder,
        "api": api,
        "before": before,
        "after": after,
        "packets": packet,
        "trace": rows,
        "ids": ids,
        "browser_before": source["before"],
        "browser_after": source["after"],
        "events": source["rows"],
        "rust_stream": stream,
    }


def summarize(sample):
    phone = Clock(sample["before"], sample["after"], 0.001)
    page = Clock(sample["browser_before"], sample["browser_after"], 0.1)
    packets = sample["packets"]
    trace = sample["trace"]
    ids = sample["ids"]
    require(
        sample["scene"] in SCENES
        and type(sample["other_mirror"]) is bool
        and type(sample["api"]) is int
        and sample["api"] in (1, 2)
        and type(sample["encoder"]) is int
        and sample["encoder"] in range(4)
        and type(sample["count"]) is int
        and 1 <= sample["count"] <= 100
        and sample["interval"] == 240,
        "configuration",
    )
    require(
        0 < len(trace) == len(packets) == len(ids) <= 1050
        and len(sample["events"]) == sample["count"],
        "counts",
    )
    for batch, width in ((trace, 5), (packets, 4)):
        require(
            all(
                len(record) == width and all(type(x) is int and 0 <= x < 1 << 63 for x in record)
                for record in batch
            ),
            "invalid_video_record",
        )
    require(
        all(fid is None or type(fid) is int and 0 <= fid <= sample["count"] for fid in ids),
        "bad_frame_id",
    )
    seen = {}
    dup = unknown = 0
    previous = -1
    out_of_order = False
    for i, (packet, output, fid) in enumerate(zip(packets, trace, ids)):
        pts, n, arrival, chunk = packet
        require(
            [pts, n] == list(output[:2]) and output[2] <= output[3] <= output[4], "packet_trace"
        )
        if i:
            require(
                pts > packets[i - 1][0]
                and arrival >= packets[i - 1][2]
                and chunk >= packets[i - 1][3]
                and output[2] >= trace[i - 1][4],
                "non_monotonic_video",
            )
        if fid is None:
            unknown += 1
            continue
        if fid < previous:
            out_of_order = True
        previous = fid
        if fid == 0:
            continue
        if fid in seen:
            dup += 1
            continue
        seen[fid] = i
    valid_ids = set(range(1, sample["count"] + 1))
    require(set(seen) <= valid_ids and not out_of_order, "invalid_id_sequence")
    segments = {
        key: []
        for key in [
            "raf_to_callback",
            "raf_to_packet",
            "callback_to_packet",
            "raf_to_dequeue",
            "raf_to_video_pts",
            "video_pts_to_dequeue",
            "dequeue_to_write",
            "write",
            "write_to_receipt",
        ]
    }
    reasons = []
    if page.reason:
        reasons.append("page_" + page.reason)
    if phone.reason:
        reasons.append("device_" + phone.reason)
    for j, row in enumerate(sample["events"], 1):
        fid, handler, styled, raf, cb = row
        require(
            all(number(x) and x >= 0 for x in row)
            and type(fid) is int
            and fid == j
            and handler <= styled <= cb
            and raf <= cb + 0.2
            and (j == 1 or sample["events"][j - 2][3] < raf),
            "bad_event",
        )
        if fid not in seen:
            continue
        i = seen[fid]
        pts, n, deq, write, done = trace[i]
        arrival = packets[i][2] / 1e6
        p = phone.host(pts / 1000)
        d = phone.host(deq / 1e6)
        w = phone.host(write / 1e6)
        a = page.host(raf)
        c = page.host(cb)
        segments["raf_to_callback"].append(cb - raf)
        segments["dequeue_to_write"].append((write - deq) / 1e6)
        segments["write"].append((done - write) / 1e6)
        if not page.reason:
            require(None not in (a, c), "page_extrapolation")
            segments["raf_to_packet"].append(arrival - a)
            segments["callback_to_packet"].append(arrival - c)
        if not phone.reason:
            require(None not in (w, d), "clock_extrapolation")
            segments["write_to_receipt"].append(arrival - w)
            if arrival - w < -phone.bound:
                reasons.append("clock_causality")
            if not page.reason:
                segments["raf_to_dequeue"].append(d - a)
                if p is None or pts * 1000 > deq or p < c - page.bound - phone.bound:
                    reasons.append("pts_unverified")
                else:
                    segments["raf_to_video_pts"].append(p - a)
                    segments["video_pts_to_dequeue"].append(deq / 1e6 - pts / 1000)
    if "clock_causality" in reasons:
        for k in ("write_to_receipt", "raf_to_dequeue", "raf_to_video_pts", "video_pts_to_dequeue"):
            segments[k] = []
    if "pts_unverified" in reasons:
        segments["raf_to_video_pts"] = []
        segments["video_pts_to_dequeue"] = []
    if len(seen) < 40:
        reasons.append("short_run")
    if len(seen) != sample["count"]:
        reasons.append("missing_events")
    if unknown:
        reasons.append("unreadable_marker")
    stream_report = None
    if sample.get("rust_stream") is not None:
        stream_report = stream_timing.correlate(sample, seen, page, phone, reasons)
        if stream_report["status"] != "paired":
            reasons.append("stream_not_paired")
    motion = sample.get("movement")
    if motion is not None:
        motion = {k: motion[k] for k in ("moving_events", "edge_changes", "checked_pairs")}
        require(
            all(type(x) is int for x in motion.values())
            and 0
            <= motion["moving_events"]
            <= motion["edge_changes"]
            <= motion["checked_pairs"]
            <= len(trace)
            and motion["moving_events"] <= len(seen),
            "bad_movement",
        )
        if motion["moving_events"] != (0 if sample["scene"] == "static" else len(seen)):
            reasons.append("verify_edge_motion")
    return {
        "scene": sample["scene"],
        "events": sample["count"],
        "matched": len(seen),
        "unknown": unknown,
        "held": dup,
        "movement": motion,
        "physical_display": "not_measured",
        "input": "not_measured",
        "video_pts_scope": "codec_timestamp_only",
        "eligible_for_default": False,
        "packets": len(packets),
        "batch_count": len(packets) - len({p[3] for p in packets}),
        "other_mirror": sample["other_mirror"],
        "api": sample["api"],
        "encoder": sample["encoder"],
        "reasons": sorted(set(reasons)),
        "clock": phone.report(),
        "browser_clock": page.report(),
        "ms": {k: stats(v) for k, v in segments.items()},
        **({"rust_stream": stream_report} if stream_report is not None else {}),
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--transport", type=int, required=True)
    p.add_argument("--adb", type=Path, required=True)
    p.add_argument("--allow-concurrent", action="store_true")
    p.add_argument(
        "--scene", choices=SCENES + ("layers", "series", "animation", "pilot"), required=True
    )
    p.add_argument("--probe", type=Path)
    p.add_argument(
        "--decoder",
        type=Path,
        help="local timing-probe executable; validate published IDs against offline decode",
    )
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    if args.scene != "layers":
        require(
            args.probe is not None
            and hashlib.sha256(args.probe.read_bytes()).hexdigest() == SCREEN_SHA,
            "invalid_probe",
        )
    phone = Phone(args)
    args.out.mkdir(exist_ok=False, parents=True)
    with page_session(phone) as page:
        if args.scene == "layers":
            check_layers(phone, page)
        else:
            axes = {"series": ("static", "motion"), "animation": ("motion", "transform")}
            if args.scene in axes:
                scenes = [axes[args.scene][k] for k in (0, 1, 1, 0, 1, 0, 0, 1)]
            else:
                scenes = ["motion" if args.scene == "pilot" else args.scene]
            for i, scene in enumerate(scenes):
                print("starting", i, scene, flush=True)
                try:
                    data = collect(
                        phone,
                        page,
                        args.probe,
                        scene,
                        12 if args.scene == "pilot" else 40,
                        240,
                        args.decoder,
                    )
                except Exception:
                    print(
                        "page state",
                        page.started.is_set(),
                        page.ended.is_set(),
                        page.lost.is_set(),
                        page.result is not None,
                        "fresh",
                        page.fresh(),
                        flush=True,
                    )
                    raise
                path = args.out / f"{i:02d}-{scene}"
                rep = summarize(data)
                with path.with_suffix(".trace.json").open("x", encoding="utf8") as trace_file:
                    json.dump(data, trace_file, allow_nan=False)
                with path.with_suffix(".json").open("x", encoding="utf8") as result_file:
                    json.dump(rep, result_file, indent=2, allow_nan=False)
                require(rep["matched"] > 0, "no_pairable_events")
                print(
                    scene,
                    rep["matched"],
                    rep["unknown"],
                    rep["reasons"],
                    {k: v["p50"] for k, v in rep["ms"].items()},
                    flush=True,
                )
    require(
        phone.mirrors() == phone.original and phone.before == phone.forwards(),
        "other_session_changed",
    )
    print("original mirror retained; back on launcher", phone.foreground() == phone.home)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, EOFError, subprocess.SubprocessError) as exc:
        label = str(exc)
        sys.exit(label if re.fullmatch("[a-z_]{1,55}", label) else type(exc).__name__)
