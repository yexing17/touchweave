"""Verify an explicitly selected USB preview from a packaged build. Never arm the client."""

import argparse
import json
import secrets
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from usb_screen_probe import CHROME, Phone, page_session
from usb_timing import require


def preview(phone, page, exe, mode):
    session = "live" + secrets.token_hex(6)
    proc = subprocess.Popen(
        [str(exe), "--diagnostics", session]
        + ([] if mode == "default" else ["--mode", mode]),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    def call(*words):
        res = subprocess.run(
            [str(exe), "--cli", session, "--timeout-ms", "4500", *words],
            capture_output=True,
            check=False,
            timeout=10,
        )
        reply = json.loads(res.stdout)
        if not reply["ok"]:
            if reply["error"]["code"] == "unavailable":
                return None
            raise ValueError(reply["error"]["code"])
        return reply["data"]

    def ready():
        end = time.monotonic() + 12
        while time.monotonic() < end and proc.poll() is None:
            status = call("status")
            if status is not None:
                return status
            time.sleep(0.15)
        raise ValueError("client_not_ready")

    def check_frame(d):
        require(
            d
            and d["state"] == "preview"
            and not d["input_armed"]
            and not d["error"]
            and d["generation"] == 1,
            "wrong_state",
        )
        require(
            d["environment"]["focused"] and not d["environment"]["minimized"],
            "lost_focus",
        )
        require(d["bitrate_mbps"] == 24 and d["max_size"] == 0, "wrong_quality")
        v = d["video"]
        require(
            v["width"] == 2400 and v["height"] == 1080 and v["displayed_frame_ready"],
            "frame_not_ready",
        )
        return v

    try:
        d = ready()
        deadline = time.monotonic() + 7
        while (
            d["environment"]["focused"] is not True
            and time.monotonic() < deadline
            and page.fresh()
        ):
            time.sleep(0.25)
            d = ready()
        env = d["environment"]
        request = d["requested"]
        print(
            "start",
            mode,
            env["session_class"],
            env["focused"],
            env["backend"],
            flush=True,
        )
        require(
            d["state"] == "home"
            and not d["input_armed"]
            and d["current_device"] is None
            and not d["offline"],
            "unexpected_connection",
        )
        require(
            env["backend"] == ("dx12" if mode == "late" else "vulkan")
            and request["late_frame"] == (mode == "late")
            and request["present_mode"]
            == ("immediate" if mode in ("default", "immediate") else "auto_vsync"),
            "mode_mismatch",
        )
        require(
            env["focused"] is True
            and env["session_class"] in ("remote_active", "local"),
            "inactive_desktop",
        )
        end = time.monotonic() + 6
        while time.monotonic() < end:
            devices = call("devices")["devices"]
            if any(
                x["transport_id"] == str(phone.transport)
                and x["selectable"]
                and x["connection"] == "usb"
                for x in devices
            ):
                break
            time.sleep(0.3)
        else:
            raise ValueError("usb_missing")
        phone.check()
        require(phone.foreground() == CHROME and page.fresh(), "test_page_required")
        require(call("select", str(phone.transport))["readonly_preview"], "no_preview")
        end = time.monotonic() + 12
        while time.monotonic() < end:
            d = ready()
            require(
                page.fresh() and not d["input_armed"] and not d["error"],
                "unsafe_or_failed_session",
            )
            if d["video"]["displayed_frame_ready"]:
                break
            time.sleep(0.1)
        first = check_frame(d)
        page.schedule("motion", 24, 240)
        page.wait(page.started.is_set)
        require(call("trace-start"), "trace_not_started")
        end = time.monotonic() + 10
        while not page.ended.is_set():
            require(page.fresh() and time.monotonic() < end, "page_changed")
            time.sleep(0.08)
        t = call("trace-stop")
        last = check_frame(ready())
        page.wait(lambda: page.result is not None)
        require(
            phone.foreground() == CHROME
            and page.fresh()
            and len(page.result["rows"]) == 24,
            "page_lost",
        )
        require(
            t["samples"]
            and all(
                not x["error"]
                and x["state"] == "preview"
                and x["focused"]
                and not x["minimized"]
                for x in t["samples"]
            ),
            "preview_interrupted",
        )
        report = {
            "mode": mode,
            "environment": env,
            "requested": d["requested"],
            "width": last["width"],
            "height": last["height"],
            "bitrate_mbps": d["bitrate_mbps"],
            "max_size": d["max_size"],
            "armed": False,
            "decoded": last["decoded_frames"] - first["decoded_frames"],
            "painted": last["painted_frames"] - first["painted_frames"],
            "trace_ms": t["duration_ms"],
            "latency": t["latency"],
            "other_mirror": bool(phone.original),
        }
        require(report["decoded"] >= 40 and report["painted"] >= 40, "too_few_frames")
        call("back")
        home = ready()
        require(home["state"] == "home" and not home["input_armed"], "back_failed")
        return report
    finally:
        if proc.poll() is None:
            call("close")
            proc.wait(timeout=16)
        require(proc.returncode == 0, "client_exit")
        phone.check()
        require(
            phone.forwards() == phone.before and phone.mirrors() == phone.original,
            "cleanup_changed",
        )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--exe", type=Path, required=True)
    p.add_argument("--adb", type=Path, required=True)
    p.add_argument("--transport", type=int, required=True)
    p.add_argument("--allow-concurrent", action="store_true")
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    phone = Phone(args)
    args.out.mkdir(parents=True, exist_ok=False)
    with page_session(phone) as page:
        for mode in ("default", "stable", "immediate", "late"):
            result = preview(phone, page, args.exe.resolve(), mode)
            with (args.out / (mode + ".json")).open("x", encoding="utf8") as stream:
                json.dump(result, stream, indent=2)
            print(
                mode,
                result["environment"]["backend"],
                result["requested"]["present_mode"],
                result["width"],
                result["height"],
                result["bitrate_mbps"],
                result["decoded"],
                result["painted"],
                "preview only",
                flush=True,
            )
    require(
        phone.foreground() == phone.home
        and phone.forwards() == phone.before
        and phone.mirrors() == phone.original,
        "check_device",
    )
    print("original phone and mirror retained")


if __name__ == "__main__":
    main()
