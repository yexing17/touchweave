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

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum VideoBitrate {
    Mbps8,
    Mbps16,
    Mbps24,
    Mbps32,
}
impl VideoBitrate {
    pub const DEFAULT_USB: Self = Self::Mbps24;
    pub const DEFAULT_WIFI: Self = Self::Mbps8;
    pub const ALL: [Self; 4] = [Self::Mbps8, Self::Mbps16, Self::Mbps24, Self::Mbps32];
    pub const fn mbps(self) -> u32 {
        match self {
            Self::Mbps8 => 8,
            Self::Mbps16 => 16,
            Self::Mbps24 => 24,
            Self::Mbps32 => 32,
        }
    }
    pub const fn bps(self) -> u32 {
        self.mbps() * 1_000_000
    }
    pub const fn label(self) -> &'static str {
        match self {
            Self::Mbps8 => "8 Mbps",
            Self::Mbps16 => "16 Mbps",
            Self::Mbps24 => "24 Mbps",
            Self::Mbps32 => "32 Mbps",
        }
    }
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum VideoResolution {
    #[default]
    Native,
    LongEdge1600,
}
impl VideoResolution {
    pub const DEFAULT: Self = Self::Native;
    pub const ALL: [Self; 2] = [Self::Native, Self::LongEdge1600];
    pub const fn max_size(self) -> u32 {
        match self {
            Self::Native => 0,
            Self::LongEdge1600 => 1600,
        }
    }
    pub const fn from_max_size(value: u32) -> Option<Self> {
        match value {
            0 => Some(Self::Native),
            1600 => Some(Self::LongEdge1600),
            _ => None,
        }
    }
    pub const fn label(self) -> &'static str {
        match self {
            Self::Native => "原生",
            Self::LongEdge1600 => "长边 ≤1600",
        }
    }
}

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
            // Windows adb devices -l may omit `usb:`; fall back to serial shape,
            // where IP:port and mDNS TLS wireless serials are not USB.
            let usb = fields.iter().any(|field| field.starts_with("usb:"))
                || (!serial.contains(':') && !serial.contains("_adb-tls-connect"));
            Some(Device {
                serial: serial.to_owned(),
                transport,
                name: value("model:").unwrap_or("Android").replace('_', " "),
                status: status.to_owned(),
                usb,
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
    serial: String,
    remote: String,
    socket: String,
    port: Option<u16>,
    server: Option<Child>,
    pushed: bool,
    forward_attempted: bool,
}
fn owned_forwards(list: &str, serial: &str, socket: &str) -> Vec<String> {
    let expected = format!("localabstract:{socket}");
    list.lines()
        .filter_map(|line| {
            let mut cols = line.split_whitespace();
            let line_serial = cols.next()?;
            let local = cols.next()?;
            let remote = cols.next()?;
            (line_serial == serial && remote == expected && local.starts_with("tcp:"))
                .then(|| local.to_owned())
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
                for local in owned_forwards(&list, &self.serial, &self.socket) {
                    let _ = run_bounded(
                        adb(&self.dir, None).args(["-t", &id, "forward", "--remove", &local]),
                    );
                }
            }
        }
    }
}
impl Tunnel {
    #[cfg(test)]
    pub fn open(
        dir: &Path,
        device: &Device,
        canceled: impl Fn() -> bool,
    ) -> io::Result<(Self, TcpStream, TcpStream)> {
        Self::open_with_bitrate(dir, device, VideoBitrate::Mbps8, canceled)
    }
    #[allow(dead_code)]
    pub fn open_with_bitrate(
        dir: &Path,
        device: &Device,
        bitrate: VideoBitrate,
        canceled: impl Fn() -> bool,
    ) -> io::Result<(Self, TcpStream, TcpStream)> {
        Self::open_with_video(dir, device, bitrate, VideoResolution::Native, canceled)
    }
    pub fn open_with_video(
        dir: &Path,
        device: &Device,
        bitrate: VideoBitrate,
        resolution: VideoResolution,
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
            serial: device.serial.clone(),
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
        let mut args = vec![
            "shell".to_owned(),
            format!("CLASSPATH={remote}"),
            "app_process".to_owned(),
            "/".to_owned(),
            "com.genymobile.scrcpy.Server".to_owned(),
            "4.0".to_owned(),
            format!("scid={sid}"),
            "tunnel_forward=true".to_owned(),
            "audio=false".to_owned(),
            "power_on=false".to_owned(),
            "video_codec=h264".to_owned(),
            "max_fps=60".to_owned(),
            format!("video_bit_rate={}", bitrate.bps()),
        ];
        if resolution.max_size() != 0 {
            args.push(format!("max_size={}", resolution.max_size()));
        }
        args.extend(["send_device_meta=false", "clipboard_autosync=false"].map(str::to_owned));
        tunnel.server = Some(
            adb(dir, Some(id))
                .args(args)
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
    use std::{
        io::Write,
        net::TcpListener,
        path::PathBuf,
        sync::{
            atomic::{AtomicBool, Ordering},
            Arc,
        },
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
    const FAKE_ADB_SOURCE: &str = include_str!("../tests/fixtures/fake_adb.rs");
    fn staged_server_dir() -> Option<PathBuf> {
        let dir = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("target/m0-win64");
        dir.join("scrcpy-server").is_file().then_some(dir)
    }
    fn fake_device() -> Device {
        Device {
            serial: "FAKE123".into(),
            transport: 42,
            name: "Fake Phone".into(),
            status: "device".into(),
            usb: true,
        }
    }
    fn free_port() -> u16 {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        listener.local_addr().unwrap().port()
    }
    struct FakeEnv {
        dir: PathBuf,
    }
    impl FakeEnv {
        /// Returns None when the staged official scrcpy-server is unavailable
        /// (for example on Linux/macOS jobs without the Windows staging step).
        fn new(name: &str) -> Option<Self> {
            let server_dir = staged_server_dir()?;
            let nanos = std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap_or_default()
                .as_nanos();
            let dir = std::env::temp_dir().join(format!(
                "touchweave-fake-adb-{}-{}-{}",
                name,
                std::process::id(),
                nanos
            ));
            fs::create_dir_all(dir.join("state").join("remote")).unwrap();
            fs::copy(server_dir.join("scrcpy-server"), dir.join("scrcpy-server")).unwrap();
            let source = dir.join("fake_adb.rs");
            fs::write(&source, FAKE_ADB_SOURCE).unwrap();
            let exe = dir.join(if cfg!(windows) { "adb.exe" } else { "adb" });
            let rustc = std::env::var_os("RUSTC")
                .filter(|value| !value.is_empty())
                .unwrap_or_else(|| "rustc".into());
            let output = Command::new(rustc)
                .args(["--edition=2021", "--crate-name", "fake_adb", "-o"])
                .arg(&exe)
                .arg(&source)
                .current_dir(&dir)
                .output()
                .expect("run rustc for fake adb");
            if !output.status.success() {
                let _ = fs::remove_dir_all(&dir);
                panic!(
                    "fake adb rustc failed: {}",
                    String::from_utf8_lossy(&output.stderr)
                );
            }
            let _ = fs::remove_file(&source);
            Some(Self { dir })
        }
        fn state(&self, name: &str) -> PathBuf {
            self.dir.join("state").join(name)
        }
        fn configure(&self, forward_port: u16, extra: &[(&str, &str)]) {
            let mut text = format!(
                "serial=FAKE123\nmodel=Fake_Phone\ntransport=42\nforward_port={forward_port}\n"
            );
            for (key, value) in extra {
                text.push_str(&format!("{key}={value}\n"));
            }
            fs::write(self.dir.join("fake-adb.conf"), text).unwrap();
        }
        fn seed_forwards(&self, lines: &[&str]) {
            let mut body = lines.join("\n");
            if !body.is_empty() {
                body.push('\n');
            }
            fs::write(self.state("forwards.txt"), body).unwrap();
        }
        fn forwards(&self) -> Vec<String> {
            let mut lines: Vec<String> = fs::read_to_string(self.state("forwards.txt"))
                .unwrap_or_default()
                .lines()
                .map(str::trim)
                .filter(|line| !line.is_empty())
                .map(str::to_owned)
                .collect();
            lines.sort();
            lines
        }
        fn remote_files(&self) -> Vec<String> {
            let mut names: Vec<String> = fs::read_dir(self.state("remote"))
                .unwrap()
                .map(|entry| entry.unwrap().file_name().to_string_lossy().into_owned())
                .collect();
            names.sort();
            names
        }
        fn invocations(&self) -> Vec<String> {
            fs::read_to_string(self.state("invocations.log"))
                .unwrap_or_default()
                .lines()
                .map(str::to_owned)
                .collect()
        }
    }
    impl Drop for FakeEnv {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.dir);
        }
    }
    fn cancel_when_seen(flag: Arc<AtomicBool>, path: PathBuf) -> mpsc::Receiver<bool> {
        let (tx, rx) = mpsc::channel();
        thread::spawn(move || {
            let start = Instant::now();
            while !path.exists() && start.elapsed() < Duration::from_secs(5) {
                thread::sleep(Duration::from_millis(5));
            }
            let seen = path.exists();
            flag.store(true, Ordering::Release);
            let _ = tx.send(seen);
        });
        rx
    }
    fn wait_for_path(path: &Path, timeout: Duration) -> bool {
        let start = Instant::now();
        while !path.exists() && start.elapsed() < timeout {
            thread::sleep(Duration::from_millis(5));
        }
        path.exists()
    }
    fn has_invocation_containing(log: &[String], needle: &str) -> bool {
        log.iter().any(|line| line.contains(needle))
    }
    #[test]
    fn owned_forward_list_matches_only_unique_socket_and_serial() {
        let list = "\
other tcp:1111 localabstract:scrcpy_other
phone tcp:23456 localabstract:scrcpy_ab12
phone tcp:34567 localabstract:scrcpy_ab12
phone tcp:2222 tcp:9999
other tcp:45678 localabstract:scrcpy_ab12
";
        assert_eq!(
            owned_forwards(list, "phone", "scrcpy_ab12"),
            vec!["tcp:23456", "tcp:34567"]
        );
        assert!(owned_forwards(list, "phone", "scrcpy_missing").is_empty());
        assert!(owned_forwards(list, "missing", "scrcpy_ab12").is_empty());
    }
    #[test]
    fn cleanup_plan_targets_only_own_forward_and_remote_file() {
        let tunnel = Tunnel {
            dir: isolated_dir(),
            id: 42,
            serial: "phone".into(),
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
            serial: "phone".into(),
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
            serial: "other".into(),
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
            serial: "phone".into(),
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
    fn fake_adb_push_cancel_after_side_effect_cleans_remote_and_spares_forwards() {
        let Some(env) = FakeEnv::new("push-cancel") else {
            eprintln!("skipped: staged scrcpy-server unavailable");
            return;
        };
        env.configure(45678, &[("push_delay_ms", "5000")]);
        env.seed_forwards(&[
            "OTHER_DEV tcp:41001 localabstract:scrcpy_unrelated",
            "FAKE123 tcp:41002 tcp:9999",
        ]);
        let flag = Arc::new(AtomicBool::new(false));
        let seen = cancel_when_seen(flag.clone(), env.state("push-created"));
        let start = Instant::now();
        let result = Tunnel::open(&env.dir, &fake_device(), || flag.load(Ordering::Acquire));
        let elapsed = start.elapsed();
        assert!(
            seen.recv_timeout(Duration::from_secs(1)).unwrap(),
            "fake push side effect never appeared"
        );
        let Err(err) = result else {
            panic!("canceled push must fail");
        };
        assert_eq!(err.kind(), io::ErrorKind::Interrupted, "{err}");
        assert!(
            elapsed < Duration::from_millis(2000),
            "cancel waited for late push: {elapsed:?}"
        );
        assert!(env.state("push-created").exists());
        assert!(!env.state("push-returned").exists());
        assert!(!env.state("forward-created").exists());
        assert!(env.remote_files().is_empty(), "{:?}", env.remote_files());
        assert_eq!(
            env.forwards(),
            vec![
                "FAKE123 tcp:41002 tcp:9999".to_string(),
                "OTHER_DEV tcp:41001 localabstract:scrcpy_unrelated".to_string(),
            ]
        );
        let log = env.invocations();
        assert!(
            has_invocation_containing(&log, "-t 42 shell rm -f /data/local/tmp/tw-"),
            "{log:?}"
        );
        assert!(!has_invocation_containing(&log, "forward"), "{log:?}");
        assert!(!has_invocation_containing(&log, "kill-server"), "{log:?}");
        eprintln!("fake_adb_push_cancel_us={}", elapsed.as_micros());
    }
    #[test]
    fn fake_adb_forward_late_result_after_cancel_removes_own_port_and_remote_file() {
        let Some(env) = FakeEnv::new("forward-late") else {
            eprintln!("skipped: staged scrcpy-server unavailable");
            return;
        };
        env.configure(45678, &[("forward_delay_ms", "800")]);
        env.seed_forwards(&[
            "FAKE123 tcp:41002 tcp:9999",
            "OTHER_DEV tcp:41001 localabstract:scrcpy_other",
        ]);
        let flag = Arc::new(AtomicBool::new(false));
        let seen = cancel_when_seen(flag.clone(), env.state("forward-created"));
        let start = Instant::now();
        let result = Tunnel::open(&env.dir, &fake_device(), || flag.load(Ordering::Acquire));
        let elapsed = start.elapsed();
        assert!(
            seen.recv_timeout(Duration::from_secs(1)).unwrap(),
            "fake forward side effect never appeared"
        );
        let Err(err) = result else {
            panic!("canceled late forward must fail");
        };
        assert_eq!(err.kind(), io::ErrorKind::Interrupted, "{err}");
        assert!(
            env.state("forward-returned").exists(),
            "forward response should arrive after cancel"
        );
        assert!(!env.state("server-started").exists());
        assert!(env.remote_files().is_empty(), "{:?}", env.remote_files());
        assert_eq!(
            env.forwards(),
            vec![
                "FAKE123 tcp:41002 tcp:9999".to_string(),
                "OTHER_DEV tcp:41001 localabstract:scrcpy_other".to_string(),
            ]
        );
        let log = env.invocations();
        assert!(
            has_invocation_containing(&log, "-t 42 forward --remove tcp:45678"),
            "{log:?}"
        );
        assert!(
            has_invocation_containing(&log, "-t 42 shell rm -f /data/local/tmp/tw-"),
            "{log:?}"
        );
        assert!(!has_invocation_containing(&log, "tcp:41001"), "{log:?}");
        assert!(!has_invocation_containing(&log, "tcp:41002"), "{log:?}");
        assert!(!has_invocation_containing(&log, "kill-server"), "{log:?}");
        eprintln!("fake_adb_forward_late_us={}", elapsed.as_micros());
    }
    #[test]
    fn fake_adb_forward_timeout_reclaims_unknown_port_and_spares_other_device_forward() {
        let Some(env) = FakeEnv::new("forward-timeout") else {
            eprintln!("skipped: staged scrcpy-server unavailable");
            return;
        };
        env.configure(
            45678,
            &[
                ("forward_delay_ms", "5000"),
                ("inject_other_same_socket", "1"),
            ],
        );
        env.seed_forwards(&[
            "FAKE123 tcp:41002 tcp:9999",
            "OTHER_DEV tcp:41001 localabstract:scrcpy_other",
        ]);
        let start = Instant::now();
        let result = Tunnel::open(&env.dir, &fake_device(), || false);
        let elapsed = start.elapsed();
        let Err(err) = result else {
            panic!("forward timeout must fail open");
        };
        assert!(err.to_string().contains("超时"), "unexpected error: {err}");
        assert!(
            elapsed >= Duration::from_millis(1900) && elapsed < Duration::from_secs(6),
            "unexpected timeout elapsed {elapsed:?}"
        );
        assert!(env.state("forward-created").exists());
        assert!(!env.state("forward-returned").exists());
        assert!(env.remote_files().is_empty(), "{:?}", env.remote_files());
        let forwards = env.forwards();
        assert!(
            !forwards
                .iter()
                .any(|line| line.starts_with("FAKE123 tcp:45678 ")),
            "own forward residue: {forwards:?}"
        );
        assert!(forwards.contains(&"FAKE123 tcp:41002 tcp:9999".to_string()));
        assert!(forwards.contains(&"OTHER_DEV tcp:41001 localabstract:scrcpy_other".to_string()));
        assert!(
            forwards
                .iter()
                .any(|line| line.starts_with("OTHER_DEV tcp:49999 localabstract:scrcpy_")),
            "other device forward must remain: {forwards:?}"
        );
        let log = env.invocations();
        assert!(
            has_invocation_containing(&log, "-t 42 forward --list"),
            "{log:?}"
        );
        assert!(
            has_invocation_containing(&log, "-t 42 forward --remove tcp:45678"),
            "{log:?}"
        );
        assert!(
            !has_invocation_containing(&log, "tcp:49999"),
            "cleanup targeted another device's forward: {log:?}"
        );
        assert!(!has_invocation_containing(&log, "tcp:41001"), "{log:?}");
        assert!(!has_invocation_containing(&log, "tcp:41002"), "{log:?}");
        assert!(!has_invocation_containing(&log, "kill-server"), "{log:?}");
        eprintln!("fake_adb_forward_timeout_ms={}", elapsed.as_millis());
    }
    #[test]
    fn fake_adb_cancel_during_handshake_kills_server_and_cleans_tunnel() {
        let Some(env) = FakeEnv::new("handshake-cancel") else {
            eprintln!("skipped: staged scrcpy-server unavailable");
            return;
        };
        let port = free_port();
        env.configure(port, &[("server_loop_ms", "5000")]);
        env.seed_forwards(&[
            "FAKE123 tcp:41002 tcp:9999",
            "OTHER_DEV tcp:41001 localabstract:scrcpy_other",
        ]);
        let flag = Arc::new(AtomicBool::new(false));
        let seen = cancel_when_seen(flag.clone(), env.state("server-started"));
        let result = Tunnel::open(&env.dir, &fake_device(), || flag.load(Ordering::Acquire));
        assert!(
            seen.recv_timeout(Duration::from_secs(1)).unwrap(),
            "fake server never started"
        );
        let Err(err) = result else {
            panic!("handshake cancel must fail open");
        };
        assert_eq!(err.kind(), io::ErrorKind::Interrupted, "{err}");
        let beat1 = fs::read_to_string(env.state("server-heartbeat")).unwrap_or_default();
        thread::sleep(Duration::from_millis(300));
        let beat2 = fs::read_to_string(env.state("server-heartbeat")).unwrap_or_default();
        assert_eq!(beat1, beat2, "server child kept running after drop");
        assert!(!env.state("server-exited").exists());
        assert!(env.remote_files().is_empty(), "{:?}", env.remote_files());
        assert_eq!(
            env.forwards(),
            vec![
                "FAKE123 tcp:41002 tcp:9999".to_string(),
                "OTHER_DEV tcp:41001 localabstract:scrcpy_other".to_string(),
            ]
        );
        let log = env.invocations();
        assert!(
            has_invocation_containing(&log, &format!("-t 42 forward --remove tcp:{port}")),
            "{log:?}"
        );
        assert!(
            has_invocation_containing(&log, "-t 42 shell rm -f /data/local/tmp/tw-"),
            "{log:?}"
        );
        assert!(!has_invocation_containing(&log, "kill-server"), "{log:?}");
    }
    #[test]
    fn fake_adb_normal_open_drop_cleans_own_resources() {
        let Some(env) = FakeEnv::new("normal-open") else {
            eprintln!("skipped: staged scrcpy-server unavailable");
            return;
        };
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        env.configure(port, &[("server_loop_ms", "5000")]);
        env.seed_forwards(&[
            "FAKE123 tcp:41002 tcp:9999",
            "OTHER_DEV tcp:41001 localabstract:scrcpy_other",
        ]);
        let server_accept = thread::spawn(move || {
            let (mut video, _) = listener.accept().unwrap();
            video.write_all(&[0]).unwrap();
            video.flush().unwrap();
            let (control, _) = listener.accept().unwrap();
            (video, control)
        });
        let result = Tunnel::open(&env.dir, &fake_device(), || false);
        let (tunnel, video, control) = match result {
            Ok(value) => value,
            Err(err) => panic!("fake adb normal open failed: {err}"),
        };
        let _server_streams = server_accept.join().unwrap();
        assert!(
            wait_for_path(&env.state("server-started"), Duration::from_secs(2)),
            "fake server never started"
        );
        assert!(
            wait_for_path(&env.state("server-heartbeat"), Duration::from_secs(2)),
            "fake server heartbeat missing"
        );
        assert_eq!(env.remote_files().len(), 1);
        assert!(
            env.forwards()
                .iter()
                .any(|line| line.starts_with(&format!("FAKE123 tcp:{port} localabstract:scrcpy_"))),
            "{:?}",
            env.forwards()
        );
        let beat1 = fs::read_to_string(env.state("server-heartbeat")).unwrap_or_default();
        drop(video);
        drop(control);
        drop(tunnel);
        let beat2 = fs::read_to_string(env.state("server-heartbeat")).unwrap_or_default();
        thread::sleep(Duration::from_millis(300));
        let beat3 = fs::read_to_string(env.state("server-heartbeat")).unwrap_or_default();
        assert_eq!(beat1, beat2);
        assert_eq!(beat2, beat3, "server child kept running after normal drop");
        assert!(!env.state("server-exited").exists());
        assert!(env.remote_files().is_empty(), "{:?}", env.remote_files());
        assert_eq!(
            env.forwards(),
            vec![
                "FAKE123 tcp:41002 tcp:9999".to_string(),
                "OTHER_DEV tcp:41001 localabstract:scrcpy_other".to_string(),
            ]
        );
        let log = env.invocations();
        assert!(
            has_invocation_containing(&log, &format!("-t 42 forward --remove tcp:{port}")),
            "{log:?}"
        );
        assert!(
            has_invocation_containing(&log, "-t 42 shell rm -f /data/local/tmp/tw-"),
            "{log:?}"
        );
        assert!(!has_invocation_containing(&log, "kill-server"), "{log:?}");
    }
    #[test]
    fn fake_adb_receives_h264_60fps_and_selected_video_bitrate() {
        let Some(env) = FakeEnv::new("video-bitrate") else {
            eprintln!("skipped: staged scrcpy-server unavailable");
            return;
        };
        assert_eq!(VideoBitrate::DEFAULT_USB, VideoBitrate::Mbps24);
        assert_eq!(VideoBitrate::DEFAULT_WIFI, VideoBitrate::Mbps8);
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        env.configure(port, &[("server_loop_ms", "5000")]);
        let servers = thread::spawn(move || {
            let mut streams = Vec::new();
            for _ in 0..VideoBitrate::ALL.len() {
                let (mut video, _) = listener.accept().unwrap();
                video.write_all(&[0]).unwrap();
                video.flush().unwrap();
                let (control, _) = listener.accept().unwrap();
                streams.push((video, control));
            }
            streams
        });
        let mut accepted = Vec::new();
        for bitrate in VideoBitrate::ALL {
            let _ = fs::remove_file(env.state("server-started"));
            let result = Tunnel::open_with_bitrate(&env.dir, &fake_device(), bitrate, || false);
            let (tunnel, video, control) =
                result.unwrap_or_else(|e| panic!("{bitrate:?} open failed: {e}"));
            assert!(
                wait_for_path(&env.state("server-started"), Duration::from_secs(2)),
                "fake server never started for {bitrate:?}"
            );
            accepted.push((video, control));
            drop(tunnel);
        }
        drop(accepted);
        drop(servers.join().unwrap());
        let log = env.invocations();
        let launches: Vec<_> = log
            .iter()
            .filter(|line| line.contains("com.genymobile.scrcpy.Server 4.0"))
            .collect();
        assert_eq!(launches.len(), VideoBitrate::ALL.len(), "{log:?}");
        for (line, bitrate) in launches.iter().zip(VideoBitrate::ALL) {
            assert!(line.contains("video_codec=h264"), "{line}");
            assert!(line.contains("max_fps=60"), "{line}");
            assert_eq!(
                line.matches("video_bit_rate=").count(),
                1,
                "missing or duplicate bitrate arg: {line}"
            );
            assert!(
                line.contains(&format!("video_bit_rate={}", bitrate.bps())),
                "{line}"
            );
        }
        let bitrates: Vec<_> = launches
            .iter()
            .map(|line| {
                line.split_whitespace()
                    .find_map(|arg| arg.strip_prefix("video_bit_rate="))
                    .unwrap()
                    .to_owned()
            })
            .collect();
        assert_eq!(
            bitrates,
            [
                "8000000".to_owned(),
                "16000000".to_owned(),
                "24000000".to_owned(),
                "32000000".to_owned()
            ]
        );
    }
    #[test]
    fn fake_adb_receives_max_size_1600_and_native_omits_it() {
        let Some(env) = FakeEnv::new("max-size") else {
            eprintln!("skipped: staged scrcpy-server unavailable");
            return;
        };
        assert_eq!(VideoResolution::DEFAULT, VideoResolution::Native);
        assert_eq!(VideoResolution::Native.max_size(), 0);
        assert_eq!(VideoResolution::LongEdge1600.max_size(), 1600);
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = listener.local_addr().unwrap().port();
        env.configure(port, &[("server_loop_ms", "5000")]);
        let servers = thread::spawn(move || {
            let mut streams = Vec::new();
            for _ in 0..2 {
                let (mut video, _) = listener.accept().unwrap();
                video.write_all(&[0]).unwrap();
                video.flush().unwrap();
                let (control, _) = listener.accept().unwrap();
                streams.push((video, control));
            }
            streams
        });
        let mut accepted = Vec::new();
        for resolution in [VideoResolution::LongEdge1600, VideoResolution::Native] {
            let _ = fs::remove_file(env.state("server-started"));
            let result = Tunnel::open_with_video(
                &env.dir,
                &fake_device(),
                VideoBitrate::Mbps24,
                resolution,
                || false,
            );
            let (tunnel, video, control) =
                result.unwrap_or_else(|e| panic!("{resolution:?} open failed: {e}"));
            assert!(
                wait_for_path(&env.state("server-started"), Duration::from_secs(2)),
                "fake server never started for {resolution:?}"
            );
            accepted.push((video, control));
            drop(tunnel);
        }
        drop(accepted);
        drop(servers.join().unwrap());
        let log = env.invocations();
        let launches: Vec<_> = log
            .iter()
            .filter(|line| line.contains("com.genymobile.scrcpy.Server 4.0"))
            .collect();
        assert_eq!(launches.len(), 2, "{log:?}");
        let low_latency = launches[0];
        assert_eq!(
            low_latency.matches("max_size=").count(),
            1,
            "low latency must add exactly one max_size: {low_latency}"
        );
        assert!(
            low_latency
                .split_whitespace()
                .any(|arg| arg == "max_size=1600"),
            "missing max_size=1600: {low_latency}"
        );
        assert!(low_latency.contains("video_codec=h264"), "{low_latency}");
        assert!(low_latency.contains("max_fps=60"), "{low_latency}");
        assert!(
            low_latency.contains("video_bit_rate=24000000"),
            "{low_latency}"
        );
        let native = launches[1];
        assert!(
            !native.contains("max_size="),
            "native launch must stay unchanged: {native}"
        );
        assert!(native.contains("video_codec=h264"), "{native}");
        assert!(native.contains("max_fps=60"), "{native}");
        assert!(native.contains("video_bit_rate=24000000"), "{native}");
        for forbidden in ["shell wm", "shell settings", "setprop", "surfaceflinger"] {
            assert!(
                !has_invocation_containing(&log, forbidden),
                "must not modify phone settings with {forbidden}: {log:?}"
            );
        }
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
    #[test]
    fn usb_detection_does_not_require_windows_missing_usb_field() {
        let rows = parse(
            "POCOUSB01 device product:lmi model:POCO_F2_Pro device:lmi transport_id:1\n\
             POCOUSB02 device usb:1-2 product:lmi model:POCO_F2_Pro device:lmi transport_id:2\n\
             192.168.1.7:5555 device model:Wireless transport_id:3\n\
             adb-abc123-xyz._adb-tls-connect._tcp device model:Wireless transport_id:4\n\
             usb:1-3 device usb:1-4 product:lmi model:POCO_F2_Pro device:lmi transport_id:5\n",
        );
        assert_eq!(rows.len(), 5);
        assert!(rows[0].usb, "Windows USB line without usb: field");
        assert!(rows[1].usb, "USB line with usb: field");
        assert!(!rows[2].usb, "IP:port wireless device");
        assert!(!rows[3].usb, "mDNS TLS wireless device");
        assert!(rows[4].usb, "explicit usb: field wins over serial shape");
    }
}
