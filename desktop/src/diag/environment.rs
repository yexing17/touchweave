//! GUI instance identity, read-only window/display context, and shared clocks.
//!
//! Values that cannot be read are represented as `None` and serialized as the
//! explicit string `"unknown"`. No paths, device serials, key values or frame
//! contents are part of this context.

use super::json::{arr, obj, string, Json};
use std::time::{SystemTime, UNIX_EPOCH};

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Instance {
    pub pid: u32,
    pub process_name: String,
    pub started_at_ms: u64,
    pub start_id: String,
}

impl Instance {
    pub fn current() -> Self {
        let pid = std::process::id();
        let now = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default();
        let started_at_ms = now.as_millis().min(u64::MAX as u128) as u64;
        let started_at_us = now.as_micros().min(u64::MAX as u128) as u64;
        let process_name = std::env::current_exe()
            .ok()
            .and_then(|path| {
                path.file_name()
                    .map(|name| name.to_string_lossy().into_owned())
            })
            .filter(|name| !name.is_empty())
            .unwrap_or_else(|| "unknown".to_owned());
        let process_name = process_name
            .rsplit(['/', '\\'])
            .next()
            .filter(|name| !name.is_empty())
            .unwrap_or("unknown")
            .to_owned();
        Self {
            pid,
            process_name,
            started_at_ms,
            start_id: format!("{pid}-{started_at_us}"),
        }
    }

    pub fn to_json(&self) -> Json {
        obj(vec![
            ("pid", Json::UInt(self.pid as u64)),
            ("process_name", string(&self.process_name)),
            ("started_at_ms", Json::UInt(self.started_at_ms)),
            ("start_id", string(&self.start_id)),
        ])
    }
}

#[derive(Clone, Debug, Default, PartialEq)]
pub struct Environment {
    pub backend: Option<String>,
    pub gpu_class: Option<String>,
    pub refresh_hz: Option<u32>,
    pub window_size: Option<[u32; 2]>,
    pub display_size: Option<[u32; 2]>,
    pub scale: Option<f32>,
    pub native_scale: Option<f32>,
    pub focused: Option<bool>,
    pub minimized: Option<bool>,
    pub fullscreen: Option<bool>,
    pub remote_session: Option<bool>,
    pub session_class: Option<String>,
}

fn unknown() -> Json {
    Json::Str("unknown".to_owned())
}

fn opt_str(value: &Option<String>) -> Json {
    value
        .as_ref()
        .filter(|text| !text.is_empty())
        .map_or_else(unknown, |text| Json::Str(text.clone()))
}

fn opt_u32(value: Option<u32>) -> Json {
    value.map_or_else(unknown, |number| Json::UInt(number as u64))
}

fn opt_bool(value: Option<bool>) -> Json {
    value.map_or_else(unknown, Json::Bool)
}

fn opt_size(value: Option<[u32; 2]>) -> Json {
    match value {
        Some([width, height]) if width > 0 && height > 0 => {
            arr(vec![Json::UInt(width as u64), Json::UInt(height as u64)])
        }
        _ => unknown(),
    }
}

fn opt_scale(value: Option<f32>) -> Json {
    match value {
        Some(scale) if scale.is_finite() && scale > 0.0 => Json::Str(format!("{scale:.3}")),
        _ => unknown(),
    }
}

impl Environment {
    pub fn to_json(&self) -> Json {
        obj(vec![
            ("backend", opt_str(&self.backend)),
            ("gpu_class", opt_str(&self.gpu_class)),
            ("refresh_hz", opt_u32(self.refresh_hz)),
            ("window_size", opt_size(self.window_size)),
            ("display_size", opt_size(self.display_size)),
            ("scale", opt_scale(self.scale)),
            ("native_scale", opt_scale(self.native_scale)),
            ("focused", opt_bool(self.focused)),
            ("minimized", opt_bool(self.minimized)),
            ("fullscreen", opt_bool(self.fullscreen)),
            ("remote_session", opt_bool(self.remote_session)),
            ("session_class", opt_str(&self.session_class)),
        ])
    }
}

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct PlatformProbe {
    pub refresh_hz: Option<u32>,
    pub display_size: Option<[u32; 2]>,
    pub remote_session: Option<bool>,
    pub session_class: Option<String>,
}

#[cfg(windows)]
#[allow(dead_code)]
mod windows {
    use super::PlatformProbe;
    use std::ffi::c_void;

    type Bool = i32;
    type Hwnd = *mut c_void;
    type Hdc = *mut c_void;
    type Hmonitor = *mut c_void;

    const MONITOR_DEFAULTTOPRIMARY: u32 = 1;
    const VREFRESH: i32 = 116;
    const HORZRES: i32 = 8;
    const VERTRES: i32 = 10;
    const SM_REMOTESESSION: i32 = 0x1000;
    const WTS_CURRENT_SESSION: u32 = 0xFFFF_FFFF;
    const WTS_CONNECTSTATE_CLASS: i32 = 8;

    #[repr(C)]
    struct Rect {
        left: i32,
        top: i32,
        right: i32,
        bottom: i32,
    }

    #[repr(C)]
    struct MonitorInfoExW {
        cb_size: u32,
        rc_monitor: Rect,
        rc_work: Rect,
        dw_flags: u32,
        sz_device: [u16; 32],
    }

    #[link(name = "user32")]
    extern "system" {
        fn EnumWindows(
            callback: Option<unsafe extern "system" fn(Hwnd, isize) -> Bool>,
            lparam: isize,
        ) -> Bool;
        fn GetWindowThreadProcessId(hwnd: Hwnd, process_id: *mut u32) -> u32;
        fn IsWindowVisible(hwnd: Hwnd) -> Bool;
        fn MonitorFromWindow(hwnd: Hwnd, flags: u32) -> Hmonitor;
        fn GetMonitorInfoW(monitor: Hmonitor, info: *mut MonitorInfoExW) -> Bool;
        fn GetSystemMetrics(index: i32) -> i32;
    }

    #[link(name = "gdi32")]
    extern "system" {
        fn CreateDCW(
            driver: *const u16,
            device: *const u16,
            output: *const u16,
            init: *const c_void,
        ) -> Hdc;
        fn DeleteDC(hdc: Hdc) -> Bool;
        fn GetDeviceCaps(hdc: Hdc, index: i32) -> i32;
    }

    #[link(name = "wtsapi32")]
    extern "system" {
        fn WTSQuerySessionInformationW(
            server: *mut c_void,
            session_id: u32,
            info_class: i32,
            buffer: *mut *mut c_void,
            bytes_returned: *mut u32,
        ) -> Bool;
        fn WTSFreeMemory(memory: *mut c_void);
    }

    #[link(name = "kernel32")]
    extern "system" {
        fn QueryPerformanceCounter(counter: *mut i64) -> Bool;
        fn QueryPerformanceFrequency(frequency: *mut i64) -> Bool;
    }

    struct WindowSearch {
        pid: u32,
        found: Option<Hwnd>,
    }

    unsafe extern "system" fn find_window(hwnd: Hwnd, lparam: isize) -> Bool {
        let search = &mut *(lparam as *mut WindowSearch);
        let mut pid = 0u32;
        GetWindowThreadProcessId(hwnd, &mut pid);
        if pid == search.pid && IsWindowVisible(hwnd) != 0 {
            search.found = Some(hwnd);
            return 0;
        }
        1
    }

    fn query_refresh_and_display() -> (Option<u32>, Option<[u32; 2]>) {
        let mut search = WindowSearch {
            pid: std::process::id(),
            found: None,
        };
        unsafe {
            EnumWindows(Some(find_window), &mut search as *mut WindowSearch as isize);
            let Some(hwnd) = search.found else {
                return (None, None);
            };
            let monitor = MonitorFromWindow(hwnd, MONITOR_DEFAULTTOPRIMARY);
            if monitor.is_null() {
                return (None, None);
            }
            let mut info = MonitorInfoExW {
                cb_size: std::mem::size_of::<MonitorInfoExW>() as u32,
                rc_monitor: Rect {
                    left: 0,
                    top: 0,
                    right: 0,
                    bottom: 0,
                },
                rc_work: Rect {
                    left: 0,
                    top: 0,
                    right: 0,
                    bottom: 0,
                },
                dw_flags: 0,
                sz_device: [0; 32],
            };
            if GetMonitorInfoW(monitor, &mut info) == 0 {
                return (None, None);
            }
            let width = info.rc_monitor.right - info.rc_monitor.left;
            let height = info.rc_monitor.bottom - info.rc_monitor.top;
            let monitor_size = if width > 0 && height > 0 {
                Some([width as u32, height as u32])
            } else {
                None
            };
            let len = info
                .sz_device
                .iter()
                .position(|&unit| unit == 0)
                .unwrap_or(info.sz_device.len());
            if len == 0 {
                return (None, monitor_size);
            }
            // "DISPLAY" driver + the monitor device name from GetMonitorInfoW.
            let driver: [u16; 8] = [
                'D' as u16, 'I' as u16, 'S' as u16, 'P' as u16, 'L' as u16, 'A' as u16, 'Y' as u16,
                0,
            ];
            let dc = CreateDCW(
                driver.as_ptr(),
                info.sz_device.as_ptr(),
                std::ptr::null(),
                std::ptr::null(),
            );
            if dc.is_null() {
                return (None, monitor_size);
            }
            let refresh = GetDeviceCaps(dc, VREFRESH);
            let dc_width = GetDeviceCaps(dc, HORZRES);
            let dc_height = GetDeviceCaps(dc, VERTRES);
            DeleteDC(dc);
            let refresh_hz = if refresh > 1 {
                Some(refresh as u32)
            } else {
                None
            };
            let display = if dc_width > 0 && dc_height > 0 {
                Some([dc_width as u32, dc_height as u32])
            } else {
                monitor_size
            };
            (refresh_hz, display)
        }
    }

    fn query_remote_session() -> (Option<bool>, Option<String>) {
        let remote = unsafe { GetSystemMetrics(SM_REMOTESESSION) != 0 };
        let remote_session = Some(remote);
        if !remote {
            return (remote_session, Some("local".to_owned()));
        }
        let mut buffer: *mut c_void = std::ptr::null_mut();
        let mut bytes = 0u32;
        let ok = unsafe {
            WTSQuerySessionInformationW(
                std::ptr::null_mut(),
                WTS_CURRENT_SESSION,
                WTS_CONNECTSTATE_CLASS,
                &mut buffer,
                &mut bytes,
            )
        };
        if ok == 0 || buffer.is_null() || bytes < 4 {
            return (remote_session, None);
        }
        let state = unsafe {
            let value = *(buffer as *const i32);
            WTSFreeMemory(buffer);
            value
        };
        let class = match state {
            0..=3 => Some("remote_active".to_owned()),
            4 => Some("remote_disconnected".to_owned()),
            _ => None,
        };
        (remote_session, class)
    }

    pub fn probe() -> PlatformProbe {
        let (refresh_hz, display_size) = query_refresh_and_display();
        let (remote_session, session_class) = query_remote_session();
        PlatformProbe {
            refresh_hz,
            display_size,
            remote_session,
            session_class,
        }
    }

    pub fn qpc_us() -> Option<u64> {
        unsafe {
            let mut frequency = 0i64;
            if QueryPerformanceFrequency(&mut frequency) == 0 || frequency <= 0 {
                return None;
            }
            let mut counter = 0i64;
            if QueryPerformanceCounter(&mut counter) == 0 || counter < 0 {
                return None;
            }
            let micros = (counter as u128 * 1_000_000u128) / frequency as u128;
            Some(micros.min(u64::MAX as u128) as u64)
        }
    }
}

#[allow(dead_code)]
pub fn platform_probe() -> PlatformProbe {
    #[cfg(windows)]
    {
        windows::probe()
    }
    #[cfg(not(windows))]
    {
        PlatformProbe::default()
    }
}

pub fn qpc_us() -> Option<u64> {
    #[cfg(windows)]
    {
        windows::qpc_us()
    }
    #[cfg(not(windows))]
    {
        None
    }
}
