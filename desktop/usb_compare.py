"""OPS-04 / T70. Screen one dual-screen group in ABBA then BAAB order, offline.

Inputs are the eight original T60 observation files, not pooled percentiles.
The output never authorizes changing a default, even for physical recordings.
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dual_screen_latency as dual

ORDER = "ABBABAAB"
# Each pair is (baseline, candidate) for adjacent, opposite-order observations.
PAIRS = ((0, 1), (3, 2), (5, 4), (6, 7))
# T60 rounds each statistic and bound to six decimals in milliseconds.
# The four rounded terms can move a comparison by up to two nanoseconds.
ROUNDING_MS = 0.000002


def screen(documents, *, quality="unknown", controls="unknown", comparable=False):
    if len(documents) != len(ORDER) or any(
        state not in ("pass", "fail", "unknown") for state in (quality, controls)
    ):
        raise ValueError("expected eight observations and known checks")
    reasons = set()
    rows = []
    scopes = set()
    expected = None
    for role, doc in zip(ORDER, documents):
        report = dual.analyze(doc)
        if report["evidence"] != "external_camera":
            reasons.add("no_physical_evidence")
        if len(report["sessions"]) != 1 or len(report["sessions"][0]["pairing_groups"]) != 1:
            raise ValueError("one session and one comparable group per recording required")
        session = report["sessions"][0]
        group = session["pairing_groups"][0]
        if session["run_id"] in scopes:
            reasons.add("reused_run")
        scopes.add(session["run_id"])
        signature = (
            report["evidence"],
            session["device_id"],
            report["source"]["source_hz"],
            report["camera"]["timing"],
            report["camera"]["fps"],
            report["camera"]["scan_readout_ms"],
            group["direction"],
            group["event_edge"],
            group["phase"],
            group["timing_resolution_ms"],
            group["source_seq_min"],
            group["source_seq_max"],
            group["raw_denominator"],
        )
        if expected is None:
            expected = signature
        if signature != expected:
            reasons.add("different_groups")
        if (
            session["capture_gap_frames"]
            or session["identity_mismatch_frames"]
            or group["missing_source_frames_in_gaps"]
            or group["unpaired_count"]
        ):
            reasons.add("review_coverage")
        if group["grade"]["status"] != "graded" or group["review_required"]:
            reasons.add("ungraded_or_ambiguous")
        stats = group["stats_ms"] or {}
        rows.append(
            {
                "role": role,
                "total": group["raw_denominator"],
                "matched": group["paired_count"],
                "error_ms": group["error_ms"],
                "p50": stats.get("p50"),
                "p95": stats.get("p95"),
                "max": stats.get("max"),
            }
        )
    if not comparable:
        reasons.add("conditions_not_confirmed")
    for field, state in (("quality", quality), ("controls", controls)):
        if state != "pass":
            reasons.add(field + "_" + state)
    checks = []
    if not reasons.intersection({"different_groups", "ungraded_or_ambiguous", "reused_run"}):
        for a, b in PAIRS:
            base, candidate = rows[a], rows[b]
            # A pessimistic sum of the per-run maximum per-event error bounds.
            uncertainty = base["error_ms"] + candidate["error_ms"]
            gain = base["p50"] - candidate["p50"]
            penalty = candidate["p95"] - base["p95"]
            if gain <= uncertainty + ROUNDING_MS:
                reasons.add("no_clear_gain")
            if penalty > uncertainty + ROUNDING_MS:
                reasons.add("tail_regression")
            elif penalty > uncertainty - ROUNDING_MS:
                reasons.add("tail_at_rounding_boundary")
            checks.append(
                {
                    "baseline": a + 1,
                    "candidate": b + 1,
                    "error_ms": round(uncertainty, 6),
                    "p50_gain_ms": round(gain, 6),
                    "p95_penalty_ms": round(penalty, 6),
                }
            )
    return {
        "schema": "touchweave.dual_screen.comparison.v1",
        "order": ORDER,
        "rounds": rows,
        "comparisons": checks,
        "reasons": sorted(reasons),
        "decision": "keep_default" if reasons else "review_for_long_run",
        "long_run": "not_measured",
        "change_default": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs=8, type=Path, metavar="T60")
    parser.add_argument(
        "--comparable",
        action="store_true",
        help="operator confirmed same hardware, settings and one changed variable",
    )
    for name in ("quality", "controls"):
        parser.add_argument("--" + name, choices=("pass", "fail", "unknown"), default="unknown")
    args = parser.parse_args()
    try:
        result = screen(
            [json.loads(p.read_text(encoding="utf8")) for p in args.files],
            comparable=args.comparable,
            quality=args.quality,
            controls=args.controls,
        )
        print(json.dumps(result, allow_nan=False, indent=2))
    except (ValueError, KeyError, TypeError, ArithmeticError, OSError):
        parser.error("invalid input, provide eight original single-group T60 observations")


if __name__ == "__main__":
    main()
