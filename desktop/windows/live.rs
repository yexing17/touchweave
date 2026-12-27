//! Device-capable #36 build. Only the device page can recreate the graphics window.
use super::*;
use std::sync::Mutex;

#[derive(Clone, Copy, PartialEq, Eq, Debug, Default)]
pub enum Mode {
    Stable,
    #[default]
    Immediate,
    Late,
}
impl Mode {
    pub fn parse(args: &[std::ffi::OsString]) -> Result<Self, &'static str> {
        let mut picked = None;
        for (i, arg) in args.iter().enumerate().skip(1) {
            if arg == "--mode" {
                if picked.is_some() {
                    return Err("重复的显示模式");
                }
                picked = Some(match args.get(i + 1).and_then(|v| v.to_str()) {
                    Some("stable") => Self::Stable,
                    Some("immediate") => Self::Immediate,
                    Some("late") => Self::Late,
                    _ => return Err("显示模式仅支持 stable / immediate / late"),
                });
            } else if arg.to_string_lossy().starts_with("--mode=") {
                return Err("请使用 --mode <模式>");
            }
        }
        if picked.is_some() && args.iter().any(|a| a == "--presentation") {
            return Err("请只选择一项显示设置");
        }
        Ok(picked.unwrap_or_default())
    }
    pub fn label(self) -> &'static str {
        match self {
            Self::Stable => "稳定模式",
            Self::Immediate => "低延迟 · Vulkan",
            Self::Late => "延后取帧 · DX12",
        }
    }
    pub fn presentation(self) -> diag::Presentation {
        match self {
            Self::Stable | Self::Immediate => diag::Presentation::Vulkan2,
            Self::Late => diag::Presentation::Dx12_2,
        }
    }
    pub fn configure(self, config: &mut egui_wgpu::WgpuConfiguration) {
        use egui_wgpu::{wgpu, WgpuSetup};
        configure_presentation(config, self.presentation());
        if self == Self::Immediate {
            config.present_mode = wgpu::PresentMode::Immediate;
            let WgpuSetup::CreateNew(setup) = &mut config.wgpu_setup else {
                unreachable!()
            };
            setup.native_adapter_selector = Some(Arc::new(|adapters, surface| {
                let surface = surface.ok_or("无法检查当前窗口的同步模式")?;
                adapters
                    .iter()
                    .filter(|a| a.is_surface_supported(surface))
                    .max_by_key(|a| match a.get_info().device_type {
                        wgpu::DeviceType::DiscreteGpu => 3,
                        wgpu::DeviceType::IntegratedGpu => 2,
                        _ => 1,
                    })
                    .filter(|a| {
                        surface
                            .get_capabilities(a)
                            .present_modes
                            .contains(&wgpu::PresentMode::Immediate)
                    })
                    .cloned()
                    .ok_or_else(|| "当前显卡或窗口不支持 Vulkan Immediate".to_string())
            }));
        }
        egui_wgpu::set_late_acquire(self == Self::Late);
    }
}

#[derive(Clone)]
pub struct Settings {
    pub mode: Mode,
    pub offline: bool,
    pub layout: [[f32; 2]; 8],
    pub owner: Option<Target>,
    pub usb: VideoBitrate,
    pub wifi: VideoBitrate,
    pub size: VideoResolution,
    pub label: String,
    pub show_keys: bool,
    pub generation: u64,
    pub warning: bool,
}
impl Settings {
    pub fn initial(mode: Mode, offline: bool) -> Self {
        Self {
            mode,
            offline,
            layout: DEFAULTS,
            owner: None,
            usb: VideoBitrate::DEFAULT_USB,
            wifi: VideoBitrate::DEFAULT_WIFI,
            size: VideoResolution::Native,
            label: "我的键位".into(),
            show_keys: true,
            generation: 0,
            warning: false,
        }
    }
}
pub type Restart = Arc<Mutex<Option<Settings>>>;

impl Desktop {
    pub fn settle_mode_change(&mut self, ctx: &egui::Context) {
        // Keep the error visible even when Back closes the preview before the
        // control thread reports a release failure. Do not discard it on restart.
        self.draining.retain(|watch| {
            if !watch.fully_finished() {
                return true;
            }
            if let Some(error) = watch.error() {
                self.switch.record_residual(error);
            }
            false
        });
        if !self.draining.is_empty() {
            ctx.request_repaint_after(Duration::from_millis(40));
        }
    }
    pub fn mode_selector(&mut self, ui: &mut egui::Ui) -> bool {
        let ctx = ui.ctx().clone();
        let selectable = self.session.is_none()
            && self.target.is_none()
            && !self.switch.is_switching()
            && self.switch_cleanup.is_none()
            && !self.switch.residual_blocked()
            && !self.input.armed()
            && self.draining.is_empty();
        let mut next = None;
        ui.add_space(10.);
        egui::Frame::new()
            .fill(Color32::WHITE)
            .stroke(Stroke::new(1_f32, Color32::from_rgb(217, 227, 239)))
            .corner_radius(10.)
            .inner_margin(12)
            .show(ui, |ui| {
                ui.set_min_width(ui.available_width());
                ui.horizontal_wrapped(|ui| {
                    ui.strong("显示模式");
                    for mode in [Mode::Immediate, Mode::Stable, Mode::Late] {
                        let active = mode == self.mode;
                        let mut button = Button::new(
                            RichText::new(mode.label())
                                .color(if active { Color32::WHITE } else { INK })
                                .strong(),
                        )
                        .min_size(vec2(116., 30.));
                        if active {
                            button = button.fill(BLUE);
                        }
                        if ui.add_enabled(selectable, button).clicked() && !active {
                            next = Some(mode);
                        }
                    }
                });
                ui.add_space(4.);
                if self.mode_warning {
                    ui.colored_label(
                        Color32::DARK_RED,
                        "实验模式初始化失败，已恢复稳定模式。请检查显卡与驱动支持。",
                    );
                } else if !selectable {
                    ui.label("请等连接收尾并处理触点警告，再切换显示模式。");
                } else {
                    ui.label(
                        RichText::new(match self.mode {
                            Mode::Stable => "自动垂直同步。切换模式会重开窗口，请重新选机。",
                            Mode::Immediate => {
                                "Immediate 减少同步等待，可能撕裂。若画面异常，请切回稳定模式。"
                            }
                            Mode::Late => {
                                "等待 DX12 交换链就绪后，再选取最新画面。切换后需重新选机。"
                            }
                        })
                        .size(13.)
                        .color(MUTED),
                    );
                }
            });
        if let Some(mode) = next {
            if !ctx.input(|i| i.focused && !i.viewport().minimized.unwrap_or(false)) {
                return false;
            }
            self.stop();
            let settings = Settings {
                mode,
                offline: self.offline,
                owner: self
                    .retained_layout
                    .as_ref()
                    .map(|(owner, _)| owner.clone()),
                layout: self
                    .retained_layout
                    .as_ref()
                    .map(|(_, layout)| *layout)
                    .unwrap_or(DEFAULTS),
                usb: self.usb_bitrate,
                wifi: self.wifi_bitrate,
                size: self.resolution,
                label: self.label.clone(),
                show_keys: self.show_keys,
                generation: self.diag_generation,
                warning: false,
            };
            *self.restart.lock().unwrap() = Some(settings);
            ctx.send_viewport_cmd(egui::ViewportCommand::Close);
            return true;
        }
        false
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn parse(values: &[&str]) -> Result<Mode, &'static str> {
        Mode::parse(
            &values
                .iter()
                .map(std::ffi::OsString::from)
                .collect::<Vec<_>>(),
        )
    }
    #[test]
    fn strict_mode_whitelist_and_default() {
        assert_eq!(parse(&["app"]), Ok(Mode::Immediate));
        assert_eq!(parse(&["app", "--mode", "stable"]), Ok(Mode::Stable));
        let initial = Settings::initial(Mode::default(), false);
        assert_eq!(initial.usb, VideoBitrate::Mbps24);
        assert_eq!(initial.wifi, VideoBitrate::DEFAULT_WIFI);
        assert_eq!(initial.size, VideoResolution::Native);
        assert_eq!(parse(&["app", "--mode", "late"]), Ok(Mode::Late));
        assert_eq!(parse(&["app", "--mode", "immediate"]), Ok(Mode::Immediate));
        for args in [
            &["app", "--mode"][..],
            &["app", "--mode", "dx12"],
            &["app", "--mode=late"],
            &["app", "--mode", "stable", "--mode", "late"],
            &["app", "--presentation", "vulkan-1", "--mode", "late"],
        ] {
            assert!(parse(args).is_err());
        }
    }
}
