//! Android 10 companion. This worker never sends control events or saves PCM.
use super::{adb, list_canceled, owned_forwards, run_bounded, run_canceled, Device, ADB_TIMEOUT};
use eframe::egui;
use std::{
    io::{Read, Write},
    net::{Ipv4Addr, TcpStream},
    path::{Path, PathBuf},
    sync::{
        atomic::{AtomicBool, AtomicU8, Ordering},
        Arc, Mutex,
    },
    thread::{self, JoinHandle},
    time::{Duration, Instant},
};
use windows_sys::Win32::Security::Cryptography::{
    BCryptGenRandom, BCRYPT_USE_SYSTEM_PREFERRED_RNG,
};
mod output;
use output::Output;
#[cfg(test)]
mod tests;

type Result<T> = std::result::Result<T, &'static str>;
const BYTES: usize = 960 * 4;
const COUNT: u32 = 1800 * 50;
const HELPER: &str = "dev.touchweave.audiometer";
const APK: &str = "7d4be86728df5c2052e882763f152462f1c6f4909bf4c07876655e4b7592c3ec";
const CONNECTION: &str = "音频连接已结束，请检查手机授权或 USB";
const INVALID: &str = "音频格式或会话不匹配，已停止";
const CANCELED: &str = "已关闭";
const INSTALL: &str = "请先在手机安装配套的 TouchWeave 应用音频 APK";
const TARGET: &str = "请在手机解锁并打开要听的应用后重试";

#[derive(Default)]
struct Status {
    message: &'static str,
    completed: u64,
    dropped: u32,
    ready: bool,
}
struct Shared {
    cancel: AtomicBool,
    gain: AtomicU8,
    status: Mutex<Status>,
}
impl Shared {
    fn stopped(&self) -> bool {
        self.cancel.load(Ordering::Acquire)
    }
    fn check(&self) -> Result<()> {
        if self.stopped() {
            Err(CANCELED)
        } else {
            Ok(())
        }
    }
    fn message(&self, text: &'static str) {
        self.status.lock().unwrap().message = text;
    }
}
struct Job {
    shared: Arc<Shared>,
    handle: JoinHandle<Result<()>>,
}
pub(crate) struct Player {
    job: Option<Job>,
    volume: u8,
    muted: bool,
    message: &'static str,
}
impl Default for Player {
    fn default() -> Self {
        Self {
            job: None,
            volume: 70,
            muted: false,
            message: "仅转发手机前台应用，需在手机确认",
        }
    }
}
impl Player {
    fn start(&mut self, dir: &Path, device: &Device) {
        if self.job.is_some() || !device.usb {
            return;
        }
        let state = Arc::new(Shared {
            cancel: AtomicBool::new(false),
            gain: AtomicU8::new(self.gain()),
            status: Mutex::new(Status {
                message: "正在检查音频设备…",
                ..Default::default()
            }),
        });
        let shared = state.clone();
        let dir = dir.to_owned();
        let device = device.clone();
        match thread::Builder::new()
            .name("usb-audio".into())
            .spawn(move || run(dir, device, &state))
        {
            Ok(handle) => self.job = Some(Job { shared, handle }),
            Err(_) => self.message = "音频线程启动失败",
        }
    }
    fn gain(&self) -> u8 {
        if self.muted {
            0
        } else {
            self.volume
        }
    }
    pub(crate) fn stop(&mut self) {
        if let Some(job) = &self.job {
            job.shared.cancel.store(true, Ordering::Release);
        }
    }
    pub(crate) fn pending(&self) -> bool {
        self.job
            .as_ref()
            .is_some_and(|j| !j.shared.status.lock().unwrap().ready || j.shared.stopped())
    }
    pub(crate) fn poll(&mut self, ctx: &egui::Context) {
        if self.job.as_ref().is_some_and(|j| j.handle.is_finished()) {
            let job = self.job.take().unwrap();
            let result = job.handle.join().unwrap_or(Err(CONNECTION));
            self.message = if job.shared.stopped() {
                CANCELED
            } else {
                result.err().unwrap_or("本次播放已结束")
            };
        }
        if self.job.is_some() {
            ctx.request_repaint_after(Duration::from_millis(100));
        }
    }
    pub(crate) fn bar(&mut self, ui: &mut egui::Ui, dir: &Path, device: &Device, enabled: bool) {
        ui.horizontal_wrapped(|ui| {
            if let Some(job) = &self.job {
                if ui.button("关闭音频").clicked() {
                    job.shared.cancel.store(true, Ordering::Release);
                }
                if ui
                    .button(if self.muted { "取消静音" } else { "静音" })
                    .clicked()
                {
                    self.muted = !self.muted;
                }
                if ui.button("音量 −").clicked() {
                    self.volume = self.volume.saturating_sub(10);
                }
                ui.label(format!("{}%", self.volume));
                if ui.button("音量 +").clicked() {
                    self.volume = (self.volume + 10).min(100);
                }
                job.shared.gain.store(self.gain(), Ordering::Release);
                let s = job.shared.status.lock().unwrap();
                ui.label(if job.shared.stopped() {
                    "正在关闭…"
                } else {
                    s.message
                });
                if s.ready {
                    ui.small(format!("已播放 {} 块 · 丢弃 {} 块", s.completed, s.dropped));
                }
            } else {
                if ui
                    .add_enabled(enabled, egui::Button::new("电脑播放手机声音"))
                    .clicked()
                {
                    self.start(dir, device);
                }
                ui.label(self.message);
            }
        });
    }
}
impl Drop for Player {
    fn drop(&mut self) {
        self.stop();
        if let Some(job) = self.job.take() {
            let _ = job.handle.join();
        }
    }
}

fn package(text: &str) -> Option<&str> {
    let name = text
        .lines()
        .find(|l| l.contains("mCurrentFocus=Window{"))?
        .split_once(" u0 ")?
        .1
        .split_once('/')?
        .0;
    let valid = name.len() <= 255
        && name.contains('.')
        && name.split('.').all(|part| {
            part.starts_with(|c: char| c.is_ascii_alphabetic())
                && part.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_')
        });
    (valid
        && !matches!(
            name,
            HELPER | "com.android.systemui" | "com.android.settings"
        ))
    .then_some(name)
}
fn ticket() -> Result<String> {
    let mut bytes = [0u8; 16];
    // SAFETY: system RNG, exact buffer length.
    if unsafe {
        BCryptGenRandom(
            std::ptr::null_mut(),
            bytes.as_mut_ptr(),
            16,
            BCRYPT_USE_SYSTEM_PREFERRED_RNG,
        )
    } != 0
    {
        return Err(INVALID);
    }
    Ok(format!("{:032x}", u128::from_le_bytes(bytes)))
}
struct Link<'a> {
    dir: PathBuf,
    device: Device,
    state: &'a Shared,
    socket: String,
}
impl Link<'_> {
    fn call(&self, words: &[&str]) -> Result<String> {
        run_canceled(
            adb(&self.dir, Some(self.device.transport)).args(words),
            &|| self.state.stopped(),
            ADB_TIMEOUT,
        )
        .map(|v| v.trim().to_owned())
        .map_err(|_| CONNECTION)
    }
    fn shell(&self, command: &str) -> Result<String> {
        self.call(&["shell", command])
    }
    fn check(&self) -> Result<()> {
        let devices = list_canceled(&self.dir, &|| self.state.stopped()).map_err(|_| CONNECTION)?;
        if !self.device.usb || self.device.status != "device" || !devices.contains(&self.device) {
            return Err(CONNECTION);
        }
        Ok(())
    }
    fn target(&self) -> Result<String> {
        let window = self.shell(
            "dumpsys window | grep -E 'mCurrentFocus=|isStatusBarKeyguard=|mDreamingLockscreen='",
        )?;
        if !window.contains("isStatusBarKeyguard=false")
            || !window.contains("mDreamingLockscreen=false")
        {
            return Err(TARGET);
        }
        Ok(package(&window).ok_or(TARGET)?.to_string())
    }
    fn helper(&self) -> Result<()> {
        let path = self
            .shell(&format!("pm path {HELPER}"))
            .map_err(|_| INSTALL)?;
        let file = path.strip_prefix("package:/data/app/").ok_or(INSTALL)?;
        if !file.ends_with("/base.apk")
            || !file
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"._/=-+".contains(&b))
        {
            return Err(INSTALL);
        }
        let hash = self.shell(&format!("sha256sum /data/app/{file}"))?;
        if hash.split_whitespace().next() != Some(APK) {
            return Err(INSTALL);
        }
        Ok(())
    }
    fn open(&self, target: &str, ticket: &str, uid: u32, output: &mut Output) -> Result<()> {
        let endpoint = format!("localabstract:{}", self.socket);
        let port = self
            .call(&["forward", "tcp:0", &endpoint])?
            .parse::<u16>()
            .map_err(|_| CONNECTION)?;
        let forwards = self.call(&["forward", "--list"])?;
        if owned_forwards(&forwards, &self.device.serial, &self.socket) != [format!("tcp:{port}")] {
            return Err(CONNECTION);
        }
        self.check()?;
        if self.target()? != target {
            return Err(TARGET);
        }
        self.state
            .message("请在手机确认目标应用并授权，随后返回原应用");
        let result=self.shell(&format!("am start -n {HELPER}/.Consent --es target {target} --es ticket {ticket} --ei seconds 1800"))?;
        if result.contains("Error") {
            return Err(INSTALL);
        }
        let start = Instant::now();
        while start.elapsed() < Duration::from_secs(180) {
            self.state.check()?;
            if let Ok(mut stream) = TcpStream::connect_timeout(
                &(Ipv4Addr::LOCALHOST, port).into(),
                Duration::from_millis(200),
            ) {
                let limit = Some(Duration::from_millis(600));
                stream.set_read_timeout(limit).map_err(|_| CONNECTION)?;
                stream.set_write_timeout(limit).map_err(|_| CONNECTION)?;
                let mut header = [0; 20];
                if stream.write_all(ticket.as_bytes()).is_ok()
                    && stream.read_exact(&mut header).is_ok()
                {
                    validate(&header, uid)?;
                    self.state.check()?;
                    stream.write_all(&[1]).map_err(|_| CONNECTION)?;
                    self.state.message("已授权，等待声音…");
                    return play(&mut stream, self.state, output);
                }
            }
            thread::sleep(Duration::from_millis(180));
        }
        Err("未收到授权，请重试")
    }
    fn cleanup(&self) -> Result<()> {
        let command = |words: &[&str]| {
            run_bounded(adb(&self.dir, Some(self.device.transport)).args(words))
                .map_err(|_| "请检查 USB 音频连接是否已关闭")
        };
        for port in owned_forwards(
            &command(&["forward", "--list"])?,
            &self.device.serial,
            &self.socket,
        ) {
            command(&["forward", "--remove", &port])?;
        }
        Ok(())
    }
}
fn run(dir: PathBuf, device: Device, state: &Shared) -> Result<()> {
    let mut output = Output::open()?;
    let token = ticket()?;
    let link = Link {
        dir,
        device,
        state,
        socket: format!("tw_app_{}", &token[..16]),
    };
    link.check()?;
    if link.shell("getprop ro.build.version.sdk")? != "29" {
        return Err("此版音频仅支持 Android 10 USB");
    }
    link.helper()?;
    let target = link.target()?;
    let info = link.shell(&format!("dumpsys package {target} | grep 'userId='"))?;
    let uid = info
        .split_whitespace()
        .find_map(|p| p.strip_prefix("userId=")?.parse::<u32>().ok())
        .filter(|n| *n >= 10000)
        .ok_or(TARGET)?;
    let result = link.open(&target, &token, uid, &mut output);
    drop(output);
    link.cleanup()?;
    result
}

fn validate(header: &[u8; 20], uid: u32) -> Result<()> {
    if &header[..4] != b"APP1"
        || !header[4..]
            .as_chunks::<4>()
            .0
            .iter()
            .zip([48000, 960, COUNT, uid])
            .all(|(a, b)| *a == b.to_be_bytes())
    {
        return Err(INVALID);
    }
    Ok(())
}
fn scale(pcm: &mut [u8], gain: u8) -> bool {
    let mut power = 0_i64;
    let mut sum = [0_i64; 2];
    for (i, sample) in pcm.as_chunks_mut::<2>().0.iter_mut().enumerate() {
        let x = i16::from_le_bytes([sample[0], sample[1]]) as i64;
        power += x * x;
        sum[i % 2] += x;
        sample.copy_from_slice(&((x * gain.min(100) as i64 / 100) as i16).to_le_bytes());
    }
    let frames = (pcm.len() / 4) as i64;
    frames > 0 && power * frames - sum[0] * sum[0] - sum[1] * sum[1] > 2 * frames * frames * 33 * 33
}
fn block(reader: &mut impl Read, index: u32, previous: u64) -> Result<(u64, [u8; BYTES])> {
    let mut head = [0; 12];
    let mut pcm = [0; BYTES];
    reader.read_exact(&mut head).map_err(|_| CONNECTION)?;
    let stamp = u64::from_be_bytes(head[4..].try_into().unwrap());
    if head[..4] != index.to_be_bytes() || stamp <= previous {
        return Err(INVALID);
    }
    reader.read_exact(&mut pcm).map_err(|_| CONNECTION)?;
    Ok((stamp, pcm))
}
#[derive(Debug, PartialEq, Eq)]
enum QueueAction {
    Submit,
    Mute,
    Skip,
}
fn queue_action(pending: usize, last: u8, gain: u8) -> QueueAction {
    if last > 0 && gain == 0 {
        QueueAction::Mute
    } else if pending >= 9 {
        QueueAction::Skip
    } else {
        QueueAction::Submit
    }
}
fn play(reader: &mut impl Read, state: &Shared, out: &mut Output) -> Result<()> {
    let mut previous = 0;
    let mut quiet = 0;
    let mut dropped = 0;
    let mut last_gain = state.gain.load(Ordering::Acquire);
    let mut last_completion = (0, Instant::now());
    for i in 0..COUNT {
        state.check()?;
        let (stamp, mut pcm) = block(reader, i, previous)?;
        previous = stamp;
        state.check()?;
        let gain = state.gain.load(Ordering::Acquire);
        if scale(&mut pcm, gain) {
            quiet = 0;
        } else {
            quiet += 1;
        }
        let pending = out.reap()?;
        if i == 0 || out.completed != last_completion.0 {
            last_completion = (out.completed, Instant::now());
        }
        if i > 50 && last_completion.1.elapsed() > Duration::from_secs(2) {
            return Err("电脑输出无响应，请检查设备");
        }
        // Completion feedback can lag by six 20 ms blocks on RDP. Never
        // reset the entire output on a burst. A user mute still flushes it.
        match queue_action(pending, last_gain, gain) {
            QueueAction::Mute => {
                out.reset()?;
                out.submit(pcm)?;
            }
            QueueAction::Submit => out.submit(pcm)?,
            QueueAction::Skip => dropped += 1,
        }
        last_gain = gain;
        let mut status = state.status.lock().unwrap();
        status.ready = true;
        status.message = if gain == 0 {
            "电脑已静音"
        } else if quiet >= 50 {
            "目前无可用声音"
        } else if out.completed == 0 {
            "连接中…"
        } else {
            "播放中"
        };
        status.completed = out.completed;
        status.dropped = dropped;
    }
    let mut end = [0; 4];
    reader.read_exact(&mut end).map_err(|_| CONNECTION)?;
    if &end != b"END1" {
        return Err(INVALID);
    }
    Ok(())
}
