use crate::{
    adb::{Device, Tunnel},
    protocol::{Size, Touch},
    video::{self, Frame},
};
use eframe::egui::Context;
use std::{
    io::{self, Read, Write},
    net::Shutdown,
    path::PathBuf,
    sync::{
        atomic::{AtomicBool, Ordering},
        mpsc::{self, SyncSender},
        Arc, Mutex,
    },
    thread::{self, JoinHandle},
    time::{Duration, Instant},
};

#[derive(Default)]
pub struct Latest {
    pub epoch: u64,
    pub frame: Option<Arc<Frame>>,
    pub count: u64,
    pub error: Option<String>,
}
struct Shared {
    latest: Mutex<Latest>,
    ctx: Context,
    cancel: AtomicBool,
}
impl Shared {
    fn canceled(&self) -> bool {
        self.cancel.load(Ordering::Acquire)
    }
    fn fail(&self, error: String) {
        let mut state = self.latest.lock().unwrap();
        state.error.get_or_insert(error);
        state.frame = None;
        self.cancel.store(true, Ordering::Release);
        drop(state);
        self.ctx.request_repaint();
    }
    fn publish(&self, frame: Option<Frame>) -> bool {
        let mut state = self.latest.lock().unwrap();
        if self.canceled() {
            return false;
        }
        if frame.is_none() {
            state.epoch += 1;
        } else {
            state.count += 1;
        }
        state.frame = frame.map(Arc::new);
        drop(state);
        self.ctx.request_repaint();
        true
    }
}

pub struct Session {
    state: Arc<Shared>,
    tx: Option<SyncSender<(u64, Touch)>>,
    worker: Option<JoinHandle<()>>,
    pub demo: bool,
    pub start: Instant,
}
impl Session {
    pub fn start(ctx: Context, dir: PathBuf, device: Option<Device>) -> Self {
        let start = Instant::now();
        let demo = device.is_none();
        let state = Arc::new(Shared {
            ctx,
            cancel: AtomicBool::new(false),
            latest: Mutex::default(),
        });
        let shared = state.clone();
        let (tx, rx) = mpsc::sync_channel::<(u64, Touch)>(64);
        let worker = thread::spawn(move || {
            let work = || -> io::Result<()> {
                if let Some(device) = device {
                    let (_guard, video, control) =
                        Tunnel::open(&dir, &device, || shared.canceled())?;
                    pump(&shared, &dir, video, control, rx)?;
                } else {
                    let bytes = std::fs::read(dir.join("demo.twv"))?;
                    while !shared.canceled() {
                        let t = Instant::now();
                        let result = video::stream(&mut &bytes[..], &dir, |_, frame| {
                            if let Some(frame) = frame {
                                thread::sleep(
                                    Duration::from_micros(frame.pts)
                                        .saturating_sub(t.elapsed())
                                        .min(Duration::from_millis(100)),
                                );
                                return shared.publish(Some(frame));
                            }
                            !shared.canceled()
                        });
                        if let Err(e) = result {
                            if e.kind() != io::ErrorKind::UnexpectedEof {
                                return Err(e);
                            }
                        }
                        if shared.latest.lock().unwrap().count == 0 && !shared.canceled() {
                            return Err(io::Error::other("演示流没有画面"));
                        }
                    }
                }
                Ok(())
            };
            if let Err(e) = work() {
                shared.fail(e.to_string());
            }
        });
        Self {
            state,
            tx: Some(tx),
            worker: Some(worker),
            demo,
            start,
        }
    }
    pub fn invalidate(&self) {
        self.state
            .fail("视频会话已改变，输入已停止，请重新选机并检查触点".into());
    }
    pub fn snapshot(&self) -> (u64, Option<Arc<Frame>>, u64, Option<String>) {
        let s = self.state.latest.lock().unwrap();
        (s.epoch, s.frame.clone(), s.count, s.error.clone())
    }
    pub fn send(&self, epoch: u64, t: Touch) {
        if self.demo || self.state.canceled() {
            return;
        }
        if self.tx.as_ref().unwrap().try_send((epoch, t)).is_err() {
            self.state.fail("输入积压，连接已停止，请检查手机".into());
        }
    }
}
impl Drop for Session {
    fn drop(&mut self) {
        // Closing the sender drains already queued releases before closing the sockets.
        self.tx.take();
        if self.demo || self.state.latest.lock().unwrap().count == 0 {
            self.state.cancel.store(true, Ordering::Release);
        }
        if let Some(worker) = self.worker.take() {
            let _ = worker.join();
        }
    }
}

// A blocked Winsock read can survive shutdown on a cloned handle. Retry
// timeouts within Read, so read_exact keeps partial headers across idle periods.
struct Interruptible<'a>(&'a mut std::net::TcpStream, &'a Shared);
impl Read for Interruptible<'_> {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        while !self.1.canceled() {
            match self.0.read(buf) {
                Err(e)
                    if matches!(
                        e.kind(),
                        io::ErrorKind::WouldBlock | io::ErrorKind::TimedOut
                    ) =>
                {
                    continue
                }
                result => return result,
            }
        }
        Ok(0)
    }
}

fn pump(
    shared: &Arc<Shared>,
    dir: &std::path::Path,
    mut video: std::net::TcpStream,
    mut control: std::net::TcpStream,
    rx: mpsc::Receiver<(u64, Touch)>,
) -> io::Result<()> {
    let dir = dir.to_owned();
    let interval = Some(Duration::from_millis(150));
    video.set_read_timeout(interval)?;
    control.set_read_timeout(interval)?;
    let wake = video.try_clone()?;
    let mut reply = control.try_clone()?;
    let v = shared.clone();
    let monitor = thread::spawn(move || {
        let mut buf = [0; 1024];
        while let Ok(1..) = Interruptible(&mut reply, &v).read(&mut buf) {}
        if !v.canceled() {
            v.fail("控制通道断开，请检查残留触点".into());
        }
    });
    let v = shared.clone();
    let decode = thread::spawn(move || {
        if let Err(e) = video::stream(&mut Interruptible(&mut video, &v), &dir, |_, f| {
            v.publish(f)
        }) {
            if v.canceled() {
                return;
            }
            v.fail(format!("视频中断 · {e}"));
        }
    });
    let waiting = Instant::now();
    while !shared.canceled() {
        if waiting.elapsed() > Duration::from_secs(10) && shared.latest.lock().unwrap().count == 0 {
            shared.fail("等待首帧超时".into());
            break;
        }
        match rx.recv_timeout(Duration::from_millis(30)) {
            Ok((epoch, t)) => {
                if shared.canceled() {
                    break;
                }
                if shared.latest.lock().unwrap().epoch != epoch {
                    shared.fail("视频会话已改变，请重新选择设备".into());
                    break;
                }
                if control.write_all(&t.wire()).is_err() {
                    shared.fail("触摸发送失败，请检查手机".into());
                    break;
                }
            }
            Err(mpsc::RecvTimeoutError::Disconnected) => break,
            Err(mpsc::RecvTimeoutError::Timeout) => (),
        }
    }
    shared.cancel.store(true, Ordering::Release);
    let _ = wake.shutdown(Shutdown::Both);
    let _ = control.shutdown(Shutdown::Both);
    let _ = decode.join();
    let _ = monitor.join();
    Ok(())
}

pub fn bench(path: &PathBuf, dir: &std::path::Path) -> io::Result<String> {
    let bytes = std::fs::read(path)?;
    let mut count = 0;
    let mut first = Duration::ZERO;
    let mut size: Size = [0; 2];
    let start = Instant::now();
    let r = video::stream(&mut &bytes[..], dir, |s, f| {
        size = s;
        if f.is_some() {
            if count == 0 {
                first = start.elapsed();
            }
            count += 1;
        }
        true
    });
    if let Err(e) = r {
        if e.kind() != io::ErrorKind::UnexpectedEof {
            return Err(e);
        }
    }
    if count == 0 {
        return Err(io::Error::other("no decoded frames"));
    }
    Ok(format!(
        "size={size:?} frames={count} first_ms={:.2} decode_fps={:.1}",
        first.as_secs_f64() * 1000.,
        count as f64 / start.elapsed().as_secs_f64()
    ))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::input::{Button::*, Input, DEFAULTS};
    use std::net::{TcpListener, TcpStream};
    fn sockets() -> (TcpStream, TcpStream) {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let peer = TcpStream::connect(listener.local_addr().unwrap()).unwrap();
        peer.set_read_timeout(Some(Duration::from_secs(2))).unwrap();
        (listener.accept().unwrap().0, peer)
    }
    #[test]
    #[ignore = "requires the staged FFmpeg libraries and demo.twv"]
    fn loopback_video_and_touch() {
        run_peer(false);
    }
    #[test]
    #[ignore = "requires the staged FFmpeg libraries and demo.twv"]
    fn disconnect_during_slide() {
        run_peer(true);
    }
    fn run_peer(disconnect: bool) {
        let dir = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("target/m0-win64");
        let clip = std::fs::read(dir.join("demo.twv")).unwrap();
        let (video, mut source) = sockets();
        let (control, mut receiver) = sockets();
        let (tx, rx) = mpsc::sync_channel(64);
        let state = Arc::new(Shared {
            ctx: Context::default(),
            latest: Mutex::default(),
            cancel: AtomicBool::new(false),
        });
        let shared = state.clone();
        let worker = thread::spawn(move || pump(&shared, &dir, video, control, rx).unwrap());
        source.write_all(&clip[..6]).unwrap();
        thread::sleep(Duration::from_millis(220));
        source.write_all(&clip[6..]).unwrap();
        let deadline = Instant::now() + Duration::from_secs(5);
        while state.latest.lock().unwrap().count < 120 {
            assert!(
                Instant::now() < deadline && !state.canceled(),
                "{:?}",
                state.latest.lock().unwrap().error
            );
            thread::sleep(Duration::from_millis(5));
        }
        let mut input = Input::default();
        let size = [960, 432];
        for t in input.change(Q, true, size, &DEFAULTS) {
            tx.send((1, t)).unwrap();
        }
        receiver.set_nonblocking(true).unwrap();
        assert_eq!(
            receiver.read(&mut [0]).unwrap_err().kind(),
            io::ErrorKind::WouldBlock
        );
        receiver.set_nonblocking(false).unwrap();
        input.arm(Default::default());
        for (key, down) in [
            (Q, true),
            (Left, true),
            (Space, true),
            (Right, true),
            (Right, false),
        ] {
            for t in input.change(key, down, size, &DEFAULTS) {
                tx.send((1, t)).unwrap();
            }
        }
        if disconnect {
            let mut received = [0; 128];
            receiver.read_exact(&mut received).unwrap();
            receiver.shutdown(Shutdown::Both).unwrap();
            let end = Instant::now() + Duration::from_secs(2);
            while !state.canceled() {
                assert!(Instant::now() < end);
                thread::sleep(Duration::from_millis(10));
            }
            worker.join().unwrap();
            assert!(state.latest.lock().unwrap().frame.is_none());
            assert!(state.latest.lock().unwrap().error.is_some());
            let releases = input.stop();
            assert_eq!(releases.len(), 2);
            assert!(!input.armed());
            assert!(tx.send((1, releases[0])).is_err());
            input.arm([Left, Q].into());
            assert!(input.change(Q, true, size, &DEFAULTS).is_empty());
            assert!(input.stop().is_empty());
            return;
        }
        for t in input.stop() {
            tx.send((1, t)).unwrap();
        }
        let closing = Instant::now();
        drop(tx);
        let mut frames = vec![];
        receiver.read_to_end(&mut frames).unwrap();
        worker.join().unwrap();
        assert!(closing.elapsed() < Duration::from_secs(2));
        let (events, rest) = frames.as_chunks::<32>();
        assert!(rest.is_empty());
        assert_eq!(frames.len(), 6 * 32);
        assert_eq!(
            events.iter().map(|e| e[1]).collect::<Vec<_>>(),
            [0, 0, 2, 2, 1, 1]
        );
        assert_ne!(&events[0][2..10], &events[1][2..10]);
        assert_eq!(&events[1][2..10], &events[2][2..10]);
        assert_ne!(&events[1][10..18], &events[2][10..18]);
        assert_eq!(&events[1][2..22], &events[3][2..22]);
        assert_eq!(&events[0][2..10], &events[4][2..10]);
        assert_eq!(&events[1][2..10], &events[5][2..10]);
    }
}
