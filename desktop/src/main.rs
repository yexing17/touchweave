#![cfg_attr(windows, windows_subsystem = "windows")]
mod adb;
mod input;
mod paint;
mod protocol;
mod session;
mod video;

use eframe::egui::{
    self, vec2, Align2, Button, Color32, FontId, Key, Rect, RichText, Sense, Stroke,
};
use input::{Button as Bind, Input, BUTTONS, DEFAULTS};
use protocol::Touch;
use session::Session;
use std::{
    collections::HashSet,
    path::PathBuf,
    sync::{
        atomic::{AtomicBool, Ordering},
        mpsc, Arc, Mutex,
    },
    thread,
    time::{Duration, Instant},
};
const BLUE: Color32 = Color32::from_rgb(42, 103, 230);
const INK: Color32 = Color32::from_rgb(24, 37, 61);
const MUTED: Color32 = Color32::from_rgb(81, 98, 125);
const BG: Color32 = Color32::from_rgb(241, 245, 250);

#[derive(Clone)]
struct AltCapture {
    pending: Arc<Mutex<Vec<bool>>>,
    armed: Arc<AtomicBool>,
    hooked: bool,
}
impl AltCapture {
    fn new() -> Self {
        Self {
            pending: Arc::new(Mutex::new(Vec::new())),
            armed: Arc::new(AtomicBool::new(false)),
            hooked: cfg!(windows),
        }
    }
    fn push(&self, down: bool) {
        if self.armed.load(Ordering::Acquire) {
            self.pending.lock().unwrap().push(down);
        }
    }
    fn begin(&self) {
        self.pending.lock().unwrap().clear();
        self.armed.store(true, Ordering::Release);
    }
    fn stop(&self) {
        self.armed.store(false, Ordering::Release);
        self.pending.lock().unwrap().clear();
    }
    fn drain(&self) -> Vec<bool> {
        std::mem::take(&mut *self.pending.lock().unwrap())
    }
    fn authoritative(&self) -> bool {
        self.hooked
    }
}

#[cfg(any(windows, test))]
const WM_KEYDOWN: u32 = 0x0100;
#[cfg(any(windows, test))]
const WM_KEYUP: u32 = 0x0101;
#[cfg(any(windows, test))]
const WM_SYSKEYDOWN: u32 = 0x0104;
#[cfg(any(windows, test))]
const WM_SYSKEYUP: u32 = 0x0105;

#[cfg(any(windows, test))]
fn alt_edge_from_parts(message: u32, wparam: usize, lparam: isize) -> Option<bool> {
    let down = match message {
        WM_KEYDOWN | WM_SYSKEYDOWN => true,
        WM_KEYUP | WM_SYSKEYUP => false,
        _ => return None,
    };
    let vk = (wparam & 0xff) as u32;
    if !matches!(vk, 0x12 | 0xA4 | 0xA5) {
        return None;
    }
    if down && (lparam & 0x4000_0000) != 0 {
        return None;
    }
    Some(down)
}

#[cfg(windows)]
#[repr(C)]
#[allow(dead_code)]
struct WinMsg {
    hwnd: *mut std::ffi::c_void,
    message: u32,
    w_param: usize,
    l_param: isize,
    time: u32,
    pt_x: i32,
    pt_y: i32,
}

#[cfg(windows)]
fn alt_edge_from_msg(ptr: *const std::ffi::c_void) -> Option<bool> {
    // Safety: winit passes a valid Win32 MSG pointer for the duration of the hook call.
    let msg = unsafe { &*(ptr as *const WinMsg) };
    alt_edge_from_parts(msg.message, msg.w_param, msg.l_param)
}

fn install_alt_hook(opts: &mut eframe::NativeOptions, alt: AltCapture) {
    #[cfg(windows)]
    {
        opts.event_loop_builder = Some(Box::new(move |builder| {
            use winit::platform::windows::EventLoopBuilderExtWindows;
            builder.with_msg_hook(move |msg| {
                if let Some(down) = alt_edge_from_msg(msg) {
                    alt.push(down);
                }
                false
            });
        }));
    }
    #[cfg(not(windows))]
    let _ = (opts, alt);
}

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
    alt_edges: &[bool],
    alt_authoritative: bool,
    size: [u32; 2],
    layout: &[[f32; 2]; 8],
) -> Vec<Touch> {
    ctx.input(|i| {
        let mut out = Vec::new();
        for &down in alt_edges {
            out.extend(input.change(Bind::Alt, down, size, layout));
        }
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
                if !*repeat {
                    if let Some(b) = Bind::key(*key) {
                        out.extend(input.change(b, *pressed, size, layout));
                    }
                }
            }
        }
        out.extend(input.change(Bind::Alt, i.modifiers.alt, size, layout));
        out
    })
}
fn main() -> eframe::Result {
    let boot = Instant::now();
    let dir = std::env::current_exe()
        .unwrap()
        .parent()
        .unwrap()
        .to_owned();
    let args: Vec<_> = std::env::args_os().collect();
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
    let probe = args.get(1).is_some_and(|v| v == "--probe");
    let smoke = probe || args.get(1).is_some_and(|v| v == "--smoke");
    let offline = smoke || args.get(1).is_some_and(|v| v == "--offline");
    let alt = AltCapture::new();
    let mut opts = eframe::NativeOptions {
        renderer: eframe::Renderer::Wgpu,
        viewport: egui::ViewportBuilder::default()
            .with_inner_size([1110., 680.])
            .with_min_inner_size([720., 470.]),
        ..Default::default()
    };
    install_alt_hook(&mut opts, alt.clone());
    eframe::run_native(
        "TouchWeave  ·  M0",
        opts,
        Box::new(move |cc| {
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
                input: Input::default(),
                alt,
                layout: DEFAULTS,
                epoch: 0,
                frame: None,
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
            }))
        }),
    )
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
    input: Input,
    alt: AltCapture,
    layout: [[f32; 2]; 8],
    epoch: u64,
    frame: Option<Arc<video::Frame>>,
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
        self.title = d
            .as_ref()
            .map(|d| d.name.clone())
            .unwrap_or_else(|| "离线演示".into());
        self.note.clear();
        self.frames = 0;
        self.first = None;
        self.epoch = 0;
        self.frame_shown = Default::default();
        self.previous_focus = false;
        self.layout = DEFAULTS;
        self.frozen = false;
        self.show_keys = true;
        self.scan = None;
        self.session = Some(Session::start(ctx.clone(), self.dir.clone(), d));
        ctx.request_repaint();
    }
    fn stop(&mut self) {
        self.alt.stop();
        let events = self.input.stop();
        if let Some(s) = &self.session {
            for e in events {
                s.send(self.epoch, e);
            }
        }
    }
    fn back(&mut self) {
        self.stop();
        self.session.take();
        self.frame = None;
        self.note.clear();
        self.devices.clear();
        self.last_scan = None;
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
            .max_height(ui.available_height() - 150.)
            .show(ui, |ui| {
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
                    ui.push_id(d.transport, |ui| {
                        card().show(ui, |ui| {
                            ui.horizontal(|ui| {
                                ui.vertical(|ui| {
                                    ui.label(RichText::new(&d.name).size(19.).strong());
                                    ui.label(
                                        RichText::new(format!(
                                            "{}    ·    #{}",
                                            if d.usb { "USB" } else { "无线 / ADB" },
                                            d.transport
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
    fn emit(&mut self, touches: Vec<Touch>) {
        if let Some(s) = &self.session {
            for t in touches {
                s.send(self.epoch, t);
                self.note = format!("#{:02}  {:?}    {}, {}", t.id, t.action, t.xy[0], t.xy[1]);
            }
        }
    }
    fn workspace(&mut self, ui: &mut egui::Ui) {
        let ctx = ui.ctx().clone();
        let s = self.session.as_ref().unwrap();
        let demo = s.demo;
        let (epoch, latest, count, error) = s.snapshot();
        let elapsed = s.start.elapsed();
        if self.epoch != epoch || error.is_some() {
            if self.input.armed() && error.is_none() {
                self.session.as_ref().unwrap().invalidate();
                self.input.stop();
                self.frame = None;
                return;
            }
            self.input.stop();
            self.frame = None;
            self.frozen = false;
            self.frame_shown = Default::default();
            self.epoch = epoch;
            self.first = None;
        }
        if !self.frozen {
            self.frame = latest;
        }
        let focused = ctx.input(|i| i.focused && !i.viewport().minimized.unwrap_or(false));
        let stop = stop_requested(&ctx);
        if stop || !focused {
            self.stop();
        }
        let mut take = false;
        let was_armed = self.input.armed();
        let mut leave = false;
        let can_arm = self.frame_shown.load(std::sync::atomic::Ordering::Acquire)
            && focused
            && !stop
            && !self.frozen
            && error.is_none();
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
                    self.stop();
                    self.frozen = !self.frozen;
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
            ui.label("连接已停止，请返回设备列表重试。");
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
        let space = ui.available_size() - vec2(0., 74.);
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
            paint::VideoPaint(
                frame,
                self.state.target_format,
                self.frame_shown.clone(),
                ctx.clone(),
            ),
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
            let touches = dispatch_frame(
                &mut self.input,
                &ctx,
                &alt_edges,
                self.alt.authoritative(),
                size,
                &self.layout,
            );
            self.emit(touches);
        }
        self.previous_focus = response.has_focus();
        self.frames = count;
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
impl Drop for Desktop {
    fn drop(&mut self) {
        self.stop();
    }
}
impl eframe::App for Desktop {
    fn update(&mut self, ctx: &egui::Context, _: &mut eframe::Frame) {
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

#[cfg(test)]
mod m0_input_regression {
    use super::*;
    use crate::input::Button::*;
    use crate::protocol::{Action, Touch};
    use eframe::egui::{Event, Key, Modifiers, PointerButton, Pos2, RawInput};

    const SIZE: [u32; 2] = [2400, 1080];
    const TARGETS: [(Bind, [u32; 2]); 8] = [
        (Left, [336, 852]),
        (Right, [624, 852]),
        (Q, [2015, 820]),
        (E, [1967, 593]),
        (Boost, [1775, 691]),
        (Brake, [1775, 917]),
        (Reset, [240, 529]),
        (Alt, [1655, 820]),
    ];

    fn modifiers(alt: bool) -> Modifiers {
        if alt {
            Modifiers::ALT
        } else {
            Modifiers::NONE
        }
    }

    fn key_press(key: Key, pressed: bool, alt: bool) -> Event {
        Event::Key {
            key,
            physical_key: None,
            pressed,
            repeat: false,
            modifiers: modifiers(alt),
        }
    }

    fn key_repeat(key: Key, alt: bool) -> Event {
        Event::Key {
            key,
            physical_key: None,
            pressed: true,
            repeat: true,
            modifiers: modifiers(alt),
        }
    }

    fn step_focus(ctx: &egui::Context, focused: bool, events: Vec<Event>, alt: bool) {
        let _ = ctx.run(
            RawInput {
                events,
                modifiers: modifiers(alt),
                focused,
                ..Default::default()
            },
            |_| {},
        );
    }

    fn step(ctx: &egui::Context, events: Vec<Event>, alt: bool) {
        step_focus(ctx, true, events, alt);
    }

    fn frame(
        ctx: &egui::Context,
        input: &mut Input,
        events: Vec<Event>,
        alt_now: bool,
        edges: &[bool],
    ) -> Vec<Touch> {
        step(ctx, events, alt_now);
        dispatch_frame(input, ctx, edges, true, SIZE, &DEFAULTS)
    }

    fn armed_context() -> (egui::Context, Input) {
        let ctx = egui::Context::default();
        step(&ctx, vec![], false);
        let mut input = Input::default();
        input.arm(arm_blocked(&ctx));
        (ctx, input)
    }

    fn actions(touches: &[Touch]) -> Vec<Action> {
        touches.iter().map(|t| t.action).collect()
    }

    fn button_for(t: Touch) -> Bind {
        TARGETS
            .iter()
            .find_map(|(b, xy)| (*xy == t.xy).then_some(*b))
            .expect("known layout target")
    }

    #[test]
    fn alt_tap_between_frames_is_not_lost() {
        let (ctx, mut input) = armed_context();
        step(&ctx, vec![], false);
        // Snapshot-only egui path sees neither a Key event nor a held modifier.
        assert!(dispatch_frame(&mut input, &ctx, &[], true, SIZE, &DEFAULTS).is_empty());
        // The ordered capture queue still delivers the tap between frames.
        let out = dispatch_frame(&mut input, &ctx, &[true, false], true, SIZE, &DEFAULTS);
        assert_eq!(actions(&out), vec![Action::Down, Action::Up]);
        assert_eq!(out[0].id, out[1].id);
        assert_eq!(button_for(out[0]), Alt);
        assert_eq!(button_for(out[1]), Alt);
        assert!(input.stop().is_empty());
    }

    #[test]
    fn alt_tap_between_frames_keeps_other_contacts() {
        let (ctx, mut input) = armed_context();
        let out = frame(
            &ctx,
            &mut input,
            vec![
                key_press(Key::ArrowLeft, true, false),
                key_press(Key::Q, true, false),
            ],
            false,
            &[],
        );
        assert_eq!(actions(&out), vec![Action::Down, Action::Down]);
        let left_id = out[0].id;
        let q_id = out[1].id;
        assert_ne!(left_id, q_id);
        let tap = frame(&ctx, &mut input, vec![], false, &[true, false]);
        assert_eq!(actions(&tap), vec![Action::Down, Action::Up]);
        assert_eq!(tap[0].id, tap[1].id);
        assert_ne!(tap[0].id, left_id);
        assert_ne!(tap[0].id, q_id);
        assert!(input.held(Left) && input.held(Q));
        let release = frame(
            &ctx,
            &mut input,
            vec![
                key_press(Key::ArrowLeft, false, false),
                key_press(Key::Q, false, false),
            ],
            false,
            &[],
        );
        assert_eq!(actions(&release), vec![Action::Up, Action::Up]);
        assert!(input.stop().is_empty());
    }

    #[test]
    fn alt_capture_orders_edges_and_resets() {
        let alt = AltCapture::new();
        alt.push(true);
        assert!(alt.drain().is_empty(), "unarmed capture is ignored");
        alt.begin();
        alt.push(true);
        alt.push(false);
        assert_eq!(alt.drain(), vec![true, false]);
        let _ = alt.authoritative();
        alt.push(true);
        alt.stop();
        assert!(alt.drain().is_empty());
        alt.push(false);
        assert!(alt.drain().is_empty(), "stopped capture is ignored");
    }

    #[test]
    fn alt_window_messages_become_edges() {
        assert_eq!(alt_edge_from_parts(WM_SYSKEYDOWN, 0x12, 0), Some(true));
        assert_eq!(alt_edge_from_parts(WM_KEYDOWN, 0xA4, 0), Some(true));
        assert_eq!(alt_edge_from_parts(WM_SYSKEYDOWN, 0xA5, 0x4000_0000), None);
        assert_eq!(alt_edge_from_parts(WM_SYSKEYUP, 0x12, 0), Some(false));
        assert_eq!(alt_edge_from_parts(WM_KEYUP, 0xA4, 0), Some(false));
        assert_eq!(alt_edge_from_parts(WM_SYSKEYDOWN, 0x51, 0), None);
        assert_eq!(alt_edge_from_parts(0x0200, 0x12, 0), None);
    }

    #[test]
    fn t19_interleaved_release_orders() {
        let (ctx, mut input) = armed_context();
        let mut out = Vec::new();
        out.extend(frame(
            &ctx,
            &mut input,
            vec![key_press(Key::ArrowLeft, true, false)],
            false,
            &[],
        ));
        out.extend(frame(
            &ctx,
            &mut input,
            vec![key_press(Key::Q, true, false)],
            false,
            &[],
        ));
        out.extend(frame(&ctx, &mut input, vec![], true, &[true]));
        out.extend(frame(
            &ctx,
            &mut input,
            vec![key_press(Key::ArrowLeft, false, true)],
            true,
            &[],
        ));
        out.extend(frame(
            &ctx,
            &mut input,
            vec![key_press(Key::Q, false, true)],
            true,
            &[],
        ));
        out.extend(frame(&ctx, &mut input, vec![], false, &[false]));
        assert_eq!(
            actions(&out),
            vec![
                Action::Down,
                Action::Down,
                Action::Down,
                Action::Up,
                Action::Up,
                Action::Up
            ]
        );
        assert_eq!(
            out.iter().map(|t| button_for(*t)).collect::<Vec<_>>(),
            vec![Left, Q, Alt, Left, Q, Alt]
        );
        for i in 0..3 {
            assert_eq!(out[i].id, out[i + 3].id);
        }
        assert_eq!(out.iter().map(|t| t.id).collect::<HashSet<_>>().len(), 3);
        assert!(input.stop().is_empty());
        for b in [Left, Q, Alt] {
            assert!(!input.held(b));
        }

        // Reverse release order: Alt first, then Q, then Left.
        let (ctx, mut input) = armed_context();
        let mut out = Vec::new();
        for (key, pressed) in [(Key::ArrowLeft, true), (Key::Q, true)] {
            out.extend(frame(
                &ctx,
                &mut input,
                vec![key_press(key, pressed, false)],
                false,
                &[],
            ));
        }
        out.extend(frame(&ctx, &mut input, vec![], true, &[true]));
        out.extend(frame(&ctx, &mut input, vec![], false, &[false]));
        for (key, pressed) in [(Key::Q, false), (Key::ArrowLeft, false)] {
            out.extend(frame(
                &ctx,
                &mut input,
                vec![key_press(key, pressed, false)],
                false,
                &[],
            ));
        }
        // Alt was released first, so modifiers stay clear for the remaining keys.
        assert_eq!(
            out.iter().map(|t| button_for(*t)).collect::<Vec<_>>(),
            vec![Left, Q, Alt, Alt, Q, Left]
        );
        for button in [Left, Q, Alt] {
            let downs: Vec<_> = out
                .iter()
                .filter(|t| t.action == Action::Down && button_for(**t) == button)
                .collect();
            let ups: Vec<_> = out
                .iter()
                .filter(|t| t.action == Action::Up && button_for(**t) == button)
                .collect();
            assert_eq!((downs.len(), ups.len()), (1, 1));
            assert_eq!(downs[0].id, ups[0].id);
        }
        assert!(input.stop().is_empty());
    }

    #[test]
    fn t19_alt_first_repeats_and_stop_keys() {
        let (ctx, mut input) = armed_context();
        let mut out = Vec::new();
        out.extend(frame(&ctx, &mut input, vec![], true, &[true]));
        out.extend(frame(
            &ctx,
            &mut input,
            vec![key_press(Key::ArrowLeft, true, true)],
            true,
            &[],
        ));
        out.extend(frame(
            &ctx,
            &mut input,
            vec![key_repeat(Key::ArrowLeft, true)],
            true,
            &[],
        ));
        out.extend(frame(
            &ctx,
            &mut input,
            vec![key_press(Key::Q, true, true), key_repeat(Key::Q, true)],
            true,
            &[],
        ));
        out.extend(frame(
            &ctx,
            &mut input,
            vec![
                key_press(Key::ArrowLeft, false, true),
                key_press(Key::Q, false, true),
            ],
            true,
            &[],
        ));
        out.extend(frame(&ctx, &mut input, vec![], false, &[false]));
        assert_eq!(
            out.iter().map(|t| button_for(*t)).collect::<Vec<_>>(),
            vec![Alt, Left, Q, Left, Q, Alt]
        );
        assert_eq!(
            actions(&out),
            vec![
                Action::Down,
                Action::Down,
                Action::Down,
                Action::Up,
                Action::Up,
                Action::Up
            ]
        );
        assert!(input.stop().is_empty());

        for stop_key in [Key::Escape, Key::F12] {
            let (ctx, mut input) = armed_context();
            let mut active = Vec::new();
            active.extend(frame(
                &ctx,
                &mut input,
                vec![key_press(Key::ArrowLeft, true, false)],
                false,
                &[],
            ));
            active.extend(frame(
                &ctx,
                &mut input,
                vec![key_press(Key::Q, true, false)],
                false,
                &[],
            ));
            active.extend(frame(&ctx, &mut input, vec![], true, &[true]));
            assert_eq!(active.len(), 3);
            step(&ctx, vec![key_press(stop_key, true, false)], false);
            assert!(stop_requested(&ctx));
            let releases = input.stop();
            assert_eq!(releases.len(), 3);
            assert!(releases.iter().all(|t| t.action == Action::Up));
            let mut released: Vec<_> = releases.iter().map(|t| t.id).collect();
            let mut expected: Vec<_> = active.iter().map(|t| t.id).collect();
            released.sort_unstable();
            expected.sort_unstable();
            assert_eq!(released, expected);
            assert!(input.stop().is_empty());
            assert!(!input.armed());
            step(&ctx, vec![key_press(Key::ArrowLeft, true, false)], false);
            assert!(dispatch_frame(&mut input, &ctx, &[], true, SIZE, &DEFAULTS).is_empty());
        }
    }

    #[test]
    fn t19_takeover_blocks_keys_and_alt_already_down() {
        let ctx = egui::Context::default();
        step(&ctx, vec![key_press(Key::Q, true, true)], true);
        let blocked = arm_blocked(&ctx);
        assert!(blocked.contains(&Q) && blocked.contains(&Alt));
        let mut input = Input::default();
        input.arm(blocked);
        let out = frame(
            &ctx,
            &mut input,
            vec![key_repeat(Key::Q, true)],
            true,
            &[true],
        );
        assert!(out.is_empty());
        let out = frame(
            &ctx,
            &mut input,
            vec![key_press(Key::Q, false, false)],
            false,
            &[false],
        );
        assert!(out.is_empty());
        let out = frame(
            &ctx,
            &mut input,
            vec![key_press(Key::Q, true, false)],
            false,
            &[],
        );
        assert_eq!(actions(&out), vec![Action::Down]);
        assert_eq!(button_for(out[0]), Q);
        let out = frame(
            &ctx,
            &mut input,
            vec![key_press(Key::Q, false, false)],
            false,
            &[],
        );
        assert_eq!(actions(&out), vec![Action::Up]);
        assert!(input.stop().is_empty());
    }

    #[test]
    fn t20_w_state_is_visible_with_zero_touch() {
        let (ctx, mut input) = armed_context();
        let out = frame(
            &ctx,
            &mut input,
            vec![key_press(Key::W, true, false)],
            false,
            &[],
        );
        assert!(out.is_empty());
        assert!(input.held(W));
        let out = frame(
            &ctx,
            &mut input,
            vec![key_repeat(Key::W, false)],
            false,
            &[],
        );
        assert!(out.is_empty());
        assert!(input.held(W));
        let down = frame(
            &ctx,
            &mut input,
            vec![key_press(Key::Q, true, false)],
            false,
            &[],
        );
        assert_eq!(actions(&down), vec![Action::Down]);
        assert_eq!(button_for(down[0]), Q);
        assert!(input.held(Q) && input.held(W));
        let up = frame(
            &ctx,
            &mut input,
            vec![key_press(Key::Q, false, false)],
            false,
            &[],
        );
        assert_eq!(actions(&up), vec![Action::Up]);
        assert_eq!(up[0].id, down[0].id);
        assert_eq!(button_for(up[0]), Q);
        assert!(!input.held(Q) && input.held(W));
        let out = frame(
            &ctx,
            &mut input,
            vec![key_press(Key::W, false, false)],
            false,
            &[],
        );
        assert!(out.is_empty());
        assert!(!input.held(W));
        assert!(input.stop().is_empty());
    }

    #[test]
    fn t37_matches_old_core_for_slide_reversal_and_repeats() {
        let (ctx, mut input) = armed_context();
        step(
            &ctx,
            vec![
                key_press(Key::ArrowRight, true, false),
                key_press(Key::Space, true, false),
                key_press(Key::ArrowLeft, true, false),
                key_press(Key::ArrowLeft, false, false),
                key_press(Key::ArrowRight, false, false),
                key_press(Key::Space, false, false),
            ],
            false,
        );
        let out = dispatch_frame(&mut input, &ctx, &[], true, SIZE, &DEFAULTS);
        assert_eq!(
            actions(&out),
            vec![Action::Down, Action::Move, Action::Move, Action::Up]
        );
        assert!(out.iter().all(|t| t.id == out[0].id));
        assert_eq!(
            out.iter().map(|t| button_for(*t)).collect::<Vec<_>>(),
            vec![Right, Left, Right, Right]
        );
        assert!(input.stop().is_empty());

        let (ctx, mut input) = armed_context();
        step(
            &ctx,
            vec![
                key_press(Key::ArrowRight, true, false),
                key_press(Key::ArrowLeft, true, false),
                key_press(Key::ArrowRight, false, false),
                key_press(Key::ArrowLeft, false, false),
            ],
            false,
        );
        let out = dispatch_frame(&mut input, &ctx, &[], true, SIZE, &DEFAULTS);
        assert_eq!(
            actions(&out),
            vec![Action::Down, Action::Up, Action::Down, Action::Up]
        );
        assert_eq!(
            out.iter().map(|t| button_for(*t)).collect::<Vec<_>>(),
            vec![Right, Right, Left, Left]
        );
        assert!(input.stop().is_empty());

        let (ctx, mut input) = armed_context();
        let down = frame(
            &ctx,
            &mut input,
            vec![key_press(Key::Q, true, false), key_repeat(Key::Q, false)],
            false,
            &[],
        );
        assert_eq!(actions(&down), vec![Action::Down]);
        let up = frame(
            &ctx,
            &mut input,
            vec![key_press(Key::Q, false, false)],
            false,
            &[],
        );
        assert_eq!(actions(&up), vec![Action::Up]);
        assert_eq!(down[0].id, up[0].id);
        assert!(input.stop().is_empty());
    }

    #[test]
    fn t37_mouse_side_buttons_are_not_mapped_in_m0() {
        let (ctx, mut input) = armed_context();
        step(
            &ctx,
            vec![
                Event::PointerButton {
                    pos: Pos2::new(100., 100.),
                    button: PointerButton::Extra1,
                    pressed: true,
                    modifiers: Modifiers::NONE,
                },
                Event::PointerButton {
                    pos: Pos2::new(1000., 100.),
                    button: PointerButton::Extra1,
                    pressed: false,
                    modifiers: Modifiers::NONE,
                },
                Event::PointerButton {
                    pos: Pos2::new(100., 100.),
                    button: PointerButton::Extra2,
                    pressed: true,
                    modifiers: Modifiers::NONE,
                },
                Event::PointerButton {
                    pos: Pos2::new(1000., 100.),
                    button: PointerButton::Extra2,
                    pressed: false,
                    modifiers: Modifiers::NONE,
                },
            ],
            false,
        );
        assert!(dispatch_frame(&mut input, &ctx, &[], true, SIZE, &DEFAULTS).is_empty());
        assert!(!input.held(Left) && !input.held(Right) && !input.held(Q));
        assert!(input.stop().is_empty());
    }

    #[test]
    fn t37_focus_loss_releases_once_and_rearm_blocks_held_keys() {
        let (ctx, mut input) = armed_context();
        let down = frame(
            &ctx,
            &mut input,
            vec![key_press(Key::Q, true, false)],
            false,
            &[],
        );
        assert_eq!(actions(&down), vec![Action::Down]);
        step_focus(&ctx, false, vec![Event::WindowFocused(false)], false);
        assert!(stop_requested(&ctx));
        let up = input.stop();
        assert_eq!(actions(&up), vec![Action::Up]);
        assert_eq!(up[0].id, down[0].id);
        assert!(input.stop().is_empty());
        step_focus(&ctx, true, vec![Event::WindowFocused(true)], false);
        let blocked = arm_blocked(&ctx);
        assert!(blocked.contains(&Q), "held key must be re-pressed");
        input.arm(blocked);
        let out = frame(
            &ctx,
            &mut input,
            vec![key_repeat(Key::Q, false)],
            false,
            &[],
        );
        assert!(out.is_empty());
        let out = frame(
            &ctx,
            &mut input,
            vec![key_press(Key::Q, false, false)],
            false,
            &[],
        );
        assert!(out.is_empty());
        let out = frame(
            &ctx,
            &mut input,
            vec![key_press(Key::Q, true, false)],
            false,
            &[],
        );
        assert_eq!(actions(&out), vec![Action::Down]);
        let out = frame(
            &ctx,
            &mut input,
            vec![key_press(Key::Q, false, false)],
            false,
            &[],
        );
        assert_eq!(actions(&out), vec![Action::Up]);
        assert!(input.stop().is_empty());
    }

    #[test]
    fn t40_synthetic_takeover_slide_and_stop_zero_contacts() {
        let ctx = egui::Context::default();
        let mut input = Input::default();
        step(&ctx, vec![key_press(Key::Q, true, true)], true);
        assert!(dispatch_frame(&mut input, &ctx, &[true], true, SIZE, &DEFAULTS).is_empty());
        step(&ctx, vec![key_press(Key::Q, false, false)], false);
        assert!(arm_blocked(&ctx).is_empty());
        input.arm([].into());
        let out = frame(
            &ctx,
            &mut input,
            vec![key_press(Key::W, true, false)],
            false,
            &[],
        );
        assert!(out.is_empty());
        assert!(input.held(W));
        let slide = frame(
            &ctx,
            &mut input,
            vec![
                key_press(Key::ArrowRight, true, false),
                key_press(Key::Space, true, false),
                key_press(Key::ArrowLeft, true, false),
            ],
            false,
            &[],
        );
        assert_eq!(actions(&slide), vec![Action::Down, Action::Move]);
        assert!(slide.iter().all(|t| t.id == slide[0].id));
        let back = frame(
            &ctx,
            &mut input,
            vec![
                key_press(Key::ArrowLeft, false, false),
                key_press(Key::ArrowRight, false, false),
                key_press(Key::Space, false, false),
            ],
            false,
            &[],
        );
        assert_eq!(actions(&back), vec![Action::Move, Action::Up]);
        assert!(back.iter().all(|t| t.id == slide[0].id));
        let q = frame(
            &ctx,
            &mut input,
            vec![key_press(Key::Q, true, false)],
            false,
            &[],
        );
        assert_eq!(actions(&q), vec![Action::Down]);
        let alt = frame(&ctx, &mut input, vec![], true, &[true]);
        assert_eq!(actions(&alt), vec![Action::Down]);
        assert_ne!(alt[0].id, q[0].id);
        let releases = input.stop();
        assert_eq!(releases.len(), 2);
        assert!(releases.iter().all(|t| t.action == Action::Up));
        assert!(input.stop().is_empty());
        for b in BUTTONS.into_iter().chain([Bind::Space, Bind::W]) {
            assert!(!input.held(b));
        }
    }

    #[test]
    fn touch_fixture_is_offline_and_separates_clear_from_reset() {
        let path =
            std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("fixtures/m0-touch-test.html");
        let html = std::fs::read_to_string(&path).expect("standalone touch fixture exists");
        for forbidden in [
            "http://",
            "https://",
            "fetch(",
            "XMLHttpRequest",
            "WebSocket",
            "sendBeacon",
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
        ] {
            assert!(
                !html.contains(forbidden),
                "fixture must not contain {forbidden:?}"
            );
        }
        for required in [
            "Content-Security-Policy",
            "default-src 'none'",
            "pointerdown",
            "pointermove",
            "pointerup",
            "pointercancel",
            "touch-action: none",
            "pointerId",
            "seq",
            "清空记录",
            "活动触点",
            "已归零",
        ] {
            assert!(html.contains(required), "fixture must contain {required:?}");
        }
    }
}
