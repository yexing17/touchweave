//! Local, per-user diagnostics endpoint for the M0 client.
//!
//! This module is intentionally independent of session/video/paint/adb so it
//! can be compiled and tested without opening a window or touching a device.

pub(crate) mod capture;
pub mod environment;
pub(crate) mod ipc;
pub mod json;
mod proto;
mod runtime;

#[allow(unused_imports)]
pub use environment::{platform_probe, qpc_us, Environment, Instance};
#[allow(unused_imports)]
pub use proto::{ErrorInfo, Response};
pub use runtime::Runtime;

use crate::latency::LatencyReport;
use json::{obj, string, Json};
use std::{
    ffi::{OsStr, OsString},
    io::Write,
    sync::{Arc, Mutex},
    time::Duration,
};

pub const SCHEMA: &str = "touchweave.diag.v1";
pub const REQUEST_SCHEMA: &str = "touchweave.diag.request.v1";
pub const DEFAULT_TIMEOUT_MS: u64 = 2000;
pub const MIN_TIMEOUT_MS: u64 = 100;
pub const MAX_TIMEOUT_MS: u64 = 60_000;
pub const DEMO_TARGET: &str = "demo";

const NO_ARG_COMMANDS: &[&str] = &[
    "devices",
    "status",
    "metrics",
    "stop",
    "back",
    "capture",
    "trace-start",
    "trace-stop",
    "close",
];

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct CmdError {
    pub code: &'static str,
    pub message: String,
}

impl CmdError {
    pub fn new(code: &'static str, message: impl Into<String>) -> Self {
        Self {
            code,
            message: message.into(),
        }
    }
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum State {
    #[default]
    Home,
    Preview,
    Frozen,
    Armed,
    Error,
}

impl State {
    pub fn as_str(self) -> &'static str {
        match self {
            State::Home => "home",
            State::Preview => "preview",
            State::Frozen => "frozen",
            State::Armed => "armed",
            State::Error => "error",
        }
    }
}

pub fn session_state(active: bool, has_error: bool, armed: bool, frozen: bool) -> State {
    if !active {
        State::Home
    } else if has_error {
        State::Error
    } else if armed {
        State::Armed
    } else if frozen {
        State::Frozen
    } else {
        State::Preview
    }
}

/// Capture is allowed only for the frame whose sequence was actually painted.
pub fn displayed_frame_ready(
    active: bool,
    has_frame: bool,
    frame_seq: u64,
    frame_shown: bool,
    last_painted_seq: u64,
) -> bool {
    active && has_frame && frame_shown && frame_seq != 0 && last_painted_seq == frame_seq
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct DeviceEntry {
    pub transport_id: String,
    pub connection: &'static str,
    pub status: String,
    pub offline: bool,
    pub selectable: bool,
}

impl DeviceEntry {
    pub fn new(transport: u64, adb_status: &str, usb: bool) -> Self {
        let status = match adb_status {
            "device" | "unauthorized" | "offline" | "authorizing" | "connecting" | "recovery"
            | "sideload" | "bootloader" => adb_status,
            _ => "other",
        }
        .to_owned();
        Self {
            transport_id: transport.to_string(),
            connection: if usb { "usb" } else { "wireless" },
            selectable: status == "device",
            status,
            offline: false,
        }
    }
    pub fn demo() -> Self {
        Self {
            transport_id: DEMO_TARGET.to_owned(),
            connection: "demo",
            status: "device".to_owned(),
            offline: true,
            selectable: true,
        }
    }
    pub(crate) fn to_json(&self) -> Json {
        obj(vec![
            ("transport_id", string(&self.transport_id)),
            ("connection", string(self.connection)),
            ("status", string(&self.status)),
            ("offline", Json::Bool(self.offline)),
            ("selectable", Json::Bool(self.selectable)),
        ])
    }
}

#[derive(Clone, Debug, Default)]
pub struct Snapshot {
    pub offline: bool,
    pub state: State,
    pub generation: u64,
    pub current_device: Option<DeviceEntry>,
    pub bitrate_mbps: Option<u32>,
    pub max_size: Option<u32>,
    pub session_active: bool,
    pub input_armed: bool,
    pub frozen: bool,
    pub video_epoch: u64,
    pub width: Option<u32>,
    pub height: Option<u32>,
    pub frame_seq: u64,
    pub decoded_frames: u64,
    pub painted_frames: u64,
    pub skipped_frames: u64,
    pub frame_shown: bool,
    pub displayed_frame_ready: bool,
    /// Raw session error text is read-only input and is never serialized.
    pub error: Option<String>,
    /// Read-only host/display context; unreadable fields serialize as "unknown".
    pub environment: Environment,
    pub presentation: Presentation,
}

pub struct FrameView<'a> {
    pub size: [u32; 2],
    pub pts: u64,
    pub seq: u64,
    pub planes: [&'a [u8]; 3],
}

pub trait Host {
    fn snapshot(&mut self) -> Snapshot;
    fn devices(&mut self) -> Vec<DeviceEntry>;
    fn frame(&self) -> Option<FrameView<'_>>;
    fn select_target(&mut self, target: &str, max_size: Option<u32>) -> Result<(), CmdError>;
    fn stop(&mut self) -> Result<(), CmdError>;
    fn back(&mut self) -> Result<(), CmdError>;
    fn close(&mut self) -> Result<(), CmdError>;
    fn request_repaint_after(&self, delay: Duration);
    fn recent_latency(&mut self) -> LatencyReport;
    fn start_trace_latency(&mut self);
    fn stop_trace_latency(&mut self) -> LatencyReport;
}

type WakeCallback = Arc<dyn Fn() + Send + Sync>;
type WakeSlot = Arc<Mutex<Option<WakeCallback>>>;

#[derive(Clone, Default)]
pub struct WakeHandle {
    inner: WakeSlot,
}

impl WakeHandle {
    pub fn new() -> Self {
        Self::default()
    }
    pub fn set<F: Fn() + Send + Sync + 'static>(&self, wake: F) {
        *self.inner.lock().unwrap() = Some(Arc::new(wake));
    }
    pub(crate) fn wake(&self) {
        let callback = self.inner.lock().unwrap().clone();
        if let Some(callback) = callback {
            callback();
        }
    }
}

#[derive(Clone, Debug, PartialEq)]
pub struct CliCommand {
    pub session: String,
    pub timeout_ms: u64,
    pub command: String,
    pub args: Vec<String>,
}

#[derive(Clone, Debug, PartialEq)]
pub enum CliAction {
    Help,
    Command(CliCommand),
}

#[derive(Clone, Debug, PartialEq)]
pub struct CliError {
    pub code: &'static str,
    pub message: String,
    pub command: Option<String>,
    pub session: Option<String>,
}

fn usage(command: Option<&str>, session: Option<&str>, message: impl Into<String>) -> CliError {
    CliError {
        code: "usage",
        message: message.into(),
        command: command.map(str::to_owned),
        session: session.map(str::to_owned),
    }
}

pub fn validate_session_name(name: &str) -> Result<(), &'static str> {
    let mut chars = name.chars();
    let Some(first) = chars.next() else {
        return Err("invalid session name");
    };
    if !first.is_ascii_alphanumeric() || name.len() > 32 {
        return Err("invalid session name");
    }
    if !chars.all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '-') {
        return Err("invalid session name");
    }
    Ok(())
}

/// Startup-only comparisons. There is no IPC command for changing a live device.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum Presentation {
    #[default]
    Default,
    Vulkan2,
    Vulkan1,
    Dx12_2,
}

impl Presentation {
    pub fn backend(self) -> &'static str {
        match self {
            Self::Default => "auto",
            Self::Vulkan1 | Self::Vulkan2 => "vulkan",
            Self::Dx12_2 => "dx12",
        }
    }
    pub fn latency(self) -> Option<u32> {
        match self {
            Self::Default => None,
            Self::Vulkan1 => Some(1),
            Self::Vulkan2 | Self::Dx12_2 => Some(2),
        }
    }
}

#[derive(Clone, Debug, PartialEq)]
pub struct GuiLaunch {
    pub session: String,
    pub offline: bool,
    pub presentation: Presentation,
}

pub fn parse_gui_args<S: AsRef<OsStr>>(args: &[S]) -> Result<Option<GuiLaunch>, String> {
    let mut session: Option<String> = None;
    let mut offline = false;
    let mut presentation = Presentation::Default;
    let mut i = 1;
    while i < args.len() {
        let Some(arg) = args[i].as_ref().to_str() else {
            i += 1;
            continue;
        };
        match arg {
            "--offline" => offline = true,
            "--presentation" => {
                if presentation != Presentation::Default {
                    return Err("duplicate --presentation option".into());
                }
                presentation = match args.get(i+1).and_then(|s| s.as_ref().to_str()) {
                    Some("vulkan-2") => Presentation::Vulkan2,
                    Some("vulkan-1") => Presentation::Vulkan1,
                    Some("dx12-2") if cfg!(all(windows, feature="dx12-experiment")) => Presentation::Dx12_2,
                    Some("dx12-2") => return Err("DX12 requires the Windows dx12-experiment build. Remove --presentation to restore defaults.".into()),
                    _ => return Err("expected --presentation vulkan-2|vulkan-1|dx12-2".into()),
                };
                i += 1;
            }
            other if other.starts_with("--presentation=") => {
                return Err("use --presentation <preset>".into())
            }
            "--diagnostics" => {
                if session.is_some() {
                    return Err("duplicate --diagnostics option".into());
                }
                let value = args
                    .get(i + 1)
                    .and_then(|v| v.as_ref().to_str())
                    .ok_or("missing --diagnostics <session-name>")?;
                validate_session_name(value)
                    .map_err(|e| format!("{e} (use 1-32 ASCII letters, digits, '_' or '-')"))?;
                session = Some(value.to_owned());
                i += 1;
            }
            _ => {}
        }
        i += 1;
    }
    if presentation != Presentation::Default && session.is_none() {
        return Err("--presentation requires --diagnostics <session-name>".into());
    }
    Ok(session.map(|session| GuiLaunch {
        session,
        offline,
        presentation,
    }))
}

fn valid_target(target: &str) -> bool {
    !target.is_empty()
        && target.len() <= 64
        && target
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '-')
}
pub(crate) fn valid_max_size(value: &str) -> bool {
    matches!(value, "0" | "1600")
}

pub fn parse_cli_args(args: &[String]) -> Result<CliAction, CliError> {
    let mut session: Option<String> = None;
    let mut timeout_ms = DEFAULT_TIMEOUT_MS;
    let mut command: Option<String> = None;
    let mut command_args: Vec<String> = Vec::new();
    let mut i = 0;
    while i < args.len() {
        let arg = &args[i];
        if command.is_none() && arg.starts_with('-') {
            match arg.as_str() {
                "--help" | "-h" => return Ok(CliAction::Help),
                "--cli" => {
                    if session.is_some() {
                        return Err(usage(None, session.as_deref(), "duplicate --cli option"));
                    }
                    i += 1;
                    let Some(value) = args.get(i) else {
                        return Err(usage(None, None, "missing --cli <session-name>"));
                    };
                    if validate_session_name(value).is_err() {
                        return Err(usage(
                            None,
                            None,
                            "invalid session name (use 1-32 ASCII letters, digits, '_' or '-')",
                        ));
                    }
                    session = Some(value.clone());
                }
                "--timeout-ms" => {
                    i += 1;
                    let Some(value) = args.get(i) else {
                        return Err(usage(
                            command.as_deref(),
                            session.as_deref(),
                            "missing --timeout-ms value",
                        ));
                    };
                    let Ok(ms) = value.parse::<u64>() else {
                        return Err(usage(
                            command.as_deref(),
                            session.as_deref(),
                            "--timeout-ms requires an integer",
                        ));
                    };
                    if !(MIN_TIMEOUT_MS..=MAX_TIMEOUT_MS).contains(&ms) {
                        return Err(usage(
                            command.as_deref(),
                            session.as_deref(),
                            "--timeout-ms must be between 100 and 60000",
                        ));
                    }
                    timeout_ms = ms;
                }
                _ => {
                    return Err(usage(
                        command.as_deref(),
                        session.as_deref(),
                        format!("unknown option {arg}"),
                    ));
                }
            }
            i += 1;
            continue;
        }
        if command.is_none() {
            command = Some(arg.clone());
            command_args.extend(args[i + 1..].iter().cloned());
            break;
        }
        i += 1;
    }
    let command = command.unwrap_or_default();
    let Some(session) = session else {
        return Err(usage(
            if command.is_empty() {
                None
            } else {
                Some(command.as_str())
            },
            None,
            "missing --cli <session-name>",
        ));
    };
    if command.is_empty() {
        return Err(usage(None, Some(&session), "missing command"));
    }
    if NO_ARG_COMMANDS.contains(&command.as_str()) {
        if !command_args.is_empty() {
            return Err(usage(
                Some(&command),
                Some(&session),
                format!("{command} takes no arguments"),
            ));
        }
    } else if command == "select" {
        let valid = match command_args.as_slice() {
            [target] => valid_target(target),
            [target, flag, value] => {
                valid_target(target) && flag == "--max-size" && valid_max_size(value)
            }
            _ => false,
        };
        if !valid {
            return Err(usage(
                Some(&command),
                Some(&session),
                "select requires <transport-id> [--max-size 0|1600]",
            ));
        }
    } else {
        return Err(usage(Some(&command), Some(&session), "unknown command"));
    }
    Ok(CliAction::Command(CliCommand {
        session,
        timeout_ms,
        command,
        args: command_args,
    }))
}

pub fn error_envelope(
    command: Option<&str>,
    session: Option<&str>,
    code: &str,
    message: &str,
) -> Json {
    obj(vec![
        ("schema", string(SCHEMA)),
        ("ok", Json::Bool(false)),
        (
            "command",
            command.map_or(Json::Null, |s| Json::Str(s.to_owned())),
        ),
        (
            "session",
            session.map_or(Json::Null, |s| Json::Str(s.to_owned())),
        ),
        ("data", Json::Null),
        (
            "error",
            obj(vec![("code", string(code)), ("message", string(message))]),
        ),
    ])
}

pub fn write_line(out: &mut dyn Write, value: &Json) -> std::io::Result<()> {
    let mut line = value.to_json_string();
    line.push('\n');
    out.write_all(line.as_bytes())?;
    out.flush()
}

#[allow(dead_code)]
pub fn is_cli_invocation<S: AsRef<OsStr>>(args: &[S]) -> bool {
    args.iter()
        .skip(1)
        .any(|arg| arg.as_ref() == OsStr::new("--cli"))
}

/// Console client entry point. `args` excludes the executable name.
#[allow(dead_code)]
pub fn run_cli(args: &[OsString]) -> i32 {
    let mut converted = Vec::with_capacity(args.len());
    for arg in args {
        match arg.to_str() {
            Some(value) => converted.push(value.to_owned()),
            None => {
                let mut out = std::io::stdout().lock();
                let _ = write_line(
                    &mut out,
                    &error_envelope(None, None, "usage", "arguments must be valid Unicode"),
                );
                return 2;
            }
        }
    }
    let mut out = std::io::stdout().lock();
    run_cli_to(&converted, &mut out)
}

const HELP: &str = "TouchWeave local diagnostics client
Usage:
  touchweave-m0 --cli <session-name> [--timeout-ms <ms>] <command> [args]

Commands:
  devices                  List redacted devices in the current session
  status                   Show read-only session status
  metrics                  Show decode/independent-paint counters
  select <transport-id> [--max-size 0|1600]
                           Bind one listed target and enter read-only preview
                           (0 native, 1600 long-edge limit for this session)
  stop                     Stop any active input session
  back                     Return to the device list
  capture                  Write one displayed frame to the private fixed path
  trace-start              Start a bounded read-only timeline
  trace-stop               Stop/collect the bounded timeline
  close                    Close the diagnosed GUI

Output is one line of ASCII JSON. Exit codes:
  0 ok, 2 usage, 3 timeout, 4 unavailable/io, 5 request rejected, 6 protocol
GUI:
  touchweave-m0 --diagnostics <session-name> [--offline] [--presentation vulkan-2|vulkan-1|dx12-2]
";

pub fn run_cli_to(args: &[String], out: &mut dyn Write) -> i32 {
    match parse_cli_args(args) {
        Ok(CliAction::Help) => {
            let _ = out.write_all(HELP.as_bytes());
            let _ = out.flush();
            0
        }
        Ok(CliAction::Command(cmd)) => {
            match ipc::request_prod(&cmd.session, &cmd.command, &cmd.args, cmd.timeout_ms) {
                Ok(response) => {
                    let _ = write_line(out, &response.to_json());
                    if response.ok {
                        0
                    } else {
                        5
                    }
                }
                Err(error) => {
                    let (code, exit) = match error.kind {
                        ipc::ClientErrorKind::Timeout => ("timeout", 3),
                        ipc::ClientErrorKind::Io => ("unavailable", 4),
                        ipc::ClientErrorKind::Protocol => ("protocol_error", 6),
                    };
                    let message = match error.kind {
                        ipc::ClientErrorKind::Timeout => {
                            "diagnostic GUI did not respond before timeout"
                        }
                        ipc::ClientErrorKind::Io => "diagnostics endpoint is unavailable",
                        ipc::ClientErrorKind::Protocol => "invalid diagnostics response",
                    };
                    let _ = write_line(
                        out,
                        &error_envelope(Some(&cmd.command), Some(&cmd.session), code, message),
                    );
                    exit
                }
            }
        }
        Err(err) => {
            let _ = write_line(
                out,
                &error_envelope(
                    err.command.as_deref(),
                    err.session.as_deref(),
                    err.code,
                    &err.message,
                ),
            );
            2
        }
    }
}
