#![cfg_attr(windows, windows_subsystem = "windows")]
mod adb;
mod alt;
mod diag;
mod input;
mod latency;
mod paint;
mod protocol;
mod session;
mod video;

#[cfg(test)]
mod input_tests;

use adb::{VideoBitrate, VideoResolution};
use alt::{install_alt_hook, AltCapture, AltEdge};
use eframe::egui::{
    self, vec2, Align2, Button, Color32, FontId, Key, Rect, RichText, Sense, Stroke,
};
use input::{Button as Bind, Input, BUTTONS, DEFAULTS};
use protocol::Touch;
use session::Session;
use std::{
    collections::HashSet,
    path::PathBuf,
    sync::{mpsc, Arc},
    thread,
    time::{Duration, Instant},
};
const BLUE: Color32 = Color32::from_rgb(42, 103, 230);
const INK: Color32 = Color32::from_rgb(24, 37, 61);
const MUTED: Color32 = Color32::from_rgb(81, 98, 125);
const BG: Color32 = Color32::from_rgb(241, 245, 250);

fn stop_requested(ctx: &egui::Context) -> bool {
    ctx.input(|i| {
        i.key_pressed(Key::Escape)
            || i.key_pressed(Key::F12)
            || i.events
                .iter()
                .any(|e| matches!(e, egui::Event::WindowFocused(false)))
    })
}

fn arm_blocked(ctx: &egui::Context) -> HashSet<Bind> {
    ctx.input(|i| {
        let mut keys: HashSet<_> = i.keys_down.iter().filter_map(|k| Bind::key(*k)).collect();
        if i.modifiers.alt {
            keys.insert(Bind::Alt);
        }
        keys
    })
}

fn dispatch_frame(
    input: &mut Input,
    ctx: &egui::Context,
    alt_edges: &[AltEdge],
    alt_authoritative: bool,
    size: [u32; 2],
    layout: &[[f32; 2]; 8],
) -> Vec<Touch> {
    ctx.input(|i| {
        let mut out = Vec::new();
        let mut edge = 0;
        let mut keys = 0;
        for event in &i.events {
            if let egui::Event::Key {
                key,
                pressed,
                repeat,
                modifiers,
                ..
            } = event
            {
                if !alt_authoritative {
                    out.extend(input.change(Bind::Alt, modifiers.alt, size, layout));
                }
                if let Some(b) = Bind::key(*key) {
                    while edge < alt_edges.len() && alt_edges[edge].after_keys <= keys {
                        let down = alt_edges[edge].down;
                        out.extend(input.change(Bind::Alt, down, size, layout));
                        edge += 1;
                    }
                    keys += 1;
                    if !*repeat {
                        out.extend(input.change(b, *pressed, size, layout));
                    }
                }
            }
        }
        while edge < alt_edges.len() {
            let down = alt_edges[edge].down;
            out.extend(input.change(Bind::Alt, down, size, layout));
            edge += 1;
        }
        out.extend(input.change(Bind::Alt, i.modifiers.alt, size, layout));
        out
    })
}
fn main() -> eframe::Result {
    let args: Vec<_> = std::env::args_os().collect();
    if diag::is_cli_invocation(&args) {
        std::process::exit(diag::run_cli(&args[1..]));
    }
    let boot = Instant::now();
    let dir = std::env::current_exe()
        .unwrap()
        .parent()
        .unwrap()
        .to_owned();
    if args.get(1).is_some_and(|v| v == "--bench") {
        let path = args
            .get(2)
            .map(PathBuf::from)
            .unwrap_or_else(|| dir.join("demo.twv"));
        match session::bench(&path, &dir) {
            Ok(line) => println!("{line}"),
            Err(e) => {
                eprintln!("{e}");
                std::process::exit(1)
            }
        }
        return Ok(());
    }
    if args.get(1).is_some_and(|v| v == "--list") {
        match adb::list(&dir) {
            Ok(d) => println!(
                "devices={} online={}",
                d.len(),
                d.iter().filter(|v| v.status == "device").count()
            ),
            Err(e) => {
                eprintln!("{e}");
                std::process::exit(1)
            }
        }
        return Ok(());
    }
    let diag_launch = match diag::parse_gui_args(&args) {
        Ok(launch) => launch,
        Err(e) => {
            eprintln!("{e}");
            std::process::exit(2);
        }
    };
    let probe = args.get(1).is_some_and(|v| v == "--probe");
    let smoke = probe || args.get(1).is_some_and(|v| v == "--smoke");
    let offline = smoke
        || args.get(1).is_some_and(|v| v == "--offline")
        || diag_launch.as_ref().is_some_and(|l| l.offline);
    let diag_wake = diag_launch.as_ref().map(|_| diag::WakeHandle::new());
    let diag_runtime = match (&diag_launch, &diag_wake) {
        (Some(launch), Some(wake)) => match diag::Runtime::start(&launch.session, wake.clone()) {
            Ok(runtime) => Some(runtime),
            Err(e) => {
                eprintln!("diagnostics: {e}");
                std::process::exit(1);
            }
        },
        _ => None,
    };
    let diag_enabled = diag_runtime.is_some();
    let mut alt = AltCapture::new();
    alt.set_mapped_timing(diag_enabled);
    let mut opts = eframe::NativeOptions {
        renderer: eframe::Renderer::Wgpu,
        viewport: egui::ViewportBuilder::default()
            .with_inner_size([1110., 680.])
            .with_min_inner_size([720., 470.]),
        ..Default::default()
    };
    install_alt_hook(&mut opts, alt.clone());
    let result = eframe::run_native(
        "TouchWeave  ·  M0",
        opts,
        Box::new(move |cc| {
            if let Some(wake) = diag_wake {
                let ctx = cc.egui_ctx.clone();
                wake.set(move || ctx.request_repaint());
            }
            style(&cc.egui_ctx);
            let state = cc.wgpu_render_state.clone().ok_or("需要 wgpu")?;
            Ok(Box::new(Desktop {
                dir,
                boot,
                smoke,
                probe,
                offline,
                state,
                devices: vec![],
                scan: None,
                last_scan: None,
                session: None,
                draining: Vec::new(),
                input: Input::default(),
                alt,
                layout: DEFAULTS,
                epoch: 0,
                frame: None,
                frame_seq: 0,
                paint_stats: Arc::new(paint::PaintStats::default()),
                stat_at: Instant::now(),
                stat_decoded: 0,
                stat_painted: 0,
                stat_text: String::new(),
                reset_stats: false,
                frozen: false,
                show_keys: true,
                title: String::new(),
                note: String::new(),
                label: "我的键位".into(),
                frames: 0,
                first: None,
                shot: false,
                fullscreen: false,
                frame_shown: Default::default(),
                previous_focus: false,
                usb_bitrate: VideoBitrate::DEFAULT_USB,
                wifi_bitrate: VideoBitrate::DEFAULT_WIFI,
                resolution: VideoResolution::DEFAULT,
                quality_open: false,
                diag: diag_runtime,
                diag_generation: 0,
                diag_current: None,
                diag_bitrate_mbps: None,
                diag_max_size: None,
                diag_enabled,
                latency: None,
                latency_trace_active: false,
            }))
        }),
    );
    if !session::wait_background(Duration::from_secs(10)) {
        eprintln!("后台清理超时，请检查 ADB 转发与临时服务文件");
    }
    result
}
fn style(ctx: &egui::Context) {
    let mut fonts = egui::FontDefinitions::default();
    let candidates = [
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/simhei.ttf",
        "/System/Library/Fonts/PingFang.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    ];
    if let Some(data) = candidates.iter().find_map(|s| std::fs::read(s).ok()) {
        fonts
            .font_data
            .insert("CJK".into(), egui::FontData::from_owned(data).into());
        for list in fonts.families.values_mut() {
            list.push("CJK".into());
        }
    }
    ctx.set_fonts(fonts);
    ctx.set_theme(egui::Theme::Light);
    ctx.set_visuals(egui::Visuals::light());
    ctx.style_mut(|s| {
        s.spacing.item_spacing = vec2(10., 10.);
        s.spacing.button_padding = vec2(15., 9.);
        s.visuals.override_text_color = Some(INK);
        s.visuals.panel_fill = BG;
        s.text_styles
            .insert(egui::TextStyle::Body, FontId::proportional(15.));
        s.text_styles
            .insert(egui::TextStyle::Button, FontId::proportional(15.));
    });
}
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Interrupt {
    None,
    StopInput,
    CancelPending,
}
fn interrupt_action(stop: bool, focused: bool, frame_shown: bool) -> Interrupt {
    if stop || !focused {
        if frame_shown {
            Interrupt::StopInput
        } else {
            Interrupt::CancelPending
        }
    } else {
        Interrupt::None
    }
}
fn can_take_over(
    frame_shown: bool,
    focused: bool,
    stop: bool,
    frozen: bool,
    has_error: bool,
    settled: bool,
) -> bool {
    frame_shown && focused && !stop && !frozen && !has_error && settled
}
fn primary(label: &str) -> Button<'_> {
    Button::new(RichText::new(label).color(Color32::WHITE).strong())
        .fill(BLUE)
        .corner_radius(7.)
}
fn card() -> egui::Frame {
    egui::Frame::new()
        .inner_margin(18)
        .fill(Color32::WHITE)
        .corner_radius(12.)
        .stroke(Stroke::new(1_f32, Color32::from_rgb(217, 227, 239)))
}
const HOME_SCROLL_RESERVE: f32 = 90.;
fn home_scroll_height(available: f32) -> f32 {
    (available - HOME_SCROLL_RESERVE).max(0.)
}
fn bitrate_for(usb: bool, usb_bitrate: VideoBitrate, wifi_bitrate: VideoBitrate) -> VideoBitrate {
    if usb {
        usb_bitrate
    } else {
        wifi_bitrate
    }
}
fn bitrate_button_label(usb: bool, option: VideoBitrate) -> String {
    let transport = if usb { "USB" } else { "无线" };
    let suffix = match (usb, option) {
        (true, VideoBitrate::Mbps24) => "（推荐）",
        (false, VideoBitrate::Mbps8) => "（默认）",
        _ => "",
    };
    format!("{transport} {}{suffix}", option.label())
}
fn resolution_button_label(option: VideoResolution) -> &'static str {
    match option {
        VideoResolution::Native => "原生（默认）",
        VideoResolution::LongEdge1600 => "长边 ≤1600 低延迟",
    }
}
fn reset_video_options(
    usb_bitrate: &mut VideoBitrate,
    wifi_bitrate: &mut VideoBitrate,
    resolution: &mut VideoResolution,
) {
    *usb_bitrate = VideoBitrate::DEFAULT_USB;
    *wifi_bitrate = VideoBitrate::DEFAULT_WIFI;
    *resolution = VideoResolution::DEFAULT;
}
fn bitrate_row(ui: &mut egui::Ui, usb: bool, selected: &mut VideoBitrate) {
    ui.horizontal_wrapped(|ui| {
        for option in VideoBitrate::ALL {
            let label = bitrate_button_label(usb, option);
            let button = if *selected == option {
                Button::new(RichText::new(label).color(Color32::WHITE).strong()).fill(BLUE)
            } else {
                Button::new(label)
            };
            if ui.add(button).clicked() {
                *selected = option;
            }
        }
    });
}
fn resolution_row(ui: &mut egui::Ui, selected: &mut VideoResolution) {
    ui.horizontal_wrapped(|ui| {
        ui.label(RichText::new("投屏分辨率").strong());
        for option in VideoResolution::ALL {
            let label = resolution_button_label(option);
            let button = if *selected == option {
                Button::new(RichText::new(label).color(Color32::WHITE).strong()).fill(BLUE)
            } else {
                Button::new(label)
            };
            let hover = match option {
                VideoResolution::Native => "保持设备原生分辨率，不改变已有清晰度（默认）",
                VideoResolution::LongEdge1600 => "长边限制为 1600 像素以降低延迟，小字会变软",
            };
            if ui.add(button).on_hover_text(hover).clicked() {
                *selected = option;
            }
        }
    });
}
fn quality_panel(
    ui: &mut egui::Ui,
    open: &mut bool,
    usb_bitrate: &mut VideoBitrate,
    wifi_bitrate: &mut VideoBitrate,
    resolution: &mut VideoResolution,
) {
    card().inner_margin(8).show(ui, |ui| {
        ui.set_min_width(ui.available_width());
        ui.horizontal_wrapped(|ui| {
            ui.spacing_mut().item_spacing.x = 8.;
            let toggle = if *open {
                "▾ 视频码率与投屏分辨率"
            } else {
                "▸ 视频码率与投屏分辨率"
            };
            if ui
                .add(Button::new(RichText::new(toggle).strong()))
                .on_hover_text(
                    "展开或收起码率与投屏分辨率选项；USB 推荐 24 Mbps · 无线默认 8 Mbps；8 Mbps 随时可选",
                )
                .clicked()
            {
                *open = !*open;
            }
            ui.label(RichText::new("H.264 · 最高 60 FPS").size(13.).color(MUTED));
            ui.label(
                RichText::new(format!(
                    "当前 USB {} / 无线 {} Mbps · 分辨率 {}",
                    usb_bitrate.mbps(),
                    wifi_bitrate.mbps(),
                    resolution.label()
                ))
                .size(13.)
                .color(BLUE)
                .strong(),
            );
        });
        if *open {
            ui.label(
                RichText::new(
                    "8 Mbps 随时可选，卡顿可改回；更改后需重选设备生效，当前会话保持启动时的码率。",
                )
                .size(13.)
                .color(MUTED),
            );
            bitrate_row(ui, true, usb_bitrate);
            bitrate_row(ui, false, wifi_bitrate);
            resolution_row(ui, resolution);
            ui.label(
                RichText::new(
                    "原生保持设备原分辨率，不改变已有清晰度；长边 ≤1600 可降低延迟，但小字会变软。分辨率更改后需重选设备生效，当前会话保持启动时的分辨率。",
                )
                .size(13.)
                .color(MUTED),
            );
            ui.horizontal(|ui| {
                let is_default = *usb_bitrate == VideoBitrate::DEFAULT_USB
                    && *wifi_bitrate == VideoBitrate::DEFAULT_WIFI
                    && *resolution == VideoResolution::DEFAULT;
                if ui
                    .add_enabled(!is_default, Button::new("恢复默认"))
                    .on_hover_text("USB 24 Mbps，无线 8 Mbps，分辨率原生")
                    .clicked()
                {
                    reset_video_options(usb_bitrate, wifi_bitrate, resolution);
                }
                ui.label(
                    RichText::new("默认：USB 24 Mbps · 无线 8 Mbps · 分辨率原生")
                        .size(13.)
                        .color(MUTED),
                );
            });
        }
    });
}

type Scan = mpsc::Receiver<std::io::Result<Vec<adb::Device>>>;
struct Desktop {
    dir: PathBuf,
    boot: Instant,
    smoke: bool,
    probe: bool,
    offline: bool,
    state: egui_wgpu::RenderState,
    devices: Vec<adb::Device>,
    scan: Option<Scan>,
    last_scan: Option<Instant>,
    session: Option<Session>,
    draining: Vec<session::SessionWatch>,
    input: Input,
    alt: AltCapture,
    layout: [[f32; 2]; 8],
    epoch: u64,
    frame: Option<Arc<video::Frame>>,
    frame_seq: u64,
    paint_stats: Arc<paint::PaintStats>,
    stat_at: Instant,
    stat_decoded: u64,
    stat_painted: u64,
    stat_text: String,
    reset_stats: bool,
    frozen: bool,
    show_keys: bool,
    title: String,
    note: String,
    label: String,
    frames: u64,
    first: Option<Duration>,
    shot: bool,
    fullscreen: bool,
    frame_shown: Arc<std::sync::atomic::AtomicBool>,
    previous_focus: bool,
    usb_bitrate: VideoBitrate,
    wifi_bitrate: VideoBitrate,
    resolution: VideoResolution,
    quality_open: bool,
    diag: Option<diag::Runtime>,
    diag_generation: u64,
    diag_current: Option<diag::DeviceEntry>,
    diag_bitrate_mbps: Option<u32>,
    diag_max_size: Option<u32>,
    diag_enabled: bool,
    latency: Option<Arc<latency::LatencyRecorder>>,
    latency_trace_active: bool,
}
impl Desktop {
    fn discover(&mut self, ctx: &egui::Context) {
        if self.offline {
            return;
        }
        if let Some(rx) = &self.scan {
            if let Ok(result) = rx.try_recv() {
                self.scan = None;
                match result {
                    Ok(list) => {
                        self.devices = list;
                        self.note.clear();
                    }
                    Err(e) => {
                        self.devices.clear();
                        self.note = format!("无法读取设备列表，请检查 ADB · {e}");
                    }
                }
            }
        }
        if self.scan.is_none()
            && self
                .last_scan
                .is_none_or(|t| t.elapsed() > Duration::from_millis(1500))
        {
            let (tx, rx) = mpsc::channel();
            self.scan = Some(rx);
            self.last_scan = Some(Instant::now());
            let c = ctx.clone();
            let dir = self.dir.clone();
            thread::spawn(move || {
                let _ = tx.send(adb::list(&dir));
                c.request_repaint();
            });
        }
        ctx.request_repaint_after(Duration::from_millis(500));
    }
    fn select(&mut self, ctx: &egui::Context, d: Option<adb::Device>) {
        self.select_with_resolution(ctx, d, None);
    }
    fn select_with_resolution(
        &mut self,
        ctx: &egui::Context,
        d: Option<adb::Device>,
        resolution: Option<VideoResolution>,
    ) {
        self.stop();
        if let Some(s) = &self.session {
            self.draining.push(s.watch());
        }
        self.title = d
            .as_ref()
            .map(|d| d.name.clone())
            .unwrap_or_else(|| "离线演示".into());
        self.note.clear();
        self.frames = 0;
        self.first = None;
        self.epoch = 0;
        self.frame = None;
        self.frame_seq = 0;
        self.paint_stats = Arc::new(paint::PaintStats::default());
        self.stat_at = Instant::now();
        self.stat_decoded = 0;
        self.stat_painted = 0;
        self.stat_text.clear();
        self.reset_stats = false;
        self.frame_shown = Default::default();
        self.previous_focus = false;
        self.layout = DEFAULTS;
        self.frozen = false;
        self.show_keys = true;
        self.scan = None;
        let bitrate = d.as_ref().map_or(VideoBitrate::Mbps8, |d| {
            bitrate_for(d.usb, self.usb_bitrate, self.wifi_bitrate)
        });
        let resolution = resolution.unwrap_or(self.resolution);
        self.diag_generation = self.diag_generation.saturating_add(1);
        self.diag_current = Some(match &d {
            Some(device) => diag::DeviceEntry::new(device.transport, &device.status, device.usb),
            None => diag::DeviceEntry::demo(),
        });
        self.diag_bitrate_mbps = Some(bitrate.mbps());
        self.diag_max_size = Some(resolution.max_size());
        self.latency = if self.diag_enabled {
            let recorder = Arc::new(latency::LatencyRecorder::new());
            if self.latency_trace_active {
                recorder.start_trace();
            }
            Some(recorder)
        } else {
            None
        };
        self.session = Some(Session::start(
            ctx.clone(),
            self.dir.clone(),
            d,
            bitrate,
            resolution,
            self.latency.clone(),
        ));
        self.draining.retain(|watch| !watch.finished());
        ctx.request_repaint();
    }
    fn stop(&mut self) {
        self.alt.stop();
        let was_armed = self.input.armed();
        let _ = self.input.stop();
        if was_armed {
            if let Some(s) = &self.session {
                s.stop();
            }
        }
    }
    fn back(&mut self) {
        self.stop();
        if let Some(s) = &self.session {
            self.draining.push(s.watch());
        }
        self.session.take();
        self.frame = None;
        self.frame_seq = 0;
        self.note.clear();
        self.devices.clear();
        self.last_scan = None;
        self.latency = None;
        paint::VideoPaint::clear(&self.state);
    }
    fn home(&mut self, ui: &mut egui::Ui) {
        let ctx = ui.ctx().clone();
        self.discover(&ctx);
        ui.add_space(24.);
        ui.horizontal(|ui| {
            ui.label(RichText::new("TouchWeave").size(25.).strong());
            ui.label(RichText::new("M0  /  桌面技术预览").color(MUTED));
            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                if ui.checkbox(&mut self.offline, "仅离线").changed() {
                    self.devices.clear();
                    self.scan = None;
                    self.note.clear();
                }
            });
        });
        ui.add_space(32.);
        ui.heading("选择设备");
        ui.label(
            RichText::new("选中后显示实时画面。确认键位并接管前，手机不会收到触摸。").color(MUTED),
        );
        ui.add_space(8.);
        let mut chosen = None;
        egui::ScrollArea::vertical()
            .max_height(home_scroll_height(ui.available_height()))
            .show(ui, |ui| {
                if !self.offline {
                    quality_panel(
                        ui,
                        &mut self.quality_open,
                        &mut self.usb_bitrate,
                        &mut self.wifi_bitrate,
                        &mut self.resolution,
                    );
                    ui.add_space(2.);
                }
                if self.devices.is_empty() {
                    card().show(ui, |ui| {
                        ui.set_min_width(ui.available_width());
                        ui.strong(if self.offline {
                            "当前仅离线"
                        } else if self.scan.is_some() {
                            "正在查找设备…"
                        } else {
                            "等待 Android 设备"
                        });
                        ui.label(if self.offline {
                            "可打开下方的离线演示。取消勾选「仅离线」后自动查找手机。"
                        } else if self.note.is_empty() {
                            "连接 USB 并在手机上允许调试，或使用已有的无线 ADB 连接。"
                        } else {
                            &self.note
                        });
                    });
                }
                for d in &self.devices {
                    let selected_bitrate = bitrate_for(d.usb, self.usb_bitrate, self.wifi_bitrate);
                    ui.push_id(d.transport, |ui| {
                        card().show(ui, |ui| {
                            ui.horizontal(|ui| {
                                ui.vertical(|ui| {
                                    ui.label(RichText::new(&d.name).size(19.).strong());
                                    ui.label(
                                        RichText::new(format!(
                                            "{}    ·    #{}    ·    H.264 · 最高 60 FPS · {}",
                                            if d.usb { "USB" } else { "无线 / ADB" },
                                            d.transport,
                                            selected_bitrate.label()
                                        ))
                                        .color(MUTED),
                                    );
                                });
                                ui.with_layout(
                                    egui::Layout::right_to_left(egui::Align::Center),
                                    |ui| {
                                        if d.status == "device" {
                                            if ui.add(primary("选择并投屏")).clicked() {
                                                chosen = Some(d.clone());
                                            }
                                        } else {
                                            ui.label(if d.status == "unauthorized" {
                                                "请在手机上允许调试"
                                            } else {
                                                "设备离线"
                                            });
                                        }
                                    },
                                );
                            });
                        });
                    });
                }
            });
        if let Some(d) = chosen {
            self.select(&ctx, Some(d));
            return;
        }
        ui.add_space(10.);
        card().show(ui, |ui| {
            ui.horizontal(|ui| {
                ui.vertical(|ui| {
                    ui.strong("离线试键");
                    ui.label(
                        RichText::new("合成 H.264 视频  ·  双指横滑  ·  中文输入").color(MUTED),
                    );
                });
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    if ui.add(primary("打开演示")).clicked() {
                        self.select(&ctx, None);
                    }
                });
            });
        });
    }
    fn emit(&mut self, touches: Vec<Touch>, input_at: Option<Instant>) {
        if let Some(s) = &self.session {
            for t in touches {
                s.send_timed(self.epoch, t, input_at);
                self.note = format!("#{:02}  {:?}    {}, {}", t.id, t.action, t.xy[0], t.xy[1]);
            }
        }
    }
    fn workspace(&mut self, ui: &mut egui::Ui) {
        let ctx = ui.ctx().clone();
        self.draining.retain(|watch| !watch.finished());
        let prior_draining = !self.draining.is_empty();
        let s = self.session.as_ref().unwrap();
        let demo = s.demo;
        let (epoch, latest, count, error) = s.snapshot();
        let elapsed = s.start.elapsed();
        if self.reset_stats {
            self.reset_stats = false;
            self.paint_stats.restart();
            self.frame_seq = 0;
            self.stat_at = Instant::now();
            self.stat_decoded = count;
            self.stat_painted = 0;
            self.stat_text.clear();
        }
        if self.epoch != epoch || error.is_some() {
            self.alt.stop();
            if self.input.armed() && error.is_none() {
                self.session.as_ref().unwrap().invalidate();
                self.input.stop();
                self.frame = None;
                return;
            }
            self.input.stop();
            self.frame = None;
            self.frame_seq = 0;
            if self.frozen {
                self.frozen = false;
                if let Some(recorder) = &self.latency {
                    recorder.set_paused(false);
                }
            }
            self.frame_shown = Default::default();
            self.epoch = epoch;
            self.first = None;
        }
        if !self.frozen {
            if latest.is_some() {
                self.frame_seq = count;
            }
            self.frame = latest;
        }
        let focused = ctx.input(|i| i.focused && !i.viewport().minimized.unwrap_or(false));
        let stop = stop_requested(&ctx);
        let shown = self.frame_shown.load(std::sync::atomic::Ordering::Acquire);
        let mut pending_cancel = false;
        match interrupt_action(stop, focused, shown) {
            Interrupt::CancelPending if !demo && error.is_none() => {
                self.session
                    .as_ref()
                    .unwrap()
                    .cancel("等待画面已取消，请返回设备列表重新选择");
                pending_cancel = true;
            }
            Interrupt::StopInput => self.stop(),
            Interrupt::CancelPending | Interrupt::None => {
                if stop || !focused {
                    self.stop();
                }
            }
        }
        let (count, error) = if pending_cancel {
            self.input.stop();
            self.frame = None;
            self.frame_seq = 0;
            if self.frozen {
                self.frozen = false;
                if let Some(recorder) = &self.latency {
                    recorder.set_paused(false);
                }
            }
            self.frame_shown = Default::default();
            self.first = None;
            let (epoch, _, count, error) = self.session.as_ref().unwrap().snapshot();
            self.epoch = epoch;
            (count, error)
        } else {
            (count, error)
        };
        let mut take = false;
        let was_armed = self.input.armed();
        let mut leave = false;
        let settled = !self.session.as_ref().unwrap().stop_pending() && !prior_draining;
        let can_arm = can_take_over(
            self.frame_shown.load(std::sync::atomic::Ordering::Acquire),
            focused,
            stop,
            self.frozen,
            error.is_some(),
            settled,
        );
        ui.horizontal(|ui| {
            leave = ui.button("‹  设备").clicked();
            ui.strong(&self.title);
            if let Some(f) = &self.frame {
                ui.label(RichText::new(format!("{} × {}", f.size[0], f.size[1])).color(MUTED));
            }
            ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                if self.input.armed() {
                    if ui.add(primary("停止  F12")).clicked() {
                        self.stop();
                    }
                } else if ui
                    .add_enabled(
                        can_arm,
                        primary(if demo {
                            "开始试键"
                        } else {
                            "确认布局并接管"
                        }),
                    )
                    .clicked()
                {
                    take = true;
                }
                if ui
                    .button(if self.frozen {
                        "恢复直播"
                    } else {
                        "调整键位"
                    })
                    .clicked()
                    && self.frame.is_some()
                {
                    let was_frozen = self.frozen;
                    self.stop();
                    self.frozen = !self.frozen;
                    if let Some(recorder) = &self.latency {
                        recorder.set_paused(self.frozen);
                    }
                    if was_frozen {
                        self.reset_stats = true;
                    }
                    self.show_keys = true;
                }
                if ui
                    .button(if self.fullscreen {
                        "退出全屏"
                    } else {
                        "全屏"
                    })
                    .clicked()
                {
                    self.fullscreen = !self.fullscreen;
                    ctx.send_viewport_cmd(egui::ViewportCommand::Fullscreen(self.fullscreen));
                }
                if !self.frozen {
                    ui.checkbox(&mut self.show_keys, "键帽");
                }
            });
        });
        if leave {
            self.back();
            return;
        }
        if let Some(error) = error {
            ui.colored_label(Color32::DARK_RED, error);
            ui.label("连接已停止，请检查手机是否残留触点，并返回设备列表重试。");
            return;
        }
        let Some(frame) = self.frame.clone() else {
            ui.spinner();
            ui.label("正在等待视频首帧…");
            return;
        };
        if self.first.is_none() {
            self.first = Some(elapsed);
        }
        if self.frozen {
            ui.horizontal(|ui| {
                ui.label("已定格");
                ui.add(egui::TextEdit::singleline(&mut self.label).desired_width(180.));
                ui.label("拖动键帽调整位置，本次预览有效");
            });
        }
        let space = ui.available_size() - vec2(0., 128.);
        let size = frame.size;
        let [w, h] = frame.size.map(|n| n as f32);
        let scale = (space.x / w).min(space.y / h);
        let (area, response) = ui.allocate_exact_size(space, Sense::click());
        let rect = Rect::from_center_size(area.center(), vec2(w, h) * scale);
        if response.clicked() {
            response.request_focus();
        }
        let p = ui.painter();
        p.rect_filled(area, 8., Color32::from_rgb(17, 24, 39));
        p.add(egui_wgpu::Callback::new_paint_callback(
            rect,
            paint::VideoPaint {
                frame,
                format: self.state.target_format,
                shown: self.frame_shown.clone(),
                ctx: ctx.clone(),
                seq: self.frame_seq,
                stats: self.paint_stats.clone(),
                latency: self.latency.clone(),
            },
        ));
        if self.show_keys || !self.input.armed() {
            for (idx, key) in BUTTONS.iter().enumerate() {
                let mut center = rect.lerp_inside(self.layout[idx].into());
                let r = Rect::from_center_size(center, vec2(44., 34.));
                if self.frozen {
                    let drag = ui.interact(r, ui.id().with(idx), Sense::drag());
                    if drag.dragged() {
                        center = rect.clamp(center + drag.drag_delta());
                        self.layout[idx] = ((center - rect.min) / rect.size()).into();
                    }
                }
                let hot = self.input.held(*key);
                let p = ui.painter();
                let key_rect = Rect::from_center_size(center, r.size());
                p.rect_filled(
                    key_rect,
                    8.,
                    if hot {
                        BLUE
                    } else {
                        Color32::from_black_alpha(166)
                    },
                );
                p.rect_stroke(
                    key_rect,
                    8.,
                    Stroke::new(1.5_f32, Color32::WHITE),
                    egui::StrokeKind::Inside,
                );
                p.text(
                    center,
                    Align2::CENTER_CENTER,
                    key.name(),
                    FontId::proportional(19.),
                    Color32::WHITE,
                );
            }
        }
        let events = ctx.input(|i| i.events.clone());
        let fresh_enter = events.iter().any(|e| {
            matches!(
                e,
                egui::Event::Key {
                    key: Key::Enter,
                    pressed: true,
                    repeat: false,
                    ..
                }
            )
        });
        if can_arm
            && !events.iter().any(|e| {
                matches!(
                    e,
                    egui::Event::Key {
                        key: Key::Enter,
                        repeat: true,
                        ..
                    }
                )
            })
            && !was_armed
            && !self.frozen
            && !self.input.armed()
            && (take || (response.has_focus() && fresh_enter && self.previous_focus))
        {
            let blocked = arm_blocked(&ctx);
            self.alt.begin();
            self.input.arm(blocked);
            response.request_focus();
            self.note.clear();
        } else if self.input.armed() {
            let alt_edges = self.alt.drain();
            let oldest_mapped = self
                .latency
                .as_ref()
                .and_then(|_| self.alt.take_oldest_mapped());
            let dispatch_at = self.latency.as_ref().map(|_| Instant::now());
            let touches = dispatch_frame(
                &mut self.input,
                &ctx,
                &alt_edges,
                self.alt.authoritative(),
                size,
                &self.layout,
            );
            self.alt.finish();
            if let (Some(recorder), Some(at), Some(oldest)) =
                (&self.latency, dispatch_at, oldest_mapped)
            {
                recorder.record_span(latency::Segment::OldestMappedMessageToDispatch, oldest, at);
            }
            self.emit(touches, dispatch_at);
        }
        self.previous_focus = response.has_focus();
        self.frames = count;
        let now = Instant::now();
        let stat_elapsed = now.saturating_duration_since(self.stat_at);
        if stat_elapsed >= Duration::from_millis(500) {
            let secs = stat_elapsed.as_secs_f64();
            let painted = self.paint_stats.painted();
            let decode_rate = count.saturating_sub(self.stat_decoded) as f64 / secs;
            let paint_rate = painted.saturating_sub(self.stat_painted) as f64 / secs;
            self.stat_decoded = count;
            self.stat_painted = painted;
            self.stat_at = now;
            self.stat_text = format!(
                "解码 {decode_rate:.0}/秒  ·  绘制 {paint_rate:.0}/秒  ·  跳过 {} 帧（独立绘制回调，非显示帧率）",
                self.paint_stats.skipped()
            );
        }
        ui.horizontal(|ui| {
            ui.strong(if self.input.armed() {
                if demo {
                    "离线试键中"
                } else {
                    "已接管 · F12 / Esc 停止"
                }
            } else if self.frozen {
                "编辑中"
            } else {
                "仅预览"
            });
            ui.label(format!(
                "{} 帧  ·  首帧 {:.0} ms",
                self.frames,
                self.first.unwrap().as_secs_f64() * 1000.
            ));
            ui.label(&self.note);
        });
        if !self.stat_text.is_empty() {
            ui.label(RichText::new(&self.stat_text).small().color(MUTED));
        }
        let held: Vec<_> = BUTTONS
            .into_iter()
            .chain([Bind::Space, Bind::W])
            .filter(|b| self.input.held(*b))
            .map(|b| b.name())
            .collect();
        ui.label(
            RichText::new(if self.input.armed() {
                format!("按住    {}", held.join("   +   "))
            } else {
                "M0 示例位置，仅本次会话使用。请核对键帽位置，按住 Space 切换方向可同指横滑。"
                    .into()
            })
            .color(MUTED),
        );
    }
}

fn valid_scale(value: f32) -> Option<f32> {
    (value.is_finite() && value > 0.0).then_some(value)
}

fn scaled_pixels(width: f32, height: f32, scale: Option<f32>) -> Option<[u32; 2]> {
    let scale = scale?;
    let width = (width as f64 * scale as f64).round();
    let height = (height as f64 * scale as f64).round();
    if (1.0..=200_000.0).contains(&width) && (1.0..=200_000.0).contains(&height) {
        Some([width as u32, height as u32])
    } else {
        None
    }
}

fn host_environment(ctx: &egui::Context, state: &egui_wgpu::RenderState) -> diag::Environment {
    use egui_wgpu::wgpu;
    let info = state.adapter.get_info();
    let backend = match info.backend {
        wgpu::Backend::Vulkan => Some("vulkan".to_owned()),
        wgpu::Backend::Metal => Some("metal".to_owned()),
        wgpu::Backend::Dx12 => Some("dx12".to_owned()),
        wgpu::Backend::Gl => Some("gl".to_owned()),
        wgpu::Backend::BrowserWebGpu => Some("browser_webgpu".to_owned()),
        _ => None,
    };
    let gpu_class = match info.device_type {
        wgpu::DeviceType::DiscreteGpu => Some("discrete_gpu".to_owned()),
        wgpu::DeviceType::IntegratedGpu => Some("integrated_gpu".to_owned()),
        wgpu::DeviceType::VirtualGpu => Some("virtual_gpu".to_owned()),
        wgpu::DeviceType::Cpu => Some("cpu".to_owned()),
        wgpu::DeviceType::Other => Some("other".to_owned()),
    };
    let probe = diag::platform_probe();
    let (window_size, viewport_display_size, scale, native_scale, focused, minimized, fullscreen) =
        ctx.input(|input| {
            let viewport = input.viewport();
            let scale = valid_scale(input.pixels_per_point);
            let native_scale = viewport.native_pixels_per_point.and_then(valid_scale);
            let window_size = viewport
                .inner_rect
                .and_then(|rect| scaled_pixels(rect.width(), rect.height(), scale));
            let display_size = viewport
                .monitor_size
                .and_then(|size| scaled_pixels(size.x, size.y, scale));
            (
                window_size,
                display_size,
                scale,
                native_scale,
                viewport.focused,
                viewport.minimized,
                viewport.fullscreen,
            )
        });
    diag::Environment {
        backend,
        gpu_class,
        refresh_hz: probe.refresh_hz,
        window_size,
        display_size: probe.display_size.or(viewport_display_size),
        scale,
        native_scale,
        focused,
        minimized,
        fullscreen,
        remote_session: probe.remote_session,
        session_class: probe.session_class,
    }
}

struct DiagHost<'a> {
    desktop: &'a mut Desktop,
    ctx: &'a egui::Context,
}

impl diag::Host for DiagHost<'_> {
    fn snapshot(&mut self) -> diag::Snapshot {
        let active = self.desktop.session.is_some();
        let (epoch, count, error) = match &self.desktop.session {
            Some(session) => {
                let (epoch, _, count, error) = session.snapshot();
                (epoch, count, error)
            }
            None => (0, 0, None),
        };
        let (width, height) = self
            .desktop
            .frame
            .as_ref()
            .map_or((None, None), |f| (Some(f.size[0]), Some(f.size[1])));
        let frame_shown = active
            && self
                .desktop
                .frame_shown
                .load(std::sync::atomic::Ordering::Acquire);
        let displayed_frame_ready = diag::displayed_frame_ready(
            active,
            self.desktop.frame.is_some(),
            self.desktop.frame_seq,
            frame_shown,
            self.desktop.paint_stats.last_seq(),
        );
        let state = diag::session_state(
            active,
            error.is_some(),
            self.desktop.input.armed(),
            self.desktop.frozen,
        );
        diag::Snapshot {
            offline: self.desktop.offline,
            state,
            generation: self.desktop.diag_generation,
            current_device: if active {
                self.desktop.diag_current.clone()
            } else {
                None
            },
            bitrate_mbps: if active {
                self.desktop.diag_bitrate_mbps
            } else {
                None
            },
            max_size: if active {
                self.desktop.diag_max_size
            } else {
                None
            },
            session_active: active,
            input_armed: self.desktop.input.armed(),
            frozen: self.desktop.frozen,
            video_epoch: epoch,
            width: if active { width } else { None },
            height: if active { height } else { None },
            frame_seq: if active { self.desktop.frame_seq } else { 0 },
            decoded_frames: if active { count } else { 0 },
            painted_frames: if active {
                self.desktop.paint_stats.painted()
            } else {
                0
            },
            skipped_frames: if active {
                self.desktop.paint_stats.skipped()
            } else {
                0
            },
            frame_shown,
            displayed_frame_ready,
            error,
            environment: host_environment(self.ctx, &self.desktop.state),
        }
    }
    fn devices(&mut self) -> Vec<diag::DeviceEntry> {
        if self.desktop.offline {
            return vec![diag::DeviceEntry::demo()];
        }
        self.desktop
            .devices
            .iter()
            .map(|d| diag::DeviceEntry::new(d.transport, &d.status, d.usb))
            .collect()
    }
    fn frame(&self) -> Option<diag::FrameView<'_>> {
        let frame = self.desktop.frame.as_deref()?;
        Some(diag::FrameView {
            size: frame.size,
            pts: frame.pts,
            seq: self.desktop.frame_seq,
            planes: [&frame.planes[0], &frame.planes[1], &frame.planes[2]],
        })
    }
    fn select_target(&mut self, target: &str, max_size: Option<u32>) -> Result<(), diag::CmdError> {
        let resolution = match max_size {
            Some(value) => Some(
                VideoResolution::from_max_size(value)
                    .ok_or_else(|| diag::CmdError::new("bad_arguments", "unsupported max_size"))?,
            ),
            None => None,
        };
        if target == diag::DEMO_TARGET {
            if !self.desktop.offline {
                return Err(diag::CmdError::new(
                    "unknown_target",
                    "offline demo is not listed",
                ));
            }
            self.desktop
                .select_with_resolution(self.ctx, None, resolution);
            return Ok(());
        }
        let matches: Vec<adb::Device> = self
            .desktop
            .devices
            .iter()
            .filter(|d| d.transport.to_string() == target && d.status == "device")
            .cloned()
            .collect();
        if matches.is_empty() {
            return Err(diag::CmdError::new(
                "unknown_target",
                "target is not in the current device list",
            ));
        }
        if matches.len() > 1 {
            return Err(diag::CmdError::new(
                "ambiguous_target",
                "target does not match exactly one listed device",
            ));
        }
        self.desktop
            .select_with_resolution(self.ctx, Some(matches[0].clone()), resolution);
        Ok(())
    }
    fn stop(&mut self) -> Result<(), diag::CmdError> {
        self.desktop.stop();
        Ok(())
    }
    fn back(&mut self) -> Result<(), diag::CmdError> {
        self.desktop.back();
        self.ctx.request_repaint();
        Ok(())
    }
    fn close(&mut self) -> Result<(), diag::CmdError> {
        self.ctx.send_viewport_cmd(egui::ViewportCommand::Close);
        Ok(())
    }
    fn request_repaint_after(&self, delay: Duration) {
        self.ctx.request_repaint_after(delay);
    }
    fn recent_latency(&mut self) -> latency::LatencyReport {
        self.desktop
            .latency
            .as_ref()
            .map(|recorder| recorder.report())
            .unwrap_or_default()
    }
    fn start_trace_latency(&mut self) {
        self.desktop.latency_trace_active = true;
        if let Some(recorder) = &self.desktop.latency {
            recorder.start_trace();
        }
    }
    fn stop_trace_latency(&mut self) -> latency::LatencyReport {
        self.desktop.latency_trace_active = false;
        self.desktop
            .latency
            .as_ref()
            .map(|recorder| recorder.stop_trace())
            .unwrap_or_default()
    }
}
impl Drop for Desktop {
    fn drop(&mut self) {
        self.stop();
    }
}
impl eframe::App for Desktop {
    fn update(&mut self, ctx: &egui::Context, _: &mut eframe::Frame) {
        // Poll before this frame's video frame is installed and submitted for
        // painting: at this point `frame` is the frame painted last pass, so
        // capture can verify `last_seq == frame_seq` for the displayed image.
        if let Some(mut runtime) = self.diag.take() {
            let mut host = DiagHost { desktop: self, ctx };
            runtime.poll(&mut host);
            self.diag = Some(runtime);
        }
        egui::CentralPanel::default()
            .frame(egui::Frame::new().fill(BG).inner_margin(20))
            .show(ctx, |ui| {
                if self.session.is_none() {
                    self.home(ui);
                } else {
                    self.workspace(ui);
                }
            });
        if self.smoke {
            if self.session.is_none() && !self.shot {
                ctx.send_viewport_cmd(egui::ViewportCommand::Screenshot(Default::default()));
                self.shot = true;
                println!(
                    "home_ms={} adapter={:?}",
                    self.boot.elapsed().as_millis(),
                    self.state.adapter.get_info().backend
                );
            } else if self.frames >= 5 && !self.shot {
                ctx.send_viewport_cmd(egui::ViewportCommand::Screenshot(Default::default()));
                self.shot = true;
            }
            if let Some(image) = ctx.input(|i| {
                i.events.iter().find_map(|e| {
                    if let egui::Event::Screenshot { image, .. } = e {
                        Some(image.clone())
                    } else {
                        None
                    }
                })
            }) {
                let home = self.session.is_none();
                if home {
                    println!("home_gpu_ms={}", self.boot.elapsed().as_millis());
                } else {
                    println!(
                        "rendered={}x{} first_update_ms={} decoded={}",
                        image.width(),
                        image.height(),
                        self.first.unwrap().as_millis(),
                        self.frames
                    );
                }
                if self.probe {
                    ctx.send_viewport_cmd(egui::ViewportCommand::Close);
                    return;
                }
                let mut ppm =
                    format!("P6\n{} {}\n255\n", image.width(), image.height()).into_bytes();
                for c in &image.pixels {
                    ppm.extend_from_slice(&c.to_array()[..3]);
                }
                std::fs::write(
                    self.dir.join(if home { "home.ppm" } else { "smoke.ppm" }),
                    ppm,
                )
                .unwrap();
                if home {
                    self.shot = false;
                    self.select(ctx, None);
                } else {
                    ctx.send_viewport_cmd(egui::ViewportCommand::Close);
                }
            }
            if self.boot.elapsed() > Duration::from_secs(8) {
                eprintln!("smoke timeout");
                ctx.send_viewport_cmd(egui::ViewportCommand::Close);
            }
            ctx.request_repaint_after(Duration::from_millis(50));
        }
    }
}

#[test]
fn video_bitrate_defaults_and_follows_device_transport() {
    use VideoBitrate::*;
    assert_eq!(VideoBitrate::DEFAULT_USB, Mbps24);
    assert_eq!(VideoBitrate::DEFAULT_WIFI, Mbps8);
    assert_eq!(
        VideoBitrate::ALL.map(VideoBitrate::bps),
        [8_000_000, 16_000_000, 24_000_000, 32_000_000]
    );
    assert_eq!(bitrate_for(true, Mbps8, Mbps16), Mbps8);
    assert_eq!(bitrate_for(true, Mbps24, Mbps16), Mbps24);
    assert_eq!(bitrate_for(false, Mbps24, Mbps16), Mbps16);
    assert_eq!(bitrate_button_label(true, Mbps8), "USB 8 Mbps");
    assert_eq!(bitrate_button_label(true, Mbps24), "USB 24 Mbps（推荐）");
    assert_eq!(bitrate_button_label(false, Mbps8), "无线 8 Mbps（默认）");
    assert_eq!(bitrate_button_label(false, Mbps32), "无线 32 Mbps");
    let (mut usb, mut wifi, mut resolution) = (Mbps8, Mbps32, VideoResolution::LongEdge1600);
    reset_video_options(&mut usb, &mut wifi, &mut resolution);
    assert_eq!(
        (usb, wifi, resolution),
        (
            VideoBitrate::DEFAULT_USB,
            VideoBitrate::DEFAULT_WIFI,
            VideoResolution::Native
        )
    );
}

#[test]
fn resolution_defaults_to_native_and_labels_and_reset_are_explicit() {
    use VideoBitrate::{Mbps24, Mbps8};
    use VideoResolution::*;
    assert_eq!(VideoResolution::DEFAULT, Native);
    assert_eq!(VideoResolution::ALL, [Native, LongEdge1600]);
    assert_eq!(
        VideoResolution::ALL.map(VideoResolution::max_size),
        [0, 1600]
    );
    assert_eq!(Native.label(), "原生");
    assert_eq!(LongEdge1600.label(), "长边 ≤1600");
    assert_eq!(resolution_button_label(Native), "原生（默认）");
    assert_eq!(resolution_button_label(LongEdge1600), "长边 ≤1600 低延迟");
    assert_eq!(VideoResolution::from_max_size(0), Some(Native));
    assert_eq!(VideoResolution::from_max_size(1600), Some(LongEdge1600));
    assert_eq!(VideoResolution::from_max_size(1200), None);
    let (mut usb, mut wifi, mut resolution) = (Mbps24, Mbps8, LongEdge1600);
    reset_video_options(&mut usb, &mut wifi, &mut resolution);
    assert_eq!((usb, wifi, resolution), (Mbps24, Mbps8, Native));
}

#[test]
fn same_layout_normalizes_to_actual_video_frame_and_wire_control_packet() {
    use protocol::Action;
    let mut wide = Input::default();
    wide.arm(Default::default());
    let mut narrow = Input::default();
    narrow.arm(Default::default());
    let from_wide = wide.change(Bind::Q, true, [2400, 1080], &DEFAULTS);
    let from_narrow = narrow.change(Bind::Q, true, [1600, 720], &DEFAULTS);
    assert_eq!(from_wide.len(), 1);
    assert_eq!(from_narrow.len(), 1);
    let (wide_touch, narrow_touch) = (from_wide[0], from_narrow[0]);
    assert_eq!(wide_touch.size, [2400, 1080]);
    assert_eq!(narrow_touch.size, [1600, 720]);
    let uv = DEFAULTS[BUTTONS.iter().position(|b| *b == Bind::Q).unwrap()];
    for (touch, size) in [(&wide_touch, [2400u32, 1080]), (&narrow_touch, [1600, 720])] {
        let expected = [
            (uv[0] * (size[0] - 1) as f32).round() as u32,
            (uv[1] * (size[1] - 1) as f32).round() as u32,
        ];
        assert_eq!(touch.xy, expected, "{size:?}");
        let relative = [
            touch.xy[0] as f32 / (touch.size[0] - 1) as f32,
            touch.xy[1] as f32 / (touch.size[1] - 1) as f32,
        ];
        assert!((relative[0] - uv[0]).abs() < 0.001);
        assert!((relative[1] - uv[1]).abs() < 0.001);
    }
    let wire = narrow_touch.wire();
    assert_eq!(wire.len(), 32);
    assert_eq!(wire[0], 2);
    assert_eq!(wire[1], Action::Down as u8);
    assert_eq!(&wire[10..14], &narrow_touch.xy[0].to_be_bytes());
    assert_eq!(&wire[14..18], &narrow_touch.xy[1].to_be_bytes());
    assert_eq!(&wire[18..20], &1600u16.to_be_bytes());
    assert_eq!(&wire[20..22], &720u16.to_be_bytes());
    assert_eq!(&wire[22..24], &[255, 255]);
}

#[test]
fn quality_panel_stays_compact_and_device_selection_remains_visible() {
    fn probe(
        width: f32,
        height: f32,
        open: bool,
        resolution: VideoResolution,
    ) -> (bool, bool, f32, f32) {
        let ctx = egui::Context::default();
        style(&ctx);
        let mut usb = VideoBitrate::DEFAULT_USB;
        let mut wifi = VideoBitrate::DEFAULT_WIFI;
        let mut resolution = resolution;
        let mut open = open;
        let mut device_visible = false;
        let mut demo_visible = false;
        let mut panel_height = 0.;
        let mut overflow = 0.;
        let input = egui::RawInput {
            screen_rect: Some(Rect::from_min_size(egui::pos2(0., 0.), vec2(width, height))),
            ..Default::default()
        };
        let _ = ctx.run(input, |ctx| {
            egui::CentralPanel::default()
                .frame(egui::Frame::new().fill(BG).inner_margin(20))
                .show(ctx, |ui| {
                    ui.add_space(24.);
                    ui.horizontal(|ui| {
                        ui.label(RichText::new("TouchWeave").size(25.).strong());
                        ui.label(RichText::new("M0  /  桌面技术预览").color(MUTED));
                        ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                            let mut offline = false;
                            ui.checkbox(&mut offline, "仅离线");
                        });
                    });
                    ui.add_space(32.);
                    ui.heading("选择设备");
                    ui.label(
                        RichText::new("选中后显示实时画面。确认键位并接管前，手机不会收到触摸。")
                            .color(MUTED),
                    );
                    ui.add_space(8.);
                    egui::ScrollArea::vertical()
                        .max_height(home_scroll_height(ui.available_height()))
                        .show(ui, |ui| {
                            let clip = ui.clip_rect();
                            let top = ui.cursor().top();
                            quality_panel(ui, &mut open, &mut usb, &mut wifi, &mut resolution);
                            panel_height = ui.cursor().top() - top;
                            ui.add_space(2.);
                            card().show(ui, |ui| {
                                ui.horizontal(|ui| {
                                    ui.vertical(|ui| {
                                        ui.label(RichText::new("Fake Phone").size(19.).strong());
                                        ui.label(
                                            RichText::new(
                                                "USB · #42 · H.264 · 最高 60 FPS · 24 Mbps",
                                            )
                                            .color(MUTED),
                                        );
                                    });
                                    ui.with_layout(
                                        egui::Layout::right_to_left(egui::Align::Center),
                                        |ui| {
                                            let rect = ui.add(primary("选择并投屏")).rect;
                                            device_visible = clip.contains_rect(rect);
                                        },
                                    );
                                });
                            });
                        });
                    ui.add_space(10.);
                    card().show(ui, |ui| {
                        ui.horizontal(|ui| {
                            ui.vertical(|ui| {
                                ui.strong("离线试键");
                                ui.label(
                                    RichText::new("合成 H.264 视频  ·  双指横滑  ·  中文输入")
                                        .color(MUTED),
                                );
                            });
                            ui.with_layout(
                                egui::Layout::right_to_left(egui::Align::Center),
                                |ui| {
                                    let rect = ui.add(primary("打开演示")).rect;
                                    demo_visible =
                                        rect.top() >= 20. && rect.bottom() <= height - 20.05;
                                },
                            );
                        });
                    });
                    overflow = ui.min_rect().right() - ui.max_rect().right();
                });
        });
        (device_visible, demo_visible, panel_height, overflow)
    }
    for (w, h) in [(720., 470.), (1110., 680.)] {
        for resolution in [VideoResolution::Native, VideoResolution::LongEdge1600] {
            let (device_visible, demo_visible, panel_height, overflow) =
                probe(w, h, false, resolution);
            assert!(
                device_visible,
                "{w}x{h} {resolution:?}: collapsed quality panel hid device button (panel {panel_height}px)"
            );
            assert!(
                demo_visible,
                "{w}x{h} {resolution:?}: offline demo card hidden"
            );
            assert!(
                overflow <= 0.5,
                "{w}x{h} {resolution:?}: horizontal overflow {overflow}"
            );
            assert!(
                panel_height <= 70.,
                "{w}x{h} {resolution:?}: panel height {panel_height}px"
            );
        }
    }
    for resolution in [VideoResolution::Native, VideoResolution::LongEdge1600] {
        let (_, _, expanded_height, overflow) = probe(720., 470., true, resolution);
        assert!(
            expanded_height > 80.,
            "{resolution:?}: expanded options did not render: {expanded_height}px"
        );
        assert!(
            overflow <= 0.5,
            "{resolution:?}: expanded panel overflow {overflow}"
        );
    }
}

#[test]
fn focus_loss_and_preview_state_gate_takeover() {
    use egui::{Event, RawInput};
    let ctx = egui::Context::default();
    let mut stop = false;
    let _ = ctx.run(RawInput::default(), |ctx| stop = stop_requested(ctx));
    assert!(!stop);
    let _ = ctx.run(
        RawInput {
            events: vec![Event::WindowFocused(false)],
            ..Default::default()
        },
        |ctx| stop = stop_requested(ctx),
    );
    assert!(stop, "focus loss must stop input");
    let _ = ctx.run(
        RawInput {
            events: vec![Event::WindowFocused(true)],
            ..Default::default()
        },
        |ctx| stop = stop_requested(ctx),
    );
    assert!(!stop, "focus gain must not replay input");
    for key in [egui::Key::Escape, egui::Key::F12] {
        let _ = ctx.run(
            RawInput {
                events: vec![Event::Key {
                    key,
                    physical_key: None,
                    pressed: true,
                    repeat: false,
                    modifiers: Default::default(),
                }],
                ..Default::default()
            },
            |ctx| stop = stop_requested(ctx),
        );
        assert!(stop, "{key:?} must stop input");
    }
    assert_eq!(interrupt_action(false, true, true), Interrupt::None);
    assert_eq!(
        interrupt_action(true, true, false),
        Interrupt::CancelPending
    );
    assert_eq!(
        interrupt_action(false, false, false),
        Interrupt::CancelPending
    );
    assert_eq!(interrupt_action(true, true, true), Interrupt::StopInput);
    assert_eq!(interrupt_action(false, false, true), Interrupt::StopInput);
    assert!(can_take_over(true, true, false, false, false, true));
    assert!(!can_take_over(false, true, false, false, false, true));
    assert!(!can_take_over(true, false, false, false, false, true));
    assert!(!can_take_over(true, true, true, false, false, true));
    assert!(!can_take_over(true, true, false, true, false, true));
    assert!(!can_take_over(true, true, false, false, true, true));
    assert!(!can_take_over(true, true, false, false, false, false));
}

#[test]
fn chinese_composition_in_editor() {
    use egui::{Event, ImeEvent};
    let ctx = egui::Context::default();
    style(&ctx);
    let mut text = String::new();
    for events in [
        vec![],
        vec![
            Event::Ime(ImeEvent::Enabled),
            Event::Ime(ImeEvent::Preedit("fu".into())),
        ],
        vec![
            Event::Ime(ImeEvent::Commit("复位".into())),
            Event::Ime(ImeEvent::Disabled),
        ],
    ] {
        let _ = ctx.run(
            egui::RawInput {
                events,
                ..Default::default()
            },
            |ctx| {
                egui::CentralPanel::default().show(ctx, |ui| {
                    ui.text_edit_singleline(&mut text).request_focus();
                });
            },
        );
    }
    assert_eq!(text, "复位");
}
