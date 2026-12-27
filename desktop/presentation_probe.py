"""T63-65: build an isolated offline-only timing variant of the exact M0 renderer.

Never edit the Cargo registry or the production lockfile. Samples stay in a bounded
thread-local queue until the GUI closes. No device, network or input is required.
"""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from usb_timing import require, stats

ROOT = Path(__file__).resolve().parent
PIN = "c5be540bdd9548dd55d8ccb931db95091552095e94fc20f5a38c3311751edde7"
PRESETS = ("vulkan-2", "vulkan-1", "dx12-2")


def patch(path, old, new):
    text = path.read_text(encoding="utf8")
    require(text.count(old) == 1, "unexpected source version")
    path.write_text(text.replace(old, new), encoding="utf8")


def build(dep, dest, target):
    h = hashlib.sha256()
    for path in sorted([dep / "Cargo.toml", *(dep / "src").rglob("*")]):
        if path.is_file():
            h.update(path.relative_to(dep).as_posix().encode() + b"\0" + path.read_bytes())
    require(h.hexdigest() == PIN, "expected exact cached egui-wgpu 0.31.1")
    dest.mkdir(parents=True, exist_ok=False)
    render = dest / "renderer"
    shutil.copytree(dep, render)
    shutil.copytree(ROOT / "src", dest / "src")
    shutil.copy2(ROOT / "Cargo.lock", dest / "Cargo.lock")
    cargo = dest / "Cargo.toml"
    cargo.write_text(
        (ROOT / "Cargo.toml").read_text("utf8")
        + '\n[patch.crates-io]\negui-wgpu = { path = "renderer" }\n',
        encoding="utf8",
    )
    shutil.copy2(ROOT / "presentation_trace.rs", render / "src/presentation_trace.rs")
    patch(render / "src/lib.rs", "pub use wgpu;", "pub use wgpu;\npub mod presentation_trace;")
    window = render / "src/winit.rs"
    patch(
        window,
        "        let mut surf_config = wgpu::SurfaceConfiguration {",
        """        let modes=surface_state.surface.get_capabilities(&render_state.adapter).present_modes;
        let request=match std::env::var("TW_LAB_MODE").as_deref() {
            Ok("immediate")=>wgpu::PresentMode::Immediate,
            Ok("mailbox")=>wgpu::PresentMode::Mailbox,
            _=>config.present_mode,
        };
        if request!=config.present_mode && !modes.contains(&request) {
            eprintln!("unsupported lab presentation mode: {request:?}");
            std::process::exit(6);
        }
        println!("tw-mode,{request:?},{},{}",u8::from(modes.contains(&wgpu::PresentMode::Immediate)),u8::from(modes.contains(&wgpu::PresentMode::Mailbox)));
        let mut surf_config = wgpu::SurfaceConfiguration {""",
    )
    patch(window, "present_mode: config.present_mode,", "present_mode: request,")
    # Acquire early only for the opt-in late-selection arm. Both paths still
    # process all texture deltas and handle acquisition failures as upstream does.
    patch(
        window,
        "let user_cmd_bufs = {",
        """let acquire = || {
            crate::presentation_trace::before_acquire();
            let result = surface_state.surface.get_current_texture();
            crate::presentation_trace::after_acquire(result.is_ok());
            result
        };
        let early = crate::presentation_trace::options().0.then(acquire);
        let user_cmd_bufs = {""",
    )
    patch(
        window,
        "let output_frame = surface_state.surface.get_current_texture();",
        "let output_frame = early.unwrap_or_else(acquire);",
    )
    patch(
        window,
        "render_state\n                .queue\n                .submit(user_cmd_bufs.into_iter().chain([encoded]));",
        "crate::presentation_trace::submit();\n            render_state.queue.submit(user_cmd_bufs.into_iter().chain([encoded]));\n            crate::presentation_trace::submitted();",
    )
    patch(
        window,
        "output_frame.present();",
        "crate::presentation_trace::present();\n            output_frame.present();\n            crate::presentation_trace::presented();",
    )
    main = dest / "src/main.rs"
    patch(
        main,
        "    let diag_wake = diag_launch.as_ref()",
        "    if !offline || diag_launch.is_none() { std::process::exit(2); }\n    let diag_wake = diag_launch.as_ref()",
    )
    patch(
        main,
        "        // Poll before this frame's video frame is installed and submitted for",
        """        if let Some(session) = self.session.as_ref() {
            let (epoch,_,_,error) = session.snapshot();
            if session.demo && epoch == self.epoch && error.is_none() {
                if let Some((seq,frame)) = self.paint_stats.displayed(self.epoch) {
                    if self.frame.as_ref().is_some_and(|f| f.size == frame.size) {
                        self.frame_seq=seq;
                        self.frame=Some(frame);
                    }
                }
            }
        }
        // Poll before this frame's video frame is installed and submitted for""",
    )
    patch(
        main,
        "                    self.frozen = !self.frozen;",
        """                    self.frozen = !self.frozen;
                    if self.frozen {
                        if let Some((seq,frame)) = self.paint_stats.displayed(self.epoch) {
                            self.frame_seq=seq;
                            self.frame=Some(frame);
                        }
                    }""",
    )
    patch(
        main,
        "        let (epoch, latest, count, error) = s.snapshot();",
        """        let (epoch, latest, count, error) = s.snapshot();
        egui_wgpu::presentation_trace::selected(count, latest.as_ref().and_then(|f|f.timing.published_at), self.latency_trace_active && demo && !self.frozen && error.is_none());""",
    )
    patch(
        main,
        'ui.checkbox(&mut self.offline, "仅离线")',
        'ui.add_enabled(false, egui::Checkbox::new(&mut self.offline, "仅离线"))',
    )
    patch(
        main,
        "    install_alt_hook(&mut opts, alt.clone());",
        """    let lab_fullscreen = std::env::var("TW_LAB_FULL").as_deref()==Ok("1");
    if lab_fullscreen { opts.viewport.inner_size=None; }
    opts.viewport=opts.viewport.with_fullscreen(lab_fullscreen);
    install_alt_hook(&mut opts, alt.clone());""",
    )
    patch(main, "                fullscreen: false,", "                fullscreen: lab_fullscreen,")
    patch(
        dest / "src/diag/runtime.rs",
        '("present_mode", string("auto_vsync")),',
        """("present_mode", string(match std::env::var("TW_LAB_MODE").as_deref() {
            Ok("immediate")=>"immediate", Ok("mailbox")=>"mailbox", _=>"auto_vsync"
        })),""",
    )
    patch(
        main,
        "                frame,\n                format: self.state.target_format,",
        """                late: self.session.as_ref().and_then(|s|s.late_frame(self.epoch,self.frozen)),
                drawn: std::sync::atomic::AtomicU64::new(self.frame_seq),
                epoch:self.epoch,
                frame,
                format: self.state.target_format,""",
    )
    patch(
        dest / "src/session.rs",
        "#[cfg(test)]\npub(crate) mod late_frame;",
        "pub(crate) mod late_frame;",
    )
    patch(
        main,
        "    if !session::wait_background(Duration::from_secs(10)) {",
        "    egui_wgpu::presentation_trace::dump();\n    if !session::wait_background(Duration::from_secs(10)) {",
    )
    paint = dest / "src/paint.rs"
    patch(
        paint,
        "pub struct PaintStats {",
        """pub struct PaintStats {
    displayed: std::sync::Mutex<Option<(u64,u64,Arc<Frame>)>>,""",
    )
    patch(
        paint,
        "impl PaintStats {",
        """impl PaintStats {
    pub fn displayed(&self, epoch:u64) -> Option<(u64,Arc<Frame>)> {
        let slot=self.displayed.lock().ok()?;
        let (generation,seq,frame)=slot.as_ref()?;
        (*generation==epoch && self.last_seq()==*seq).then(||(*seq,frame.clone()))
    }""",
    )
    patch(
        paint,
        "pub struct VideoPaint {",
        """pub struct VideoPaint {
    pub epoch:u64,
    pub late: Option<crate::session::late_frame::LateFrame>,
    pub drawn: AtomicU64,""",
    )
    text = paint.read_text("utf8")
    start = text.index("        if let Some(r) = res.get::<Resources>()")
    stop = text.index("    fn paint(", start)
    prep = text[start:stop].replace("self.frame", "frame").replace("self.seq", "seq")
    require(prep.count("frame.timing.published_at") == 1, "expected video callback")
    text = (
        text[:start]
        + """        let newer = self.late.as_ref().filter(|_|egui_wgpu::presentation_trace::options().0)
            .and_then(|source|source.newer(self.seq,self.frame.size));
        let (seq,frame)=newer.unwrap_or_else(||(self.seq,self.frame.clone()));
        self.drawn.store(seq,Ordering::Release);
"""
        + prep
        + text[stop:]
    )
    paint.write_text(text, encoding="utf8")
    patch(
        paint,
        "        let prepare_at = self.latency.as_ref().map(|_| Instant::now());",
        "        egui_wgpu::presentation_trace::prepare(seq,frame.timing.published_at);\n        let prepare_at = self.latency.as_ref().map(|_| Instant::now());",
    )
    patch(
        paint,
        "        let paint_at = self.latency.as_ref().map(|_| Instant::now());",
        "        let seq=self.drawn.load(Ordering::Acquire);\n        egui_wgpu::presentation_trace::paint(seq);\n        let paint_at = self.latency.as_ref().map(|_| Instant::now());",
    )
    patch(
        paint,
        "self.stats.record(self.seq);",
        """if self.stats.record(seq) {
            *self.stats.displayed.lock().unwrap()=Some((self.epoch,seq,r.last.clone()));
        }""",
    )
    patch(
        paint, "recorder.record_paint(self.seq, paint_at);", "recorder.record_paint(seq, paint_at);"
    )
    subprocess.run(
        [
            "cargo",
            "build",
            "--manifest-path",
            str(cargo),
            "--offline",
            "--release",
            "--features",
            "dx12-experiment",
            "--target-dir",
            str(target),
            "-j4",
        ],
        check=True,
    )
    stage = dest / "stage"
    stage.mkdir()
    shutil.copy2(target / "release/touchweave-m0.exe", stage)
    for name in ("avcodec-62.dll", "avutil-60.dll", "swresample-6.dll"):
        shutil.copy2(ROOT / "target/m0-win64" / name, stage)
    shutil.copy2(ROOT / "target/bench.twv", stage / "demo.twv")


def analyze(text):
    lines = text.splitlines()
    footer = [s for s in lines if s.startswith("tw-end,")]
    require(len(footer) == 1, "incomplete_trace")
    _, count, drops, failed = footer[0].split(",")
    rows = [[int(x) for x in s.split(",")[1:]] for s in lines if s.startswith("tw-frame,")]
    require(
        len(rows) == int(count) and int(drops) == int(failed) == 0, "overflow_or_failed_acquire"
    )
    profiles = [s for s in lines if s.startswith("tw-profile,")]
    require(len(profiles) == 1, "missing_profile")
    _, late, delay = profiles[0].split(",")
    require(late in ("0", "1") and delay in ("0", "16", "32"), "unknown_profile")
    late = late == "1"
    order = (3, 4, 1, 2, 5, 6, 7, 8, 9) if late else (1, 2, 3, 4, 5, 6, 7, 8, 9)
    for row in rows:
        require(
            len(row) == 11
            and row[0] > 0
            and all(t >= 0 for t in row)
            and row[10] <= row[1]
            and (late or not row[10]),
            "invalid_interval",
        )
        stages = [row[k] for k in order]
        require(stages == sorted(stages), "invalid_interval")
    # Column 10 is the publication-time advance of the chosen frame relative
    # to the initial snapshot. The optional delay is before the acquire call.
    keys = {
        "age_at_selection": (1, 10),
        "selection_to_prepare": (2, 1),
        "acquire": (4, 3),
        "acquire_to_paint": (5, 4),
        "paint_to_submit": (6, 5),
        "submit": (7, 6),
        "present": (9, 8),
        "age_at_present": (8, 10),
        "age_after_present": (9, 10),
        "advanced": (10, None),
    }
    stable = rows[10:]
    require(
        len(stable) >= 40 and all(x[0] < y[0] for x, y in zip(rows, rows[1:])), "short_or_reordered"
    )
    return {
        "count": len(rows),
        "late": late,
        "delay_ms": int(delay),
        "advanced_frames": sum(r[10] > 0 for r in stable),
        "warmup": 10,
        "samples": len(stable),
        "skipped_between": stable[-1][0] - stable[0][0] + 1 - len(stable),
        "ms": {
            k: stats((r[a] - (r[b] if b is not None else 0)) / 1000 for r in stable)
            for k, (a, b) in keys.items()
        },
        "displayed": "not_measured",
    }


def trial(exe, session, preset, seconds, out, late=False, delay=0, full=False, mode="auto_vsync"):
    require(
        preset in PRESETS
        and 2 <= seconds <= 50
        and delay in (0, 16, 32)
        and mode in ("auto_vsync", "immediate", "mailbox"),
        "unsupported_trial",
    )
    launch_env = dict(
        os.environ,
        TW_LAB_LATE=str(int(late)),
        TW_LAB_WAIT_MS=str(delay),
        TW_LAB_FULL=str(int(full)),
        TW_LAB_MODE=mode,
    )

    def cli(*args):
        result = subprocess.run(
            [str(exe), "--cli", session, "--timeout-ms", "5000", *args],
            capture_output=True,
            check=False,
            timeout=9,
        )
        data = json.loads(result.stdout)
        return data["data"] if data["ok"] else None

    proc = subprocess.Popen(
        [str(exe), "--diagnostics", session, "--offline", "--presentation", preset],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=launch_env,
    )
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            status = cli("status")
            if status:
                break
            if proc.poll() is not None:
                raise ValueError("startup_failed")
            time.sleep(0.15)
        require(
            status and status["instance"]["pid"] == proc.pid and status["offline"], "wrong_instance"
        )
        require(cli("select", "demo")["readonly_preview"], "not_demo")
        time.sleep(0.65)
        start = cli("status")
        env = start["environment"]
        v = start["video"]
        require(
            env["session_class"] in ("local", "remote_active")
            and env["backend"] == preset.split("-")[0]
            and env["focused"] is True
            and env["minimized"] is False,
            "inactive_or_wrong_backend",
        )
        require(
            [v["width"], v["height"]] == [2400, 1080] and not start["input_armed"], "wrong_source"
        )
        require(
            env["fullscreen"] is full
            and (not full or (isinstance(env['display_size'],list) and env['window_size']==env['display_size']))
            and start["requested"]["present_mode"] == mode
            and start["requested"]["max_frame_latency"] == int(preset[-1]),
            "wrong_mode",
        )
        require(cli("trace-start"), "trace_init")
        time.sleep(seconds)
        timeline = cli("trace-stop")
        end = cli("status")
        valid = (
            end["environment"] == env
            and timeline["samples"]
            and all(
                r["focused"] is True
                and r["minimized"] is False
                and r["state"] == "preview"
                and not r["error"]
                for r in timeline["samples"]
            )
        )
        if not valid:
            out.with_suffix(".excluded").write_text(
                json.dumps([env, end["environment"], timeline["samples"]]), encoding="utf8"
            )
            raise ValueError("session_changed")
    finally:
        try:
            if proc.poll() is None:
                cli("close")
            log, _ = proc.communicate(timeout=10)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(5)
    require(proc.returncode == 0, "abnormal_exit")
    text = log.decode("ascii", errors="replace")
    out.with_suffix(".log").write_text(text, encoding="utf8")
    report = analyze(text)
    modes = {line for line in text.splitlines() if line.startswith("tw-mode,")}
    require(len(modes) == 1, "missing_or_inconsistent_capabilities")
    _, configured, immediate, mailbox = modes.pop().split(",")
    require(
        configured
        == {"immediate": "Immediate", "mailbox": "Mailbox", "auto_vsync": "AutoVsync"}[mode],
        "mode_not_configured",
    )
    report.update(
        configured=configured,
        immediate_supported=immediate == "1",
        mailbox_supported=mailbox == "1",
    )
    require(report["late"] == late and report["delay_ms"] == delay, "wrong_experiment")
    report.update(
        environment=env,
        requested=start["requested"],
        duration_ms=timeline["duration_ms"],
        timeline=timeline["latency"],
        callbacks_per_second=round(1000 * report["count"] / timeline["duration_ms"], 2),
    )
    out.with_suffix(".json").write_text(json.dumps(report, indent=2), encoding="utf8")
    print(
        preset,
        env["session_class"],
        report["samples"],
        {k: v["p50"] for k, v in report["ms"].items()},
        flush=True,
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cmd = cli.add_subparsers(dest="action", required=True)
    b = cmd.add_parser("build")
    b.add_argument("--dep", type=Path, required=True)
    b.add_argument("--dest", type=Path, required=True)
    b.add_argument("--target", type=Path, required=True)
    r = cmd.add_parser("run")
    r.add_argument("--exe", type=Path, required=True)
    r.add_argument("--out", type=Path, required=True)
    r.add_argument("--seconds", type=int, default=4)
    r.add_argument(
        "--axis",
        choices=(
            "queue",
            "backend",
            "pilot",
            "late",
            "controlled",
            "fullscreen",
            "immediate",
            "mailbox",
        ),
        required=True,
    )
    args = cli.parse_args()
    if args.action == "build":
        build(args.dep.resolve(), args.dest.resolve(), args.target.resolve())
    else:
        import secrets

        args.out.mkdir(parents=True, exist_ok=False)
        order = (0, 1, 1, 0, 1, 0, 0, 1)
        if args.axis == "pilot":
            plan = [(k, False, 0) for k in PRESETS]
        elif args.axis == "late":
            plan = [("dx12-2", bool(k), 0) for k in order]
        elif args.axis == "controlled":
            plan = [("dx12-2", bool(k), ms) for ms in (16, 32) for k in order]
        elif args.axis in ("fullscreen", "immediate", "mailbox"):
            plan = [("vulkan-2", False, 0) for _ in order]
        else:
            plan = [
                (PRESETS[0] if k == 0 else PRESETS[1 if args.axis == "queue" else 2], False, 0)
                for k in order
            ]
        for i, (preset, late, delay) in enumerate(plan):
            full = args.axis == "fullscreen" and bool(order[i])
            mode = args.axis if args.axis in ("immediate", "mailbox") and order[i] else "auto_vsync"
            trial(
                args.exe.resolve(),
                "render" + secrets.token_hex(6),
                preset,
                args.seconds,
                args.out / f"{i:02d}-{preset}",
                late,
                delay,
                full,
                mode,
            )
