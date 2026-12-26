use sha2::{Digest, Sha256};
use std::{
    fs,
    io::{self, Read},
    net::{Ipv4Addr, TcpStream},
    path::Path,
    process::{Child, Command, Stdio},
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
fn run(c: &mut Command) -> io::Result<String> {
    let mut child = c.stdout(Stdio::piped()).spawn()?;
    let mut out = child.stdout.take().unwrap();
    let reader = thread::spawn(move || {
        let mut s = String::new();
        out.read_to_string(&mut s).map(|_| s)
    });
    let start = Instant::now();
    loop {
        if let Some(status) = child.try_wait()? {
            if !status.success() {
                return Err(io::Error::other(format!("ADB 操作失败 {status}")));
            }
            return reader
                .join()
                .map_err(|_| io::Error::other("读取设备结果失败"))?;
        }
        if start.elapsed() > Duration::from_secs(8) {
            let _ = child.kill();
            let _ = child.wait();
            return Err(io::Error::other("ADB 超时"));
        }
        thread::sleep(Duration::from_millis(20));
    }
}
pub fn list(dir: &Path) -> io::Result<Vec<Device>> {
    Ok(parse(&run(adb(dir, None).args(["devices", "-l"]))?))
}

pub struct Tunnel {
    dir: std::path::PathBuf,
    id: u64,
    remote: String,
    port: Option<u16>,
    server: Option<Child>,
}
impl Drop for Tunnel {
    fn drop(&mut self) {
        if let Some(mut child) = self.server.take() {
            let _ = child.kill();
            let _ = child.wait();
        }
        if let Some(p) = self.port {
            let _ = run(adb(&self.dir, Some(self.id)).args([
                "forward",
                "--remove",
                &format!("tcp:{p}"),
            ]));
        }
        let _ = run(adb(&self.dir, Some(self.id)).args(["shell", "rm", "-f", &self.remote]));
    }
}
impl Tunnel {
    pub fn open(
        dir: &Path,
        device: &Device,
        canceled: impl Fn() -> bool,
    ) -> io::Result<(Self, TcpStream, TcpStream)> {
        let id = device.transport;
        let server = dir.join("scrcpy-server");
        if format!("{:x}", Sha256::digest(fs::read(&server)?))
            != "84924bd564a1eb6089c872c7521f968058977f91f5ff02514a8c74aff3210f3a"
        {
            return Err(io::Error::other("需要官方 scrcpy-server 4.0，文件校验失败"));
        }
        if device.status != "device" || !list(dir)?.contains(device) || canceled() {
            return Err(io::Error::other("设备已变化，请重新选择"));
        }
        let nonce = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap_or_default()
            .as_nanos() as u32;
        let sid = format!("{:08x}", (nonce ^ std::process::id()) & 0x7fff_ffff);
        let remote = format!("/data/local/tmp/tw-{sid}.jar");
        let mut tunnel = Self {
            dir: dir.to_owned(),
            id,
            remote: remote.clone(),
            port: None,
            server: None,
        };
        run(adb(dir, Some(id)).arg("push").arg(server).arg(&remote))?;
        if canceled() {
            return Err(io::Error::other("连接已取消"));
        }
        let port = run(adb(dir, Some(id)).args([
            "forward",
            "tcp:0",
            &format!("localabstract:scrcpy_{sid}"),
        ]))?
        .trim()
        .parse::<u16>()
        .map_err(io::Error::other)?;
        tunnel.port = Some(port);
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
        let connect = || {
            TcpStream::connect_timeout(
                &(Ipv4Addr::LOCALHOST, port).into(),
                Duration::from_millis(400),
            )
        };
        let start = Instant::now();
        let video = loop {
            if canceled()
                || start.elapsed() > Duration::from_secs(6)
                || tunnel.server.as_mut().unwrap().try_wait()?.is_some()
            {
                return Err(io::Error::other("手机端握手失败或取消，请检查连接"));
            }
            if let Ok(mut v) = connect() {
                v.set_read_timeout(Some(Duration::from_millis(800)))?;
                let mut dummy = [1];
                if v.read_exact(&mut dummy).is_ok() && dummy == [0] {
                    break v;
                }
            }
            thread::sleep(Duration::from_millis(70));
        };
        let control = connect()?;
        control.set_nodelay(true)?;
        control.set_write_timeout(Some(Duration::from_secs(1)))?;
        video.set_read_timeout(None)?;
        Ok((tunnel, video, control))
    }
}
#[cfg(test)]
mod tests {
    use super::*;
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
