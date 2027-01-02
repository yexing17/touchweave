"""Generate the live #36 Windows variant outside the normal Cargo source and cache."""

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
import build_variant
from presentation_probe import PIN, patch


def variant_arguments(parser):
    """Add Cargo release-profile variant overrides (#51 / OPT-3)."""
    parser.add_argument(
        "--lto", default=None,
        help="Cargo release lto override: off/false, thin, or fat/true",
    )
    parser.add_argument(
        "--codegen-units", type=int, default=None,
        help="Cargo release codegen-units override (1-256)",
    )
    parser.add_argument(
        "--opt-level", default=None,
        help="Cargo release opt-level override: 0-3, s, or z",
    )
    parser.add_argument(
        "--variant-label", default=None,
        help="distinguishable variant label (default: derived or baseline)",
    )


def resolve_cli_variant(args, env=None):
    return build_variant.resolve_variant(
        {
            "lto": getattr(args, "lto", None),
            "codegen_units": getattr(args, "codegen_units", None),
            "opt_level": getattr(args, "opt_level", None),
            "label": getattr(args, "variant_label", None),
        },
        env=env,
    )


def cargo_manifest(base_text, variant=None):
    """Compose the generated Cargo.toml with patches and profile overrides."""
    text = (
        base_text
        + '\n[dependencies.windows-sys]\nversion = "=0.61.2"\nfeatures = ["Win32_Media_Audio", "Win32_Security_Cryptography"]\n'
        + '\n[patch.crates-io]\negui-wgpu = { path = "renderer" }\n'
    )
    profile = (variant or {}).get("profile") or {}
    return build_variant.apply_profile_overrides(text, profile)


def renderer(dep, dest):
    h = hashlib.sha256()
    for file in sorted([dep / "Cargo.toml", *(dep / "src").rglob("*")]):
        if file.is_file():
            h.update(
                file.relative_to(dep).as_posix().encode() + b"\0" + file.read_bytes()
            )
    if h.hexdigest() != PIN:
        raise ValueError("expected unmodified egui-wgpu 0.31.1")
    shutil.copytree(dep, dest)
    patch(
        dest / "src/lib.rs",
        "pub use wgpu;",
        """pub use wgpu;
static LATE_ACQUIRE: std::sync::atomic::AtomicBool=std::sync::atomic::AtomicBool::new(false);
pub fn set_late_acquire(value:bool) { LATE_ACQUIRE.store(value,std::sync::atomic::Ordering::Release); }""",
    )
    window = dest / "src/winit.rs"
    patch(
        window,
        "let user_cmd_bufs = {",
        """let early=crate::LATE_ACQUIRE.load(std::sync::atomic::Ordering::Acquire)
            .then(||surface_state.surface.get_current_texture());
        let user_cmd_bufs = {""",
    )
    patch(
        window,
        "let output_frame = surface_state.surface.get_current_texture();",
        "let output_frame = early.unwrap_or_else(||surface_state.surface.get_current_texture());",
    )


def application(src):
    audio = src / "adb" / "audio"
    audio.mkdir(parents=True)
    shutil.copy2(HERE / "audio.rs", audio / "mod.rs")
    shutil.copy2(HERE / "output.rs", audio / "output.rs")
    shutil.copy2(HERE / "audio_tests.rs", audio / "tests.rs")
    with (src / "adb.rs").open("a", encoding="utf8") as f:
        f.write('\n#[path = "adb/audio/mod.rs"]\npub(crate) mod audio;\n')
    shutil.copy2(HERE / "live.rs", src)
    shutil.copy2(HERE / "live_frame.rs", src / "session")
    patch(
        src / "session.rs",
        "#[cfg(test)]\npub(crate) mod late_frame;",
        "pub(crate) mod live_frame;",
    )
    main = src / "main.rs"
    patch(main, "mod latency;", "mod latency;\nmod live;")
    patch(
        main,
        "    let diag_wake = diag_launch.as_ref()",
        """    let mode=match live::Mode::parse(&args) {
        Ok(mode)=>mode,Err(message)=>{eprintln!("{message}");std::process::exit(2)}
    };
    let mut settings=live::Settings::initial(mode,offline);
    // eframe reuses the event loop. Its Windows message hook and all successive
    // windows must share the same capture, disarmed across every restart.
    let mut hook=AltCapture::new();
    hook.set_mapped_timing(diag_launch.is_some());
    loop {
        hook.stop();
        let restart=live::Restart::default();
        let result=run_window(dir.clone(),boot,smoke,probe,diag_launch.as_ref(),hook.clone(),settings.clone(),restart.clone());
        if !session::wait_background(Duration::from_secs(10)) {
            return Err(eframe::Error::AppCreation(std::io::Error::other("等待上一个投屏退出超时").into()));
        }
        let requested=restart.lock().unwrap().take();
        if result.is_err() && settings.mode!=live::Mode::Stable && requested.is_none() {
            settings.mode=live::Mode::Stable;
            settings.warning=true;
            continue;
        }
        if let Some(next)=requested { result?;settings=next; } else { return result; }
    }
}
#[allow(clippy::too_many_arguments)]
fn run_window(dir:PathBuf,boot:Instant,smoke:bool,probe:bool,diag_launch:Option<&diag::GuiLaunch>,alt:AltCapture,settings:live::Settings,restart:live::Restart)->eframe::Result {
    let mode=settings.mode;
    let offline=settings.offline;
    let diag_wake = diag_launch.as_ref()""",
    )
    patch(
        main,
        "    let mut alt = AltCapture::new();\n    alt.set_mapped_timing(diag_enabled);",
        "",
    )
    patch(
        main,
        "    configure_presentation(&mut opts.wgpu_options, presentation);",
        """    let presentation=if presentation==diag::Presentation::Default {
        mode.configure(&mut opts.wgpu_options);mode.presentation()
    }else{
        egui_wgpu::set_late_acquire(false);
        configure_presentation(&mut opts.wgpu_options,presentation);presentation
    };""",
    )
    patch(
        main,
        '"TouchWeave  ·  M0",',
        '&format!("TouchWeave  ·  低延迟实验版  /  {}",mode.label()),',
    )
    patch(
        main,
        '                println!("requested_backend={} adapter={actual:?} max_frame_latency_request={} present_mode=auto_vsync", presentation.backend(), presentation.latency().unwrap_or(2));',
        "",
    )
    patch(
        main,
        '    if !session::wait_background(Duration::from_secs(10)) {\n        eprintln!("后台清理超时，请检查 ADB 转发与临时服务文件");\n    }',
        "",
    )
    patch(
        main,
        "struct Desktop {",
        """struct Desktop {
    audio:adb::audio::Player,
    mode:live::Mode,
    mode_warning:bool,
    restart:live::Restart,
    retained_layout:Option<[[f32;2];8]>,""",
    )
    patch(
        main,
        "            Ok(Box::new(Desktop {",
        """            Ok(Box::new(Desktop {
                audio:Default::default(),mode, mode_warning:settings.warning, restart,
                retained_layout:Some(settings.layout),""",
    )
    for key, old, new in [
        ("usb_bitrate", "VideoBitrate::DEFAULT_USB", "settings.usb"),
        ("wifi_bitrate", "VideoBitrate::DEFAULT_WIFI", "settings.wifi"),
        ("resolution", "VideoResolution::DEFAULT", "settings.size"),
        ("label", '"我的键位".into()', "settings.label"),
        ("show_keys", "true", "settings.show_keys"),
        ("diag_generation", "0", "settings.generation"),
    ]:
        patch(
            main,
            "                " + key + ": " + old + ",",
            "                " + key + ": " + new + ",",
        )
    # Never transfer a temporary calibration to a different target. Carry its
    # owner in RAM and restore only if the same target is explicitly reselected.
    patch(
        main,
        "    retained_layout:Option<[[f32;2];8]>,",
        "    retained_layout:Option<(Target,[[f32;2];8])>,",
    )
    patch(
        main,
        "        self.last_scan = None;\n        self.latency = None;\n        self.draining.retain(|watch| !watch.fully_finished());",
        "        self.last_scan = None;\n        self.latency = None;",
    )
    patch(
        main,
        "    ) -> bool {\n        if self.switch.residual_blocked() {",
        """    ) -> bool {
        if !self.draining.is_empty() {ctx.request_repaint();return false;}
        if self.switch.residual_blocked() {""",
    )
    patch(
        main,
        "        if let Some(mut runtime) = self.diag.take() {",
        """        self.audio.poll(ctx);
        if self.session.is_none() && self.target.is_none() {self.settle_mode_change(ctx);}
        if let Some(mut runtime) = self.diag.take() {""",
    )
    patch(
        main,
        "                retained_layout:Some(settings.layout),",
        "                retained_layout:settings.owner.map(|owner|(owner,settings.layout)),",
    )
    patch(
        main, "#[derive(Clone)]\nenum Target", "#[derive(Clone,PartialEq)]\nenum Target"
    )
    patch(
        main,
        "        if self.epoch != epoch || error.is_some() {",
        """        if error.is_some() { self.audio.stop(); }
        if self.epoch != epoch || error.is_some() {""",
    )
    for line in (
        "    fn back(&mut self) {\n        self.stop();",
        "    fn begin_cleanup_for_session(&mut self, check_error: bool) {",
        "        self.title = d",
        "    fn drop(&mut self) {\n        self.stop();",
        "        self.switch.acknowledge_residual();",
    ):
        if line == "        self.title = d":
            patch(main, line, "        self.audio.stop();\n" + line)
        else:
            patch(main, line, line + "\n        self.audio.stop();")
    patch(
        main,
        "        let can_arm = !self.switch.residual_blocked()",
        "        let can_arm = !self.audio.pending() && !self.switch.residual_blocked()",
    )
    patch(
        main,
        "        if can_arm\n            && !events.iter()",
        "        if can_arm && !self.audio.pending()\n            && !events.iter()",
    )
    patch(
        main,
        "        let mut switch_request = None;",
        """        if let Some(Target::Device(device))=&self.target {
            if device.usb && !self.offline && !demo {
                self.audio.bar(ui,&self.dir,device,can_arm && !was_armed && !take);
            }
        }
        let mut switch_request = None;""",
    )
    patch(
        main,
        "        self.layout = DEFAULTS;",
        """        self.layout = match self.retained_layout.take() {
            Some((target, layout)) if target.device()==d => layout,
            _ => DEFAULTS,
        };""",
    )
    patch(
        main,
        "    fn back(&mut self) {\n        self.stop();",
        """    fn back(&mut self) {
        self.stop();
        if let Some(target)=self.target.clone() {self.retained_layout=Some((target,self.layout));}""",
    )
    patch(
        main,
        '        ui.add_space(32.);\n        ui.heading("选择设备");',
        """        if self.mode_selector(ui){return;}
        ui.add_space(10.);
        ui.heading("选择设备");""",
    )
    patch(
        main,
        '\n            ui.label(RichText::new("M0  /  桌面技术预览").color(MUTED));',
        '\n            ui.label(RichText::new("低延迟实验版  /  #36").color(MUTED));',
    )
    patch(
        main,
        'ui.label(RichText::new("实验配置").strong());',
        'ui.label(RichText::new(format!("{} · 返回设备页可更换显示模式",self.mode.label())).strong());',
    )
    patch(
        main,
        "        // Poll before this frame's video frame is installed and submitted for",
        """        if self.restart.lock().unwrap().is_some() {
            ctx.send_viewport_cmd(egui::ViewportCommand::Close);return;
        }
        if let Some(session)=self.session.as_ref() {
            let (epoch,_,_,error)=session.snapshot();
            if epoch==self.epoch && error.is_none() {
                if let Some((seq,frame))=self.paint_stats.displayed(epoch){
                    if self.frame.as_ref().is_some_and(|old|old.size==frame.size) {
                        self.frame_seq=seq;self.frame=Some(frame);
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
                        if let Some((seq,frame))=self.paint_stats.displayed(self.epoch){self.frame_seq=seq;self.frame=Some(frame);}
                    }""",
    )
    patch(
        main,
        "                frame,\n                format: self.state.target_format,",
        """                source:self.session.as_ref().unwrap().live_frame(self.epoch),
                late:self.mode==live::Mode::Late && !self.frozen,
                drawn:std::sync::atomic::AtomicU64::new(0),epoch:self.epoch,
                frame,
                format:self.state.target_format,""",
    )
    patch(
        main,
        "            active,\n            self.desktop.frame.is_some(),",
        "            active && self.desktop.epoch==epoch && error.is_none(),\n            self.desktop.frame.is_some(),",
    )
    patch(
        main,
        "            presentation: self.desktop.presentation,",
        """            presentation: self.desktop.presentation,
            immediate:self.desktop.mode==live::Mode::Immediate,
            late:self.desktop.mode==live::Mode::Late,""",
    )
    patch(
        src / "diag/mod.rs",
        "    pub environment: Environment,",
        "    pub environment: Environment,\n    pub immediate:bool,\n    pub late:bool,",
    )
    patch(
        src / "diag/runtime.rs",
        '("present_mode", string("auto_vsync")),',
        """("present_mode", string(if snapshot.immediate {"immediate"} else {"auto_vsync"})),
        ("late_frame", Json::Bool(snapshot.late)),""",
    )


def paint_source(src):
    paint = src / "paint.rs"
    patch(
        paint,
        "pub struct PaintStats {",
        """pub struct PaintStats {
    displayed:std::sync::Mutex<Option<(u64,u64,Arc<Frame>)>>,""",
    )
    patch(
        paint,
        "impl PaintStats {",
        """impl PaintStats {
    pub fn displayed(&self,epoch:u64)->Option<(u64,Arc<Frame>)>{
        let record=self.displayed.lock().ok()?;
        let (generation,seq,frame)=record.as_ref()?;
        (*generation==epoch && self.last_seq()==*seq).then(||(*seq,frame.clone()))
    }""",
    )
    patch(
        paint,
        "pub struct VideoPaint {",
        """pub struct VideoPaint {
    pub source:crate::session::live_frame::LiveFrame,
    pub epoch:u64,pub late:bool,pub drawn:AtomicU64,""",
    )
    code = paint.read_text("utf8")
    start = code.index("        if let Some(r) = res.get::<Resources>()")
    end = code.index("    fn paint(", start)
    body = code[start:end].replace("self.frame", "frame").replace("self.seq", "seq")
    code = (
        code[:start]
        + """        let Some((seq,frame))=self.source.select(self.seq,&self.frame,self.late) else {return vec![];};
        self.drawn.store(seq,Ordering::Release);
"""
        + body
        + code[end:]
    )
    paint.write_text(code, encoding="utf8")
    patch(
        paint,
        "        let paint_at = self.latency.as_ref().map(|_| Instant::now());",
        """        let seq=self.drawn.load(Ordering::Acquire);
        if seq==0 || self.source.select(seq,&self.frame,false).is_none() {return;}
        let paint_at = self.latency.as_ref().map(|_| Instant::now());""",
    )
    patch(
        paint,
        "self.stats.record(self.seq);",
        """if self.stats.record(seq) {
            *self.stats.displayed.lock().unwrap()=Some((self.epoch,seq,r.last.clone()));
        }""",
    )
    patch(
        paint,
        "recorder.record_paint(self.seq, paint_at);",
        "recorder.record_paint(seq, paint_at);",
    )


def build(dep, dest, target, variant=None):
    if variant is None:
        variant = build_variant.resolve_variant({}, env={})
    dest.mkdir(parents=True, exist_ok=False)
    renderer(dep, dest / "renderer")
    shutil.copytree(ROOT / "src", dest / "src")
    shutil.copy2(ROOT / "Cargo.lock", dest / "Cargo.lock")
    cargo = dest / "Cargo.toml"
    cargo.write_text(
        cargo_manifest((ROOT / "Cargo.toml").read_text("utf8"), variant),
        encoding="utf8",
    )
    application(dest / "src")
    paint_source(dest / "src")
    subprocess.run(["cargo", "fmt", "--manifest-path", str(cargo)], check=True)
    env = os.environ.copy()
    # rustc selects the last matching remap. The more specific root must win.
    env["CARGO_ENCODED_RUSTFLAGS"] = "\x1f".join(
        f"--remap-path-prefix={p}=workspace" for p in (Path.home(), ROOT.parent)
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
        env=env,
    )
    stage = dest / "stage"
    stage.mkdir()
    shutil.copy2(target / "release/touchweave-m0.exe", stage)
    for name in ("avcodec-62.dll", "avutil-60.dll", "swresample-6.dll", "demo.twv"):
        shutil.copy2(ROOT / "target/m0-win64" / name, stage)
    build_variant.write_marker(stage, variant)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for key in ("dep", "dest", "target"):
        p.add_argument("--" + key, required=True, type=Path)
    variant_arguments(p)
    args = p.parse_args()
    try:
        variant = resolve_cli_variant(args)
    except ValueError as exc:
        p.error(str(exc))
    build(
        dep=args.dep.resolve(), dest=args.dest.resolve(),
        target=args.target.resolve(), variant=variant,
    )
