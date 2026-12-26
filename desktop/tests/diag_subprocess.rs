//! Subprocess checks for the console client path of the Windows GUI binary.
//! Only usage/help paths are exercised so no GUI, ADB or device is touched.

use std::process::Command;

fn exe() -> &'static str {
    env!("CARGO_BIN_EXE_touchweave-m0")
}

#[test]
fn cli_usage_errors_are_single_line_ascii_json_on_stdout() {
    // Never spawn without --cli: the GUI binary starts a window with no args.
    for args in [
        &["--cli", "demo", "nope"][..],
        &["--cli", "demo"][..],
        &["--cli", "bad/name", "status"][..],
        &["--cli", "demo", "select"][..],
        &["--cli", "demo", "status", "extra"][..],
        &["--cli", "demo", "--timeout-ms", "99", "status"][..],
        &["--cli", "demo", "--unknown", "status"][..],
    ] {
        let output = Command::new(exe()).args(args).output().expect("spawn cli");
        assert_eq!(output.status.code(), Some(2), "args {args:?}");
        let stdout = String::from_utf8(output.stdout).expect("utf8");
        assert!(stdout.is_ascii(), "stdout must be ASCII: {stdout:?}");
        assert!(stdout.ends_with('\n'), "one JSON line expected");
        assert_eq!(stdout.lines().count(), 1, "stdout: {stdout:?}");
        assert!(stdout.contains("\"schema\":\"touchweave.diag.v1\""));
        assert!(stdout.contains("\"ok\":false"));
        assert!(stdout.contains("\"code\":\"usage\""));
        assert!(output.stderr.is_empty(), "stderr: {:?}", output.stderr);
    }
}

#[test]
fn cli_help_exits_zero_without_opening_a_window() {
    let output = Command::new(exe())
        .args(["--cli", "demo", "--help"])
        .output()
        .expect("spawn cli");
    assert_eq!(output.status.code(), Some(0));
    let stdout = String::from_utf8(output.stdout).expect("utf8");
    assert!(stdout.contains("--diagnostics <session-name>"));
    assert!(stdout.contains("trace-start"));
    assert!(output.stderr.is_empty());
}
