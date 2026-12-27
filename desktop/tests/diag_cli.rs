//! Behavioral tests for the local diagnostics endpoint and console client.
//! Seams:
//! - CLI parsing / stdout JSON / exit codes (`parse_cli_args`, `run_cli_to`)
//! - GUI launch flag parsing (`parse_gui_args`)
//! - Diagnostics runtime over the private atomic request/response directory,
//!   driven through a fake GUI host (`Runtime`, `Host`, `ipc::client_request_in`).

#[path = "../src/diag/mod.rs"]
mod diag;
#[path = "../src/latency.rs"]
mod latency;

use diag::{parse_cli_args, CliAction};

fn strings(items: &[&str]) -> Vec<String> {
    items.iter().map(|s| (*s).to_owned()).collect()
}

#[test]
fn cli_parses_all_documented_commands_and_timeout() {
    for (words, command, args) in [
        (&["--cli", "demo", "devices"][..], "devices", &[][..]),
        (&["--cli", "demo", "status"][..], "status", &[][..]),
        (&["--cli", "demo", "metrics"][..], "metrics", &[][..]),
        (
            &["--cli", "demo", "select", "42"][..],
            "select",
            &["42"][..],
        ),
        (
            &["--cli", "demo", "select", "demo"][..],
            "select",
            &["demo"][..],
        ),
        (
            &["--cli", "demo", "select", "42", "--max-size", "1600"][..],
            "select",
            &["42", "--max-size", "1600"][..],
        ),
        (
            &["--cli", "demo", "select", "42", "--max-size", "0"][..],
            "select",
            &["42", "--max-size", "0"][..],
        ),
        (&["--cli", "demo", "stop"][..], "stop", &[][..]),
        (&["--cli", "demo", "back"][..], "back", &[][..]),
        (&["--cli", "demo", "capture"][..], "capture", &[][..]),
        (
            &["--cli", "demo", "trace-start"][..],
            "trace-start",
            &[][..],
        ),
        (&["--cli", "demo", "trace-stop"][..], "trace-stop", &[][..]),
        (&["--cli", "demo", "close"][..], "close", &[][..]),
    ] {
        let parsed = parse_cli_args(&strings(words)).expect("valid command");
        match parsed {
            CliAction::Command(c) => {
                assert_eq!(c.session, "demo");
                assert_eq!(c.timeout_ms, 2000);
                assert_eq!(c.command, command);
                assert_eq!(c.args, strings(args));
            }
            CliAction::Help => panic!("unexpected help for {words:?}"),
        }
    }
    let parsed = parse_cli_args(&strings(&[
        "--cli",
        "demo",
        "--timeout-ms",
        "350",
        "select",
        "7",
    ]))
    .expect("timeout option");
    let CliAction::Command(c) = parsed else {
        panic!("expected command");
    };
    assert_eq!(c.timeout_ms, 350);
    assert_eq!(c.command, "select");
    assert_eq!(c.args, ["7"]);
}

#[test]
fn cli_rejects_missing_options_and_bad_usage() {
    for words in [
        &[][..],
        &["devices"][..],
        &["--cli"][..],
        &["--cli", "demo"][..],
        &["--cli", "bad/name", "status"][..],
        &["--cli", "demo", "select"][..],
        &["--cli", "demo", "select", "1", "2"][..],
        &["--cli", "demo", "select", "42", "--max-size"][..],
        &["--cli", "demo", "select", "42", "--max-size", "1200"][..],
        &["--cli", "demo", "select", "42", "--max-size", "abc"][..],
        &[
            "--cli",
            "demo",
            "select",
            "42",
            "--max-size",
            "1600",
            "extra",
        ][..],
        &["--cli", "demo", "select", "--max-size", "1600", "42"][..],
        &["--cli", "demo", "status", "extra"][..],
        &["--cli", "demo", "bogus"][..],
        &["--cli", "demo", "--timeout-ms", "99", "status"][..],
        &["--cli", "demo", "--timeout-ms", "60001", "status"][..],
        &["--cli", "demo", "--timeout-ms", "abc", "status"][..],
        &["--cli", "demo", "--unknown", "status"][..],
        &["--cli", "demo", "--cli", "other", "status"][..],
    ] {
        let err = parse_cli_args(&strings(words))
            .err()
            .unwrap_or_else(|| panic!("expected rejection for {words:?}"));
        assert_eq!(err.code, "usage", "{words:?}");
        assert!(!err.message.is_empty());
    }
}

#[test]
fn cli_help_is_explicit() {
    assert_eq!(
        parse_cli_args(&strings(&["--help"])).unwrap(),
        CliAction::Help
    );
    assert_eq!(
        parse_cli_args(&strings(&["--cli", "demo", "--help"])).unwrap(),
        CliAction::Help
    );
}

#[test]
fn cli_usage_error_is_json_with_exit_code_two() {
    let mut out = Vec::new();
    let code = diag::run_cli_to(&strings(&["--cli", "demo", "nope"]), &mut out);
    assert_eq!(code, 2);
    let text = String::from_utf8(out).expect("ascii/utf8 output");
    assert!(
        text.is_ascii(),
        "JSON output stays ASCII for Windows consoles"
    );
    assert!(text.ends_with('\n'));
    let value = diag::json::parse(&text).expect("valid JSON");
    assert_eq!(value.get_str("schema"), Some(diag::SCHEMA));
    assert_eq!(value.get_bool("ok"), Some(false));
    assert_eq!(
        value.get("error").and_then(|e| e.get_str("code")),
        Some("usage")
    );
}

#[test]
fn json_roundtrips_ascii_and_unicode_without_raw_non_ascii_output() {
    let value = diag::json::obj(vec![
        ("text", diag::json::string("离线演示 \"quoted\"\n\\")),
        ("n", diag::json::Json::UInt(1_760_000_000_000)),
        ("neg", diag::json::Json::Int(-7)),
        ("ok", diag::json::Json::Bool(true)),
        ("items", diag::json::arr(vec![diag::json::Json::Null])),
    ]);
    let text = value.to_json_string();
    assert!(text.is_ascii(), "encoded JSON must be ASCII");
    assert_eq!(diag::json::parse(&text).unwrap(), value);
    assert!(diag::json::parse("{\"a\":1} trailing").is_err());
    assert!(diag::json::parse("{\"a\":1.5}").is_err());
    assert!(diag::json::parse("{\"a\":\"\\ud800\"}").is_err());
    // Surrogate pair decodes back to the original astral character.
    assert_eq!(
        diag::json::parse("\"\\ud83d\\ude00\"").unwrap(),
        diag::json::string("😀")
    );
}

#[test]
fn gui_diagnostics_flag_requires_valid_session_and_keeps_offline() {
    let none = diag::parse_gui_args(&["touchweave-m0.exe", "--offline"]).unwrap();
    assert!(none.is_none());
    let launch = diag::parse_gui_args(&[
        "touchweave-m0.exe",
        "--diagnostics",
        "my-session_1",
        "--offline",
    ])
    .unwrap()
    .expect("diagnostics launch");
    assert_eq!(launch.session, "my-session_1");
    assert!(launch.offline);
    let launch = diag::parse_gui_args(&["touchweave-m0.exe", "--offline", "--diagnostics", "demo"])
        .unwrap()
        .unwrap();
    assert_eq!(launch.session, "demo");
    assert!(launch.offline);
    for bad in [
        &["touchweave-m0.exe", "--diagnostics"][..],
        &["touchweave-m0.exe", "--diagnostics", "bad/name"][..],
        &[
            "touchweave-m0.exe",
            "--diagnostics",
            "demo",
            "--diagnostics",
            "x",
        ][..],
    ] {
        assert!(diag::parse_gui_args(bad).is_err(), "{bad:?}");
    }
}

#[test]
fn presentation_requires_opt_in_and_an_available_preset() {
    for (name, limit) in [("vulkan-2", 2), ("vulkan-1", 1)] {
        let launch = diag::parse_gui_args(&[
            "m0",
            "--presentation",
            name,
            "--offline",
            "--diagnostics",
            "check",
        ])
        .unwrap()
        .unwrap();
        assert!(launch.offline);
        assert_eq!(launch.presentation.latency(), Some(limit));
        assert_eq!(launch.presentation.backend(), "vulkan");
    }
    let dx = diag::parse_gui_args(&["m0", "--diagnostics", "check", "--presentation", "dx12-2"]);
    assert_eq!(dx.is_ok(), cfg!(all(windows, feature = "dx12-experiment")));
    for bad in [
        &["m0", "--presentation", "vulkan-1"][..],
        &["m0", "--diagnostics", "check", "--presentation"][..],
        &["m0", "--diagnostics", "check", "--presentation=dx12-2"][..],
        &["m0", "--diagnostics", "check", "--presentation", "vulkan-0"][..],
        &["m0", "--diagnostics", "check", "--presentation", "dx12-1"][..],
        &[
            "m0",
            "--diagnostics",
            "check",
            "--presentation",
            "vulkan-1",
            "--presentation",
            "vulkan-2",
        ][..],
    ] {
        assert!(diag::parse_gui_args(bad).is_err());
    }
}

// ---------------------------------------------------------------------------
// Runtime / IPC / host semantics

use diag::{DeviceEntry, FrameView, Host, Runtime, Snapshot, State, WakeHandle};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::mpsc;
use std::time::{Duration, Instant};

fn record_latency(recorder: &latency::LatencyRecorder, segment: latency::Segment, us: u64) {
    let start = Instant::now();
    recorder.record_span(segment, start, start + Duration::from_micros(us));
}

static TEMP_SEQ: AtomicU64 = AtomicU64::new(0);

struct TempBase(PathBuf);
impl TempBase {
    fn new(tag: &str) -> Self {
        let path = std::env::temp_dir().join(format!(
            "touchweave-diag-test-{}-{}-{tag}",
            std::process::id(),
            TEMP_SEQ.fetch_add(1, Ordering::Relaxed)
        ));
        let _ = std::fs::remove_dir_all(&path);
        std::fs::create_dir_all(&path).unwrap();
        Self(path)
    }
    fn path(&self) -> &Path {
        &self.0
    }
}
impl Drop for TempBase {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

#[derive(Default)]
struct FakeHost {
    snapshot: Snapshot,
    devices: Vec<DeviceEntry>,
    selected: Vec<String>,
    selected_max_size: Vec<Option<u32>>,
    resolution_choice: u32,
    stopped: usize,
    backed: usize,
    closed: usize,
    repaint: std::cell::RefCell<Vec<Duration>>,
    frame: Option<FakeFrame>,
    latency: latency::LatencyRecorder,
}

struct FakeFrame {
    size: [u32; 2],
    pts: u64,
    seq: u64,
    planes: [Vec<u8>; 3],
}

impl Host for FakeHost {
    fn snapshot(&mut self) -> Snapshot {
        self.snapshot.clone()
    }
    fn devices(&mut self) -> Vec<DeviceEntry> {
        self.devices.clone()
    }
    fn frame(&self) -> Option<FrameView<'_>> {
        let f = self.frame.as_ref()?;
        Some(FrameView {
            size: f.size,
            pts: f.pts,
            seq: f.seq,
            planes: [&f.planes[0], &f.planes[1], &f.planes[2]],
        })
    }
    fn select_target(&mut self, target: &str, max_size: Option<u32>) -> Result<(), diag::CmdError> {
        let Some(entry) = self
            .devices
            .iter()
            .find(|d| d.transport_id == target && d.selectable)
            .cloned()
        else {
            return Err(diag::CmdError::new("unknown_target", "target not found"));
        };
        self.selected.push(target.to_owned());
        self.selected_max_size.push(max_size);
        self.snapshot.generation += 1;
        self.snapshot.current_device = Some(entry);
        self.snapshot.bitrate_mbps = Some(24);
        self.snapshot.max_size = Some(max_size.unwrap_or(self.resolution_choice));
        self.snapshot.state = State::Preview;
        self.snapshot.session_active = true;
        self.snapshot.input_armed = false;
        self.snapshot.frozen = false;
        Ok(())
    }
    fn stop(&mut self) -> Result<(), diag::CmdError> {
        self.stopped += 1;
        self.snapshot.input_armed = false;
        if self.snapshot.state == State::Armed {
            self.snapshot.state = State::Preview;
        }
        Ok(())
    }
    fn back(&mut self) -> Result<(), diag::CmdError> {
        self.backed += 1;
        self.snapshot.state = State::Home;
        self.snapshot.session_active = false;
        self.snapshot.input_armed = false;
        self.snapshot.frozen = false;
        self.snapshot.current_device = None;
        self.snapshot.bitrate_mbps = None;
        self.snapshot.max_size = None;
        self.snapshot.decoded_frames = 0;
        self.snapshot.painted_frames = 0;
        self.snapshot.skipped_frames = 0;
        self.snapshot.displayed_frame_ready = false;
        self.snapshot.frame_shown = false;
        Ok(())
    }
    fn close(&mut self) -> Result<(), diag::CmdError> {
        self.closed += 1;
        Ok(())
    }
    fn request_repaint_after(&self, delay: Duration) {
        self.repaint.borrow_mut().push(delay);
    }
    fn recent_latency(&mut self) -> latency::LatencyReport {
        self.latency.report()
    }
    fn start_trace_latency(&mut self) {
        self.latency.start_trace();
    }
    fn stop_trace_latency(&mut self) -> latency::LatencyReport {
        self.latency.stop_trace()
    }
}

fn call_ipc(
    runtime: &mut Runtime,
    host: &mut FakeHost,
    base: &Path,
    session: &str,
    command: &str,
    args: &[&str],
) -> diag::Response {
    let (tx, rx) = mpsc::channel();
    let base = base.to_path_buf();
    let session = session.to_owned();
    let command_owned = command.to_owned();
    let args: Vec<String> = args.iter().map(|s| (*s).to_owned()).collect();
    let worker = std::thread::spawn(move || {
        let result = diag::ipc::client_request_in(
            &base,
            &session,
            &command_owned,
            &args,
            Duration::from_millis(1500),
        );
        let _ = tx.send(result);
    });
    let deadline = Instant::now() + Duration::from_secs(4);
    loop {
        runtime.poll(host);
        if let Ok(result) = rx.try_recv() {
            worker.join().unwrap();
            return result.unwrap_or_else(|e| panic!("ipc failed: {e:?}"));
        }
        if Instant::now() > deadline {
            panic!("test timed out waiting for {command}");
        }
        std::thread::sleep(Duration::from_millis(2));
    }
}

#[test]
fn client_times_out_without_creating_an_endpoint() {
    let base = TempBase::new("absent");
    let started = Instant::now();
    let err = diag::ipc::client_request_in(
        base.path(),
        "missing",
        "status",
        &[],
        Duration::from_millis(120),
    )
    .unwrap_err();
    assert_eq!(err.kind, diag::ipc::ClientErrorKind::Timeout);
    assert!(started.elapsed() < Duration::from_millis(1000));
    assert!(!base.path().join("s-missing").exists());
}

#[test]
fn devices_status_metrics_roundtrip_with_redacted_envelope() {
    let base = TempBase::new("basic");
    let wake = WakeHandle::new();
    let mut host = FakeHost {
        snapshot: Snapshot {
            offline: true,
            ..Default::default()
        },
        devices: vec![DeviceEntry::demo()],
        ..Default::default()
    };
    let mut runtime = Runtime::start_in("demo", base.path(), wake.clone()).expect("runtime");
    // Wake is optional but must be callable from a server thread without blocking.
    wake.set(|| {});

    let resp = call_ipc(&mut runtime, &mut host, base.path(), "demo", "devices", &[]);
    assert!(resp.ok);
    assert_eq!(resp.command, "devices");
    assert_eq!(resp.session, "demo");
    let envelope = resp.to_json();
    let keys: Vec<&str> = envelope
        .as_obj()
        .unwrap()
        .iter()
        .map(|(k, _)| k.as_str())
        .collect();
    assert_eq!(
        keys,
        ["schema", "ok", "command", "session", "data", "error"]
    );
    let devices = resp.data.get("devices").unwrap().as_arr().unwrap();
    assert_eq!(devices.len(), 1);
    let d = devices[0].as_obj().unwrap();
    let dkeys: Vec<&str> = d.iter().map(|(k, _)| k.as_str()).collect();
    assert_eq!(
        dkeys,
        [
            "transport_id",
            "connection",
            "status",
            "offline",
            "selectable"
        ]
    );
    assert_eq!(devices[0].get_str("transport_id"), Some("demo"));
    assert_eq!(devices[0].get_str("connection"), Some("demo"));
    assert!(!resp.data.to_json_string().contains("离线演示"));

    let status = call_ipc(&mut runtime, &mut host, base.path(), "demo", "status", &[]);
    assert!(status.ok);
    assert_eq!(status.data.get_str("state"), Some("home"));
    assert!(matches!(
        status.data.get("current_device"),
        Some(diag::json::Json::Null)
    ));
    assert!(matches!(
        status.data.get("max_size"),
        Some(diag::json::Json::Null)
    ));
    assert_eq!(status.data.get_str("error"), None);
    assert!(matches!(
        status.data.get("error"),
        Some(diag::json::Json::Null)
    ));
    let video = status.data.get("video").unwrap();
    assert_eq!(video.get_bool("active"), Some(false));
    assert_eq!(video.get_bool("paint_independent_of_decode"), Some(true));

    let metrics = call_ipc(&mut runtime, &mut host, base.path(), "demo", "metrics", &[]);
    assert!(metrics.ok);
    assert_eq!(metrics.data.get_str("state"), Some("home"));
    assert_eq!(
        metrics.data.get_bool("paint_independent_of_decode"),
        Some(true)
    );
    assert_eq!(
        metrics.data.get("decoded_frames").unwrap().as_u64(),
        Some(0)
    );
}

#[test]
fn select_binds_unique_listed_target_and_enters_readonly_preview() {
    let base = TempBase::new("select");
    let wake = WakeHandle::new();
    let mut host = FakeHost {
        snapshot: Snapshot::default(),
        devices: vec![
            DeviceEntry::new(1, "device", true),
            DeviceEntry::new(2, "device", false),
        ],
        ..Default::default()
    };
    let mut runtime = Runtime::start_in("s1", base.path(), wake).expect("runtime");

    let resp = call_ipc(&mut runtime, &mut host, base.path(), "s1", "select", &["2"]);
    assert!(resp.ok, "{}", resp.to_json().to_json_string());
    assert_eq!(host.selected, ["2"]);
    assert_eq!(resp.data.get_bool("readonly_preview"), Some(true));
    assert_eq!(
        resp.data.get("selected").unwrap().get_str("transport_id"),
        Some("2")
    );
    assert_eq!(
        resp.data.get("selected").unwrap().get_str("connection"),
        Some("wireless")
    );
    assert_eq!(resp.data.get("generation").unwrap().as_u64(), Some(1));

    let status = call_ipc(&mut runtime, &mut host, base.path(), "s1", "status", &[]);
    assert_eq!(status.data.get_str("state"), Some("preview"));
    assert_eq!(status.data.get_bool("input_armed"), Some(false));
    assert_eq!(
        status
            .data
            .get("current_device")
            .unwrap()
            .get_str("transport_id"),
        Some("2")
    );
    assert_eq!(status.data.get("generation").unwrap().as_u64(), Some(1));
    assert_eq!(status.data.get("bitrate_mbps").unwrap().as_u64(), Some(24));
    assert_eq!(status.data.get("max_size").unwrap().as_u64(), Some(0));
}

#[test]
fn select_explicit_max_size_applies_only_to_that_session_and_status_reports_native_zero() {
    let base = TempBase::new("select-max-size");
    let wake = WakeHandle::new();
    let mut host = FakeHost {
        snapshot: Snapshot::default(),
        devices: vec![DeviceEntry::new(1, "device", true)],
        ..Default::default()
    };
    let mut runtime = Runtime::start_in("s4", base.path(), wake).expect("runtime");
    let resp = call_ipc(
        &mut runtime,
        &mut host,
        base.path(),
        "s4",
        "select",
        &["1", "--max-size", "1600"],
    );
    assert!(resp.ok, "{}", resp.to_json().to_json_string());
    assert_eq!(host.selected_max_size, [Some(1600)]);
    assert_eq!(resp.data.get("max_size").unwrap().as_u64(), Some(1600));
    let status = call_ipc(&mut runtime, &mut host, base.path(), "s4", "status", &[]);
    assert_eq!(status.data.get("max_size").unwrap().as_u64(), Some(1600));

    // A plain select keeps the GUI's own choice; the CLI override was session-only.
    let again = call_ipc(&mut runtime, &mut host, base.path(), "s4", "select", &["1"]);
    assert!(again.ok, "{}", again.to_json().to_json_string());
    assert_eq!(host.selected_max_size, [Some(1600), None]);
    assert_eq!(again.data.get("max_size").unwrap().as_u64(), Some(0));
    let status = call_ipc(&mut runtime, &mut host, base.path(), "s4", "status", &[]);
    assert_eq!(status.data.get("max_size").unwrap().as_u64(), Some(0));

    let native = call_ipc(
        &mut runtime,
        &mut host,
        base.path(),
        "s4",
        "select",
        &["1", "--max-size", "0"],
    );
    assert!(native.ok);
    assert_eq!(native.data.get("max_size").unwrap().as_u64(), Some(0));
}

#[test]
fn offline_demo_select_with_max_size_reports_status_and_back_clears_it() {
    let base = TempBase::new("offline-max-size");
    let wake = WakeHandle::new();
    let mut host = FakeHost {
        snapshot: Snapshot {
            offline: true,
            ..Default::default()
        },
        devices: vec![DeviceEntry::demo()],
        ..Default::default()
    };
    let mut runtime = Runtime::start_in("s5", base.path(), wake).expect("runtime");
    let resp = call_ipc(
        &mut runtime,
        &mut host,
        base.path(),
        "s5",
        "select",
        &["demo", "--max-size", "1600"],
    );
    assert!(resp.ok, "{}", resp.to_json().to_json_string());
    assert_eq!(host.selected, ["demo"]);
    assert_eq!(host.selected_max_size, [Some(1600)]);
    assert_eq!(resp.data.get("max_size").unwrap().as_u64(), Some(1600));
    let status = call_ipc(&mut runtime, &mut host, base.path(), "s5", "status", &[]);
    assert_eq!(status.data.get_str("state"), Some("preview"));
    assert_eq!(status.data.get("max_size").unwrap().as_u64(), Some(1600));

    let plain = call_ipc(
        &mut runtime,
        &mut host,
        base.path(),
        "s5",
        "select",
        &["demo"],
    );
    assert!(plain.ok, "{}", plain.to_json().to_json_string());
    assert_eq!(plain.data.get("max_size").unwrap().as_u64(), Some(0));
    let back = call_ipc(&mut runtime, &mut host, base.path(), "s5", "back", &[]);
    assert!(back.ok);
    let status = call_ipc(&mut runtime, &mut host, base.path(), "s5", "status", &[]);
    assert!(matches!(
        status.data.get("max_size"),
        Some(diag::json::Json::Null)
    ));
}

#[test]
fn select_rejects_unknown_ambiguous_and_not_ready_targets_without_mutating() {
    let base = TempBase::new("select-neg");
    let wake = WakeHandle::new();
    let mut dup_a = DeviceEntry::new(3, "device", true);
    let mut dup_b = DeviceEntry::new(3, "device", true);
    dup_a.connection = "usb";
    dup_b.connection = "usb";
    let mut host = FakeHost {
        snapshot: Snapshot::default(),
        devices: vec![
            DeviceEntry::new(1, "device", true),
            dup_a,
            dup_b,
            DeviceEntry::new(4, "unauthorized", true),
        ],
        ..Default::default()
    };
    let mut runtime = Runtime::start_in("s2", base.path(), wake).expect("runtime");
    for (target, code) in [
        ("99", "unknown_target"),
        ("3", "ambiguous_target"),
        ("4", "target_not_ready"),
        ("demo", "unknown_target"),
    ] {
        let resp = call_ipc(
            &mut runtime,
            &mut host,
            base.path(),
            "s2",
            "select",
            &[target],
        );
        assert!(!resp.ok, "target {target}");
        assert_eq!(resp.data, diag::json::Json::Null);
        assert_eq!(
            resp.error.as_ref().map(|e| e.code.as_str()),
            Some(code),
            "target {target}"
        );
        assert!(host.selected.is_empty(), "target {target} must not select");
    }
    assert_eq!(host.snapshot.generation, 0);
    assert_eq!(host.snapshot.state, State::Home);
}

#[test]
fn stop_and_back_are_idempotent_and_never_arm_input() {
    let base = TempBase::new("stop-back");
    let wake = WakeHandle::new();
    let mut host = FakeHost {
        snapshot: Snapshot {
            state: State::Armed,
            input_armed: true,
            session_active: true,
            generation: 5,
            bitrate_mbps: Some(24),
            current_device: Some(DeviceEntry::new(1, "device", true)),
            ..Default::default()
        },
        ..Default::default()
    };
    let mut runtime = Runtime::start_in("s3", base.path(), wake).expect("runtime");

    let stop = call_ipc(&mut runtime, &mut host, base.path(), "s3", "stop", &[]);
    assert!(stop.ok);
    assert_eq!(stop.data.get_bool("stopped"), Some(true));
    assert_eq!(stop.data.get_bool("input_armed"), Some(false));
    assert_eq!(stop.data.get_str("state"), Some("preview"));
    let stop_again = call_ipc(&mut runtime, &mut host, base.path(), "s3", "stop", &[]);
    assert!(stop_again.ok);
    assert_eq!(host.stopped, 2);

    let back = call_ipc(&mut runtime, &mut host, base.path(), "s3", "back", &[]);
    assert!(back.ok);
    assert_eq!(back.data.get_str("state"), Some("home"));
    assert_eq!(back.data.get("generation").unwrap().as_u64(), Some(5));
    assert_eq!(host.backed, 1);
    let back_again = call_ipc(&mut runtime, &mut host, base.path(), "s3", "back", &[]);
    assert!(back_again.ok);
    assert_eq!(host.backed, 2);
}

#[test]
fn capture_requires_current_displayed_frame_and_writes_fixed_ppm_only_when_asked() {
    let base = TempBase::new("capture");
    let wake = WakeHandle::new();
    let mut host = FakeHost {
        snapshot: Snapshot {
            generation: 2,
            session_active: true,
            state: State::Preview,
            frame_shown: true,
            displayed_frame_ready: false,
            width: Some(2),
            height: Some(2),
            frame_seq: 9,
            ..Default::default()
        },
        frame: Some(FakeFrame {
            size: [2, 2],
            pts: 1234,
            seq: 9,
            planes: [vec![16, 235, 235, 16], vec![128], vec![128]],
        }),
        ..Default::default()
    };
    let session_dir = base.path().join("s-cap");
    let mut runtime = Runtime::start_in("cap", base.path(), wake).expect("runtime");
    assert!(
        !session_dir.join("captures").exists(),
        "diagnostics startup must not collect frames"
    );

    let denied = call_ipc(&mut runtime, &mut host, base.path(), "cap", "capture", &[]);
    assert!(!denied.ok);
    assert_eq!(
        denied.error.as_ref().map(|e| e.code.as_str()),
        Some("no_displayed_frame")
    );
    assert!(!session_dir.join("captures").exists());

    host.snapshot.displayed_frame_ready = true;
    let ok = call_ipc(&mut runtime, &mut host, base.path(), "cap", "capture", &[]);
    assert!(ok.ok, "{}", ok.to_json().to_json_string());
    let expected_path = session_dir.join("captures").join("current.ppm");
    assert_eq!(
        ok.data.get_str("path"),
        Some(expected_path.to_string_lossy().as_ref())
    );
    assert_eq!(ok.data.get_str("format"), Some("ppm"));
    assert_eq!(ok.data.get("width").unwrap().as_u64(), Some(2));
    assert_eq!(ok.data.get("height").unwrap().as_u64(), Some(2));
    assert_eq!(ok.data.get("frame_seq").unwrap().as_u64(), Some(9));
    assert_eq!(ok.data.get("frame_pts_us").unwrap().as_u64(), Some(1234));
    assert_eq!(ok.data.get("generation").unwrap().as_u64(), Some(2));
    let bytes = std::fs::read(&expected_path).expect("capture file");
    assert_eq!(
        ok.data.get("bytes").unwrap().as_u64(),
        Some(bytes.len() as u64)
    );
    assert_eq!(
        &bytes[..],
        b"P6\n2 2\n255\n\x00\x00\x00\xff\xff\xff\xff\xff\xff\x00\x00\x00"
    );

    // A path argument is rejected before it can reach the host.
    let path_arg = call_ipc(
        &mut runtime,
        &mut host,
        base.path(),
        "cap",
        "capture",
        &["C:\\Windows\\Temp\\evil.ppm"],
    );
    assert!(!path_arg.ok);
    assert_eq!(
        path_arg.error.as_ref().map(|e| e.code.as_str()),
        Some("bad_arguments")
    );
}

#[test]
fn trace_start_stop_and_bounds_are_bounded_read_only_timeline() {
    let base = TempBase::new("trace");
    let wake = WakeHandle::new();
    let mut host = FakeHost {
        snapshot: Snapshot {
            offline: true,
            state: State::Preview,
            generation: 4,
            session_active: true,
            video_epoch: 2,
            decoded_frames: 10,
            painted_frames: 8,
            skipped_frames: 2,
            displayed_frame_ready: true,
            ..Default::default()
        },
        devices: vec![DeviceEntry::demo()],
        ..Default::default()
    };
    let mut runtime =
        Runtime::start_in_with_trace("tr", base.path(), wake, Duration::from_millis(10), 3)
            .expect("runtime");

    let never = call_ipc(
        &mut runtime,
        &mut host,
        base.path(),
        "tr",
        "trace-stop",
        &[],
    );
    assert!(!never.ok);
    assert_eq!(
        never.error.as_ref().map(|e| e.code.as_str()),
        Some("trace_not_active")
    );

    let started = call_ipc(
        &mut runtime,
        &mut host,
        base.path(),
        "tr",
        "trace-start",
        &[],
    );
    assert!(started.ok, "{}", started.to_json().to_json_string());
    assert_eq!(started.data.get_bool("active"), Some(true));
    assert_eq!(started.data.get("interval_ms").unwrap().as_u64(), Some(10));
    assert_eq!(started.data.get("max_samples").unwrap().as_u64(), Some(3));
    assert_eq!(started.data.get("sample_count").unwrap().as_u64(), Some(1));
    assert_eq!(started.data.get("generation").unwrap().as_u64(), Some(4));
    assert_eq!(started.data.get_str("state"), Some("preview"));

    for step in 0..8u64 {
        host.snapshot.decoded_frames += 1;
        host.snapshot.painted_frames += 1;
        std::thread::sleep(Duration::from_millis(14));
        runtime.poll(&mut host);
        let _ = step;
    }
    let status = call_ipc(&mut runtime, &mut host, base.path(), "tr", "status", &[]);
    let trace = status.data.get("trace").unwrap();
    assert_eq!(trace.get_bool("active"), Some(false));
    assert_eq!(trace.get("sample_count").unwrap().as_u64(), Some(3));
    assert_eq!(trace.get_str("stopped_reason"), Some("limit_reached"));

    let stopped = call_ipc(
        &mut runtime,
        &mut host,
        base.path(),
        "tr",
        "trace-stop",
        &[],
    );
    assert!(stopped.ok);
    assert_eq!(stopped.data.get_bool("active"), Some(false));
    assert_eq!(
        stopped.data.get_str("stopped_reason"),
        Some("limit_reached")
    );
    assert_eq!(stopped.data.get("sample_count").unwrap().as_u64(), Some(3));
    let samples = stopped.data.get("samples").unwrap().as_arr().unwrap();
    assert_eq!(samples.len(), 3);
    let mut last_t = 0;
    for sample in samples {
        let t = sample.get("t_ms").unwrap().as_u64().unwrap();
        assert!(t >= last_t, "timeline timestamps must not go backwards");
        last_t = t;
        assert_eq!(sample.get("generation").unwrap().as_u64(), Some(4));
        assert_eq!(sample.get_str("state"), Some("preview"));
        assert!(sample.get("video_epoch").unwrap().as_u64().is_some());
        assert!(sample.get("decoded_frames").unwrap().as_u64().is_some());
        assert!(sample.get("painted_frames").unwrap().as_u64().is_some());
        assert!(sample.get("skipped_frames").unwrap().as_u64().is_some());
        assert_eq!(sample.get_bool("displayed_frame_ready"), Some(true));
        assert_eq!(sample.get_bool("error"), Some(false));
    }
    // Retrieving after auto-stop returns the same bounded trace.
    let stopped_again = call_ipc(
        &mut runtime,
        &mut host,
        base.path(),
        "tr",
        "trace-stop",
        &[],
    );
    assert!(stopped_again.ok);
    assert_eq!(
        stopped_again.data.get("sample_count").unwrap().as_u64(),
        Some(3)
    );
}

#[test]
fn trace_start_twice_while_active_is_rejected() {
    let base = TempBase::new("trace-active");
    let mut host = FakeHost::default();
    let mut runtime = Runtime::start_in_with_trace(
        "tra",
        base.path(),
        WakeHandle::new(),
        Duration::from_secs(10),
        240,
    )
    .expect("runtime");
    let started = call_ipc(
        &mut runtime,
        &mut host,
        base.path(),
        "tra",
        "trace-start",
        &[],
    );
    assert!(started.ok);
    let again = call_ipc(
        &mut runtime,
        &mut host,
        base.path(),
        "tra",
        "trace-start",
        &[],
    );
    assert!(!again.ok);
    assert_eq!(
        again.error.as_ref().map(|e| e.code.as_str()),
        Some("trace_active")
    );
}

#[test]
fn trace_stop_requests_stop_and_redacts_raw_session_error() {
    let base = TempBase::new("trace2");
    let wake = WakeHandle::new();
    let mut host = FakeHost {
        snapshot: Snapshot {
            state: State::Error,
            generation: 1,
            session_active: true,
            error: Some("SECRET_SERIAL_ABC raw failure".into()),
            ..Default::default()
        },
        devices: vec![DeviceEntry::new(1, "device", true)],
        ..Default::default()
    };
    let mut runtime =
        Runtime::start_in_with_trace("tr2", base.path(), wake, Duration::from_millis(50), 240)
            .expect("runtime");
    let status = call_ipc(&mut runtime, &mut host, base.path(), "tr2", "status", &[]);
    assert!(!status
        .to_json()
        .to_json_string()
        .contains("SECRET_SERIAL_ABC"));
    assert_eq!(
        status.data.get("error").and_then(|e| e.get_str("code")),
        Some("session_error")
    );

    let started = call_ipc(
        &mut runtime,
        &mut host,
        base.path(),
        "tr2",
        "trace-start",
        &[],
    );
    assert!(started.ok);
    std::thread::sleep(Duration::from_millis(65));
    runtime.poll(&mut host);
    let stopped = call_ipc(
        &mut runtime,
        &mut host,
        base.path(),
        "tr2",
        "trace-stop",
        &[],
    );
    assert!(stopped.ok);
    assert_eq!(stopped.data.get_bool("active"), Some(false));
    assert_eq!(stopped.data.get_str("stopped_reason"), Some("requested"));
    let samples = stopped.data.get("samples").unwrap().as_arr().unwrap();
    assert!(samples.len() >= 2);
    assert!(samples.iter().all(|s| s.get_bool("error") == Some(true)));
    assert!(!stopped
        .to_json()
        .to_json_string()
        .contains("SECRET_SERIAL_ABC"));
    assert!(stopped.data.get("duration_ms").unwrap().as_u64().is_some());

    let restarted = call_ipc(
        &mut runtime,
        &mut host,
        base.path(),
        "tr2",
        "trace-start",
        &[],
    );
    assert!(restarted.ok);
    assert_eq!(restarted.data.get_bool("active"), Some(true));
    assert_eq!(
        restarted.data.get("sample_count").unwrap().as_u64(),
        Some(1)
    );
    // Trace is read-only: no selection/input/back side effects.
    assert!(host.selected.is_empty());
    assert_eq!(host.stopped, 0);
    assert_eq!(host.backed, 0);
}

#[test]
fn session_is_singleton_and_recovers_after_clean_shutdown() {
    let base = TempBase::new("lock");
    let first = Runtime::start_in("one", base.path(), WakeHandle::new()).expect("first runtime");
    let second = Runtime::start_in("one", base.path(), WakeHandle::new());
    assert!(second.is_err(), "a second GUI must not share a session");
    drop(first);
    let third = Runtime::start_in("one", base.path(), WakeHandle::new())
        .expect("stale lock file must not block a new session");
    drop(third);
    for bad in ["", "a/b", "..", "with space", "中文", &"a".repeat(33)] {
        assert!(
            Runtime::start_in(bad, base.path(), WakeHandle::new()).is_err(),
            "session {bad:?} must be rejected"
        );
    }
}

#[test]
fn expired_request_never_executes_late() {
    let base = TempBase::new("expire");
    let wake = WakeHandle::new();
    let mut host = FakeHost {
        snapshot: Snapshot {
            state: Snapshot::default().state,
            ..Default::default()
        },
        devices: vec![DeviceEntry::demo()],
        ..Default::default()
    };
    host.snapshot.offline = true;
    let mut runtime = Runtime::start_in("exp", base.path(), wake).expect("runtime");
    let base_owned = base.path().to_path_buf();
    let worker = std::thread::spawn(move || {
        diag::ipc::client_request_in(
            &base_owned,
            "exp",
            "select",
            &["demo".to_owned()],
            Duration::from_millis(120),
        )
    });
    let err = worker.join().unwrap().unwrap_err();
    assert_eq!(err.kind, diag::ipc::ClientErrorKind::Timeout);
    // The request may already sit in the GUI queue; it must expire instead of running.
    runtime.poll(&mut host);
    assert!(host.selected.is_empty());
    assert_eq!(host.snapshot.generation, 0);
}

#[test]
fn malformed_and_invalid_requests_rejected_or_ignored_without_host_side_effects() {
    let base = TempBase::new("badreq");
    let wake = WakeHandle::new();
    let mut host = FakeHost {
        snapshot: Snapshot {
            offline: true,
            ..Default::default()
        },
        devices: vec![DeviceEntry::demo()],
        ..Default::default()
    };
    let mut runtime = Runtime::start_in("bad", base.path(), wake).expect("runtime");
    let session_dir = base.path().join("s-bad");
    std::fs::write(session_dir.join("req-garbage.json"), b"not json").unwrap();
    std::fs::write(session_dir.join("tmp-old.part"), b"leftover").unwrap();

    let unknown = call_ipc(&mut runtime, &mut host, base.path(), "bad", "tap", &[]);
    assert!(!unknown.ok);
    assert_eq!(
        unknown.error.as_ref().map(|e| e.code.as_str()),
        Some("unknown_command")
    );
    let extra = call_ipc(
        &mut runtime,
        &mut host,
        base.path(),
        "bad",
        "select",
        &["demo", "x"],
    );
    assert!(!extra.ok);
    assert_eq!(
        extra.error.as_ref().map(|e| e.code.as_str()),
        Some("bad_arguments")
    );
    let bad_max = call_ipc(
        &mut runtime,
        &mut host,
        base.path(),
        "bad",
        "select",
        &["demo", "--max-size", "1200"],
    );
    assert!(!bad_max.ok);
    assert_eq!(
        bad_max.error.as_ref().map(|e| e.code.as_str()),
        Some("bad_arguments")
    );
    let key = call_ipc(&mut runtime, &mut host, base.path(), "bad", "key", &["A"]);
    assert!(!key.ok);
    assert_eq!(key.data, diag::json::Json::Null);
    assert!(host.selected.is_empty());
    assert_eq!(host.stopped, 0);
    assert_eq!(host.backed, 0);
    assert_eq!(host.closed, 0);
}

#[test]
fn close_responds_before_requesting_window_close() {
    let base = TempBase::new("close");
    let wake = WakeHandle::new();
    let mut host = FakeHost::default();
    let mut runtime = Runtime::start_in("cls", base.path(), wake).expect("runtime");
    let resp = call_ipc(&mut runtime, &mut host, base.path(), "cls", "close", &[]);
    assert!(resp.ok);
    assert_eq!(resp.data.get_bool("closing"), Some(true));
    assert_eq!(host.closed, 1);
}

#[cfg(unix)]
#[test]
fn private_session_directory_uses_owner_only_mode() {
    use std::os::unix::fs::PermissionsExt;
    let base = TempBase::new("perm");
    let runtime = Runtime::start_in("perm", base.path(), WakeHandle::new()).expect("runtime");
    let meta = std::fs::symlink_metadata(base.path().join("s-perm")).unwrap();
    assert_eq!(meta.permissions().mode() & 0o777, 0o700);
    drop(runtime);
}

#[test]
fn metrics_reports_bounded_pipeline_latency_summary() {
    let base = TempBase::new("latency-metrics");
    let wake = WakeHandle::new();
    let mut host = FakeHost::default();
    let mut runtime = Runtime::start_in("lat", base.path(), wake).expect("runtime");
    let resp = call_ipc(&mut runtime, &mut host, base.path(), "lat", "metrics", &[]);
    assert!(resp.ok, "{}", resp.to_json().to_json_string());
    let latency = resp
        .data
        .get("latency")
        .expect("metrics must expose bounded latency summary");
    assert_eq!(
        latency
            .get("window_samples")
            .and_then(diag::json::Json::as_u64),
        Some(240)
    );
    for name in [
        "decode_call",
        "decoded_to_publish",
        "publish_to_prepare",
        "prepare_to_paint",
        "publish_to_paint",
        "armed_input_to_control_write",
        "oldest_mapped_message_to_dispatch",
    ] {
        let segment = latency
            .get(name)
            .unwrap_or_else(|| panic!("missing {name}"));
        assert_eq!(
            segment.get("samples").and_then(diag::json::Json::as_u64),
            Some(0),
            "{name}"
        );
        assert!(matches!(
            segment.get("p50_us"),
            Some(diag::json::Json::Null)
        ));
    }
}

#[test]
fn metrics_latency_reports_percentiles_from_injected_pipeline_samples() {
    let base = TempBase::new("latency-values");
    let wake = WakeHandle::new();
    let mut host = FakeHost::default();
    for us in [100u64, 200, 300, 400] {
        record_latency(&host.latency, latency::Segment::DecodeCall, us);
    }
    let frame_base = Instant::now();
    host.latency
        .record_prepare(7, frame_base, frame_base + Duration::from_micros(40));
    host.latency
        .record_paint(7, frame_base + Duration::from_micros(55));
    record_latency(&host.latency, latency::Segment::DecodedToPublish, 9);
    record_latency(
        &host.latency,
        latency::Segment::ArmedInputToControlWrite,
        12,
    );
    record_latency(
        &host.latency,
        latency::Segment::OldestMappedMessageToDispatch,
        17,
    );
    let mut runtime = Runtime::start_in("latv", base.path(), wake).expect("runtime");
    let resp = call_ipc(&mut runtime, &mut host, base.path(), "latv", "metrics", &[]);
    assert!(resp.ok, "{}", resp.to_json().to_json_string());
    let latency = resp.data.get("latency").unwrap();
    assert_eq!(latency.get("window_samples").unwrap().as_u64(), Some(240));
    let decode = latency.get("decode_call").unwrap();
    assert_eq!(decode.get("samples").unwrap().as_u64(), Some(4));
    assert_eq!(decode.get("p50_us").unwrap().as_u64(), Some(200));
    assert_eq!(decode.get("p95_us").unwrap().as_u64(), Some(400));
    assert_eq!(decode.get("max_us").unwrap().as_u64(), Some(400));
    for (name, expected) in [
        ("decoded_to_publish", 9u64),
        ("publish_to_prepare", 40),
        ("prepare_to_paint", 15),
        ("publish_to_paint", 55),
        ("armed_input_to_control_write", 12),
        ("oldest_mapped_message_to_dispatch", 17),
    ] {
        let segment = latency.get(name).unwrap();
        assert_eq!(segment.get("samples").unwrap().as_u64(), Some(1), "{name}");
        assert_eq!(
            segment.get("p50_us").unwrap().as_u64(),
            Some(expected),
            "{name}"
        );
        assert_eq!(
            segment.get("p95_us").unwrap().as_u64(),
            Some(expected),
            "{name}"
        );
        assert_eq!(
            segment.get("max_us").unwrap().as_u64(),
            Some(expected),
            "{name}"
        );
    }
}

#[test]
fn trace_stop_reports_trace_window_latency_and_keeps_recent_separate() {
    let base = TempBase::new("latency-trace");
    let wake = WakeHandle::new();
    let mut host = FakeHost::default();
    record_latency(&host.latency, latency::Segment::DecodeCall, 1000);
    let mut runtime = Runtime::start_in("ltrace", base.path(), wake).expect("runtime");
    let started = call_ipc(
        &mut runtime,
        &mut host,
        base.path(),
        "ltrace",
        "trace-start",
        &[],
    );
    assert!(started.ok);
    record_latency(&host.latency, latency::Segment::DecodeCall, 2000);
    let frame_base = Instant::now();
    host.latency
        .record_prepare(1, frame_base, frame_base + Duration::from_micros(10));
    host.latency
        .record_paint(1, frame_base + Duration::from_micros(25));
    record_latency(&host.latency, latency::Segment::ArmedInputToControlWrite, 7);

    let stopped = call_ipc(
        &mut runtime,
        &mut host,
        base.path(),
        "ltrace",
        "trace-stop",
        &[],
    );
    assert!(stopped.ok, "{}", stopped.to_json().to_json_string());
    let latency = stopped.data.get("latency").unwrap();
    let decode = latency.get("decode_call").unwrap();
    assert_eq!(decode.get("samples").unwrap().as_u64(), Some(1));
    assert_eq!(decode.get("p50_us").unwrap().as_u64(), Some(2000));
    assert_eq!(decode.get("max_us").unwrap().as_u64(), Some(2000));
    assert_eq!(
        latency
            .get("publish_to_paint")
            .unwrap()
            .get("max_us")
            .unwrap()
            .as_u64(),
        Some(25)
    );
    assert_eq!(
        latency
            .get("armed_input_to_control_write")
            .unwrap()
            .get("max_us")
            .unwrap()
            .as_u64(),
        Some(7)
    );

    // Repeated reads keep the trace-window summary stable and ignore new samples.
    record_latency(&host.latency, latency::Segment::DecodeCall, 5000);
    let repeated = call_ipc(
        &mut runtime,
        &mut host,
        base.path(),
        "ltrace",
        "trace-stop",
        &[],
    );
    assert!(repeated.ok);
    let decode = repeated
        .data
        .get("latency")
        .unwrap()
        .get("decode_call")
        .unwrap();
    assert_eq!(decode.get("samples").unwrap().as_u64(), Some(1));
    assert_eq!(decode.get("max_us").unwrap().as_u64(), Some(2000));

    // `metrics` describes the recent current-session window, not only the trace.
    let metrics = call_ipc(
        &mut runtime,
        &mut host,
        base.path(),
        "ltrace",
        "metrics",
        &[],
    );
    let recent = metrics
        .data
        .get("latency")
        .unwrap()
        .get("decode_call")
        .unwrap();
    assert_eq!(recent.get("samples").unwrap().as_u64(), Some(3));
    assert_eq!(recent.get("p50_us").unwrap().as_u64(), Some(2000));
    assert_eq!(recent.get("max_us").unwrap().as_u64(), Some(5000));
}

#[test]
fn max_capacity_trace_with_latency_stays_bounded_and_parseable() {
    let base = TempBase::new("trace-max-latency");
    let wake = WakeHandle::new();
    let mut host = FakeHost {
        snapshot: Snapshot {
            offline: true,
            state: State::Preview,
            generation: 3,
            session_active: true,
            ..Default::default()
        },
        devices: vec![DeviceEntry::demo()],
        ..Default::default()
    };
    let mut runtime =
        Runtime::start_in_with_trace("tmax", base.path(), wake, Duration::from_millis(1), 240)
            .expect("runtime");
    let started = call_ipc(
        &mut runtime,
        &mut host,
        base.path(),
        "tmax",
        "trace-start",
        &[],
    );
    assert!(started.ok, "{}", started.to_json().to_json_string());
    assert_eq!(started.data.get("max_samples").unwrap().as_u64(), Some(240));
    for us in 0..300u64 {
        record_latency(&host.latency, latency::Segment::DecodeCall, us);
        record_latency(
            &host.latency,
            latency::Segment::ArmedInputToControlWrite,
            us + 1,
        );
    }
    let deadline = Instant::now() + Duration::from_secs(3);
    loop {
        let status = call_ipc(&mut runtime, &mut host, base.path(), "tmax", "status", &[]);
        let trace = status.data.get("trace").unwrap();
        if trace.get_bool("active") == Some(false) {
            assert_eq!(trace.get_str("stopped_reason"), Some("limit_reached"));
            assert_eq!(trace.get("sample_count").unwrap().as_u64(), Some(240));
            break;
        }
        assert!(
            Instant::now() < deadline,
            "trace did not reach sample limit"
        );
        let spin = Instant::now();
        while spin.elapsed() < Duration::from_millis(2) {
            runtime.poll(&mut host);
            std::thread::yield_now();
        }
    }
    let stopped = call_ipc(
        &mut runtime,
        &mut host,
        base.path(),
        "tmax",
        "trace-stop",
        &[],
    );
    assert!(stopped.ok);
    let samples = stopped.data.get("samples").unwrap().as_arr().unwrap();
    assert_eq!(samples.len(), 240);
    let latency = stopped.data.get("latency").unwrap();
    assert_eq!(latency.get("window_samples").unwrap().as_u64(), Some(240));
    assert_eq!(
        latency
            .get("decode_call")
            .unwrap()
            .get("samples")
            .unwrap()
            .as_u64(),
        Some(240),
        "latency ring is bounded to the same window"
    );
    let line = stopped.to_line();
    assert!(line.is_ascii(), "IPC output must stay ASCII JSON");
    assert!(
        line.len() < 256 * 1024,
        "max trace response {} bytes exceeds IPC limit",
        line.len()
    );
    let parsed = diag::Response::parse(&line).expect("full trace response parses");
    assert!(parsed.ok);
    assert_eq!(
        parsed.data.get("samples").unwrap().as_arr().unwrap().len(),
        240
    );
    assert_eq!(
        parsed
            .data
            .get("latency")
            .unwrap()
            .get("window_samples")
            .unwrap()
            .as_u64(),
        Some(240)
    );
}

#[test]
fn displayed_frame_gate_and_state_mapping_are_explicit() {
    assert!(diag::displayed_frame_ready(true, true, 9, true, 9));
    assert!(
        !diag::displayed_frame_ready(true, true, 9, true, 8),
        "a newer decoded frame must be painted before capture"
    );
    assert!(!diag::displayed_frame_ready(true, true, 9, false, 9));
    assert!(!diag::displayed_frame_ready(false, true, 9, true, 9));
    assert!(!diag::displayed_frame_ready(true, false, 9, true, 9));
    assert!(!diag::displayed_frame_ready(true, true, 0, true, 0));
    assert_eq!(diag::session_state(false, true, true, true), State::Home);
    assert_eq!(diag::session_state(true, true, true, true), State::Error);
    assert_eq!(diag::session_state(true, false, true, true), State::Armed);
    assert_eq!(diag::session_state(true, false, false, true), State::Frozen);
    assert_eq!(
        diag::session_state(true, false, false, false),
        State::Preview
    );
}

#[test]
fn status_reports_gui_instance_requested_values_and_unknown_environment() {
    let base = TempBase::new("instance-env");
    let wake = WakeHandle::new();
    let mut host = FakeHost {
        snapshot: Snapshot {
            bitrate_mbps: Some(24),
            max_size: Some(0),
            generation: 3,
            ..Default::default()
        },
        ..Default::default()
    };
    let mut runtime = Runtime::start_in("inst", base.path(), wake).expect("runtime");
    let status = call_ipc(&mut runtime, &mut host, base.path(), "inst", "status", &[]);
    assert!(status.ok, "{}", status.to_json().to_json_string());

    let instance = status.data.get("instance").expect("instance context");
    assert_eq!(
        instance.get("pid").and_then(diag::json::Json::as_u64),
        Some(std::process::id() as u64)
    );
    assert!(instance
        .get("process_name")
        .and_then(diag::json::Json::as_str)
        .is_some_and(|name| { !name.is_empty() && !name.contains('/') && !name.contains('\\') }));
    assert!(instance
        .get("started_at_ms")
        .and_then(diag::json::Json::as_u64)
        .is_some_and(|ms| ms > 1_600_000_000_000));
    let start_id = instance
        .get_str("start_id")
        .expect("startup identity")
        .to_owned();
    assert!(!start_id.is_empty());

    let requested = status.data.get("requested").expect("requested values");
    assert_eq!(
        requested
            .get("bitrate_mbps")
            .and_then(diag::json::Json::as_u64),
        Some(24)
    );
    assert_eq!(
        requested.get("max_size").and_then(diag::json::Json::as_u64),
        Some(0)
    );
    assert_eq!(requested.get_str("renderer"), Some("wgpu"));
    assert_eq!(requested.get_str("backend"), Some("auto"));
    assert_eq!(requested.get_str("present_mode"), Some("auto_vsync"));
    assert_eq!(
        requested
            .get("max_frame_latency")
            .and_then(diag::json::Json::as_u64),
        Some(2)
    );

    let environment = status.data.get("environment").expect("environment");
    for key in [
        "backend",
        "gpu_class",
        "refresh_hz",
        "window_size",
        "display_size",
        "scale",
        "native_scale",
        "focused",
        "minimized",
        "fullscreen",
        "remote_session",
        "session_class",
    ] {
        assert_eq!(
            environment.get_str(key),
            Some("unknown"),
            "unreadable/absent value must be explicitly unknown: {key}"
        );
    }

    // The same GUI instance is reported across CLI commands.
    let status_again = call_ipc(&mut runtime, &mut host, base.path(), "inst", "status", &[]);
    assert_eq!(
        status_again.data.get("instance"),
        status.data.get("instance")
    );
    let metrics = call_ipc(&mut runtime, &mut host, base.path(), "inst", "metrics", &[]);
    assert_eq!(metrics.data.get("instance"), status.data.get("instance"));
    assert_eq!(
        metrics
            .data
            .get("instance")
            .and_then(|i| i.get_str("start_id")),
        Some(start_id.as_str())
    );
    assert!(
        !status
            .to_json()
            .to_json_string()
            .contains(base.path().to_string_lossy().as_ref()),
        "diagnostics output must not include local paths"
    );
}

#[test]
fn status_reports_known_environment_and_unknown_missing_fields() {
    let base = TempBase::new("known-env");
    let wake = WakeHandle::new();
    let mut host = FakeHost::default();
    host.snapshot.environment = diag::Environment {
        backend: Some("vulkan".into()),
        gpu_class: Some("discrete_gpu".into()),
        refresh_hz: Some(60),
        window_size: Some([1110, 680]),
        display_size: Some([1920, 1080]),
        scale: Some(1.25),
        native_scale: Some(1.0),
        focused: Some(true),
        minimized: Some(false),
        fullscreen: Some(true),
        remote_session: Some(true),
        session_class: Some("remote_disconnected".into()),
    };
    let mut runtime = Runtime::start_in("env2", base.path(), wake).expect("runtime");
    let status = call_ipc(&mut runtime, &mut host, base.path(), "env2", "status", &[]);
    let env = status.data.get("environment").expect("environment");
    assert_eq!(env.get_str("backend"), Some("vulkan"));
    assert_eq!(env.get_str("gpu_class"), Some("discrete_gpu"));
    assert_eq!(env.get("refresh_hz").unwrap().as_u64(), Some(60));
    assert_eq!(
        env.get("window_size").unwrap().as_arr().unwrap(),
        [diag::json::Json::UInt(1110), diag::json::Json::UInt(680)]
    );
    assert_eq!(
        env.get("display_size").unwrap().as_arr().unwrap(),
        [diag::json::Json::UInt(1920), diag::json::Json::UInt(1080)]
    );
    assert_eq!(env.get_str("scale"), Some("1.250"));
    assert_eq!(env.get_str("native_scale"), Some("1.000"));
    assert_eq!(env.get_bool("focused"), Some(true));
    assert_eq!(env.get_bool("minimized"), Some(false));
    assert_eq!(env.get_bool("fullscreen"), Some(true));
    assert_eq!(env.get_bool("remote_session"), Some(true));
    assert_eq!(env.get_str("session_class"), Some("remote_disconnected"));

    host.snapshot.environment.refresh_hz = None;
    host.snapshot.environment.window_size = None;
    host.snapshot.environment.scale = Some(f32::NAN);
    host.snapshot.environment.focused = None;
    host.snapshot.environment.session_class = None;
    let status = call_ipc(&mut runtime, &mut host, base.path(), "env2", "status", &[]);
    let env = status.data.get("environment").expect("environment");
    assert_eq!(env.get_str("refresh_hz"), Some("unknown"));
    assert_eq!(env.get_str("window_size"), Some("unknown"));
    assert_eq!(env.get_str("scale"), Some("unknown"));
    assert_eq!(env.get_str("focused"), Some("unknown"));
    assert_eq!(env.get_str("session_class"), Some("unknown"));
    assert_eq!(env.get_str("backend"), Some("vulkan"));
}

#[test]
fn trace_marks_instance_generation_focus_minimized_remote_and_qpc_bounds() {
    let base = TempBase::new("trace-env");
    let wake = WakeHandle::new();
    let mut host = FakeHost {
        snapshot: Snapshot {
            state: State::Preview,
            generation: 4,
            session_active: true,
            ..Default::default()
        },
        devices: vec![DeviceEntry::demo()],
        ..Default::default()
    };
    host.snapshot.environment.focused = Some(false);
    host.snapshot.environment.minimized = Some(false);
    host.snapshot.environment.remote_session = Some(true);
    host.snapshot.environment.session_class = Some("remote_disconnected".into());
    let mut runtime =
        Runtime::start_in_with_trace("tenv", base.path(), wake, Duration::from_millis(10), 16)
            .expect("runtime");
    let started = call_ipc(
        &mut runtime,
        &mut host,
        base.path(),
        "tenv",
        "trace-start",
        &[],
    );
    assert!(started.ok, "{}", started.to_json().to_json_string());
    let traced_start_id = started
        .data
        .get("instance")
        .and_then(|i| i.get_str("start_id"))
        .expect("trace instance")
        .to_owned();
    assert!(!traced_start_id.is_empty());
    if cfg!(windows) {
        assert!(
            started
                .data
                .get("started_qpc_us")
                .and_then(diag::json::Json::as_u64)
                .is_some(),
            "Windows shared QPC start must be reported"
        );
    }

    host.snapshot.generation = 5;
    host.snapshot.environment.focused = Some(true);
    host.snapshot.environment.minimized = Some(true);
    let deadline = Instant::now() + Duration::from_secs(2);
    loop {
        std::thread::sleep(Duration::from_millis(12));
        runtime.poll(&mut host);
        let status = call_ipc(&mut runtime, &mut host, base.path(), "tenv", "status", &[]);
        let trace = status.data.get("trace").unwrap();
        if trace
            .get("sample_count")
            .and_then(diag::json::Json::as_u64)
            .unwrap_or(0)
            >= 2
        {
            break;
        }
        assert!(Instant::now() < deadline, "trace did not sample twice");
    }
    let stopped = call_ipc(
        &mut runtime,
        &mut host,
        base.path(),
        "tenv",
        "trace-stop",
        &[],
    );
    assert!(stopped.ok, "{}", stopped.to_json().to_json_string());
    let instance = stopped.data.get("instance").expect("instance");
    let start_id = instance.get_str("start_id").unwrap().to_owned();
    assert_eq!(start_id, traced_start_id);
    assert!(stopped
        .data
        .get("stopped_at_ms")
        .and_then(diag::json::Json::as_u64)
        .is_some());
    if cfg!(windows) {
        let start_qpc = stopped
            .data
            .get("started_qpc_us")
            .and_then(diag::json::Json::as_u64)
            .expect("started qpc");
        let stop_qpc = stopped
            .data
            .get("stopped_qpc_us")
            .and_then(diag::json::Json::as_u64)
            .expect("stopped qpc");
        assert!(stop_qpc >= start_qpc);
    }
    let samples = stopped.data.get("samples").unwrap().as_arr().unwrap();
    assert!(samples.len() >= 2);
    assert_eq!(
        samples[0].get_str("instance_id"),
        Some(start_id.as_str()),
        "timeline samples are tagged with the GUI startup identity"
    );
    assert_eq!(samples[0].get_bool("focused"), Some(false));
    assert_eq!(samples[0].get_bool("minimized"), Some(false));
    assert_eq!(samples[0].get_bool("remote_session"), Some(true));
    assert_eq!(samples[0].get("generation").unwrap().as_u64(), Some(4));
    let last = samples.last().unwrap();
    assert_eq!(last.get_bool("focused"), Some(true));
    assert_eq!(last.get_bool("minimized"), Some(true));
    let generations: Vec<u64> = samples
        .iter()
        .map(|s| s.get("generation").unwrap().as_u64().unwrap())
        .collect();
    assert!(generations.contains(&4) && generations.contains(&5));
    // Unknown environment fields stay explicit on timeline samples.
    let unknown_status = {
        let mut host2 = FakeHost::default();
        host2.snapshot.environment.focused = None;
        host2.snapshot.environment.minimized = None;
        host2.snapshot.environment.remote_session = None;
        let base2 = TempBase::new("trace-unknown");
        let mut runtime2 = Runtime::start_in_with_trace(
            "tunk",
            base2.path(),
            WakeHandle::new(),
            Duration::from_millis(50),
            4,
        )
        .expect("runtime");
        let _ = call_ipc(
            &mut runtime2,
            &mut host2,
            base2.path(),
            "tunk",
            "trace-start",
            &[],
        );
        let stopped = call_ipc(
            &mut runtime2,
            &mut host2,
            base2.path(),
            "tunk",
            "trace-stop",
            &[],
        );
        stopped
    };
    let sample = &unknown_status
        .data
        .get("samples")
        .unwrap()
        .as_arr()
        .unwrap()[0];
    assert_eq!(sample.get_str("focused"), Some("unknown"));
    assert_eq!(sample.get_str("minimized"), Some("unknown"));
    assert_eq!(sample.get_str("remote_session"), Some("unknown"));
}
