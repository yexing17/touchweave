//! Explicit, fixed-path capture of the frame currently shown by the GUI.

use super::{ipc, CmdError, FrameView};
use std::{
    fs::{self, OpenOptions},
    io::Write,
    path::{Path, PathBuf},
    sync::atomic::{AtomicU64, Ordering},
};

const MAX_PIXELS: u64 = 16_777_216;
const FILENAME: &str = "current.ppm";
static TEMP_SEQ: AtomicU64 = AtomicU64::new(0);

pub(crate) struct CaptureInfo {
    pub path: PathBuf,
    pub width: u32,
    pub height: u32,
    pub bytes: u64,
    pub frame_seq: u64,
    pub frame_pts_us: u64,
    pub captured_at_ms: u64,
}

pub(crate) fn write_ppm(
    session_dir: &Path,
    frame: &FrameView<'_>,
    generation: u64,
) -> Result<CaptureInfo, CmdError> {
    let [width, height] = frame.size;
    if width == 0 || height == 0 || width > 8192 || height > 8192 {
        return Err(CmdError::new(
            "invalid_frame",
            "frame dimensions are out of range",
        ));
    }
    let pixels = (width as u64)
        .checked_mul(height as u64)
        .filter(|&n| n <= MAX_PIXELS)
        .ok_or_else(|| CmdError::new("invalid_frame", "frame is too large"))?;
    let chroma_w = width.div_ceil(2);
    let chroma_h = height.div_ceil(2);
    let chroma_len = (chroma_w as usize)
        .checked_mul(chroma_h as usize)
        .ok_or_else(|| CmdError::new("invalid_frame", "frame is too large"))?;
    let [y_plane, u_plane, v_plane] = frame.planes;
    if y_plane.len() != pixels as usize
        || u_plane.len() != chroma_len
        || v_plane.len() != chroma_len
    {
        return Err(CmdError::new("invalid_frame", "frame planes are malformed"));
    }
    let rgb_len = (pixels as usize)
        .checked_mul(3)
        .ok_or_else(|| CmdError::new("invalid_frame", "frame is too large"))?;
    let mut ppm = Vec::with_capacity(rgb_len + 32);
    let _ = write!(ppm, "P6\n{width} {height}\n255\n");
    for y in 0..height as usize {
        for x in 0..width as usize {
            let luma = y_plane[y * width as usize + x] as f64;
            let ci = (y / 2) * chroma_w as usize + (x / 2);
            let u = u_plane[ci] as f64 - 128.0;
            let v = v_plane[ci] as f64 - 128.0;
            let level = 1.16438 * (luma - 16.0);
            let r = (level + 1.596 * v).round().clamp(0.0, 255.0) as u8;
            let g = (level - 0.392 * u - 0.813 * v).round().clamp(0.0, 255.0) as u8;
            let b = (level + 2.017 * u).round().clamp(0.0, 255.0) as u8;
            ppm.extend_from_slice(&[r, g, b]);
        }
    }

    let captures = session_dir.join("captures");
    ipc::ensure_private_dir(&captures).map_err(|_| {
        CmdError::new(
            "capture_failed",
            "cannot prepare the private capture directory",
        )
    })?;
    let target = captures.join(FILENAME);
    let temp = captures.join(format!(
        "tmp-capture-{}-{}-{}-{}.part",
        std::process::id(),
        ipc::unix_ms(),
        generation,
        TEMP_SEQ.fetch_add(1, Ordering::Relaxed)
    ));
    let mut file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&temp)
        .map_err(|_| CmdError::new("capture_failed", "cannot create capture file"))?;
    if let Err(_e) = file.write_all(&ppm).and_then(|_| file.flush()) {
        drop(file);
        let _ = fs::remove_file(&temp);
        return Err(CmdError::new("capture_failed", "cannot write capture file"));
    }
    drop(file);
    if target.exists() {
        let _ = fs::remove_file(&target);
    }
    if fs::rename(&temp, &target).is_err() {
        let _ = fs::remove_file(&temp);
        return Err(CmdError::new("capture_failed", "cannot store capture file"));
    }
    Ok(CaptureInfo {
        path: target,
        width,
        height,
        bytes: ppm.len() as u64,
        frame_seq: frame.seq,
        frame_pts_us: frame.pts,
        captured_at_ms: ipc::unix_ms(),
    })
}
