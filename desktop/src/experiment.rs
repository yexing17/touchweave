//! Allow-listed experiment configurations and the shared safe switch controller.
//!
//! Every setting is a typed, enumerated choice. There is no way to pass an
//! arbitrary command, codec parameter, or device argument through this module;
//! future experiment axes must be added as typed fields with explicit checks.

use crate::adb::{VideoBitrate, VideoResolution};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ExperimentPreset {
    Baseline,
    SafeNoOp,
}
impl ExperimentPreset {
    pub const fn label(self) -> &'static str {
        match self {
            Self::Baseline => "稳定基线",
            Self::SafeNoOp => "安全无操作测试",
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct ExperimentConfig {
    pub preset: ExperimentPreset,
    pub resolution: VideoResolution,
    pub usb_bitrate: VideoBitrate,
    pub wifi_bitrate: VideoBitrate,
}
impl Default for ExperimentConfig {
    fn default() -> Self {
        Self {
            preset: ExperimentPreset::Baseline,
            resolution: VideoResolution::DEFAULT,
            usb_bitrate: VideoBitrate::DEFAULT_USB,
            wifi_bitrate: VideoBitrate::DEFAULT_WIFI,
        }
    }
}
impl ExperimentConfig {
    pub fn summary(&self) -> String {
        format!(
            "{} · {} · USB {} / 无线 {} Mbps",
            self.preset.label(),
            self.resolution.label(),
            self.usb_bitrate.mbps(),
            self.wifi_bitrate.mbps()
        )
    }
    pub const fn plan(self, link: Link) -> SessionPlan {
        SessionPlan {
            bitrate: match link {
                Link::Demo => VideoBitrate::Mbps8,
                Link::Usb => self.usb_bitrate,
                Link::Wireless => self.wifi_bitrate,
            },
            resolution: self.resolution,
        }
    }
    pub fn validate(self, caps: Capabilities) -> Result<(), SwitchError> {
        if self.resolution == VideoResolution::LongEdge1600 && !caps.resolution_1600 {
            return Err(SwitchError::Unsupported("长边 ≤1600 在当前目标不可用"));
        }
        if self.preset == ExperimentPreset::SafeNoOp && !caps.safe_noop {
            return Err(SwitchError::Unsupported(
                "安全无操作测试预设在当前目标不可用",
            ));
        }
        Ok(())
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Link {
    Demo,
    Usb,
    Wireless,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct SessionPlan {
    pub bitrate: VideoBitrate,
    pub resolution: VideoResolution,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Capabilities {
    pub resolution_1600: bool,
    pub safe_noop: bool,
}
impl Capabilities {
    pub const CURRENT: Self = Self {
        resolution_1600: true,
        safe_noop: true,
    };
}
impl Default for Capabilities {
    fn default() -> Self {
        Self::CURRENT
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum SwitchError {
    Busy,
    ConnectionLost,
    ResidualCheck,
    Unsupported(&'static str),
}
impl SwitchError {
    pub const fn message(self) -> &'static str {
        match self {
            Self::Busy => "正在收尾上一次切换，请稍候",
            Self::ConnectionLost => "连接已断开，无法确认触点释放，请检查残留并返回重选",
            Self::ResidualCheck => "存在未确认的手机残留触点检查，请先确认后再重新选择或重开",
            Self::Unsupported(reason) => reason,
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ReleaseHealth {
    Trusted,
    ConnectionLost,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Phase {
    Stable,
    Releasing {
        token: u64,
        candidate: ExperimentConfig,
    },
    Opening {
        token: u64,
        candidate: ExperimentConfig,
    },
    Fallback {
        token: u64,
        reason: String,
    },
}
impl Phase {
    pub fn token(&self) -> Option<u64> {
        match self {
            Self::Stable => None,
            Self::Releasing { token, .. }
            | Self::Opening { token, .. }
            | Self::Fallback { token, .. } => Some(*token),
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum RequestOutcome {
    Started { token: u64 },
    Rejected(SwitchError),
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum SettleOutcome {
    Start {
        token: u64,
        config: ExperimentConfig,
    },
    Ignored,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum ReadyOutcome {
    Candidate {
        active: ExperimentConfig,
        stable: ExperimentConfig,
    },
    Fallback {
        active: ExperimentConfig,
        stable: ExperimentConfig,
        reason: String,
    },
    Ignored,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum FailureOutcome {
    Fallback {
        token: u64,
        config: ExperimentConfig,
        reason: String,
    },
    Final {
        active: ExperimentConfig,
        error: String,
    },
    Ignored,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum CancelOutcome {
    Fallback {
        token: u64,
        config: ExperimentConfig,
        reason: String,
    },
    Ignored,
}

/// The shared switch state machine. The caller stops input and closes the old
/// session before `release_settled`, waits for that session's background end,
/// then starts the returned config as a fresh read-only preview.
pub struct SwitchController {
    stable: ExperimentConfig,
    active: ExperimentConfig,
    phase: Phase,
    next_token: u64,
    residual_release_warning: Option<String>,
}
impl SwitchController {
    pub fn new(initial: ExperimentConfig) -> Self {
        Self {
            stable: initial,
            active: initial,
            phase: Phase::Stable,
            next_token: 0,
            residual_release_warning: None,
        }
    }
    pub fn stable(&self) -> ExperimentConfig {
        self.stable
    }
    pub fn active(&self) -> ExperimentConfig {
        self.active
    }
    pub fn phase(&self) -> &Phase {
        &self.phase
    }
    pub fn is_switching(&self) -> bool {
        !matches!(self.phase, Phase::Stable)
    }
    pub fn residual_warning(&self) -> Option<&str> {
        self.residual_release_warning.as_deref()
    }
    pub fn residual_blocked(&self) -> bool {
        self.residual_release_warning.is_some()
    }
    pub fn record_residual(&mut self, error: String) {
        self.residual_release_warning = Some(error);
    }
    pub fn acknowledge_residual(&mut self) {
        self.residual_release_warning = None;
    }
    pub fn establish(&mut self, config: ExperimentConfig) {
        self.next_token = self.next_token.saturating_add(1);
        self.stable = config;
        self.active = config;
        self.phase = Phase::Stable;
    }
    pub fn abort(&mut self) {
        self.next_token = self.next_token.saturating_add(1);
        self.phase = Phase::Stable;
    }
    pub fn request(
        &mut self,
        candidate: ExperimentConfig,
        caps: Capabilities,
        health: ReleaseHealth,
    ) -> RequestOutcome {
        if self.residual_blocked() {
            return RequestOutcome::Rejected(SwitchError::ResidualCheck);
        }
        if self.phase != Phase::Stable {
            return RequestOutcome::Rejected(SwitchError::Busy);
        }
        if health == ReleaseHealth::ConnectionLost {
            return RequestOutcome::Rejected(SwitchError::ConnectionLost);
        }
        if let Err(error) = candidate.validate(caps) {
            return RequestOutcome::Rejected(error);
        }
        self.next_token = self.next_token.saturating_add(1);
        let token = self.next_token;
        self.phase = Phase::Releasing { token, candidate };
        RequestOutcome::Started { token }
    }
    pub fn release_settled(&mut self, token: u64) -> SettleOutcome {
        let Phase::Releasing {
            token: current,
            candidate,
        } = self.phase
        else {
            return SettleOutcome::Ignored;
        };
        if current != token {
            return SettleOutcome::Ignored;
        }
        self.phase = Phase::Opening { token, candidate };
        SettleOutcome::Start {
            token,
            config: candidate,
        }
    }
    pub fn ready(&mut self, token: u64) -> ReadyOutcome {
        match &self.phase {
            Phase::Opening {
                token: current,
                candidate,
            } if *current == token => {
                let active = *candidate;
                let stable = self.stable;
                self.active = active;
                self.phase = Phase::Stable;
                ReadyOutcome::Candidate { active, stable }
            }
            Phase::Fallback {
                token: current,
                reason,
            } if *current == token => {
                let reason = reason.clone();
                let stable = self.stable;
                self.active = stable;
                self.phase = Phase::Stable;
                ReadyOutcome::Fallback {
                    active: stable,
                    stable,
                    reason,
                }
            }
            _ => ReadyOutcome::Ignored,
        }
    }
    pub fn failed(&mut self, token: u64, error: String) -> FailureOutcome {
        match self.phase.clone() {
            Phase::Releasing { token: current, .. } if current == token => {
                self.next_token = self.next_token.saturating_add(1);
                self.active = self.stable;
                self.phase = Phase::Stable;
                self.residual_release_warning = Some(error.clone());
                FailureOutcome::Final {
                    active: self.stable,
                    error,
                }
            }
            Phase::Opening { token: current, .. } if current == token => {
                self.next_token = self.next_token.saturating_add(1);
                let token = self.next_token;
                let reason = error.clone();
                self.phase = Phase::Fallback {
                    token,
                    reason: error,
                };
                FailureOutcome::Fallback {
                    token,
                    config: self.stable,
                    reason,
                }
            }
            Phase::Fallback {
                token: current,
                reason,
            } if current == token => {
                let combined = format!("{reason}；回退也失败：{error}");
                self.next_token = self.next_token.saturating_add(1);
                self.active = self.stable;
                self.phase = Phase::Stable;
                self.residual_release_warning = Some(combined.clone());
                FailureOutcome::Final {
                    active: self.stable,
                    error: combined,
                }
            }
            _ => FailureOutcome::Ignored,
        }
    }
    pub fn cancel(&mut self, token: u64) -> CancelOutcome {
        match self.phase.clone() {
            Phase::Releasing { token: current, .. } | Phase::Opening { token: current, .. }
                if current == token =>
            {
                self.next_token = self.next_token.saturating_add(1);
                let token = self.next_token;
                let reason = "切换已取消".to_owned();
                self.phase = Phase::Fallback {
                    token,
                    reason: reason.clone(),
                };
                CancelOutcome::Fallback {
                    token,
                    config: self.stable,
                    reason,
                }
            }
            _ => CancelOutcome::Ignored,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::adb::{VideoBitrate, VideoResolution};
    use crate::input::{Button as Bind, Input, DEFAULTS};
    use crate::protocol::{Action, Touch};
    use crate::session::{test_support, Session};
    use std::{
        io::Read,
        net::{TcpListener, TcpStream},
        thread,
        time::{Duration, Instant},
    };

    fn sockets() -> (TcpStream, TcpStream) {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let peer = TcpStream::connect(listener.local_addr().unwrap()).unwrap();
        peer.set_read_timeout(Some(Duration::from_secs(2))).unwrap();
        (listener.accept().unwrap().0, peer)
    }
    fn wait_frame(session: &Session) {
        let deadline = Instant::now() + Duration::from_secs(2);
        loop {
            let (_, frame, count, error) = session.snapshot();
            if count > 0 && frame.is_some() {
                return;
            }
            assert!(error.is_none(), "unexpected session error: {error:?}");
            assert!(Instant::now() < deadline, "first frame not published");
            thread::sleep(Duration::from_millis(2));
        }
    }
    fn wait_until(mut done: impl FnMut() -> bool, what: &str) {
        let deadline = Instant::now() + Duration::from_secs(2);
        while !done() {
            assert!(Instant::now() < deadline, "timed out waiting for {what}");
            thread::sleep(Duration::from_millis(2));
        }
    }
    fn packet(bytes: &[u8]) -> Touch {
        assert!(bytes.len() == 32);
        let action = match bytes[1] {
            0 => Action::Down,
            1 => Action::Up,
            2 => Action::Move,
            other => panic!("unknown action {other}"),
        };
        Touch {
            id: u64::from_be_bytes(bytes[2..10].try_into().unwrap()),
            action,
            xy: [
                u32::from_be_bytes(bytes[10..14].try_into().unwrap()),
                u32::from_be_bytes(bytes[14..18].try_into().unwrap()),
            ],
            size: [
                u16::from_be_bytes(bytes[18..20].try_into().unwrap()) as u32,
                u16::from_be_bytes(bytes[20..22].try_into().unwrap()) as u32,
            ],
        }
    }
    fn read_exact_bytes(peer: &mut TcpStream, len: usize) -> Vec<u8> {
        let mut bytes = vec![0u8; len];
        peer.read_exact(&mut bytes).unwrap();
        bytes
    }

    #[test]
    fn default_config_is_native_usb24_wifi8() {
        let cfg = ExperimentConfig::default();
        assert_eq!(cfg.preset, ExperimentPreset::Baseline);
        assert_eq!(cfg.resolution, VideoResolution::Native);
        assert_eq!(cfg.usb_bitrate, VideoBitrate::Mbps24);
        assert_eq!(cfg.wifi_bitrate, VideoBitrate::Mbps8);
        assert_eq!(
            cfg.plan(Link::Usb),
            SessionPlan {
                bitrate: VideoBitrate::Mbps24,
                resolution: VideoResolution::Native,
            }
        );
        assert_eq!(
            cfg.plan(Link::Wireless),
            SessionPlan {
                bitrate: VideoBitrate::Mbps8,
                resolution: VideoResolution::Native,
            }
        );
        assert_eq!(
            cfg.plan(Link::Demo),
            SessionPlan {
                bitrate: VideoBitrate::Mbps8,
                resolution: VideoResolution::Native,
            }
        );
    }

    #[test]
    fn long_edge_1600_is_explicit_and_safe_noop_preset_adds_no_parameters() {
        let base = ExperimentConfig::default();
        let mut wide = base;
        wide.resolution = VideoResolution::LongEdge1600;
        assert_eq!(wide.plan(Link::Usb).bitrate, VideoBitrate::Mbps24);
        assert_eq!(wide.plan(Link::Usb).resolution.max_size(), 1600);
        let noop = ExperimentConfig {
            preset: ExperimentPreset::SafeNoOp,
            ..base
        };
        assert_ne!(noop, base);
        assert_eq!(noop.plan(Link::Usb), base.plan(Link::Usb));
        assert_eq!(noop.plan(Link::Wireless), base.plan(Link::Wireless));
        assert_eq!(noop.plan(Link::Demo), base.plan(Link::Demo));
    }

    #[test]
    fn unsupported_experiment_config_is_rejected_with_a_static_reason() {
        let cfg = ExperimentConfig {
            resolution: VideoResolution::LongEdge1600,
            ..ExperimentConfig::default()
        };
        let caps = Capabilities {
            resolution_1600: false,
            safe_noop: true,
        };
        assert_eq!(
            cfg.validate(caps),
            Err(SwitchError::Unsupported("长边 ≤1600 在当前目标不可用"))
        );
        let noop = ExperimentConfig {
            preset: ExperimentPreset::SafeNoOp,
            ..ExperimentConfig::default()
        };
        let caps = Capabilities {
            resolution_1600: true,
            safe_noop: false,
        };
        assert_eq!(
            noop.validate(caps),
            Err(SwitchError::Unsupported(
                "安全无操作测试预设在当前目标不可用"
            ))
        );
        assert!(ExperimentConfig::default()
            .validate(Capabilities::default())
            .is_ok());
    }

    fn candidate() -> ExperimentConfig {
        ExperimentConfig {
            preset: ExperimentPreset::SafeNoOp,
            resolution: VideoResolution::LongEdge1600,
            ..ExperimentConfig::default()
        }
    }

    #[test]
    fn switch_requires_release_then_reopen_and_keeps_stable_config() {
        let initial = ExperimentConfig::default();
        let mut controller = SwitchController::new(initial);
        let next = candidate();
        assert_eq!(
            controller.request(next, Capabilities::default(), ReleaseHealth::Trusted),
            RequestOutcome::Started { token: 1 }
        );
        assert!(controller.is_switching());
        assert_eq!(
            controller.request(initial, Capabilities::default(), ReleaseHealth::Trusted),
            RequestOutcome::Rejected(SwitchError::Busy)
        );
        assert_eq!(controller.active(), initial);
        assert_eq!(controller.stable(), initial);
        assert_eq!(
            controller.release_settled(1),
            SettleOutcome::Start {
                token: 1,
                config: next
            }
        );
        assert_eq!(
            controller.phase(),
            &Phase::Opening {
                token: 1,
                candidate: next
            }
        );
        assert_eq!(
            controller.ready(1),
            ReadyOutcome::Candidate {
                active: next,
                stable: initial
            }
        );
        assert!(!controller.is_switching());
        assert_eq!(controller.active(), next);
        assert_eq!(controller.stable(), initial);
        assert_eq!(
            controller.request(initial, Capabilities::default(), ReleaseHealth::Trusted),
            RequestOutcome::Started { token: 2 }
        );
    }

    #[test]
    fn unsupported_or_lost_connection_never_enters_switch() {
        let initial = ExperimentConfig::default();
        let mut controller = SwitchController::new(initial);
        let wide = ExperimentConfig {
            resolution: VideoResolution::LongEdge1600,
            ..initial
        };
        let caps = Capabilities {
            resolution_1600: false,
            ..Capabilities::default()
        };
        assert_eq!(
            controller.request(wide, caps, ReleaseHealth::Trusted),
            RequestOutcome::Rejected(SwitchError::Unsupported("长边 ≤1600 在当前目标不可用"))
        );
        assert_eq!(
            controller.request(
                initial,
                Capabilities::default(),
                ReleaseHealth::ConnectionLost
            ),
            RequestOutcome::Rejected(SwitchError::ConnectionLost)
        );
        assert_eq!(controller.phase(), &Phase::Stable);
        assert_eq!(controller.active(), initial);
        assert_eq!(controller.stable(), initial);
    }

    #[test]
    fn startup_failure_and_failed_fallback_return_to_stable_then_stop() {
        let initial = ExperimentConfig::default();
        let next = candidate();
        let mut controller = SwitchController::new(initial);
        assert_eq!(
            controller.request(next, Capabilities::default(), ReleaseHealth::Trusted),
            RequestOutcome::Started { token: 1 }
        );
        assert_eq!(
            controller.release_settled(1),
            SettleOutcome::Start {
                token: 1,
                config: next
            }
        );
        assert_eq!(
            controller.failed(1, "模拟启动失败".into()),
            FailureOutcome::Fallback {
                token: 2,
                config: initial,
                reason: "模拟启动失败".into(),
            }
        );
        assert_eq!(
            controller.phase(),
            &Phase::Fallback {
                token: 2,
                reason: "模拟启动失败".into()
            }
        );
        assert_eq!(controller.active(), initial);
        assert_eq!(
            controller.ready(2),
            ReadyOutcome::Fallback {
                active: initial,
                stable: initial,
                reason: "模拟启动失败".into(),
            }
        );
        assert_eq!(controller.phase(), &Phase::Stable);

        assert_eq!(
            controller.request(next, Capabilities::default(), ReleaseHealth::Trusted),
            RequestOutcome::Started { token: 3 }
        );
        assert!(matches!(
            controller.release_settled(3),
            SettleOutcome::Start { token: 3, .. }
        ));
        assert_eq!(
            controller.failed(3, "候选失败".into()),
            FailureOutcome::Fallback {
                token: 4,
                config: initial,
                reason: "候选失败".into(),
            }
        );
        match controller.failed(4, "回退失败".into()) {
            FailureOutcome::Final { active, error } => {
                assert_eq!(active, initial);
                assert!(error.contains("候选失败"));
                assert!(error.contains("回退失败"));
            }
            other => panic!("unexpected outcome: {other:?}"),
        }
        assert_eq!(controller.phase(), &Phase::Stable);
        assert_eq!(controller.active(), initial);
        assert_eq!(controller.stable(), initial);
    }

    #[test]
    fn cancel_during_release_or_candidate_open_falls_back_to_stable() {
        let initial = ExperimentConfig::default();
        let next = candidate();
        let mut controller = SwitchController::new(initial);
        assert_eq!(
            controller.request(next, Capabilities::default(), ReleaseHealth::Trusted),
            RequestOutcome::Started { token: 1 }
        );
        assert_eq!(
            controller.cancel(1),
            CancelOutcome::Fallback {
                token: 2,
                config: initial,
                reason: "切换已取消".into(),
            }
        );
        assert_eq!(
            controller.release_settled(1),
            SettleOutcome::Ignored,
            "cancelled release callback must not start the candidate"
        );
        assert_eq!(
            controller.ready(2),
            ReadyOutcome::Fallback {
                active: initial,
                stable: initial,
                reason: "切换已取消".into(),
            }
        );

        assert_eq!(
            controller.request(next, Capabilities::default(), ReleaseHealth::Trusted),
            RequestOutcome::Started { token: 3 }
        );
        assert!(matches!(
            controller.release_settled(3),
            SettleOutcome::Start { token: 3, .. }
        ));
        assert_eq!(
            controller.cancel(3),
            CancelOutcome::Fallback {
                token: 4,
                config: initial,
                reason: "切换已取消".into(),
            }
        );
        assert_eq!(
            controller.ready(3),
            ReadyOutcome::Ignored,
            "cancelled candidate callback must not become active"
        );
        assert!(matches!(
            controller.ready(4),
            ReadyOutcome::Fallback { active, .. } if active == initial
        ));

        assert_eq!(
            controller.request(next, Capabilities::default(), ReleaseHealth::Trusted),
            RequestOutcome::Started { token: 5 }
        );
        assert!(matches!(
            controller.release_settled(5),
            SettleOutcome::Start { token: 5, .. }
        ));
        let fallback_token = match controller.failed(5, "候选失败".into()) {
            FailureOutcome::Fallback { token, .. } => token,
            other => panic!("unexpected outcome: {other:?}"),
        };
        assert_eq!(
            controller.cancel(fallback_token),
            CancelOutcome::Ignored,
            "restoring the stable config is not itself cancellable"
        );
        assert_eq!(
            controller.phase(),
            &Phase::Fallback {
                token: fallback_token,
                reason: "候选失败".into()
            }
        );
    }

    #[test]
    fn stale_tokens_and_aborts_are_ignored_after_new_attempts() {
        let initial = ExperimentConfig::default();
        let next = candidate();
        let mut controller = SwitchController::new(initial);
        assert_eq!(
            controller.request(next, Capabilities::default(), ReleaseHealth::Trusted),
            RequestOutcome::Started { token: 1 }
        );
        assert!(matches!(
            controller.release_settled(1),
            SettleOutcome::Start { token: 1, .. }
        ));
        let fallback_token = match controller.failed(1, "候选失败".into()) {
            FailureOutcome::Fallback { token, .. } => token,
            other => panic!("unexpected outcome: {other:?}"),
        };
        assert_eq!(controller.ready(1), ReadyOutcome::Ignored);
        assert_eq!(controller.cancel(1), CancelOutcome::Ignored);
        assert_eq!(controller.release_settled(1), SettleOutcome::Ignored);
        assert_eq!(
            controller.failed(1, "迟到回调".into()),
            FailureOutcome::Ignored
        );
        assert_eq!(
            controller.phase(),
            &Phase::Fallback {
                token: fallback_token,
                reason: "候选失败".into()
            }
        );
        assert!(matches!(
            controller.ready(fallback_token),
            ReadyOutcome::Fallback { .. }
        ));

        assert_eq!(
            controller.request(next, Capabilities::default(), ReleaseHealth::Trusted),
            RequestOutcome::Started { token: 3 }
        );
        let established = ExperimentConfig {
            resolution: VideoResolution::LongEdge1600,
            ..initial
        };
        controller.establish(established);
        assert_eq!(controller.active(), established);
        assert_eq!(controller.stable(), established);
        assert_eq!(controller.phase(), &Phase::Stable);
        assert_eq!(controller.ready(3), ReadyOutcome::Ignored);
        assert_eq!(controller.cancel(3), CancelOutcome::Ignored);
        assert_eq!(controller.release_settled(3), SettleOutcome::Ignored);
        assert_eq!(
            controller.failed(3, "旧会话迟到错误".into()),
            FailureOutcome::Ignored
        );

        let token = match controller.request(next, Capabilities::default(), ReleaseHealth::Trusted)
        {
            RequestOutcome::Started { token } => token,
            other => panic!("unexpected outcome: {other:?}"),
        };
        assert!(token > 3, "tokens never repeat across aborted attempts");
        controller.abort();
        assert_eq!(controller.phase(), &Phase::Stable);
        assert_eq!(controller.ready(token), ReadyOutcome::Ignored);
        assert_eq!(controller.release_settled(token), SettleOutcome::Ignored);
        assert_eq!(controller.cancel(token), CancelOutcome::Ignored);
        assert_eq!(
            controller.failed(token, "旧的释放失败".into()),
            FailureOutcome::Ignored
        );
    }

    #[test]
    fn switch_while_held_releases_owned_contacts_once_and_new_peer_stays_silent() {
        let initial = ExperimentConfig::default();
        let next = candidate();
        let mut layout = DEFAULTS;
        layout[0] = [0.25, 0.75];
        layout[2] = [0.8, 0.75];
        let old_size = [2400, 1080];
        let (video, _video_source) = sockets();
        let (control, mut old_peer) = sockets();
        let old = test_support::launch_loopback(video, control);
        wait_frame(&old);
        let mut input = Input::default();
        input.arm(Default::default());
        let mut touches = Vec::new();
        touches.extend(input.change(Bind::Left, true, old_size, &layout));
        touches.extend(input.change(Bind::Q, true, old_size, &layout));
        assert!(input
            .change(Bind::Space, true, old_size, &layout)
            .is_empty());
        touches.extend(input.change(Bind::Right, true, old_size, &layout));
        touches.extend(input.change(Bind::Alt, true, old_size, &layout));
        assert_eq!(touches.len(), 4);
        let mut latest = std::collections::HashMap::new();
        for touch in &touches {
            latest.insert(touch.id, *touch);
            old.send(0, *touch);
        }
        let sent = read_exact_bytes(&mut old_peer, touches.len() * 32);
        for (chunk, touch) in sent.chunks(32).zip(&touches) {
            assert_eq!(chunk, touch.wire());
        }
        assert_eq!(latest.len(), 3, "slide keeps one steer contact id");

        let mut controller = SwitchController::new(initial);
        let token = match controller.request(next, Capabilities::default(), ReleaseHealth::Trusted)
        {
            RequestOutcome::Started { token } => token,
            other => panic!("unexpected outcome: {other:?}"),
        };
        assert!(input.stop().len() == 3, "local input clears active entries");
        assert!(!input.armed());
        assert!(input.stop().is_empty(), "stop is idempotent");
        old.stop();
        let watch = old.watch();
        let returned = Instant::now();
        drop(old);
        assert!(returned.elapsed() < Duration::from_millis(80));
        let mut tail = Vec::new();
        old_peer.read_to_end(&mut tail).unwrap();
        assert_eq!(tail.len(), latest.len() * 32);
        let mut released = std::collections::HashMap::new();
        for chunk in tail.chunks(32) {
            let touch = packet(chunk);
            assert_eq!(touch.action, Action::Up);
            assert!(released.insert(touch.id, touch).is_none(), "duplicate Up");
        }
        assert_eq!(released.len(), latest.len());
        for (id, last) in &latest {
            let up = released[id];
            assert_eq!(up.xy, last.xy, "Up uses latest owned position");
            assert_eq!(up.size, last.size);
        }
        wait_until(|| watch.fully_finished(), "old session cleanup");
        assert!(watch.error().is_none());
        assert_eq!(
            controller.release_settled(token),
            SettleOutcome::Start {
                token,
                config: next
            }
        );

        let (video2, _video_source2) = sockets();
        let (control2, mut new_peer) = sockets();
        let fresh_session = test_support::launch_loopback(video2, control2);
        wait_frame(&fresh_session);
        assert_eq!(
            controller.ready(token),
            ReadyOutcome::Candidate {
                active: next,
                stable: initial
            }
        );
        new_peer
            .set_read_timeout(Some(Duration::from_millis(150)))
            .unwrap();
        let mut probe = [0u8; 32];
        let received = match new_peer.read(&mut probe) {
            Ok(n) => n,
            Err(e)
                if matches!(
                    e.kind(),
                    std::io::ErrorKind::WouldBlock | std::io::ErrorKind::TimedOut
                ) =>
            {
                0
            }
            Err(e) => panic!("new peer read failed: {e}"),
        };
        assert_eq!(received, 0, "new session must stay silent in preview");

        // Held physical keys stay blocked after takeover; a fresh action works
        // with the preserved calibration against the actual stream size.
        let mut fresh_input = Input::default();
        fresh_input.arm([Bind::Left, Bind::Q, Bind::Alt].into());
        let new_size = [1600, 720];
        for bind in [Bind::Left, Bind::Q, Bind::Alt] {
            assert!(fresh_input.change(bind, true, new_size, &layout).is_empty());
        }
        assert!(fresh_input
            .change(Bind::Q, false, new_size, &layout)
            .is_empty());
        let fresh = fresh_input.change(Bind::Q, true, new_size, &layout);
        assert_eq!(fresh.len(), 1);
        let fresh = fresh[0];
        assert_eq!(fresh.action, Action::Down);
        assert_eq!(fresh.size, new_size);
        assert_eq!(
            fresh.xy,
            [
                (layout[2][0] * (new_size[0] - 1) as f32).round() as u32,
                (layout[2][1] * (new_size[1] - 1) as f32).round() as u32,
            ]
        );
        fresh_session.send(0, fresh);
        new_peer
            .set_read_timeout(Some(Duration::from_secs(2)))
            .unwrap();
        let got = read_exact_bytes(&mut new_peer, 32);
        assert_eq!(got, fresh.wire());
        let up = fresh_input.change(Bind::Q, false, new_size, &layout);
        assert_eq!(up.len(), 1);
        fresh_session.send(0, up[0]);
        let got = read_exact_bytes(&mut new_peer, 32);
        assert_eq!(got, up[0].wire());
        let watch = fresh_session.watch();
        drop(fresh_session);
        wait_until(|| watch.fully_finished(), "new session cleanup");
    }

    #[test]
    fn startup_failure_reopens_stable_config_as_silent_preview() {
        let initial = ExperimentConfig::default();
        let next = candidate();
        let mut controller = SwitchController::new(initial);
        let token = match controller.request(next, Capabilities::default(), ReleaseHealth::Trusted)
        {
            RequestOutcome::Started { token } => token,
            other => panic!("unexpected outcome: {other:?}"),
        };
        let failed = test_support::launch_failed("模拟编码启动失败");
        wait_until(
            || failed.snapshot().3.is_some(),
            "candidate startup failure",
        );
        let (_, _, count, error) = failed.snapshot();
        assert_eq!(count, 0);
        let error = error.expect("startup error must be visible");
        assert_eq!(
            controller.release_settled(token),
            SettleOutcome::Start {
                token,
                config: next
            }
        );
        let fallback_token = match controller.failed(token, error) {
            FailureOutcome::Fallback {
                token,
                config,
                reason,
            } => {
                assert_eq!(config, initial, "stable config is preserved");
                assert_eq!(reason, "模拟编码启动失败");
                token
            }
            other => panic!("unexpected outcome: {other:?}"),
        };
        let watch = failed.watch();
        drop(failed);
        wait_until(|| watch.fully_finished(), "failed candidate cleanup");

        let (video, _video_source) = sockets();
        let (control, mut fallback_peer) = sockets();
        let stable = test_support::launch_loopback(video, control);
        wait_frame(&stable);
        assert_eq!(
            controller.ready(fallback_token),
            ReadyOutcome::Fallback {
                active: initial,
                stable: initial,
                reason: "模拟编码启动失败".into(),
            }
        );
        fallback_peer
            .set_read_timeout(Some(Duration::from_millis(150)))
            .unwrap();
        let mut probe = [0u8; 32];
        let received = match fallback_peer.read(&mut probe) {
            Ok(n) => n,
            Err(e)
                if matches!(
                    e.kind(),
                    std::io::ErrorKind::WouldBlock | std::io::ErrorKind::TimedOut
                ) =>
            {
                0
            }
            Err(e) => panic!("fallback peer read failed: {e}"),
        };
        assert_eq!(received, 0, "fallback must be preview only");
        assert_eq!(controller.active(), initial);
        assert_eq!(controller.stable(), initial);
        let watch = stable.watch();
        drop(stable);
        wait_until(|| watch.fully_finished(), "fallback cleanup");
    }

    #[test]
    fn switch_waits_for_background_cleanup_before_reopening() {
        let initial = ExperimentConfig::default();
        let next = candidate();
        let mut controller = SwitchController::new(initial);
        let old = test_support::launch_delayed_cleanup(Duration::from_millis(120));
        wait_frame(&old);
        let token = match controller.request(next, Capabilities::default(), ReleaseHealth::Trusted)
        {
            RequestOutcome::Started { token } => token,
            other => panic!("unexpected outcome: {other:?}"),
        };
        let watch = old.watch();
        let dropped = Instant::now();
        drop(old);
        assert!(!watch.fully_finished());
        while !watch.fully_finished() {
            assert_eq!(
                controller.phase(),
                &Phase::Releasing {
                    token,
                    candidate: next
                }
            );
            assert_eq!(
                controller.request(initial, Capabilities::default(), ReleaseHealth::Trusted),
                RequestOutcome::Rejected(SwitchError::Busy),
                "re-entry stays blocked until cleanup ends"
            );
            thread::sleep(Duration::from_millis(2));
        }
        let waited = dropped.elapsed();
        assert!(
            waited >= Duration::from_millis(90),
            "waited only {waited:?}"
        );
        assert_eq!(
            controller.release_settled(token),
            SettleOutcome::Start {
                token,
                config: next
            }
        );
    }

    #[test]
    fn residual_release_warning_blocks_until_explicit_ack_and_success_stays_clear() {
        let initial = ExperimentConfig::default();
        let next = candidate();
        let mut controller = SwitchController::new(initial);
        let token = match controller.request(next, Capabilities::default(), ReleaseHealth::Trusted)
        {
            RequestOutcome::Started { token } => token,
            other => panic!("unexpected outcome: {other:?}"),
        };
        let failed = match controller.failed(token, "连接在释放时断开".into()) {
            FailureOutcome::Final { active, error } => {
                assert_eq!(active, initial);
                assert!(error.contains("释放"));
                error
            }
            other => panic!("unexpected outcome: {other:?}"),
        };
        assert_eq!(controller.phase(), &Phase::Stable);
        assert_eq!(controller.active(), initial);
        assert_eq!(controller.residual_warning(), Some(failed.as_str()));
        assert!(controller.residual_blocked());
        assert_eq!(
            controller.request(next, Capabilities::default(), ReleaseHealth::Trusted),
            RequestOutcome::Rejected(SwitchError::ResidualCheck)
        );
        assert!(SwitchError::ResidualCheck.message().contains("确认"));
        // Returning / aborting must not lose the residual warning.
        controller.abort();
        assert!(controller.residual_blocked());
        assert_eq!(
            controller.request(next, Capabilities::default(), ReleaseHealth::Trusted),
            RequestOutcome::Rejected(SwitchError::ResidualCheck)
        );
        controller.acknowledge_residual();
        assert!(!controller.residual_blocked());
        assert_eq!(controller.residual_warning(), None);

        // Normal success path remains unblocked.
        let token = match controller.request(next, Capabilities::default(), ReleaseHealth::Trusted)
        {
            RequestOutcome::Started { token } => token,
            other => panic!("unexpected outcome: {other:?}"),
        };
        assert_eq!(
            controller.release_settled(token),
            SettleOutcome::Start {
                token,
                config: next
            }
        );
        assert_eq!(
            controller.ready(token),
            ReadyOutcome::Candidate {
                active: next,
                stable: initial
            }
        );
        assert!(!controller.residual_blocked());
        assert!(matches!(
            controller.request(initial, Capabilities::default(), ReleaseHealth::Trusted),
            RequestOutcome::Started { .. }
        ));
    }

    #[test]
    fn failed_fallback_requires_residual_ack_before_new_attempt() {
        let initial = ExperimentConfig::default();
        let next = candidate();
        let mut controller = SwitchController::new(initial);
        let token = match controller.request(next, Capabilities::default(), ReleaseHealth::Trusted)
        {
            RequestOutcome::Started { token } => token,
            other => panic!("unexpected outcome: {other:?}"),
        };
        assert!(matches!(
            controller.release_settled(token),
            SettleOutcome::Start { .. }
        ));
        let fallback_token = match controller.failed(token, "候选启动失败".into()) {
            FailureOutcome::Fallback { token, .. } => token,
            other => panic!("unexpected outcome: {other:?}"),
        };
        match controller.failed(fallback_token, "回退连接断开".into()) {
            FailureOutcome::Final { active, error } => {
                assert_eq!(active, initial);
                assert!(error.contains("回退连接断开"));
            }
            other => panic!("unexpected outcome: {other:?}"),
        }
        assert_eq!(controller.phase(), &Phase::Stable);
        assert!(controller.residual_blocked());
        assert!(controller
            .residual_warning()
            .is_some_and(|text| text.contains("回退连接断开")));
        assert_eq!(
            controller.request(next, Capabilities::default(), ReleaseHealth::Trusted),
            RequestOutcome::Rejected(SwitchError::ResidualCheck)
        );
        controller.acknowledge_residual();
        assert!(matches!(
            controller.request(next, Capabilities::default(), ReleaseHealth::Trusted),
            RequestOutcome::Started { .. }
        ));
    }

    #[test]
    fn connection_loss_during_release_is_final_and_never_reopens() {
        let initial = ExperimentConfig::default();
        let next = candidate();
        let (video, _video_source) = sockets();
        let (control, mut peer) = sockets();
        let old = test_support::launch_loopback(video, control);
        wait_frame(&old);
        let down = Touch {
            id: 9,
            action: Action::Down,
            xy: [100, 200],
            size: [2400, 1080],
        };
        old.send(0, down);
        let got = read_exact_bytes(&mut peer, 32);
        assert_eq!(got, down.wire());
        let mut controller = SwitchController::new(initial);
        let token = match controller.request(next, Capabilities::default(), ReleaseHealth::Trusted)
        {
            RequestOutcome::Started { token } => token,
            other => panic!("unexpected outcome: {other:?}"),
        };
        peer.shutdown(std::net::Shutdown::Both).unwrap();
        drop(peer);
        old.stop();
        let watch = old.watch();
        drop(old);
        wait_until(|| watch.fully_finished(), "lost connection cleanup");
        let error = watch
            .error()
            .expect("loss during release must keep an error for the prompt");
        assert!(
            error.contains("检查") || error.contains("手机"),
            "unexpected error: {error}"
        );
        match controller.failed(token, error) {
            FailureOutcome::Final { active, error } => {
                assert_eq!(active, initial);
                assert!(!error.is_empty());
            }
            other => panic!("unexpected outcome: {other:?}"),
        }
        assert_eq!(controller.phase(), &Phase::Stable);
        assert_eq!(controller.active(), initial);
        assert_eq!(controller.stable(), initial);
    }
}
