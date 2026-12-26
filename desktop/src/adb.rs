use sha2::{Digest, Sha256};
use std::{
    fs,
    io::{self, Read},
    net::{Ipv4Addr, TcpStream},
    path::Path,
    process::{Child, Command, Stdio},
    sync::mpsc,
    thread,
    time::{Duration, Instant},
};

#[derive(Debug, Clone, PartialEq)]
pub struct Device {
    // Only used for selection revalidation, never logged or persisted.
    serial: String,
    pub transport: u64,
    pub name: String,
    pub status: String,
    pub usb: bool,
}
fn parse(text: &str) -> Vec<Device> {
    text.lines()
        .filter_map(|line| {
            let mut cols = line.split_whitespace();
            let serial = cols.next()?;
            let status = cols.next()?;
            let fields: Vec<_> = cols.collect();
            let value = |prefix: &str| fields.iter().find_map(|c| c.strip_prefix(prefix));
            let transport = value("transport_id:")?.parse().ok()?;
            Some(Device {
                serial: serial.to_owned(),
                transport,
                name: value("model:").unwrap_or("Android").replace('_', " "),
                status: status.to_owned(),
                usb: !serial.contains(':') && !serial.contains("_adb-tls-connect"),
            })
        })
        .collect()
}
fn adb(dir: &Path, id: Option<u64>) -> Command {
    let mut c = Command::new(dir.join(if cfg!(windows) { "adb.exe" } else { "adb" }));
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        c.creation_flags(0x08000000);
    }
    c.stdin(Stdio::null()).stderr(Stdio::null());
    if let Some(t) = id {
        c.arg("-t").arg(t.to_string());
    }
    c
}
const ADB_TIMEOUT: Duration = Duration::from_secs(8);
const CLEANUP_TIMEOUT: Duration = Duration::from_secs(2);
fn cancelled_error() -> io::Error {
    io::Error::new(io::ErrorKind::Interrupted, "ADB 操作已取消")
}
fn run_canceled(
    c: &mut Command,
    canceled: &dyn Fn() -> bool,
    timeout: Duration,
) -> io::Result<String> {
    if canceled() {
        return Err(cancelled_error());
    }
    let mut child = c.stdout(Stdio::piped()).spawn()?;
    let mut out = child.stdout.take().unwrap();
    let (tx, rx) = mpsc::channel();
    thread::spawn(move || {
        let mut s = String::new();
        let result = out.read_to_string(&mut s).map(|_| s);
        let _ = tx.send(result);
    });
    let start = Instant::now();
    loop {
        if canceled() {
            let _ = child.kill();
            let _ = child.wait();
            return Err(cancelled_error());
        }
        if let Some(status) = child.try_wait()? {
            if !status.success() {
                return Err(io::Error::other(format!("ADB 操作失败 {status}")));
            }
            let remaining = timeout
                .saturating_sub(start.elapsed())
                .max(Duration::from_millis(200));
            return rx
                .recv_timeout(remaining)
                .map_err(|_| io::Error::other("读取设备结果失败"))?;
        }
        if start.elapsed() > timeout {
            let _ = child.kill();
            let _ = child.wait();
            return Err(io::Error::other("ADB 超时"));
        }
        thread::sleep(Duration::from_millis(10));
    }
}
fn run_bounded(c: &mut Command) -> io::Result<String> {
    run_canceled(c, &|| false, CLEANUP_TIMEOUT)
}
fn list_canceled(dir: &Path, canceled: &dyn Fn() -> bool) -> io::Result<Vec<Device>> {
    Ok(parse(&run_canceled(
        adb(dir, None).args(["devices", "-l"]),
        canceled,
        ADB_TIMEOUT,
    )?))
}
pub fn list(dir: &Path) -> io::Result<Vec<Device>> {
    list_canceled(dir, &|| false)
}

pub struct Tunnel {
    dir: std::path::PathBuf,
    id: u64,
    remote: String,
    socket: String,
    port: Option<u16>,
    server: Option<Child>,
    pushed: bool,
    forward_attempted: bool,
}
fn owned_forwards(list: &str, socket: &str) -> Vec<String> {
    let expected = format!("localabstract:{socket}");
    list.lines()
        .filter_map(|line| {
            let mut cols = line.split_whitespace();
            let _serial = cols.next()?;
            let local = cols.next()?;
            let remote = cols.next()?;
            (remote == expected && local.starts_with("tcp:")).then(|| local.to_owned())
        })
        .collect()
}
impl Tunnel {
    fn needs_forward_lookup(&self) -> bool {
        self.forward_attempted && self.port.is_none()
    }
    fn cleanup_plan(&self) -> Vec<Vec<String>> {
        let mut plan = Vec::new();
        if let Some(port) = self.port {
            plan.push(vec![
                "-t".into(),
                self.id.to_string(),
                "forward".into(),
                "--remove".into(),
                format!("tcp:{port}"),
            ]);
        }
        if self.pushed {
            plan.push(vec![
                "-t".into(),
                self.id.to_string(),
                "shell".into(),
                "rm".into(),
                "-f".into(),
                self.remote.clone(),
            ]);
        }
        plan
    }
}
impl Drop for Tunnel {
    fn drop(&mut self) {
        if let Some(mut child) = self.server.take() {
            let _ = child.kill();
            let _ = child.wait();
        }
        for args in self.cleanup_plan() {
            let _ = run_bounded(adb(&self.dir, None).args(args));
        }
        if self.needs_forward_lookup() {
            let id = self.id.to_string();
            let list = run_bounded(adb(&self.dir, None).args(["-t", &id, "forward", "--list"]));
            if let Ok(list) = list {
                for local in owned_forwards(&list, &self.socket) {
                    let _ = run_bounded(
                        adb(&self.dir, None).args(["-t", &id, "forward", "--remove", &local]),
                    );
                }
            }
        }
    }
}
impl Tunnel {
    pub fn open(
        dir: &Path,
        device: &Device,
        canceled: impl Fn() -> bool,
    ) -> io::Result<(Self, TcpStream, TcpStream)> {
        if canceled() {
            return Err(cancelled_error());
        }
        let id = device.transport;
        let server = dir.join("scrcpy-server");
        if format!("{:x}", Sha256::digest(fs::read(&server)?))
            != "84924bd564a1eb6089c872c7521f968058977f91f5ff02514a8c74aff3210f3a"
        {
            return Err(io::Error::other("需要官方 scrcpy-server 4.0，文件校验失败"));
        }
        if device.status != "device" || canceled() {
            return Err(io::Error::other("设备已变化，请重新选择"));
        }
        if !list_canceled(dir, &canceled)?.contains(device) || canceled() {
            return Err(io::Error::other("设备已变化，请重新选择"));
        }
        let nonce = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap_or_default()
            .as_nanos() as u32;
        let sid = format!("{:08x}", (nonce ^ std::process::id()) & 0x7fff_ffff);
        let remote = format!("/data/local/tmp/tw-{sid}.jar");
        let socket = format!("scrcpy_{sid}");
        let mut tunnel = Self {
            dir: dir.to_owned(),
            id,
            remote: remote.clone(),
            socket: socket.clone(),
            port: None,
            server: None,
            pushed: false,
            forward_attempted: false,
        };
        tunnel.pushed = true;
        run_canceled(
            adb(dir, Some(id)).arg("push").arg(server).arg(&remote),
            &canceled,
            ADB_TIMEOUT,
        )?;
        if canceled() {
            return Err(cancelled_error());
        }
        // Let a short forward finish so its assigned port is captured for cleanup;
        // cancellation still returns to the UI immediately and removes it here.
        // If it times out before reporting, Drop looks up our unique socket name.
        tunnel.forward_attempted = true;
        let port = run_bounded(adb(dir, Some(id)).args([
            "forward",
            "tcp:0",
            &format!("localabstract:{socket}"),
        ]))?
        .trim()
        .parse::<u16>()
        .map_err(io::Error::other)?;
        tunnel.port = Some(port);
        if canceled() {
            return Err(cancelled_error());
        }
        tunnel.server = Some(
            adb(dir, Some(id))
                .args([
                    "shell",
                    &format!("CLASSPATH={remote}"),
                    "app_process",
                    "/",
                    "com.genymobile.scrcpy.Server",
                    "4.0",
                    &format!("scid={sid}"),
                    "tunnel_forward=true",
                    "audio=false",
                    "power_on=false",
                    "video_codec=h264",
                    "max_fps=60",
                    "video_bit_rate=8000000",
                    "send_device_meta=false",
                    "clipboard_autosync=false",
                ])
                .stdout(Stdio::null())
                .spawn()?,
        );
        if canceled() {
            return Err(cancelled_error());
        }
        let connect = || {
            TcpStream::connect_timeout(
                &(Ipv4Addr::LOCALHOST, port).into(),
                Duration::from_millis(150),
            )
        };
        let start = Instant::now();
        let video = loop {
            if canceled() {
                return Err(cancelled_error());
            }
            if start.elapsed() > Duration::from_secs(6)
                || tunnel.server.as_mut().unwrap().try_wait()?.is_some()
            {
                return Err(io::Error::other("手机端握手失败或取消，请检查连接"));
            }
            if let Ok(mut v) = connect() {
                v.set_read_timeout(Some(Duration::from_millis(50)))?;
                let mut dummy = [1];
                let attempt = Instant::now();
                let mut ready = false;
                while attempt.elapsed() < Duration::from_millis(800) {
                    if canceled() {
                        return Err(cancelled_error());
                    }
                    match v.read(&mut dummy) {
                        Ok(1) if dummy == [0] => {
                            ready = true;
                            break;
                        }
                        Ok(0) => break,
                        Ok(_) => {}
                        Err(e)
                            if matches!(
                                e.kind(),
                                io::ErrorKind::WouldBlock | io::ErrorKind::TimedOut
                            ) =>
                        {
                            continue
                        }
                        Err(_) => break,
                    }
                }
                if ready {
                    break v;
                }
            }
            thread::sleep(Duration::from_millis(40));
        };
        if canceled() {
            return Err(cancelled_error());
        }
        let control = connect()?;
        if canceled() {
            return Err(cancelled_error());
        }
        control.set_nodelay(true)?;
        control.set_write_timeout(Some(Duration::from_secs(1)))?;
        video.set_read_timeout(None)?;
        if canceled() {
            return Err(cancelled_error());
        }
        Ok((tunnel, video, control))
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::{
        atomic::{AtomicBool, Ordering},
        Arc,
    };
    fn sleeper() -> Command {
        #[cfg(windows)]
        {
            let mut c = Command::new("ping");
            c.args(["-n", "30", "127.0.0.1"]);
            c
        }
        #[cfg(not(windows))]
        {
            let mut c = Command::new("sleep");
            c.arg("30");
            c
        }
    }
    #[test]
    fn active_command_is_killed_and_cancel_returns_promptly() {
        let flag = Arc::new(AtomicBool::new(false));
        let trigger = flag.clone();
        let (stamp_tx, stamp_rx) = mpsc::channel();
        let killer = thread::spawn(move || {
            thread::sleep(Duration::from_millis(80));
            let stamp = Instant::now();
            trigger.store(true, Ordering::Release);
            let _ = stamp_tx.send(stamp);
        });
        let start = Instant::now();
        let err = run_canceled(
            &mut sleeper(),
            &|| flag.load(Ordering::Acquire),
            Duration::from_secs(8),
        )
        .unwrap_err();
        let finished = Instant::now();
        killer.join().unwrap();
        let canceled_at = stamp_rx.recv().unwrap();
        let response = finished.saturating_duration_since(canceled_at);
        let total = finished.saturating_duration_since(start);
        assert_eq!(err.kind(), io::ErrorKind::Interrupted);
        assert!(total < Duration::from_millis(700), "cancel took {total:?}");
        assert!(
            response < Duration::from_millis(250),
            "response {response:?}"
        );
        eprintln!(
            "adb_cancel_total_us={} adb_cancel_response_us={}",
            total.as_micros(),
            response.as_micros()
        );
    }
    fn isolated_dir() -> std::path::PathBuf {
        std::env::temp_dir().join(format!("touchweave-test-no-adb-{}", std::process::id()))
    }
    #[test]
    fn owned_forward_list_matches_only_unique_socket() {
        let list = "\
other tcp:1111 localabstract:scrcpy_other
phone tcp:23456 localabstract:scrcpy_ab12
phone tcp:34567 localabstract:scrcpy_ab12
phone tcp:2222 tcp:9999
";
        assert_eq!(
            owned_forwards(list, "scrcpy_ab12"),
            vec!["tcp:23456", "tcp:34567"]
        );
        assert!(owned_forwards(list, "scrcpy_missing").is_empty());
    }
    #[test]
    fn cleanup_plan_targets_only_own_forward_and_remote_file() {
        let tunnel = Tunnel {
            dir: isolated_dir(),
            id: 42,
            remote: "/data/local/tmp/tw-own.jar".into(),
            socket: "scrcpy_own".into(),
            port: Some(34567),
            server: None,
            pushed: true,
            forward_attempted: true,
        };
        let plan = tunnel.cleanup_plan();
        assert_eq!(
            plan,
            vec![
                vec!["-t", "42", "forward", "--remove", "tcp:34567"],
                vec![
                    "-t",
                    "42",
                    "shell",
                    "rm",
                    "-f",
                    "/data/local/tmp/tw-own.jar"
                ],
            ]
        );
        assert!(plan.iter().flatten().all(|a| !a.contains("kill-server")));
        let partial = Tunnel {
            dir: isolated_dir(),
            id: 42,
            remote: "/data/local/tmp/tw-own.jar".into(),
            socket: "scrcpy_own".into(),
            port: None,
            server: None,
            pushed: true,
            forward_attempted: true,
        };
        assert_eq!(partial.cleanup_plan().len(), 1);
        assert!(partial.needs_forward_lookup());
        let no_push = Tunnel {
            dir: isolated_dir(),
            id: 7,
            remote: "/data/local/tmp/tw-other.jar".into(),
            socket: "scrcpy_other".into(),
            port: Some(23456),
            server: None,
            pushed: false,
            forward_attempted: true,
        };
        assert!(!no_push.needs_forward_lookup());
        assert_eq!(
            no_push.cleanup_plan(),
            vec![vec!["-t", "7", "forward", "--remove", "tcp:23456"]]
        );
    }
    #[test]
    #[cfg(windows)]
    fn tunnel_drop_kills_its_server_child_promptly() {
        let mut command = Command::new("ping");
        command
            .args(["-n", "30", "127.0.0.1"])
            .stdout(Stdio::piped());
        let mut child = command.spawn().unwrap();
        let mut out = child.stdout.take().unwrap();
        let (tx, rx) = mpsc::channel();
        thread::spawn(move || {
            let mut buf = [0u8; 64];
            while let Ok(1..) = out.read(&mut buf) {}
            let _ = tx.send(());
        });
        let tunnel = Tunnel {
            dir: isolated_dir(),
            id: 9,
            remote: "/data/local/tmp/tw-own.jar".into(),
            socket: "scrcpy_own".into(),
            port: None,
            server: Some(child),
            pushed: false,
            forward_attempted: false,
        };
        let start = Instant::now();
        drop(tunnel);
        let elapsed = start.elapsed();
        assert!(
            elapsed < Duration::from_millis(800),
            "drop took {elapsed:?}"
        );
        assert!(rx.recv_timeout(Duration::from_secs(1)).is_ok());
        eprintln!("tunnel_child_kill_us={}", elapsed.as_micros());
    }
    #[test]
    fn tunnel_open_canceled_before_start_skips_files_and_adb() {
        let dir = std::env::temp_dir().join("touchweave-tunnel-cancel-test");
        let device = Device {
            serial: "test".into(),
            transport: 1,
            name: "test".into(),
            status: "device".into(),
            usb: true,
        };
        let start = Instant::now();
        let result = Tunnel::open(&dir, &device, || true);
        let elapsed = start.elapsed();
        let Err(err) = result else {
            panic!("canceled open must fail");
        };
        assert_eq!(err.kind(), io::ErrorKind::Interrupted);
        assert!(elapsed < Duration::from_millis(100));
        eprintln!("tunnel_early_cancel_us={}", elapsed.as_micros());
    }
    #[test]
    fn enumeration() {
        assert!(parse("List of devices attached\n").is_empty());
        let rows=parse("a device model:Same_Name transport_id:4\nb device model:Same_Name transport_id:8\nusb unauthorized transport_id:9\n");
        assert_eq!(rows.len(), 3);
        assert_ne!(rows[0], rows[1]);
        assert_eq!(rows[2].status, "unauthorized");
        assert_eq!(parse("a device model:Same_Name transport_id:4"), rows[..1]);
    }
}
