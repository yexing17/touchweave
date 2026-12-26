#[cfg(any(windows, test))]
use std::time::Duration;
use std::{
    sync::{
        atomic::{AtomicBool, Ordering},
        Arc, Mutex,
    },
    time::Instant,
};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) struct AltEdge {
    pub(crate) after_keys: usize,
    pub(crate) down: bool,
}

#[derive(Default)]
struct AltBuffer {
    pending: Vec<AltEdge>,
    keys_seen: usize,
    consumed_keys: usize,
    oldest_mapped: Option<Instant>,
}

#[derive(Clone)]
pub(crate) struct AltCapture {
    buffer: Arc<Mutex<AltBuffer>>,
    armed: Arc<AtomicBool>,
    hooked: bool,
    #[cfg_attr(not(any(windows, test)), allow(dead_code))]
    mapped_timing: bool,
}
impl AltCapture {
    pub(crate) fn new() -> Self {
        Self {
            buffer: Arc::new(Mutex::new(AltBuffer::default())),
            armed: Arc::new(AtomicBool::new(false)),
            hooked: cfg!(windows),
            mapped_timing: false,
        }
    }
    pub(crate) fn set_mapped_timing(&mut self, enabled: bool) {
        self.mapped_timing = enabled;
    }
    #[cfg(any(windows, test))]
    fn wants_mapped_timing(&self) -> bool {
        self.mapped_timing && self.armed.load(Ordering::Acquire)
    }
    /// Record only the first mapped non-repeat key message time in this batch;
    /// no key value or virtual-key code is retained.
    #[cfg(any(windows, test))]
    pub(crate) fn record_mapped_message_at(&self, at: Instant) {
        if !self.mapped_timing || !self.armed.load(Ordering::Acquire) {
            return;
        }
        let mut buf = self.buffer.lock().unwrap();
        if buf.oldest_mapped.is_none() {
            buf.oldest_mapped = Some(at);
        }
    }
    pub(crate) fn take_oldest_mapped(&self) -> Option<Instant> {
        self.buffer.lock().unwrap().oldest_mapped.take()
    }
    #[cfg(any(windows, test))]
    pub(crate) fn record_alt(&self, down: bool) {
        if self.armed.load(Ordering::Acquire) {
            let mut buf = self.buffer.lock().unwrap();
            let after_keys = buf.keys_seen;
            buf.pending.push(AltEdge { after_keys, down });
        }
    }
    #[cfg(any(windows, test))]
    pub(crate) fn record_key(&self) {
        if self.armed.load(Ordering::Acquire) {
            self.buffer.lock().unwrap().keys_seen += 1;
        }
    }
    pub(crate) fn begin(&self) {
        let mut buf = self.buffer.lock().unwrap();
        buf.pending.clear();
        buf.keys_seen = 0;
        buf.consumed_keys = 0;
        buf.oldest_mapped = None;
        self.armed.store(true, Ordering::Release);
    }
    pub(crate) fn stop(&self) {
        self.armed.store(false, Ordering::Release);
        let mut buf = self.buffer.lock().unwrap();
        buf.pending.clear();
        buf.keys_seen = 0;
        buf.consumed_keys = 0;
        buf.oldest_mapped = None;
    }
    pub(crate) fn drain(&self) -> Vec<AltEdge> {
        let mut buf = self.buffer.lock().unwrap();
        let base = buf.consumed_keys;
        let mut edges = std::mem::take(&mut buf.pending);
        for edge in &mut edges {
            edge.after_keys = edge.after_keys.saturating_sub(base);
        }
        edges
    }
    pub(crate) fn finish(&self) {
        let mut buf = self.buffer.lock().unwrap();
        buf.consumed_keys = buf.keys_seen;
    }
    pub(crate) fn authoritative(&self) -> bool {
        self.hooked
    }
}

#[cfg(any(windows, test))]
pub(crate) const WM_KEYDOWN: u32 = 0x0100;
#[cfg(any(windows, test))]
pub(crate) const WM_KEYUP: u32 = 0x0101;
#[cfg(any(windows, test))]
pub(crate) const WM_SYSKEYDOWN: u32 = 0x0104;
#[cfg(any(windows, test))]
pub(crate) const WM_SYSKEYUP: u32 = 0x0105;

#[cfg(any(windows, test))]
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum CaptureSignal {
    Alt(bool),
    BoundKey,
}

#[cfg(any(windows, test))]
fn key_is_repeat(message: u32, lparam: isize) -> bool {
    matches!(message, WM_KEYDOWN | WM_SYSKEYDOWN) && (lparam & 0x4000_0000) != 0
}

#[cfg(any(windows, test))]
const MAX_MESSAGE_AGE_MS: u32 = 60_000;

/// Convert a Win32 `MSG.time` tick (u32, wraps ~49.7 days) into this process's
/// monotonic `Instant` clock. Out-of-range/future-looking ticks fall back to
/// hook receipt time instead of inventing a huge age.
#[cfg(any(windows, test))]
fn message_instant(now: Instant, now_tick: u32, message_time: u32) -> Instant {
    let age_ms = now_tick.wrapping_sub(message_time);
    if age_ms <= MAX_MESSAGE_AGE_MS {
        now.checked_sub(Duration::from_millis(age_ms as u64))
            .unwrap_or(now)
    } else {
        now
    }
}

#[cfg(any(windows, test))]
pub(crate) fn key_signal_from_parts(
    message: u32,
    wparam: usize,
    lparam: isize,
) -> Option<CaptureSignal> {
    let down = match message {
        WM_KEYDOWN | WM_SYSKEYDOWN => true,
        WM_KEYUP | WM_SYSKEYUP => false,
        _ => return None,
    };
    let vk = (wparam & 0xff) as u32;
    if matches!(vk, 0x12 | 0xA4 | 0xA5) {
        if down && (lparam & 0x4000_0000) != 0 {
            return None;
        }
        return Some(CaptureSignal::Alt(down));
    }
    if matches!(
        vk,
        0x20 | 0x25 | 0x26 | 0x27 | 0x28 | 0x45 | 0x51 | 0x52 | 0x57
    ) {
        return Some(CaptureSignal::BoundKey);
    }
    None
}

#[cfg(windows)]
#[repr(C)]
#[allow(dead_code)]
struct WinMsg {
    hwnd: *mut std::ffi::c_void,
    message: u32,
    w_param: usize,
    l_param: isize,
    time: u32,
    pt_x: i32,
    pt_y: i32,
}

#[cfg(windows)]
#[link(name = "user32")]
unsafe extern "system" {
    fn GetActiveWindow() -> *mut std::ffi::c_void;
    fn GetWindowThreadProcessId(hwnd: *mut std::ffi::c_void, process_id: *mut u32) -> u32;
}

#[cfg(windows)]
#[link(name = "kernel32")]
unsafe extern "system" {
    fn GetCurrentProcessId() -> u32;
    fn GetCurrentThreadId() -> u32;
    fn GetTickCount() -> u32;
}

#[cfg(windows)]
fn own_window(hwnd: *mut std::ffi::c_void) -> bool {
    if hwnd.is_null() {
        return false;
    }
    let mut pid = 0u32;
    // Safety: winit passes a live Win32 MSG; this only queries window/process identity.
    unsafe {
        if GetActiveWindow() != hwnd {
            return false;
        }
        let thread = GetWindowThreadProcessId(hwnd, &mut pid);
        thread != 0 && thread == GetCurrentThreadId() && pid == GetCurrentProcessId()
    }
}

#[cfg(windows)]
fn mapped_message_instant(msg: &WinMsg) -> Instant {
    let now = Instant::now();
    // Safety: GetTickCount has no preconditions and shares the MSG.time epoch.
    let now_tick = unsafe { GetTickCount() };
    message_instant(now, now_tick, msg.time)
}

#[cfg(windows)]
fn hook_window_message(ptr: *const std::ffi::c_void, alt: &AltCapture) {
    // Safety: winit passes a valid Win32 MSG pointer for the duration of the hook call.
    let msg = unsafe { &*(ptr as *const WinMsg) };
    if !own_window(msg.hwnd) {
        return;
    }
    let Some(signal) = key_signal_from_parts(msg.message, msg.w_param, msg.l_param) else {
        return;
    };
    let mapped_at = (!key_is_repeat(msg.message, msg.l_param) && alt.wants_mapped_timing())
        .then(|| mapped_message_instant(msg));
    match signal {
        CaptureSignal::Alt(down) => alt.record_alt(down),
        CaptureSignal::BoundKey => alt.record_key(),
    }
    if let Some(at) = mapped_at {
        alt.record_mapped_message_at(at);
    }
}

pub(crate) fn install_alt_hook(opts: &mut eframe::NativeOptions, alt: AltCapture) {
    #[cfg(windows)]
    {
        opts.event_loop_builder = Some(Box::new(move |builder| {
            use winit::platform::windows::EventLoopBuilderExtWindows;
            builder.with_msg_hook(move |msg| {
                hook_window_message(msg, &alt);
                false
            });
        }));
    }
    #[cfg(not(windows))]
    let _ = (opts, alt);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn alt_capture_orders_edges_and_resets() {
        let alt = AltCapture::new();
        alt.record_alt(true);
        assert!(alt.drain().is_empty(), "unarmed capture is ignored");
        alt.begin();
        alt.record_key();
        alt.record_alt(true);
        alt.record_key();
        alt.record_alt(false);
        assert_eq!(
            alt.drain(),
            vec![
                AltEdge {
                    after_keys: 1,
                    down: true
                },
                AltEdge {
                    after_keys: 2,
                    down: false
                }
            ]
        );
        alt.finish();
        alt.record_key();
        alt.record_alt(true);
        assert_eq!(
            alt.drain(),
            vec![AltEdge {
                after_keys: 1,
                down: true
            }]
        );
        let _ = alt.authoritative();
        alt.stop();
        assert!(alt.drain().is_empty());
        alt.record_key();
        alt.record_alt(false);
        assert!(alt.drain().is_empty(), "stopped capture is ignored");
        alt.begin();
        alt.record_alt(true);
        assert_eq!(
            alt.drain(),
            vec![AltEdge {
                after_keys: 0,
                down: true
            }]
        );
    }

    #[test]
    fn window_messages_split_alt_and_bound_keys() {
        assert_eq!(
            key_signal_from_parts(WM_SYSKEYDOWN, 0x12, 0),
            Some(CaptureSignal::Alt(true))
        );
        assert_eq!(
            key_signal_from_parts(WM_KEYDOWN, 0xA4, 0),
            Some(CaptureSignal::Alt(true))
        );
        assert_eq!(
            key_signal_from_parts(WM_SYSKEYDOWN, 0xA5, 0x4000_0000),
            None
        );
        assert_eq!(
            key_signal_from_parts(WM_SYSKEYUP, 0x12, 0),
            Some(CaptureSignal::Alt(false))
        );
        assert_eq!(
            key_signal_from_parts(WM_KEYUP, 0xA4, 0),
            Some(CaptureSignal::Alt(false))
        );
        for vk in [0x20, 0x25, 0x26, 0x27, 0x28, 0x45, 0x51, 0x52, 0x57] {
            assert_eq!(
                key_signal_from_parts(WM_SYSKEYDOWN, vk, 0),
                Some(CaptureSignal::BoundKey),
                "vk {vk:#x}"
            );
        }
        assert_eq!(key_signal_from_parts(WM_SYSKEYDOWN, 0x30, 0), None);
        assert_eq!(key_signal_from_parts(0x0200, 0x12, 0), None);
    }

    #[test]
    fn mapped_message_timing_keeps_oldest_and_clears_on_handoff_or_disarm() {
        let mut alt = AltCapture::new();
        let t0 = Instant::now();
        let t1 = t0 + Duration::from_micros(10);
        alt.record_mapped_message_at(t1);
        assert_eq!(alt.take_oldest_mapped(), None, "disabled timing ignored");
        alt.set_mapped_timing(true);
        alt.record_mapped_message_at(t1);
        assert_eq!(alt.take_oldest_mapped(), None, "unarmed capture ignored");
        alt.begin();
        alt.record_mapped_message_at(t0);
        alt.record_mapped_message_at(t1);
        assert_eq!(alt.take_oldest_mapped(), Some(t0), "oldest in batch");
        assert_eq!(alt.take_oldest_mapped(), None, "handoff clears batch");
        alt.record_mapped_message_at(t1);
        alt.finish();
        assert_eq!(alt.take_oldest_mapped(), Some(t1));
        alt.record_mapped_message_at(t0);
        alt.stop();
        assert_eq!(alt.take_oldest_mapped(), None, "disarm clears timing");
        alt.begin();
        alt.record_mapped_message_at(t0);
        alt.begin();
        assert_eq!(alt.take_oldest_mapped(), None, "re-arm resets timing");
    }

    #[test]
    fn message_instant_handles_tick_wrap_and_safe_age() {
        let now = Instant::now();
        let ten_ms = message_instant(now, 1000, 990);
        assert_eq!(now.duration_since(ten_ms), Duration::from_millis(10));
        let wrapped = message_instant(now, 5, u32::MAX - 4);
        assert_eq!(now.duration_since(wrapped), Duration::from_millis(10));
        assert_eq!(message_instant(now, 100, 100), now);
        let future = message_instant(now, 100, 5000);
        assert_eq!(now.duration_since(future), Duration::ZERO);
        let too_old = message_instant(now, 100_000, 0);
        assert_eq!(now.duration_since(too_old), Duration::ZERO);
    }

    #[test]
    fn repeat_key_messages_are_not_timestamped() {
        assert!(key_is_repeat(WM_KEYDOWN, 0x4000_0000));
        assert!(key_is_repeat(WM_SYSKEYDOWN, 0x4000_0000));
        assert!(!key_is_repeat(WM_KEYUP, 0x4000_0000));
        assert!(!key_is_repeat(WM_KEYDOWN, 0));
    }
}
