use std::sync::{
    atomic::{AtomicBool, Ordering},
    Arc, Mutex,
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
}

#[derive(Clone)]
pub(crate) struct AltCapture {
    buffer: Arc<Mutex<AltBuffer>>,
    armed: Arc<AtomicBool>,
    hooked: bool,
}
impl AltCapture {
    pub(crate) fn new() -> Self {
        Self {
            buffer: Arc::new(Mutex::new(AltBuffer::default())),
            armed: Arc::new(AtomicBool::new(false)),
            hooked: cfg!(windows),
        }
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
        self.armed.store(true, Ordering::Release);
    }
    pub(crate) fn stop(&self) {
        self.armed.store(false, Ordering::Release);
        let mut buf = self.buffer.lock().unwrap();
        buf.pending.clear();
        buf.keys_seen = 0;
        buf.consumed_keys = 0;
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
fn key_signal_from_msg(ptr: *const std::ffi::c_void) -> Option<CaptureSignal> {
    // Safety: winit passes a valid Win32 MSG pointer for the duration of the hook call.
    let msg = unsafe { &*(ptr as *const WinMsg) };
    if !own_window(msg.hwnd) {
        return None;
    }
    key_signal_from_parts(msg.message, msg.w_param, msg.l_param)
}

pub(crate) fn install_alt_hook(opts: &mut eframe::NativeOptions, alt: AltCapture) {
    #[cfg(windows)]
    {
        opts.event_loop_builder = Some(Box::new(move |builder| {
            use winit::platform::windows::EventLoopBuilderExtWindows;
            builder.with_msg_hook(move |msg| {
                match key_signal_from_msg(msg) {
                    Some(CaptureSignal::Alt(down)) => alt.record_alt(down),
                    Some(CaptureSignal::BoundKey) => alt.record_key(),
                    None => {}
                }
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
}
