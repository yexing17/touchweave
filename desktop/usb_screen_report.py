"""T67: offline-only reanalysis of numbered screen events and optional local Android gfx traces."""

import argparse
import bisect
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from usb_screen_probe import summarize
from usb_timing import Clock, require, stats

# Atrace prints microseconds. Restrict to the compositor main thread and the
# expected composition path. Other threads can also use the name queueBuffer.
ROW = re.compile(
    r"^\s*surfaceflinger-(\d+)\s+\(\s*(\d+)\)\s+.*?(\d+)\.(\d{6}): tracing_mark_write: (.*)$"
)
MAX_OFFSET_US = 50


def queue_intervals(lines):
    stack = []
    pid = None
    flip = refresh = compose = latch = None
    written = 0
    actual = 0
    previous = 0
    result = []
    for line in lines:
        if line.startswith("#"):
            header = re.search(r"entries-in-buffer/entries-written:\s*(\d+)/(\d+)", line)
            if header:
                require(header[1] == header[2], "trace_overflow")
                written = int(header[1])
            continue
        if line.strip():
            actual += 1
        row = ROW.match(line)
        if not row or row[1] != row[2]:
            continue
        pid = pid or row[1]
        ts = int(row[3] + row[4])
        require(pid == row[1] and ts >= previous, "compositor_restarted_or_time_reversed")
        previous = ts
        event = row[5].split("|")
        if event[0] == "B":
            require(len(event) >= 3 and event[1] == pid, "invalid_trace_marker")
            name = event[2]
            if name == "handlePageFlip":
                flip = ts
                latch = None
            elif (
                name == "latchBuffer"
                and flip is not None
                and any(x[0] == "handlePageFlip" for x in stack)
            ):
                # First observed layer latch, not necessarily a Chrome buffer.
                latch = latch or ts
            elif name == "handleMessageRefresh":
                refresh = ts
            elif name == "doComposition" and refresh is not None:
                compose = ts
            stack.append((name, ts))
        elif event[0] == "E" and stack:
            name, start = stack.pop()
            if name == "queueBuffer" and None not in (compose, refresh, flip, latch):
                if flip <= latch <= refresh <= compose <= start and start - flip < 16667:
                    result.append((start, ts, flip, latch, refresh, compose))
            elif name == "doComposition":
                compose = None
            elif name == "handleMessageRefresh":
                flip = latch = refresh = compose = None
    require(written == actual and written > 0 and result, "incomplete_system_trace")
    return result


def clock_adjustment(sample, clock):
    if clock == "mono":
        return 0.0, 0.0
    require(clock == "boot", "unknown_trace_clock")
    ranges = sample["boot"]
    require(
        len(ranges) == 2
        and all(
            len(pair) == 2 and all(type(x) is int for x in pair) and 0 <= pair[1] - pair[0] <= 2000
            for pair in ranges
        ),
        "bad_boot_time_bounds",
    )
    lo, hi = max(q[0] for q in ranges), min(q[1] for q in ranges)
    require(lo <= hi, "discontinuous_boot_clock")
    return (lo + hi) / 2000, (hi - lo) / 2000


def match_queues(pts, intervals, adjustment, uncertainty):
    """No nearest-time fallback. A PTS must lie in a unique live call near its entry."""
    starts = [r[0] for r in intervals]
    require(starts == sorted(starts) and all(r[1] >= r[0] for r in intervals), "queue_order")
    candidates = {}
    rejected = Counter()
    for i, stamp in enumerate(pts):
        point = stamp + adjustment
        if not starts[0] <= point <= intervals[-1][1]:
            rejected["outside_trace"] += 1
            continue
        # Account for truncation of PTS and ftrace to integer microseconds.
        first = bisect.bisect_left(starts, point - MAX_OFFSET_US - uncertainty - 1)
        last = bisect.bisect_right(starts, point + uncertainty + 1)
        hits = [j for j in range(first, last) if point <= intervals[j][1] + uncertainty + 1]
        if len(hits) == 1:
            candidates[i] = hits[0]
        else:
            rejected["ambiguous" if hits else "no_valid_interval"] += 1
    uses = Counter(candidates.values())
    matches = {}
    for i, slot in candidates.items():
        if uses[slot] != 1:
            rejected["reused_interval"] += 1
        else:
            matches[i] = intervals[slot]
    return matches, dict(rejected)


def system_report(sample, lines, clock):
    checked = summarize(sample)
    require(not checked["reasons"] and checked["unknown"] == 0, "invalid_screen_observations")
    intervals = queue_intervals(lines)
    offset, error = clock_adjustment(sample, clock)
    pts = [x[0] for x in sample["trace"]]
    matched, skipped = match_queues(pts, intervals, offset, error)
    events = {}
    for i, number in enumerate(sample["ids"]):
        if number:
            events.setdefault(number, i)
    browser = Clock(sample["browser_before"], sample["browser_after"], 0.1)
    device = Clock(sample["before"], sample["after"], 0.001)
    diffs = {
        key: []
        for key in (
            "raf_to_flip",
            "flip_to_queue",
            "first_latch_to_queue",
            "refresh_to_queue",
            "this_composition_to_queue",
            "queue_to_dequeue",
            "raf_to_receipt",
        )
    }
    for number, i in events.items():
        if i not in matched:
            continue
        begin, _, flip, latch, refresh, compose = matched[i]
        request = browser.host(sample["events"][number - 1][3])
        on_device = device.host((flip - offset) / 1000)
        require(on_device is not None and request is not None, "outside_calibration")
        diffs["raf_to_flip"].append(on_device - request)
        diffs["flip_to_queue"].append((begin - flip) / 1000)
        diffs["first_latch_to_queue"].append((begin - latch) / 1000)
        diffs["refresh_to_queue"].append((begin - refresh) / 1000)
        diffs["this_composition_to_queue"].append((begin - compose) / 1000)
        diffs["queue_to_dequeue"].append((sample["trace"][i][2] / 1000 - (begin - offset)) / 1000)
        diffs["raf_to_receipt"].append(sample["packets"][i][2] / 1e6 - request)
    return {
        "scope": "system_trace_subset_only",
        "physical_display": "not_measured",
        "application_submit": "not_measured",
        "clock": clock,
        "boot_uncertainty_us": error,
        "queue_intervals": len(intervals),
        "matched_packets": len(matched),
        "packets_in_window": len(pts) - skipped.get("outside_trace", 0),
        "shifted_matches": {
            str(shift): len(match_queues(pts, intervals, offset + shift, error)[0])
            for shift in (-1000, 1000)
        },
        "min_queue_separation_us": min(
            (b[0] - a[0] for a, b in zip(intervals, intervals[1:])), default=None
        ),
        "rejected_packets": skipped,
        "events_in_trace": sum(
            intervals[0][0] <= pts[i] + offset <= intervals[-1][1] for i in events.values()
        ),
        "matched_events": len(diffs["raf_to_flip"]),
        "packet_count": len(pts),
        "pts_minus_queue_start_us": stats(pts[i] + offset - r[0] for i, r in matched.items()),
        "ms": {k: stats(v) for k, v in diffs.items()},
    }


def review(path, gfx=False):
    sample = json.loads(path.read_text(encoding="utf8"))
    result = summarize(sample)
    if gfx:
        require(path.name.endswith(".trace.json"), "expected_trace_file")
        prefix = path.with_suffix("")
        clock = prefix.with_suffix(".clock").read_text(encoding="ascii").strip()
        with prefix.with_suffix(".ftrace").open(encoding="utf8", errors="replace") as lines:
            result["system"] = system_report(sample, lines, clock)
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("inputs", nargs="+", type=Path)
    cli.add_argument(
        "--gfx", action="store_true", help="include matching .clock and .ftrace from the same run"
    )
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    try:
        trials = [review(path, args.gfx) for path in args.inputs]
        text = json.dumps(
            {"schema": "touchweave.screen_software.v1", "trials": trials, "change_default": False},
            indent=2,
            allow_nan=False,
        )
        with args.out.open("x", encoding="utf8") as fh:
            fh.write(text + "\n")
    except (OSError, ValueError, KeyError, IndexError, ArithmeticError, TypeError) as exc:
        cli.error(f"invalid evidence or output ({type(exc).__name__})")


if __name__ == "__main__":
    main()
