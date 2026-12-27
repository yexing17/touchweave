use crate::{
    adb::{Device, Tunnel, VideoBitrate, VideoResolution},
    latency::{LatencyRecorder, Segment},
    protocol::{Action, Size, Touch},
    video::{self, Frame},
};
use eframe::egui::Context;
use std::{
    io::{self, Read, Write},
    net::Shutdown,
    path::PathBuf,
    sync::{
        atomic::{AtomicBool, AtomicU64, Ordering},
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
    done: AtomicBool,
    stop_gen: AtomicU64,
    stop_applied: AtomicU64,
    latency: Option<Arc<LatencyRecorder>>,
}
#[derive(Clone, Copy)]
struct Queued {
    generation: u64,
    epoch: u64,
    touch: Touch,
    input_at: Option<Instant>,
}
pub struct SessionWatch {
    state: Arc<Shared>,
}
impl SessionWatch {
    /// True once old input releases are applied or the old session has fully ended.
    #[allow(dead_code)]
    pub fn finished(&self) -> bool {
        self.state.done.load(Ordering::Acquire)
            || self.state.stop_applied.load(Ordering::Acquire)
                >= self.state.stop_gen.load(Ordering::Acquire)
    }
    /// True only after the background worker has returned, including cleanup.
    pub fn fully_finished(&self) -> bool {
        self.state.done.load(Ordering::Acquire)
    }
    /// First recorded session error, observed without mutating old state.
    pub fn error(&self) -> Option<String> {
        self.state.latest.lock().unwrap().error.clone()
    }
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
        let has_frame = frame.is_some();
        let mut state = self.latest.lock().unwrap();
        if self.canceled() {
            return false;
        }
        let published_at = if has_frame && self.latency.is_some() {
            Some(Instant::now())
        } else {
            None
        };
        let mut frame = frame;
        if let Some(f) = frame.as_mut() {
            if let Some(at) = published_at {
                f.timing.published_at = Some(at);
            }
            state.count += 1;
        } else {
            state.epoch += 1;
            if let Some(recorder) = &self.latency {
                recorder.reset();
            }
        }
        let timing = frame.as_ref().map(|f| f.timing);
        state.frame = frame.map(Arc::new);
        drop(state);
        if let (Some(recorder), Some(published_at), Some(timing)) =
            (&self.latency, published_at, timing)
        {
            if let (Some(started), Some(ready)) = (timing.decode_started, timing.decoded_ready) {
                recorder.record_span(Segment::DecodeCall, started, ready);
                recorder.record_span(Segment::DecodedToPublish, ready, published_at);
            }
        }
        if has_frame {
            request_video_repaint(&self.ctx);
        } else {
            self.ctx.request_repaint();
        }
        true
    }
}

// egui's immediate request schedules a second "settle" pass at the next pass
// start. Video frames are latest-wins, so a non-zero delay shorter than the
// predicted frame time still calls back immediately (zero delay after egui
// subtracts the frame time) while requesting only one pass per pending frame.
fn request_video_repaint(ctx: &Context) {
    ctx.request_repaint_after(Duration::from_micros(1));
}

static ACTIVE: Mutex<usize> = Mutex::new(0);
static ACTIVE_CV: std::sync::Condvar = std::sync::Condvar::new();
struct ActiveGuard;
impl Drop for ActiveGuard {
    fn drop(&mut self) {
        let mut count = ACTIVE.lock().unwrap();
        *count = count.saturating_sub(1);
        if *count == 0 {
            ACTIVE_CV.notify_all();
        }
    }
}
/// Wait for detached session workers to finish cleanup (used after the window closes).
pub fn wait_background(timeout: Duration) -> bool {
    let start = Instant::now();
    let mut count = ACTIVE.lock().unwrap();
    while *count > 0 {
        let Some(remaining) = timeout.checked_sub(start.elapsed()) else {
            return false;
        };
        let (guard, timeout) = ACTIVE_CV.wait_timeout(count, remaining).unwrap();
        count = guard;
        if timeout.timed_out() {
            return *count == 0;
        }
    }
    true
}

pub struct Session {
    state: Arc<Shared>,
    tx: Option<SyncSender<Queued>>,
    worker: Option<JoinHandle<()>>,
    pub demo: bool,
    pub start: Instant,
}
impl Session {
    pub fn start(
        ctx: Context,
        dir: PathBuf,
        device: Option<Device>,
        bitrate: VideoBitrate,
        resolution: VideoResolution,
        latency: Option<Arc<LatencyRecorder>>,
    ) -> Self {
        let start = Instant::now();
        let demo = device.is_none();
        Self::launch_with_latency(ctx, start, demo, latency, move |shared, rx| {
            if let Some(device) = device {
                let (guard, video, control) =
                    Tunnel::open_with_video(&dir, &device, bitrate, resolution, || {
                        shared.canceled()
                    })?;
                let result = pump(shared, &dir, video, control, rx);
                drop(guard);
                result
            } else {
                let _ = rx;
                let bytes = std::fs::read(dir.join("demo.twv"))?;
                while !shared.canceled() {
                    let t = Instant::now();
                    let timed = shared.latency.is_some();
                    let result = video::stream(&mut &bytes[..], &dir, timed, |_, mut frame| {
                        if let Some(f) = frame.as_mut() {
                            thread::sleep(
                                Duration::from_micros(f.pts)
                                    .saturating_sub(t.elapsed())
                                    .min(Duration::from_millis(100)),
                            );
                            // Demo pacing is artificial; do not report it as
                            // decode-to-publish latency.
                            f.timing = video::FrameTiming::default();
                            return shared.publish(frame.take());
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
                Ok(())
            }
        })
    }
    #[cfg(test)]
    fn launch(
        ctx: Context,
        start: Instant,
        demo: bool,
        work: impl FnOnce(&Arc<Shared>, mpsc::Receiver<Queued>) -> io::Result<()> + Send + 'static,
    ) -> Self {
        Self::launch_with_latency(ctx, start, demo, None, work)
    }
    fn launch_with_latency(
        ctx: Context,
        start: Instant,
        demo: bool,
        latency: Option<Arc<LatencyRecorder>>,
        work: impl FnOnce(&Arc<Shared>, mpsc::Receiver<Queued>) -> io::Result<()> + Send + 'static,
    ) -> Self {
        let mut active = ACTIVE.lock().unwrap();
        *active += 1;
        drop(active);
        let (tx, rx) = mpsc::sync_channel::<Queued>(64);
        let state = Arc::new(Shared {
            ctx,
            cancel: AtomicBool::new(false),
            done: AtomicBool::new(false),
            stop_gen: AtomicU64::new(0),
            stop_applied: AtomicU64::new(0),
            latest: Mutex::default(),
            latency,
        });
        let shared = state.clone();
        let worker = thread::spawn(move || {
            let _active = ActiveGuard;
            let result = work(&shared, rx);
            if let Err(e) = result {
                if !shared.canceled() {
                    shared.fail(e.to_string());
                }
            }
            shared.done.store(true, Ordering::Release);
            shared.ctx.request_repaint();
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
        self.cancel("视频会话已改变，输入已停止，请重新选机并检查触点");
    }
    pub fn cancel(&self, reason: &str) {
        self.state.fail(reason.to_owned());
    }
    pub fn snapshot(&self) -> (u64, Option<Arc<Frame>>, u64, Option<String>) {
        let s = self.state.latest.lock().unwrap();
        (s.epoch, s.frame.clone(), s.count, s.error.clone())
    }
    pub fn watch(&self) -> SessionWatch {
        SessionWatch {
            state: self.state.clone(),
        }
    }
    #[cfg(test)]
    pub fn send(&self, epoch: u64, t: Touch) {
        self.send_timed(epoch, t, None);
    }
    pub fn send_timed(&self, epoch: u64, t: Touch, input_at: Option<Instant>) {
        if self.demo || self.state.canceled() {
            return;
        }
        let generation = self.state.stop_gen.load(Ordering::Acquire);
        if self
            .tx
            .as_ref()
            .unwrap()
            .try_send(Queued {
                generation,
                epoch,
                touch: t,
                input_at,
            })
            .is_err()
        {
            self.state.fail("输入积压，连接已停止，请检查手机".into());
        }
    }
    /// Stop delivering queued touches and release only contacts actually written.
    pub fn stop(&self) {
        if self.demo || self.state.canceled() {
            return;
        }
        self.state.stop_gen.fetch_add(1, Ordering::AcqRel);
        self.state.ctx.request_repaint();
    }
    pub fn stop_pending(&self) -> bool {
        self.state.stop_applied.load(Ordering::Acquire)
            < self.state.stop_gen.load(Ordering::Acquire)
    }
}
impl Drop for Session {
    fn drop(&mut self) {
        // Closing the sender stops new input. Pending connections and demos cancel
        // immediately; a live session releases only contacts that were actually
        // written, then cleans up on the worker thread so the UI never waits for ADB
        // or sockets. Queued touches that were never sent are discarded by generation.
        // Mark the stop before closing the sender so the worker cannot race a queued
        // touch past the stop request.
        let count = self.state.latest.lock().unwrap().count;
        if self.demo || count == 0 {
            self.state.cancel.store(true, Ordering::Release);
        } else if !self.state.canceled() {
            self.state.stop_gen.fetch_add(1, Ordering::AcqRel);
        }
        self.tx.take();
        self.worker.take();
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

fn write_touch(
    out: &mut impl Write,
    touch: Touch,
    active: &mut Vec<(u64, Touch)>,
) -> io::Result<()> {
    out.write_all(&touch.wire())?;
    match touch.action {
        Action::Down | Action::Move => {
            if let Some(entry) = active.iter_mut().find(|(id, _)| *id == touch.id) {
                entry.1 = touch;
            } else {
                active.push((touch.id, touch));
            }
        }
        Action::Up => {
            if let Some(index) = active.iter().position(|(id, _)| *id == touch.id) {
                active.remove(index);
            }
        }
    }
    Ok(())
}
fn flush_stop(
    out: &mut impl Write,
    shared: &Shared,
    handled_gen: &mut u64,
    active: &mut Vec<(u64, Touch)>,
) -> io::Result<()> {
    let target = shared.stop_gen.load(Ordering::Acquire);
    if target == *handled_gen {
        return Ok(());
    }
    for (_, last) in active.iter() {
        let up = Touch {
            action: Action::Up,
            ..*last
        };
        out.write_all(&up.wire())?;
    }
    active.clear();
    *handled_gen = target;
    shared.stop_applied.fetch_max(target, Ordering::Release);
    shared.ctx.request_repaint();
    Ok(())
}
fn pump_loop(
    shared: &Shared,
    rx: &mpsc::Receiver<Queued>,
    out: &mut impl Write,
    waiting: Instant,
    first_frame_timeout: Duration,
) -> io::Result<()> {
    pump_loop_observed(shared, rx, out, waiting, first_frame_timeout, |_, _| {})
}
fn pump_loop_observed(
    shared: &Shared,
    rx: &mpsc::Receiver<Queued>,
    out: &mut impl Write,
    waiting: Instant,
    first_frame_timeout: Duration,
    mut received: impl FnMut(&Shared, &Queued),
) -> io::Result<()> {
    let mut handled_gen = 0u64;
    let mut active = Vec::new();
    let mut closed = false;
    while !shared.canceled() {
        if flush_stop(out, shared, &mut handled_gen, &mut active).is_err() {
            shared.fail("触摸发送失败，请检查手机".into());
            return Ok(());
        }
        if closed {
            break;
        }
        if waiting.elapsed() > first_frame_timeout && shared.latest.lock().unwrap().count == 0 {
            shared.fail("等待首帧超时".into());
            break;
        }
        match rx.recv_timeout(Duration::from_millis(10)) {
            Ok(message) => {
                received(shared, &message);
                if shared.canceled() {
                    break;
                }
                // A stop requested after the message was queued (or while it sat
                // in the channel) wins over that queued touch: discard it and let
                // the loop head release only contacts that were actually written.
                if message.generation != handled_gen
                    || shared.stop_gen.load(Ordering::Acquire) != handled_gen
                {
                    continue;
                }
                if shared.latest.lock().unwrap().epoch != message.epoch {
                    shared.fail("视频会话已改变，请重新选择设备".into());
                    break;
                }
                if write_touch(out, message.touch, &mut active).is_err() {
                    shared.fail("触摸发送失败，请检查手机".into());
                    break;
                }
                if let (Some(recorder), Some(input_at)) = (&shared.latency, message.input_at) {
                    recorder.record_span(
                        Segment::ArmedInputToControlWrite,
                        input_at,
                        Instant::now(),
                    );
                }
            }
            Err(mpsc::RecvTimeoutError::Disconnected) => closed = true,
            Err(mpsc::RecvTimeoutError::Timeout) => (),
        }
    }
    Ok(())
}

fn pump(
    shared: &Arc<Shared>,
    dir: &std::path::Path,
    mut video: std::net::TcpStream,
    mut control: std::net::TcpStream,
    rx: mpsc::Receiver<Queued>,
) -> io::Result<()> {
    let dir = dir.to_owned();
    let interval = Some(Duration::from_millis(50));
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
        let timed = v.latency.is_some();
        if let Err(e) = video::stream(&mut Interruptible(&mut video, &v), &dir, timed, |_, f| {
            v.publish(f)
        }) {
            if v.canceled() {
                return;
            }
            v.fail(format!("视频中断 · {e}"));
        }
    });
    let waiting = Instant::now();
    pump_loop(shared, &rx, &mut control, waiting, Duration::from_secs(10))?;
    shared.cancel.store(true, Ordering::Release);
    let _ = wake.shutdown(Shutdown::Both);
    let _ = control.shutdown(Shutdown::Both);
    let _ = decode.join();
    let _ = monitor.join();
    Ok(())
}

#[cfg(test)]
pub(crate) mod late_frame;
#[cfg(feature = "timing-probe")]
pub(crate) mod timing_probe;

pub fn bench(path: &PathBuf, dir: &std::path::Path) -> io::Result<String> {
    let bytes = std::fs::read(path)?;
    let mut count = 0;
    let mut first = Duration::ZERO;
    let mut size: Size = [0; 2];
    let start = Instant::now();
    let r = video::stream(&mut &bytes[..], dir, false, |s, f| {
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
pub(crate) mod test_support {
    use super::*;

    fn asset_dir() -> PathBuf {
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("target/m0-win64")
    }
    fn fake_frame() -> Frame {
        Frame::from_planes([2, 2], 0, [vec![16; 4], vec![128], vec![128]])
    }
    pub(crate) fn launch_loopback(
        video: std::net::TcpStream,
        control: std::net::TcpStream,
    ) -> Session {
        let dir = asset_dir();
        Session::launch(
            Context::default(),
            Instant::now(),
            false,
            move |shared, rx| {
                assert!(shared.publish(Some(fake_frame())));
                pump(shared, &dir, video, control, rx)
            },
        )
    }
    pub(crate) fn launch_failed(message: &'static str) -> Session {
        Session::launch(
            Context::default(),
            Instant::now(),
            false,
            move |shared, _| {
                shared.fail(message.to_owned());
                Ok(())
            },
        )
    }
    pub(crate) fn launch_delayed_cleanup(delay: Duration) -> Session {
        Session::launch(
            Context::default(),
            Instant::now(),
            false,
            move |shared, rx| {
                assert!(shared.publish(Some(fake_frame())));
                while rx.recv().is_ok() {}
                thread::sleep(delay);
                Ok(())
            },
        )
    }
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
    fn wait_done(state: &Arc<Shared>) -> Duration {
        let start = Instant::now();
        while !state.done.load(Ordering::Acquire) {
            assert!(start.elapsed() < Duration::from_secs(2), "cleanup stuck");
            thread::sleep(Duration::from_millis(2));
        }
        start.elapsed()
    }
    #[test]
    fn drop_returns_without_waiting_for_pending_cleanup() {
        let session = Session::launch(Context::default(), Instant::now(), false, |state, _| {
            while !state.canceled() {
                thread::sleep(Duration::from_millis(5));
            }
            thread::sleep(Duration::from_millis(150));
            Ok(())
        });
        let state = session.state.clone();
        let returned = Instant::now();
        drop(session);
        let returned = returned.elapsed();
        assert!(
            returned < Duration::from_millis(60),
            "drop blocked for {returned:?}"
        );
        let cleanup = wait_done(&state);
        assert!(cleanup >= Duration::from_millis(140));
        eprintln!(
            "pending_drop_us={} pending_cleanup_us={}",
            returned.as_micros(),
            cleanup.as_micros()
        );
    }
    fn fake_frame() -> Frame {
        Frame::from_planes([2, 2], 0, [vec![16; 4], vec![128], vec![128]])
    }
    fn test_shared(recorder: Option<Arc<LatencyRecorder>>) -> Arc<Shared> {
        Arc::new(Shared {
            ctx: Context::default(),
            latest: Mutex::default(),
            cancel: AtomicBool::new(false),
            done: AtomicBool::new(false),
            stop_gen: AtomicU64::new(0),
            stop_applied: AtomicU64::new(0),
            latency: recorder,
        })
    }
    #[test]
    fn publish_records_same_frame_pipeline_latency_and_epoch_resets_window() {
        let recorder = Arc::new(LatencyRecorder::new());
        let shared = test_shared(Some(recorder.clone()));
        let started = Instant::now();
        thread::sleep(Duration::from_millis(2));
        let mut frame = fake_frame();
        frame.timing.decode_started = Some(started);
        frame.timing.decoded_ready = Some(started + Duration::from_micros(11));
        assert!(shared.publish(Some(frame)));
        let report = recorder.report();
        assert_eq!(report.decode_call.samples, 1);
        assert_eq!(report.decode_call.max_us, Some(11));
        assert_eq!(report.decoded_to_publish.samples, 1);
        assert!(report.decoded_to_publish.max_us.unwrap() >= 1000);
        assert!(shared
            .latest
            .lock()
            .unwrap()
            .frame
            .as_ref()
            .unwrap()
            .timing
            .published_at
            .is_some());

        // A video epoch change must not mix samples from different epochs.
        assert!(shared.publish(None));
        let report = recorder.report();
        assert_eq!(report.decode_call.samples, 0);
        assert_eq!(report.decoded_to_publish.samples, 0);
    }
    #[test]
    fn armed_input_timing_records_only_after_control_socket_write() {
        use crate::protocol::Action::Down;
        let recorder = Arc::new(LatencyRecorder::new());
        let shared = test_shared(Some(recorder.clone()));
        shared.latest.lock().unwrap().count = 1;
        let (tx, rx) = mpsc::sync_channel::<Queued>(8);
        let input_at = Instant::now();
        thread::sleep(Duration::from_millis(2));
        tx.send(Queued {
            generation: 0,
            epoch: 0,
            touch: touch(1, Down),
            input_at: Some(input_at),
        })
        .unwrap();
        drop(tx);
        let mut out = Vec::new();
        pump_loop(
            &shared,
            &rx,
            &mut out,
            Instant::now(),
            Duration::from_secs(10),
        )
        .unwrap();
        assert_eq!(out.len(), 32);
        let report = recorder.report();
        assert_eq!(report.armed_input_to_control_write.samples, 1);
        assert!(report.armed_input_to_control_write.max_us.unwrap() >= 1000);

        // Untimed/cleanup-style writes still send bytes but add no input sample.
        let (tx, rx) = mpsc::sync_channel::<Queued>(8);
        tx.send(Queued {
            generation: 0,
            epoch: 0,
            touch: touch(2, Down),
            input_at: None,
        })
        .unwrap();
        drop(tx);
        let mut out = Vec::new();
        pump_loop(
            &shared,
            &rx,
            &mut out,
            Instant::now(),
            Duration::from_secs(10),
        )
        .unwrap();
        assert_eq!(out.len(), 32);
        assert_eq!(recorder.report().armed_input_to_control_write.samples, 1);
    }
    #[test]
    fn video_publish_requests_one_immediate_repaint_per_pending_batch() {
        let ctx = Context::default();
        let events = Arc::new(Mutex::new(Vec::new()));
        let sink = events.clone();
        ctx.set_request_repaint_callback(move |info| {
            sink.lock().unwrap().push(info);
        });
        let shared = Arc::new(Shared {
            ctx: ctx.clone(),
            latest: Mutex::default(),
            cancel: AtomicBool::new(false),
            done: AtomicBool::new(false),
            stop_gen: AtomicU64::new(0),
            stop_applied: AtomicU64::new(0),
            latency: None,
        });
        let _ = ctx.run(eframe::egui::RawInput::default(), |_| {});
        events.lock().unwrap().clear();
        let _ = ctx.run(eframe::egui::RawInput::default(), |_| {});
        assert!(
            events.lock().unwrap().is_empty(),
            "startup settle passes must be exhausted"
        );
        assert!(shared.publish(Some(fake_frame())));
        {
            let events = events.lock().unwrap();
            assert_eq!(events.len(), 1);
            assert_eq!(events[0].delay, Duration::ZERO);
        }
        let _ = ctx.run(eframe::egui::RawInput::default(), |_| {});
        assert_eq!(
            events.lock().unwrap().len(),
            1,
            "a video frame must not schedule an extra settle pass"
        );
        assert!(shared.publish(Some(fake_frame())));
        assert!(shared.publish(Some(fake_frame())));
        {
            let events = events.lock().unwrap();
            assert_eq!(events.len(), 2);
            assert_eq!(events[1].delay, Duration::ZERO);
        }
        let _ = ctx.run(eframe::egui::RawInput::default(), |_| {});
        assert_eq!(events.lock().unwrap().len(), 2);
    }
    fn touch(id: u64, action: crate::protocol::Action) -> Touch {
        Touch {
            id,
            action,
            xy: [3, 4],
            size: [2, 2],
        }
    }
    fn test_dir() -> PathBuf {
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("target/m0-win64")
    }
    struct GateState {
        bytes: Vec<u8>,
        blocked: bool,
        release: bool,
    }
    struct GatedWriter {
        gate: Arc<(Mutex<GateState>, std::sync::Condvar)>,
    }
    impl std::io::Write for GatedWriter {
        fn write(&mut self, buf: &[u8]) -> io::Result<usize> {
            let (lock, cv) = &*self.gate;
            let mut state = lock.lock().unwrap();
            if state.bytes.len() >= 32 && !state.release {
                state.blocked = true;
                cv.notify_all();
                while !state.release {
                    state = cv.wait(state).unwrap();
                }
            }
            state.bytes.extend_from_slice(buf);
            cv.notify_all();
            Ok(buf.len())
        }
        fn flush(&mut self) -> io::Result<()> {
            Ok(())
        }
    }
    fn wait_gate(
        gate: &Arc<(Mutex<GateState>, std::sync::Condvar)>,
        mut ready: impl FnMut(&GateState) -> bool,
    ) {
        let (lock, cv) = &**gate;
        let start = Instant::now();
        let mut state = lock.lock().unwrap();
        while !ready(&state) {
            let Some(remaining) = Duration::from_secs(2).checked_sub(start.elapsed()) else {
                panic!("gate wait timed out");
            };
            let (next, result) = cv.wait_timeout(state, remaining).unwrap();
            state = next;
            assert!(!result.timed_out(), "gate wait timed out");
        }
    }
    #[test]
    fn stop_between_receive_and_dispatch_discards_pending_touch_and_releases_active_once() {
        use crate::protocol::Action::*;
        let shared = Arc::new(Shared {
            ctx: Context::default(),
            latest: Mutex::default(),
            cancel: AtomicBool::new(false),
            done: AtomicBool::new(false),
            stop_gen: AtomicU64::new(0),
            stop_applied: AtomicU64::new(0),
            latency: None,
        });
        shared.latest.lock().unwrap().count = 1;
        let (tx, rx) = mpsc::sync_channel::<Queued>(8);
        let first = touch(1, Down);
        let pending = touch(2, Down);
        tx.send(Queued {
            generation: 0,
            epoch: 0,
            touch: first,
            input_at: None,
        })
        .unwrap();
        tx.send(Queued {
            generation: 0,
            epoch: 0,
            touch: pending,
            input_at: None,
        })
        .unwrap();
        drop(tx);
        let mut out = Vec::new();
        let mut received = 0;
        pump_loop_observed(
            &shared,
            &rx,
            &mut out,
            Instant::now(),
            Duration::from_secs(10),
            |shared, _message| {
                received += 1;
                if received == 2 {
                    // Stop arrives after the receiver returned the queued touch
                    // but before it is accepted for writing.
                    shared.stop_gen.fetch_add(1, Ordering::AcqRel);
                }
            },
        )
        .unwrap();
        assert_eq!(received, 2);
        assert_eq!(
            out.len(),
            64,
            "queued touch returned after stop must not be written"
        );
        assert_eq!(&out[..32], &first.wire());
        let up = Touch {
            action: Up,
            ..first
        };
        assert_eq!(&out[32..], &up.wire());
        assert_eq!(shared.stop_applied.load(Ordering::Acquire), 1);
    }

    #[test]
    fn blocked_sender_stop_releases_only_actually_sent_contacts() {
        use crate::protocol::Action::*;
        let shared = Arc::new(Shared {
            ctx: Context::default(),
            latest: Mutex::default(),
            cancel: AtomicBool::new(false),
            done: AtomicBool::new(false),
            stop_gen: AtomicU64::new(0),
            stop_applied: AtomicU64::new(0),
            latency: None,
        });
        shared.latest.lock().unwrap().count = 1;
        let (tx, rx) = mpsc::sync_channel::<Queued>(8);
        let gate = Arc::new((
            Mutex::new(GateState {
                bytes: Vec::new(),
                blocked: false,
                release: false,
            }),
            std::sync::Condvar::new(),
        ));
        let down = touch(1, Down);
        let moving = Touch {
            action: Move,
            xy: [9, 8],
            ..down
        };
        let pending = touch(2, Down);
        let applied = thread::scope(|scope| {
            let mut writer = GatedWriter { gate: gate.clone() };
            let shared_ref = &shared;
            let handle = scope.spawn(move || {
                pump_loop(
                    shared_ref,
                    &rx,
                    &mut writer,
                    Instant::now(),
                    Duration::from_secs(10),
                )
            });
            tx.send(Queued {
                generation: 0,
                epoch: 0,
                touch: down,
                input_at: None,
            })
            .unwrap();
            wait_gate(&gate, |state| state.bytes.len() >= 32);
            tx.send(Queued {
                generation: 0,
                epoch: 0,
                touch: moving,
                input_at: None,
            })
            .unwrap();
            wait_gate(&gate, |state| state.blocked);
            // Queued while the sender is blocked; never delivered because stop wins.
            tx.send(Queued {
                generation: 0,
                epoch: 0,
                touch: pending,
                input_at: None,
            })
            .unwrap();
            shared.stop_gen.fetch_add(1, Ordering::AcqRel);
            drop(tx);
            {
                let (lock, cv) = &*gate;
                let mut state = lock.lock().unwrap();
                state.release = true;
                cv.notify_all();
            }
            handle.join().unwrap().unwrap();
            shared.stop_applied.load(Ordering::Acquire)
        });
        assert_eq!(applied, 1);
        let bytes = gate.0.lock().unwrap().bytes.clone();
        assert_eq!(bytes.len(), 96, "newest queued touch must not be sent");
        assert_eq!(&bytes[..32], &down.wire());
        assert_eq!(&bytes[32..64], &moving.wire());
        let expected_up = Touch {
            action: Up,
            ..moving
        };
        assert_eq!(&bytes[64..], &expected_up.wire());
        eprintln!(
            "blocked_stop_sent_bytes={} released_contacts=1",
            bytes.len()
        );
    }
    #[test]
    fn normal_stop_releases_active_once_without_blocking_drop() {
        use crate::protocol::Action::*;
        let (video, _video_source) = sockets();
        let (control, mut receiver) = sockets();
        let dir = test_dir();
        let session = Session::launch(
            Context::default(),
            Instant::now(),
            false,
            move |shared, rx| {
                assert!(shared.publish(Some(fake_frame())));
                pump(shared, &dir, video, control, rx)
            },
        );
        let state = session.state.clone();
        let deadline = Instant::now() + Duration::from_secs(2);
        while state.latest.lock().unwrap().count == 0 {
            assert!(Instant::now() < deadline, "first frame not published");
            thread::sleep(Duration::from_millis(2));
        }
        let down = touch(1, Down);
        session.send(0, down);
        receiver
            .set_read_timeout(Some(Duration::from_secs(2)))
            .unwrap();
        let mut got = [0u8; 32];
        receiver.read_exact(&mut got).unwrap();
        assert_eq!(got, down.wire());
        let stop_start = Instant::now();
        session.stop();
        let mut up = [0u8; 32];
        receiver.read_exact(&mut up).unwrap();
        let expected_up = Touch { action: Up, ..down };
        assert_eq!(up, expected_up.wire());
        let release = stop_start.elapsed();
        let deadline = Instant::now() + Duration::from_secs(1);
        while session.stop_pending() {
            assert!(Instant::now() < deadline, "stop did not settle");
            thread::sleep(Duration::from_millis(1));
        }
        let returned = Instant::now();
        drop(session);
        let drop_time = returned.elapsed();
        assert!(drop_time < Duration::from_millis(60));
        let mut eof = [0u8; 1];
        assert_eq!(
            receiver.read(&mut eof).unwrap(),
            0,
            "duplicate release or channel left open"
        );
        let done_tail = wait_done(&state);
        let stop_to_done = stop_start.elapsed();
        eprintln!(
            "normal_stop_release_us={} normal_stop_drop_us={} stop_to_done_us={} done_tail_us={}",
            release.as_micros(),
            drop_time.as_micros(),
            stop_to_done.as_micros(),
            done_tail.as_micros()
        );
    }
    #[test]
    fn first_frame_cancel_rejects_late_frame_and_queued_touch() {
        use crate::protocol::Action::Down;
        let (video, _video_source) = sockets();
        let (control, mut receiver) = sockets();
        let dir = test_dir();
        let late_ok = Arc::new(AtomicBool::new(false));
        let late_flag = late_ok.clone();
        let saw_cancel = Arc::new(AtomicBool::new(false));
        let saw_flag = saw_cancel.clone();
        let (late_tx, late_rx) = mpsc::channel();
        let session = Session::launch(
            Context::default(),
            Instant::now(),
            false,
            move |shared, rx| {
                // Simulate a delayed connection result that arrives only after cancel.
                let _ = late_rx.recv_timeout(Duration::from_secs(2));
                saw_flag.store(shared.canceled(), Ordering::Release);
                if shared.publish(Some(fake_frame())) {
                    late_flag.store(true, Ordering::Release);
                }
                pump(shared, &dir, video, control, rx)
            },
        );
        let state = session.state.clone();
        session.send(0, touch(1, Down));
        let returned = Instant::now();
        drop(session);
        let drop_ms = returned.elapsed();
        assert!(
            drop_ms < Duration::from_millis(60),
            "drop blocked {drop_ms:?}"
        );
        late_tx.send(()).unwrap();
        let cleanup_ms = wait_done(&state);
        assert!(
            saw_cancel.load(Ordering::Acquire),
            "drop did not cancel pending work"
        );
        assert!(
            !late_ok.load(Ordering::Acquire),
            "late frame accepted after cancel"
        );
        receiver
            .set_read_timeout(Some(Duration::from_secs(2)))
            .unwrap();
        let mut buf = [0u8; 64];
        assert_eq!(
            receiver.read(&mut buf).unwrap(),
            0,
            "queued touch sent after cancel"
        );
        let snapshot = state.latest.lock().unwrap();
        assert!(snapshot.frame.is_none());
        eprintln!(
            "first_frame_cancel_drop_us={} late_reject_cleanup_us={}",
            drop_ms.as_micros(),
            cleanup_ms.as_micros()
        );
    }
    #[test]
    fn cancel_while_waiting_rejects_late_preview_and_sends_nothing() {
        use crate::protocol::Action::Down;
        let (video, _video_source) = sockets();
        let (control, mut receiver) = sockets();
        let dir = test_dir();
        let late_ok = Arc::new(AtomicBool::new(false));
        let late_flag = late_ok.clone();
        let saw_cancel = Arc::new(AtomicBool::new(false));
        let saw_flag = saw_cancel.clone();
        let (late_tx, late_rx) = mpsc::channel();
        let session = Session::launch(
            Context::default(),
            Instant::now(),
            false,
            move |shared, rx| {
                let _ = late_rx.recv_timeout(Duration::from_secs(2));
                saw_flag.store(shared.canceled(), Ordering::Release);
                if shared.publish(Some(fake_frame())) {
                    late_flag.store(true, Ordering::Release);
                }
                pump(shared, &dir, video, control, rx)
            },
        );
        let state = session.state.clone();
        session.send(0, touch(1, Down));
        let cancel_start = Instant::now();
        session.cancel("等待画面已取消，请返回设备列表重新选择");
        let cancel_sync = cancel_start.elapsed();
        {
            assert!(state.canceled());
            let snapshot = state.latest.lock().unwrap();
            assert!(snapshot.frame.is_none());
            assert!(snapshot
                .error
                .as_deref()
                .is_some_and(|e| e.contains("等待画面已取消")));
        }
        let returned = Instant::now();
        drop(session);
        let drop_time = returned.elapsed();
        assert!(drop_time < Duration::from_millis(60));
        late_tx.send(()).unwrap();
        let cleanup_tail = wait_done(&state);
        let cancel_to_done = cancel_start.elapsed();
        assert!(saw_cancel.load(Ordering::Acquire));
        assert!(!late_ok.load(Ordering::Acquire), "late preview restored");
        receiver
            .set_read_timeout(Some(Duration::from_secs(2)))
            .unwrap();
        let mut buf = [0u8; 64];
        assert_eq!(receiver.read(&mut buf).unwrap(), 0);
        eprintln!(
            "pending_cancel_sync_us={} drop_us={} cleanup_tail_us={} cancel_to_done_us={}",
            cancel_sync.as_micros(),
            drop_time.as_micros(),
            cleanup_tail.as_micros(),
            cancel_to_done.as_micros()
        );
    }
    #[test]
    fn disconnect_while_held_stops_sending_and_reconnect_stays_preview() {
        use crate::protocol::Action::*;
        let dir = test_dir();
        let (video1, _video_source1) = sockets();
        let (control1, mut peer1) = sockets();
        let dir1 = dir.clone();
        let session1 = Session::launch(
            Context::default(),
            Instant::now(),
            false,
            move |shared, rx| {
                assert!(shared.publish(Some(fake_frame())));
                pump(shared, &dir1, video1, control1, rx)
            },
        );
        let old_state = session1.state.clone();
        let down = touch(7, Down);
        session1.send(0, down);
        peer1
            .set_read_timeout(Some(Duration::from_secs(2)))
            .unwrap();
        let mut got = [0u8; 32];
        peer1.read_exact(&mut got).unwrap();
        assert_eq!(got, down.wire());
        let unplug = Instant::now();
        peer1.shutdown(Shutdown::Both).unwrap();
        let deadline = Instant::now() + Duration::from_secs(2);
        while !old_state.canceled() {
            assert!(Instant::now() < deadline, "disconnect not detected");
            thread::sleep(Duration::from_millis(2));
        }
        let detected_ms = unplug.elapsed();
        {
            let snapshot = old_state.latest.lock().unwrap();
            assert!(snapshot.frame.is_none());
            assert!(snapshot.error.is_some());
        }
        // A local stop after loss must not send or let old callbacks revive the session.
        session1.send(0, touch(7, Up));
        assert!(!old_state.publish(Some(fake_frame())));
        let returned = Instant::now();
        drop(session1);
        let old_drop_ms = returned.elapsed();
        assert!(old_drop_ms < Duration::from_millis(60));
        let old_cleanup_ms = wait_done(&old_state);

        // Reconnect: fresh session shows the first frame but receives zero control by default.
        let (video2, _video_source2) = sockets();
        let (control2, mut peer2) = sockets();
        let dir2 = dir.clone();
        let session2 = Session::launch(
            Context::default(),
            Instant::now(),
            false,
            move |shared, rx| {
                assert!(shared.publish(Some(fake_frame())));
                pump(shared, &dir2, video2, control2, rx)
            },
        );
        let new_state = session2.state.clone();
        peer2
            .set_read_timeout(Some(Duration::from_millis(150)))
            .unwrap();
        let mut buf = [0u8; 32];
        let received = match peer2.read(&mut buf) {
            Ok(n) => n,
            Err(e)
                if matches!(
                    e.kind(),
                    io::ErrorKind::WouldBlock | io::ErrorKind::TimedOut
                ) =>
            {
                0
            }
            Err(e) => panic!("reconnect read failed: {e}"),
        };
        assert_eq!(received, 0, "reconnect replayed old input");
        {
            let (epoch, frame, count, error) = session2.snapshot();
            assert_eq!(epoch, 0);
            assert!(frame.is_some());
            assert_eq!(count, 1);
            assert!(error.is_none());
        }
        assert!(!old_state.publish(Some(fake_frame())));
        assert_eq!(session2.snapshot().2, 1);
        let fresh = touch(2, Down);
        session2.send(0, fresh);
        peer2
            .set_read_timeout(Some(Duration::from_secs(2)))
            .unwrap();
        let mut got2 = [0u8; 32];
        peer2.read_exact(&mut got2).unwrap();
        assert_eq!(got2, fresh.wire());
        let returned = Instant::now();
        drop(session2);
        let recon_drop_ms = returned.elapsed();
        assert!(recon_drop_ms < Duration::from_millis(60));
        let recon_cleanup_ms = wait_done(&new_state);
        eprintln!(
            "disconnect_detect_us={} old_drop_us={} old_cleanup_us={} reconnect_preview_wait_ms=150 recon_drop_us={} recon_cleanup_us={}",
            detected_ms.as_micros(),
            old_drop_ms.as_micros(),
            old_cleanup_ms.as_micros(),
            recon_drop_ms.as_micros(),
            recon_cleanup_ms.as_micros()
        );
    }
    #[test]
    fn switch_device_releases_sent_contacts_and_never_replays_to_new_peer() {
        use crate::protocol::Action::*;
        let dir = test_dir();
        let (video1, _video_source1) = sockets();
        let (control1, mut old_peer) = sockets();
        let dir1 = dir.clone();
        let old = Session::launch(
            Context::default(),
            Instant::now(),
            false,
            move |shared, rx| {
                assert!(shared.publish(Some(fake_frame())));
                pump(shared, &dir1, video1, control1, rx)
            },
        );
        let old_state = old.state.clone();
        let deadline = Instant::now() + Duration::from_secs(2);
        while old_state.latest.lock().unwrap().count == 0 {
            assert!(Instant::now() < deadline);
            thread::sleep(Duration::from_millis(2));
        }
        let down = touch(3, Down);
        old.send(0, down);
        old_peer
            .set_read_timeout(Some(Duration::from_secs(2)))
            .unwrap();
        let mut first = [0u8; 32];
        old_peer.read_exact(&mut first).unwrap();
        assert_eq!(first, down.wire());
        let old_stop = Instant::now();
        old.stop();
        let returned = Instant::now();
        drop(old);
        let old_drop = returned.elapsed();
        assert!(old_drop < Duration::from_millis(60));
        let mut released = [0u8; 32];
        old_peer.read_exact(&mut released).unwrap();
        let expected_up = Touch { action: Up, ..down };
        assert_eq!(released, expected_up.wire());
        let mut eof = [0u8; 1];
        assert_eq!(
            old_peer.read(&mut eof).unwrap(),
            0,
            "old channel still open"
        );
        let old_cleanup_tail = wait_done(&old_state);
        let old_total = old_stop.elapsed();

        let (video2, _video_source2) = sockets();
        let (control2, mut new_peer) = sockets();
        let dir2 = dir.clone();
        let new = Session::launch(
            Context::default(),
            Instant::now(),
            false,
            move |shared, rx| {
                assert!(shared.publish(Some(fake_frame())));
                pump(shared, &dir2, video2, control2, rx)
            },
        );
        let new_state = new.state.clone();
        let deadline = Instant::now() + Duration::from_secs(2);
        while new_state.latest.lock().unwrap().count == 0 {
            assert!(Instant::now() < deadline);
            thread::sleep(Duration::from_millis(2));
        }
        new_peer
            .set_read_timeout(Some(Duration::from_millis(120)))
            .unwrap();
        let mut buf = [0u8; 32];
        let received = match new_peer.read(&mut buf) {
            Ok(n) => n,
            Err(e)
                if matches!(
                    e.kind(),
                    io::ErrorKind::WouldBlock | io::ErrorKind::TimedOut
                ) =>
            {
                0
            }
            Err(e) => panic!("new peer read failed: {e}"),
        };
        assert_eq!(received, 0, "old queue replayed to new device");
        assert!(
            !old_state.publish(Some(fake_frame())),
            "old callback still accepted"
        );
        {
            let (epoch, frame, count, error) = new.snapshot();
            assert_eq!(epoch, 0);
            assert!(frame.is_some());
            assert_eq!(count, 1);
            assert!(error.is_none());
        }
        let new_drop_start = Instant::now();
        drop(new);
        let new_drop = new_drop_start.elapsed();
        let new_cleanup_tail = wait_done(&new_state);
        let new_total = new_drop_start.elapsed();
        eprintln!(
            "switch_old_drop_us={} old_total_us={} old_cleanup_tail_us={} new_drop_us={} new_total_us={} new_cleanup_tail_us={}",
            old_drop.as_micros(),
            old_total.as_micros(),
            old_cleanup_tail.as_micros(),
            new_drop.as_micros(),
            new_total.as_micros(),
            new_cleanup_tail.as_micros()
        );
    }
    #[test]
    fn session_watch_stays_pending_until_background_stop_ends() {
        let session = Session::launch(Context::default(), Instant::now(), false, |shared, rx| {
            assert!(shared.publish(Some(fake_frame())));
            while rx.recv().is_ok() {}
            thread::sleep(Duration::from_millis(150));
            Ok(())
        });
        let state = session.state.clone();
        let deadline = Instant::now() + Duration::from_secs(2);
        while state.latest.lock().unwrap().count == 0 {
            assert!(Instant::now() < deadline);
            thread::sleep(Duration::from_millis(2));
        }
        let watch = session.watch();
        let returned = Instant::now();
        drop(session);
        let drop_time = returned.elapsed();
        assert!(drop_time < Duration::from_millis(60));
        assert!(!watch.finished(), "old session still stopping");
        let done_tail = wait_done(&state);
        assert!(watch.finished());
        eprintln!(
            "watch_drop_us={} watch_done_tail_us={}",
            drop_time.as_micros(),
            done_tail.as_micros()
        );
    }
    #[test]
    fn stale_epoch_touch_is_rejected_without_writing() {
        use crate::protocol::Action::Down;
        let (video, _video_source) = sockets();
        let (control, mut receiver) = sockets();
        let dir = test_dir();
        let session = Session::launch(
            Context::default(),
            Instant::now(),
            false,
            move |shared, rx| {
                assert!(shared.publish(Some(fake_frame())));
                assert!(shared.publish(None));
                pump(shared, &dir, video, control, rx)
            },
        );
        let state = session.state.clone();
        session.send(0, touch(1, Down));
        let deadline = Instant::now() + Duration::from_secs(2);
        while !state.canceled() {
            assert!(Instant::now() < deadline, "stale epoch not rejected");
            thread::sleep(Duration::from_millis(2));
        }
        let error = state.latest.lock().unwrap().error.clone().unwrap();
        assert!(error.contains("视频会话已改变"), "{error}");
        receiver
            .set_read_timeout(Some(Duration::from_millis(150)))
            .unwrap();
        let mut buf = [0u8; 32];
        let received = match receiver.read(&mut buf) {
            Ok(n) => n,
            Err(e)
                if matches!(
                    e.kind(),
                    io::ErrorKind::WouldBlock | io::ErrorKind::TimedOut
                ) =>
            {
                0
            }
            Err(e) => panic!("stale touch read failed: {e}"),
        };
        assert_eq!(received, 0);
        drop(session);
        let cleanup_ms = wait_done(&state);
        eprintln!("stale_epoch_cleanup_us={}", cleanup_ms.as_micros());
    }
    #[test]
    fn repeated_enter_exit_cleanup_stays_off_ui_thread() {
        let mut max_drop = Duration::ZERO;
        let mut cleanup_total = Duration::ZERO;
        for _ in 0..20 {
            let session =
                Session::launch(Context::default(), Instant::now(), false, |shared, _| {
                    while !shared.canceled() {
                        thread::sleep(Duration::from_millis(2));
                    }
                    thread::sleep(Duration::from_millis(5));
                    Ok(())
                });
            let state = session.state.clone();
            let returned = Instant::now();
            drop(session);
            let drop_ms = returned.elapsed();
            max_drop = max_drop.max(drop_ms);
            let cleanup = wait_done(&state);
            cleanup_total += cleanup;
            assert!(drop_ms < Duration::from_millis(60), "drop {drop_ms:?}");
        }
        eprintln!(
            "reenter_20_max_drop_us={} reenter_20_avg_cleanup_us={}",
            max_drop.as_micros(),
            cleanup_total.as_micros() / 20
        );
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
        let (tx, rx) = mpsc::sync_channel::<Queued>(64);
        let state = Arc::new(Shared {
            ctx: Context::default(),
            latest: Mutex::default(),
            cancel: AtomicBool::new(false),
            done: AtomicBool::new(false),
            stop_gen: AtomicU64::new(0),
            stop_applied: AtomicU64::new(0),
            latency: None,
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
            tx.send(Queued {
                generation: 0,
                epoch: 1,
                touch: t,
                input_at: None,
            })
            .unwrap();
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
                tx.send(Queued {
                    generation: 0,
                    epoch: 1,
                    touch: t,
                    input_at: None,
                })
                .unwrap();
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
            assert!(tx
                .send(Queued {
                    generation: 0,
                    epoch: 1,
                    touch: releases[0],
                    input_at: None,
                })
                .is_err());
            input.arm([Left, Q].into());
            assert!(input.change(Q, true, size, &DEFAULTS).is_empty());
            assert!(input.stop().is_empty());
            return;
        }
        for t in input.stop() {
            tx.send(Queued {
                generation: 0,
                epoch: 1,
                touch: t,
                input_at: None,
            })
            .unwrap();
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
