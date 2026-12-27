//! GUI-side diagnostics runtime. Commands are executed on the GUI thread via
//! `Runtime::poll`; request files never mutate state from the server thread.

use super::{
    environment,
    ipc::{self, Server},
    json::{arr, obj, string, Json},
    proto::{validate_command_args, Response},
    CmdError, DeviceEntry, Host, Instance, Snapshot, State, WakeHandle, DEMO_TARGET,
};
use crate::latency::{self, LatencyReport, SegmentSummary};
use std::{
    path::PathBuf,
    sync::mpsc::{Receiver, TryRecvError},
    time::{Duration, Instant},
};

const MAX_COMMANDS_PER_POLL: usize = 8;
const CLOSE_ACK_TIMEOUT: Duration = Duration::from_millis(500);
const TRACE_INTERVAL: Duration = Duration::from_millis(250);
const TRACE_MAX_SAMPLES: usize = 240;

#[derive(Clone, Debug)]
struct TraceSample {
    t_ms: u64,
    instance_id: String,
    generation: u64,
    state: State,
    video_epoch: u64,
    decoded_frames: u64,
    painted_frames: u64,
    skipped_frames: u64,
    displayed_frame_ready: bool,
    error: bool,
    focused: Option<bool>,
    minimized: Option<bool>,
    remote_session: Option<bool>,
}

impl TraceSample {
    fn from_snapshot(snapshot: &Snapshot, t_ms: u64, instance_id: &str) -> Self {
        Self {
            t_ms,
            instance_id: instance_id.to_owned(),
            generation: snapshot.generation,
            state: snapshot.state,
            video_epoch: snapshot.video_epoch,
            decoded_frames: snapshot.decoded_frames,
            painted_frames: snapshot.painted_frames,
            skipped_frames: snapshot.skipped_frames,
            displayed_frame_ready: snapshot.displayed_frame_ready,
            error: snapshot.error.is_some(),
            focused: snapshot.environment.focused,
            minimized: snapshot.environment.minimized,
            remote_session: snapshot.environment.remote_session,
        }
    }
    fn to_json(&self) -> Json {
        obj(vec![
            ("t_ms", Json::UInt(self.t_ms)),
            ("instance_id", string(&self.instance_id)),
            ("generation", Json::UInt(self.generation)),
            ("state", string(self.state.as_str())),
            ("video_epoch", Json::UInt(self.video_epoch)),
            ("decoded_frames", Json::UInt(self.decoded_frames)),
            ("painted_frames", Json::UInt(self.painted_frames)),
            ("skipped_frames", Json::UInt(self.skipped_frames)),
            (
                "displayed_frame_ready",
                Json::Bool(self.displayed_frame_ready),
            ),
            ("error", Json::Bool(self.error)),
            ("focused", bool_or_unknown(self.focused)),
            ("minimized", bool_or_unknown(self.minimized)),
            ("remote_session", bool_or_unknown(self.remote_session)),
        ])
    }
}

struct TraceState {
    interval: Duration,
    max_samples: usize,
    started_once: bool,
    active: bool,
    started_at: Option<Instant>,
    started_at_ms: Option<u64>,
    started_qpc_us: Option<u64>,
    stopped_at_ms: Option<u64>,
    stopped_qpc_us: Option<u64>,
    next_due: Option<Instant>,
    samples: Vec<TraceSample>,
    stopped_reason: Option<&'static str>,
    stopped_duration_ms: Option<u64>,
    latency: LatencyReport,
}

impl TraceState {
    fn new(interval: Duration, max_samples: usize) -> Self {
        Self {
            interval: interval.max(Duration::from_millis(1)),
            max_samples: max_samples.clamp(1, TRACE_MAX_SAMPLES),
            started_once: false,
            active: false,
            started_at: None,
            started_at_ms: None,
            started_qpc_us: None,
            stopped_at_ms: None,
            stopped_qpc_us: None,
            next_due: None,
            samples: Vec::new(),
            stopped_reason: None,
            stopped_duration_ms: None,
            latency: LatencyReport::default(),
        }
    }
    fn duration_ms(&self) -> u64 {
        self.stopped_duration_ms.unwrap_or_else(|| {
            self.started_at
                .map(|t| t.elapsed().as_millis() as u64)
                .unwrap_or(0)
        })
    }
    fn stop(&mut self, reason: &'static str) {
        if self.active {
            self.active = false;
            self.stopped_reason = Some(reason);
            self.stopped_duration_ms = Some(self.duration_ms());
            self.stopped_at_ms = Some(ipc::unix_ms());
            self.stopped_qpc_us = if self.started_qpc_us.is_some() {
                environment::qpc_us()
            } else {
                None
            };
            self.next_due = None;
        }
    }
    fn meta_json(&self) -> Json {
        obj(vec![
            ("active", Json::Bool(self.active)),
            ("interval_ms", Json::UInt(self.interval.as_millis() as u64)),
            ("max_samples", Json::UInt(self.max_samples as u64)),
            ("sample_count", Json::UInt(self.samples.len() as u64)),
            (
                "started_at_ms",
                self.started_at_ms.map_or(Json::Null, Json::UInt),
            ),
            (
                "stopped_reason",
                self.stopped_reason.map_or(Json::Null, string),
            ),
        ])
    }
}

pub struct Runtime {
    session: String,
    dir: PathBuf,
    rx: Receiver<ipc::GuiRequest>,
    server: Option<Server>,
    trace: TraceState,
    instance: Instance,
}

impl Runtime {
    #[allow(dead_code)]
    pub fn start(session: &str, wake: WakeHandle) -> Result<Self, String> {
        super::validate_session_name(session).map_err(str::to_owned)?;
        let base = ipc::local_base_dir().map_err(|e| format!("diagnostics dir: {e}"))?;
        Self::start_in(session, &base, wake)
    }

    pub(crate) fn start_in(
        session: &str,
        base: &std::path::Path,
        wake: WakeHandle,
    ) -> Result<Self, String> {
        Self::start_in_with_trace(session, base, wake, TRACE_INTERVAL, TRACE_MAX_SAMPLES)
    }

    pub(crate) fn start_in_with_trace(
        session: &str,
        base: &std::path::Path,
        wake: WakeHandle,
        interval: Duration,
        max_samples: usize,
    ) -> Result<Self, String> {
        let (server, rx) = ipc::start_server(session, base, wake)?;
        Ok(Self {
            session: session.to_owned(),
            dir: server.dir().to_path_buf(),
            rx,
            server: Some(server),
            trace: TraceState::new(interval, max_samples),
            instance: Instance::current(),
        })
    }

    pub fn poll(&mut self, host: &mut dyn Host) {
        let mut handled = 0;
        while handled < MAX_COMMANDS_PER_POLL {
            let request = match self.rx.try_recv() {
                Ok(request) => request,
                Err(TryRecvError::Empty | TryRecvError::Disconnected) => break,
            };
            handled += 1;
            let result = if ipc::unix_ms() > request.expires_at_ms {
                Err(CmdError::new("expired", "request deadline elapsed"))
            } else {
                self.handle_command(&request.command, &request.args, host)
            };
            let closing = request.command == "close" && result.is_ok();
            let response = match result {
                Ok(data) => Response::success(&request.command, &self.session, data),
                Err(error) => Response::failure(&request.command, &self.session, &error),
            };
            let _ = request.reply.send(response);
            if closing {
                let _ = request.ack.recv_timeout(CLOSE_ACK_TIMEOUT);
                let _ = host.close();
            }
        }
        self.sample_trace_if_due(host);
    }

    fn sample_trace_if_due(&mut self, host: &mut dyn Host) {
        if !self.trace.active {
            return;
        }
        let now = Instant::now();
        match self.trace.next_due {
            Some(due) if now >= due => {
                let t_ms = self
                    .trace
                    .started_at
                    .map(|t| now.saturating_duration_since(t).as_millis() as u64)
                    .unwrap_or(0);
                let snapshot = host.snapshot();
                self.trace.samples.push(TraceSample::from_snapshot(
                    &snapshot,
                    t_ms,
                    &self.instance.start_id,
                ));
                if self.trace.samples.len() >= self.trace.max_samples {
                    self.trace.stop("limit_reached");
                    self.trace.latency = host.stop_trace_latency();
                } else {
                    self.trace.next_due = Some(now + self.trace.interval);
                    host.request_repaint_after(self.trace.interval);
                }
            }
            Some(due) => {
                host.request_repaint_after(due.saturating_duration_since(now));
            }
            None => {}
        }
    }

    fn handle_command(
        &mut self,
        command: &str,
        args: &[String],
        host: &mut dyn Host,
    ) -> Result<Json, CmdError> {
        validate_command_args(command, args)?;
        match command {
            "devices" => {
                let snapshot = host.snapshot();
                let devices = host.devices();
                Ok(obj(vec![
                    ("offline", Json::Bool(snapshot.offline)),
                    ("state", string(snapshot.state.as_str())),
                    ("generation", Json::UInt(snapshot.generation)),
                    (
                        "current_transport_id",
                        snapshot
                            .current_device
                            .as_ref()
                            .map_or(Json::Null, |d| string(&d.transport_id)),
                    ),
                    ("count", Json::UInt(devices.len() as u64)),
                    (
                        "devices",
                        arr(devices.iter().map(DeviceEntry::to_json).collect()),
                    ),
                ]))
            }
            "status" => {
                let snapshot = host.snapshot();
                Ok(obj(vec![
                    ("state", string(snapshot.state.as_str())),
                    ("offline", Json::Bool(snapshot.offline)),
                    ("generation", Json::UInt(snapshot.generation)),
                    (
                        "current_device",
                        device_or_null(snapshot.current_device.as_ref()),
                    ),
                    (
                        "bitrate_mbps",
                        snapshot
                            .bitrate_mbps
                            .map_or(Json::Null, |v| Json::UInt(v as u64)),
                    ),
                    (
                        "max_size",
                        snapshot
                            .max_size
                            .map_or(Json::Null, |v| Json::UInt(v as u64)),
                    ),
                    ("video", video_json(&snapshot)),
                    ("input_armed", Json::Bool(snapshot.input_armed)),
                    ("error", error_json(&snapshot)),
                    ("trace", self.trace.meta_json()),
                    ("instance", self.instance.to_json()),
                    ("requested", requested_json(&snapshot)),
                    ("environment", snapshot.environment.to_json()),
                    ("qpc_us", qpc_json()),
                ]))
            }
            "metrics" => {
                let snapshot = host.snapshot();
                let latency = host.recent_latency();
                Ok(obj(vec![
                    ("state", string(snapshot.state.as_str())),
                    ("generation", Json::UInt(snapshot.generation)),
                    ("session_active", Json::Bool(snapshot.session_active)),
                    ("video_epoch", Json::UInt(snapshot.video_epoch)),
                    ("decoded_frames", Json::UInt(snapshot.decoded_frames)),
                    ("painted_frames", Json::UInt(snapshot.painted_frames)),
                    ("skipped_frames", Json::UInt(snapshot.skipped_frames)),
                    ("paint_independent_of_decode", Json::Bool(true)),
                    (
                        "displayed_frame_ready",
                        Json::Bool(snapshot.displayed_frame_ready),
                    ),
                    ("input_armed", Json::Bool(snapshot.input_armed)),
                    ("trace_active", Json::Bool(self.trace.active)),
                    ("error", error_json(&snapshot)),
                    ("latency", latency_json(&latency)),
                    ("instance", self.instance.to_json()),
                    ("qpc_us", qpc_json()),
                ]))
            }
            "select" => self.select(args, host),
            "stop" => {
                host.stop()?;
                let snapshot = host.snapshot();
                Ok(obj(vec![
                    ("stopped", Json::Bool(true)),
                    ("state", string(snapshot.state.as_str())),
                    ("generation", Json::UInt(snapshot.generation)),
                    ("input_armed", Json::Bool(snapshot.input_armed)),
                ]))
            }
            "back" => {
                host.back()?;
                let snapshot = host.snapshot();
                Ok(obj(vec![
                    ("state", string(snapshot.state.as_str())),
                    ("generation", Json::UInt(snapshot.generation)),
                ]))
            }
            "capture" => {
                let snapshot = host.snapshot();
                if !snapshot.session_active || !snapshot.displayed_frame_ready {
                    return Err(CmdError::new(
                        "no_displayed_frame",
                        "no currently displayed video frame is ready",
                    ));
                }
                let frame = host.frame().ok_or_else(|| {
                    CmdError::new(
                        "no_displayed_frame",
                        "no currently displayed video frame is ready",
                    )
                })?;
                let info = super::capture::write_ppm(&self.dir, &frame, snapshot.generation)?;
                Ok(obj(vec![
                    ("path", string(info.path.to_string_lossy())),
                    ("format", string("ppm")),
                    ("width", Json::UInt(info.width as u64)),
                    ("height", Json::UInt(info.height as u64)),
                    ("bytes", Json::UInt(info.bytes)),
                    ("frame_seq", Json::UInt(info.frame_seq)),
                    ("frame_pts_us", Json::UInt(info.frame_pts_us)),
                    ("generation", Json::UInt(snapshot.generation)),
                    ("captured_at_ms", Json::UInt(info.captured_at_ms)),
                ]))
            }
            "trace-start" => self.trace_start(host),
            "trace-stop" => self.trace_stop(host),
            "close" => {
                let snapshot = host.snapshot();
                Ok(obj(vec![
                    ("closing", Json::Bool(true)),
                    ("state", string(snapshot.state.as_str())),
                    ("generation", Json::UInt(snapshot.generation)),
                ]))
            }
            _ => Err(CmdError::new("unknown_command", "unknown command")),
        }
    }

    fn trace_start(&mut self, host: &mut dyn Host) -> Result<Json, CmdError> {
        if self.trace.active {
            return Err(CmdError::new(
                "trace_active",
                "a trace is already active; stop it before starting another",
            ));
        }
        let snapshot = host.snapshot();
        let now = Instant::now();
        host.start_trace_latency();
        self.trace.started_once = true;
        self.trace.active = true;
        self.trace.started_at = Some(now);
        self.trace.started_at_ms = Some(ipc::unix_ms());
        self.trace.started_qpc_us = environment::qpc_us();
        self.trace.stopped_at_ms = None;
        self.trace.stopped_qpc_us = None;
        self.trace.next_due = Some(now + self.trace.interval);
        self.trace.stopped_reason = None;
        self.trace.stopped_duration_ms = None;
        self.trace.latency = LatencyReport::default();
        self.trace.samples.clear();
        self.trace.samples.push(TraceSample::from_snapshot(
            &snapshot,
            0,
            &self.instance.start_id,
        ));
        if self.trace.samples.len() >= self.trace.max_samples {
            self.trace.stop("limit_reached");
            self.trace.latency = host.stop_trace_latency();
        } else {
            host.request_repaint_after(self.trace.interval);
        }
        Ok(obj(vec![
            ("active", Json::Bool(self.trace.active)),
            (
                "interval_ms",
                Json::UInt(self.trace.interval.as_millis() as u64),
            ),
            ("max_samples", Json::UInt(self.trace.max_samples as u64)),
            (
                "started_at_ms",
                self.trace.started_at_ms.map_or(Json::Null, Json::UInt),
            ),
            ("sample_count", Json::UInt(self.trace.samples.len() as u64)),
            ("generation", Json::UInt(snapshot.generation)),
            ("state", string(snapshot.state.as_str())),
            ("instance", self.instance.to_json()),
            (
                "started_qpc_us",
                self.trace.started_qpc_us.map_or(Json::Null, Json::UInt),
            ),
        ]))
    }

    fn trace_stop(&mut self, host: &mut dyn Host) -> Result<Json, CmdError> {
        if !self.trace.started_once {
            return Err(CmdError::new(
                "trace_not_active",
                "no trace has been started",
            ));
        }
        if self.trace.active {
            self.trace.stop("requested");
            self.trace.latency = host.stop_trace_latency();
        }
        Ok(obj(vec![
            ("active", Json::Bool(false)),
            (
                "stopped_reason",
                self.trace.stopped_reason.map_or(Json::Null, string),
            ),
            (
                "interval_ms",
                Json::UInt(self.trace.interval.as_millis() as u64),
            ),
            ("max_samples", Json::UInt(self.trace.max_samples as u64)),
            (
                "started_at_ms",
                self.trace.started_at_ms.map_or(Json::Null, Json::UInt),
            ),
            (
                "stopped_at_ms",
                self.trace.stopped_at_ms.map_or(Json::Null, Json::UInt),
            ),
            ("duration_ms", Json::UInt(self.trace.duration_ms())),
            ("sample_count", Json::UInt(self.trace.samples.len() as u64)),
            ("latency", latency_json(&self.trace.latency)),
            (
                "samples",
                arr(self
                    .trace
                    .samples
                    .iter()
                    .map(TraceSample::to_json)
                    .collect()),
            ),
            ("instance", self.instance.to_json()),
            (
                "started_qpc_us",
                self.trace.started_qpc_us.map_or(Json::Null, Json::UInt),
            ),
            (
                "stopped_qpc_us",
                self.trace.stopped_qpc_us.map_or(Json::Null, Json::UInt),
            ),
        ]))
    }

    fn select(&mut self, args: &[String], host: &mut dyn Host) -> Result<Json, CmdError> {
        let target = &args[0];
        let max_size = match args {
            [_, _, value] => Some(
                value
                    .parse::<u32>()
                    .map_err(|_| CmdError::new("bad_arguments", "invalid --max-size"))?,
            ),
            _ => None,
        };
        let devices = host.devices();
        let matches: Vec<&DeviceEntry> = devices
            .iter()
            .filter(|d| d.transport_id == *target)
            .collect();
        if matches.is_empty() {
            return Err(CmdError::new(
                "unknown_target",
                "target is not in the current device list",
            ));
        }
        if matches.len() > 1 {
            return Err(CmdError::new(
                "ambiguous_target",
                "target does not match exactly one listed device",
            ));
        }
        let entry = matches[0];
        if !entry.selectable || entry.status != "device" {
            return Err(CmdError::new(
                "target_not_ready",
                "target is listed but not ready to select",
            ));
        }
        if target == DEMO_TARGET && !entry.offline {
            return Err(CmdError::new(
                "unknown_target",
                "offline demo is not listed",
            ));
        }
        host.select_target(target, max_size)?;
        let snapshot = host.snapshot();
        let readonly_preview =
            snapshot.session_active && snapshot.state == State::Preview && !snapshot.input_armed;
        if !readonly_preview {
            return Err(CmdError::new(
                "internal_error",
                "selection did not enter read-only preview",
            ));
        }
        Ok(obj(vec![
            ("selected", entry.to_json()),
            ("state", string(snapshot.state.as_str())),
            ("generation", Json::UInt(snapshot.generation)),
            (
                "max_size",
                snapshot
                    .max_size
                    .map_or(Json::Null, |v| Json::UInt(v as u64)),
            ),
            ("readonly_preview", Json::Bool(true)),
            ("input_armed", Json::Bool(snapshot.input_armed)),
        ]))
    }
}

fn requested_json(snapshot: &Snapshot) -> Json {
    obj(vec![
        (
            "bitrate_mbps",
            snapshot
                .bitrate_mbps
                .map_or(Json::Null, |v| Json::UInt(v as u64)),
        ),
        (
            "max_size",
            snapshot
                .max_size
                .map_or(Json::Null, |v| Json::UInt(v as u64)),
        ),
        ("renderer", string("wgpu")),
        ("backend", string(snapshot.presentation.backend())),
        ("present_mode", string("auto_vsync")),
        (
            "max_frame_latency",
            Json::UInt(snapshot.presentation.latency().unwrap_or(2).into()),
        ),
        (
            "max_frame_latency_source",
            string(if snapshot.presentation.latency().is_some() {
                "explicit_request"
            } else {
                "wgpu_default"
            }),
        ),
    ])
}

fn qpc_json() -> Json {
    environment::qpc_us().map_or(Json::Null, Json::UInt)
}

fn bool_or_unknown(value: Option<bool>) -> Json {
    value.map_or_else(|| Json::Str("unknown".to_owned()), Json::Bool)
}

fn latency_json(report: &LatencyReport) -> Json {
    obj(vec![
        ("window_samples", Json::UInt(latency::WINDOW_SAMPLES as u64)),
        ("decode_call", segment_json(&report.decode_call)),
        (
            "decoded_to_publish",
            segment_json(&report.decoded_to_publish),
        ),
        (
            "publish_to_prepare",
            segment_json(&report.publish_to_prepare),
        ),
        ("prepare_to_paint", segment_json(&report.prepare_to_paint)),
        ("publish_to_paint", segment_json(&report.publish_to_paint)),
        (
            "armed_input_to_control_write",
            segment_json(&report.armed_input_to_control_write),
        ),
        (
            "oldest_mapped_message_to_dispatch",
            segment_json(&report.oldest_mapped_message_to_dispatch),
        ),
    ])
}

fn segment_json(summary: &SegmentSummary) -> Json {
    obj(vec![
        ("samples", Json::UInt(summary.samples)),
        ("p50_us", summary.p50_us.map_or(Json::Null, Json::UInt)),
        ("p95_us", summary.p95_us.map_or(Json::Null, Json::UInt)),
        ("max_us", summary.max_us.map_or(Json::Null, Json::UInt)),
    ])
}

fn device_or_null(device: Option<&DeviceEntry>) -> Json {
    device.map_or(Json::Null, DeviceEntry::to_json)
}

fn video_json(snapshot: &Snapshot) -> Json {
    obj(vec![
        ("active", Json::Bool(snapshot.session_active)),
        ("epoch", Json::UInt(snapshot.video_epoch)),
        (
            "width",
            snapshot.width.map_or(Json::Null, |v| Json::UInt(v as u64)),
        ),
        (
            "height",
            snapshot.height.map_or(Json::Null, |v| Json::UInt(v as u64)),
        ),
        ("frame_seq", Json::UInt(snapshot.frame_seq)),
        ("decoded_frames", Json::UInt(snapshot.decoded_frames)),
        ("painted_frames", Json::UInt(snapshot.painted_frames)),
        ("skipped_frames", Json::UInt(snapshot.skipped_frames)),
        ("paint_independent_of_decode", Json::Bool(true)),
        (
            "displayed_frame_ready",
            Json::Bool(snapshot.displayed_frame_ready),
        ),
        ("frame_shown", Json::Bool(snapshot.frame_shown)),
        ("frozen", Json::Bool(snapshot.frozen)),
    ])
}

fn error_json(snapshot: &Snapshot) -> Json {
    if snapshot.error.is_some() {
        obj(vec![
            ("code", string("session_error")),
            ("message", string("video session stopped")),
        ])
    } else {
        Json::Null
    }
}

impl Drop for Runtime {
    fn drop(&mut self) {
        // Server is dropped after this body; it stops its thread and joins it.
        self.server.take();
    }
}
