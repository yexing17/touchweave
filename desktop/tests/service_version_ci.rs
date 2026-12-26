//! Synthetic wrong-service-version check. Reuses the production adb module
//! without modifying it; Tunnel::open must reject a fake server before ADB.
#![allow(dead_code)]
#![allow(clippy::items_after_test_module)]
mod adb_synthetic {
    include!("../src/adb.rs");

    pub fn try_open_with(dir: &Path) -> io::Result<()> {
        let device = Device {
            serial: "SYNTHETIC-WRONG-VERSION".into(),
            transport: 4,
            name: "Synthetic Device".into(),
            status: "device".into(),
            usb: true,
        };
        Tunnel::open(dir, &device, || false).map(|_| ())
    }
}

use std::path::PathBuf;

fn temp_dir(name: &str) -> PathBuf {
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    std::env::temp_dir().join(format!(
        "touchweave-ci-{}-{}-{}",
        name,
        std::process::id(),
        nanos
    ))
}

#[test]
fn wrong_service_version_rejected_before_deploy() {
    let dir = temp_dir("wrong-server");
    std::fs::create_dir_all(&dir).unwrap();
    // Wrong server build/version bytes, named exactly like the pinned server.
    std::fs::write(
        dir.join("scrcpy-server"),
        b"synthetic scrcpy-server 4.1 wrong version payload",
    )
    .unwrap();

    // If ADB were invoked before validating the server, this invalid adb
    // executable would produce a completely different spawn error (and on
    // Unix would leave a marker file behind).
    let marker = dir.join("adb-was-called.marker");
    #[cfg(windows)]
    {
        std::fs::write(dir.join("adb.exe"), b"not a valid windows executable").unwrap();
    }
    #[cfg(not(windows))]
    {
        use std::os::unix::fs::PermissionsExt;
        let script = dir.join("adb");
        std::fs::write(
            &script,
            format!("#!/bin/sh\ntouch '{}'\nexit 0\n", marker.display()),
        )
        .unwrap();
        std::fs::set_permissions(&script, std::fs::Permissions::from_mode(0o755)).unwrap();
    }

    let err = adb_synthetic::try_open_with(&dir).unwrap_err();
    let message = err.to_string();
    assert!(
        message.contains("scrcpy-server 4.0"),
        "unexpected error: {message}"
    );
    assert!(message.contains("校验失败"), "unexpected error: {message}");
    assert!(
        !marker.exists(),
        "adb must not be invoked before server version rejection"
    );
    let _ = std::fs::remove_dir_all(&dir);
}

#[test]
fn missing_server_is_rejected_before_deploy() {
    let dir = temp_dir("missing-server");
    std::fs::create_dir_all(&dir).unwrap();
    let err = adb_synthetic::try_open_with(&dir).unwrap_err();
    assert_eq!(err.kind(), std::io::ErrorKind::NotFound);
    let _ = std::fs::remove_dir_all(&dir);
}
