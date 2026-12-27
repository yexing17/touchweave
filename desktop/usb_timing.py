"""T61A / T67 software timestamps only. No ADB, image files or physical grades."""

import argparse
import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path

OFFICIAL = "84924bd564a1eb6089c872c7521f968058977f91f5ff02514a8c74aff3210f3a"
ECHO_PAGE = "5443089dfc09ce7f1315bb62685697029a0d6ba28ef3ef8b6e5938348987c38e"
MIN_EVENTS = 40


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def number(x):
    return type(x) in (int, float) and math.isfinite(x)


def stats(values):
    """Use the same interpolated quantiles as the original echo captures."""
    data = sorted(values)
    require(all(number(v) for v in data), "invalid_sample")

    def percentile(f):
        if not data:
            return None
        pos = (len(data) - 1) * f
        i = int(pos)
        return round(data[i] + (data[math.ceil(pos)] - data[i]) * (pos - i), 4)

    return {
        "n": len(data),
        "min": percentile(0),
        "p50": percentile(0.5),
        "p95": percentile(0.95),
        "max": percentile(1),
    }


class Clock:
    """Model PC minus phone time in ms from two bursts of four-timestamp exchanges."""

    def __init__(self, before, after, resolution):
        require(number(resolution) and 0 < resolution <= 1, "clock_resolution")
        self.bursts = []
        self.anchors = []
        self.reason = None
        for rows in (before, after):
            good = []
            for t0, t1, t2, t3 in rows:  # phone, host, host, phone, in ms
                if not all(number(t) and t >= 0 for t in (t0, t1, t2, t3)):
                    continue
                net = (t3 - t0) - (t2 - t1)
                if net < 0 or t2 < t1:
                    continue
                good.append((net, (t0 + t3) / 2, ((t1 - t0) + (t2 - t3)) / 2))
            self.bursts.append(
                {"rtt_ms": stats(v[0] for v in good), "invalid": len(rows) - len(good)}
            )
            if len(good) < 8:
                self.reason = "clock_missing"
            else:
                self.anchors.append(min(good))
        self.bound = self.drift = None
        if self.reason:
            return
        (left, start, a), (right, stop, b) = self.anchors
        self.drift = b - a
        self.bound = max(left, right) / 2 + 3 * resolution + abs(self.drift) / 2
        # Conservative screening for these short runs. Do not extrapolate.
        if stop <= start or stop + b <= start + a:
            self.reason = "clock_order"
        elif abs(self.drift) > (left + right) / 2 + 2 * resolution:
            self.reason = "clock_drift"
        elif self.bound > 5:
            self.reason = "clock_uncertain"

    def host(self, phone_ms):
        if self.reason or not number(phone_ms):
            return None
        (_, start, a), (_, stop, b) = self.anchors
        if not start <= phone_ms <= stop:
            return None
        return phone_ms + a + (b - a) * ((phone_ms - start) / (stop - start))

    def report(self):
        return {
            "reason": self.reason,
            "bursts": self.bursts,
            "offset_change_ms": None if self.drift is None else round(self.drift, 4),
            "model_bound_ms": None if self.bound is None else round(self.bound, 4),
        }


def packet_timing(packets):
    """Chunk indices and PTS have meaning only within one epoch."""
    previous = None
    chunks = Counter()
    gaps, spans = [], []
    for i, row in enumerate(packets):
        start, end = row["byte_first_recv_ns"], row["last_byte_recv_ns"]
        a, b, pts = row["first_chunk_seq"], row["last_chunk_seq"], row["pts_us"]
        require(
            all(type(x) is int and x >= 0 for x in (start, end, a, b, pts, row["i"]))
            and start <= end
            and a <= b
            and row["i"] == i,
            "packet_order",
        )
        if previous:
            require(pts > previous["pts_us"], "pts_not_increasing")
            require(
                start >= previous["last_byte_recv_ns"] and a >= previous["last_chunk_seq"],
                "arrival_order",
            )
            if a == previous["last_chunk_seq"]:
                require(start == previous["last_byte_recv_ns"], "chunk_time")
            gaps.append((end - previous["last_byte_recv_ns"]) / 1e6)
        chunks[b] += 1
        spans.append((end - start) / 1e6)
        previous = row
    return {
        "packets": len(packets),
        "completion_batches": sum(n > 1 for n in chunks.values()),
        "packets_in_batches": sum(n for n in chunks.values() if n > 1),
        "max_batch": max(chunks.values(), default=0),
        "arrival_gap_ms": stats(gaps),
        "packet_span_ms": stats(spans),
    }


def pair_events(total, events, rafs, decoded, packets, clock, interval):
    """Legacy flashes have no frame ID. Never shift later events to fill a hole."""
    require(
        type(total) is int and 0 < total <= 500 and number(interval) and 40 <= interval <= 2000,
        "invalid_experiment",
    )
    packet_info = packet_timing(packets)
    require(len(decoded) == len(packets) > 0, "frame_count")
    transitions = []
    last = None
    for i, f in enumerate(decoded):
        y = f["luma_center"]
        require(
            f["i"] == i and f["offline"] is True and number(y) and 0 <= y <= 255, "invalid_decode"
        )
        if 90 < y < 150:
            last = None  # first visible edge is ambiguous across unreadable frames
            continue
        color = int(y >= 150)
        if last is not None and color != last:
            transitions.append((i, color))
        last = color

    def index(rows):
        result = defaultdict(list)
        for row in rows:
            require(type(row["seq"]) is int and 1 <= row["seq"] <= total, "source_range")
            result[row["seq"]].append(row)
        return result

    by_event, by_raf = index(events), index(rafs)
    failures = Counter()
    edges = {}
    used = Counter()
    last_raf = None
    for seq in range(1, total + 1):
        if len(by_event[seq]) != 1 or len(by_raf[seq]) != 1:
            failures["missing_or_duplicate_source"] += 1
            continue
        ev, rf = by_event[seq][0], by_raf[seq][0]
        if (
            ev["color"] != seq % 2
            or rf["color"] != ev["color"]
            or rf["after_style_ms"] != ev["after_style_ms"]
            or not number(rf["raf_ts_ms"])
            or not number(ev["after_style_ms"])
            or rf["raf_ts_ms"] < ev["after_style_ms"] - 17
        ):
            failures["inconsistent_source"] += 1
            continue
        stamp = rf["raf_ts_ms"]
        require(last_raf is None or stamp > last_raf, "source_order")
        last_raf = stamp
        at = clock.host(stamp)
        if at is None:
            failures[clock.reason or "outside_clock_window"] += 1
            continue
        # Same colour returns after two intervals. Find all possible matches
        # in the full cycle and reject collisions in either direction.
        candidates = [
            i
            for i, c in transitions
            if c == ev["color"]
            and -clock.bound <= packets[i]["last_byte_recv_ns"] / 1e6 - at < 2 * interval
        ]
        used.update(candidates)
        edges[seq] = at, candidates

    matched = []
    for seq, (at, possible) in edges.items():
        if not possible:
            failures["no_edge_in_window"] += 1
        elif len(possible) != 1 or used[possible[0]] != 1:
            failures["ambiguous_edge"] += 1
        elif matched and possible[0] <= matched[-1][1]:
            failures["edge_order"] += 1
        else:
            matched.append((seq, possible[0], at))
    data = [
        (s, t, packets[i]["pts_us"] / 1000, packets[i]["last_byte_recv_ns"] / 1e6)
        for s, i, t in matched
    ]
    # Compare only adjacent source events. Unknown fixed offsets cancel. This
    # does not establish a common clock or the instant an encoder finished.
    changes = [
        (abs((p2 - p1) - (t2 - t1)), abs((r2 - r1) - (p2 - p1)))
        for (s1, t1, p1, r1), (s2, t2, p2, r2) in zip(data, data[1:])
        if s2 == s1 + 1
    ]
    reasons = sorted(failures)
    if len(matched) < MIN_EVENTS:
        reasons.append("insufficient_events")
    if len(transitions) != len(matched):
        reasons.append("unpaired_transitions")
    if any(r < at for _, at, _, r in data):
        reasons.append("negative_difference")
    if packet_info["packets_in_batches"]:
        reasons.append("batched_completions")
    return {
        "events": total,
        "matched": len(matched),
        "failures": dict(failures),
        "usable_for_adoption": False,
        "paired_subset_only": len(matched) != total,
        "transitions": len(transitions),
        "unpaired_transitions": len(transitions) - len(matched),
        "clock": clock.report(),
        "packet_timing": packet_info,
        "flags": reasons,
        "raf_to_first_ms": stats(packets[i]["byte_first_recv_ns"] / 1e6 - t for _, i, t in matched),
        "raf_to_complete_ms": stats(r - t for _, t, _, r in data),
        "abs_change_raf_to_pts_ms": stats(x[0] for x in changes),
        "abs_change_pts_to_complete_ms": stats(x[1] for x in changes),
    }


def jsonlines(path):
    with path.open(encoding="utf8") as rows:
        return [json.loads(line) for line in rows if line.strip()]


def review(folder):
    summary = json.loads((folder / "summary.json").read_text(encoding="utf8"))
    run = summary["run"]
    require(
        summary["schema"] == "touchweave.echo-baseline-summary.v1"
        and summary["capture_mode"] == "memory-offline"
        and run["html_sha256"] == ECHO_PAGE
        and run["server_jar_sha256"] == OFFICIAL
        and run["bitrate_target_bps"] == 24000000
        and run["max_fps"] == 60
        and run.get("codec_options") in (None, "", "priority=0"),
        "unsupported_capture",
    )
    raw = jsonlines(folder / "clock-sync.jsonl")
    events, rafs = [jsonlines(folder / name) for name in ("auto-events.jsonl", "auto-raf.jsonl")]
    require(
        all(
            x["runId"] == summary["run_id"] and x["group"] in ("static", "motion")
            for x in events + rafs
        )
        and len({x["time_origin_ms"] for x in events + rafs}) == 1,
        "mixed_sources",
    )
    groups = {}
    for group in ("static", "motion"):
        base = folder / group
        meta = json.loads((base / "capture.meta.json").read_text(encoding="utf8"))
        video = meta["session"]
        size = [video["width"], video["height"]]
        require(
            meta["group"] == group
            and meta["server_sha256"] == OFFICIAL
            and meta["control_writes"] == 0
            and meta["codec_tag"] == "h264"
            and meta["capture_mode"] == "memory-offline"
            and meta["offline_decode"] is True
            and meta["max_fps"] == 60
            and meta["bitrate_target_bps"] == 24000000
            and (meta.get("codec_options") or None) == (run.get("codec_options") or None)
            and size in ([2400, 1080], [1600, 720], [1920, 864])
            and (run.get("max_size") or 2400) == size[0],
            "configuration_mismatch",
        )
        log = (base / "capture.server.log").read_text(encoding="utf8")
        codecs = re.findall(r"Using video encoder: '([^']+)'", log)
        require(len(codecs) == 1, "unconfirmed_encoder")
        packets = jsonlines(base / "capture.packets.jsonl")
        require(meta["packets"] == meta["decoded_frames"] == len(packets), "packet_count")
        bursts = [
            [
                (r["t0_ms"], r["t1_ns"] / 1e6, r["t2_ns"] / 1e6, r["t3_ms"])
                for r in raw
                if r["tag"] == prefix + group
            ]
            for prefix in ("before_", "after_")
        ]
        clock = Clock(*bursts, summary["clock"]["perf_resolution_ms"])
        result = pair_events(
            run["flips_per_group"],
            [r for r in events if r["group"] == group],
            [r for r in rafs if r["group"] == group],
            jsonlines(base / "capture.decoded.jsonl"),
            packets,
            clock,
            run["interval_ms"],
        )
        groups[group] = dict(
            result,
            size=size,
            encoder="qcom_avc" if codecs[0] == "OMX.qcom.video.encoder.avc" else "other",
            repeated_priority=meta.get("codec_options") == "priority=0",
            priority_write_logged="Video codec option set: priority (Integer) = 0" in log,
            hardware_adoption="unknown",
        )
    return groups


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", nargs="+", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    try:
        report = {
            "schema": "touchweave.usb_software.v1",
            "scope": "legacy_color_events",
            "physical_display": "not_measured",
            "input": "not_measured",
            "runs": [review(folder) for folder in args.runs],
        }
        text = json.dumps(report, allow_nan=False, indent=2)
        if args.out:
            with args.out.open("x", encoding="utf8") as f:
                f.write(text + "\n")
        else:
            print(text)
    except (OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
        parser.error(f"cannot review capture or create output ({type(exc).__name__})")


if __name__ == "__main__":
    main()
