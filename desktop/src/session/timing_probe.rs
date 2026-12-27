//! Explicitly enabled diagnostic build only. This consumes one framed stream on stdin.
//! A 2x2 session header is the out-of-band end marker, never a decoded picture.
use super::*;
use crate::diag::qpc_us;
use std::path::Path;

const MAX_FRAMES: usize = 120_000;

fn identifier(y: &[u8]) -> Option<u32> {
    let row = y.get(454 * 2400..455 * 2400)?;
    let mut word = 0u32;
    for i in 0..25 {
        let x = 288 + (1824 * (2 * i + 1) + 25) / 50;
        let sum: u32 = row[x - 7..x + 7].iter().map(|&v| u32::from(v)).sum();
        word = (word << 1)
            | match sum {
                0..=980 => 0,
                2590.. => 1,
                _ => return None,
            };
    }
    let code = (word >> 4) & 0x1ffff;
    (word >> 21 == 11 && word & 15 == !code & 15).then_some(code)
}

pub(crate) fn measure(dir: &Path) -> io::Result<()> {
    let mut input = io::stdin().lock();
    let mut mode = [0; 4];
    input.read_exact(&mut mode)?;
    let marked = match &mode {
        b"BAR1" => true,
        b"LOAD" => false,
        _ => return Err(io::ErrorKind::InvalidInput.into()),
    };
    let shared = Shared {
        ctx: Context::default(),
        cancel: false.into(),
        done: false.into(),
        stop_gen: 0.into(),
        stop_applied: 0.into(),
        latest: Mutex::default(),
        latency: Some(Arc::new(LatencyRecorder::new())),
    };
    let mut output = io::BufWriter::new(io::stdout().lock());
    let mut count = 0;
    let mut started = false;
    let mut finished = false;
    let mut last_pts = None;
    let mut batch = Vec::with_capacity(256);
    let mut write_error = None;
    video::stream(&mut input, dir, true, |size, frame| {
        let Some(f) = frame else {
            if !started && size == [2400, 1080] {
                started = true;
                return shared.publish(None);
            }
            finished = size == [2, 2] && count > 0;
            return false;
        };
        if !started || count >= MAX_FRAMES || last_pts.is_some_and(|last| f.pts <= last) {
            return false;
        }
        let pts = f.pts;
        last_pts = Some(pts);
        if !shared.publish(Some(f)) {
            return false;
        }
        // Re-read the published frame, including its marker. An input packet's
        // PTS by itself is not evidence that the decoder returned that image.
        let state = shared.latest.lock().unwrap();
        let published = state.frame.as_ref().unwrap();
        let t = published.timing;
        let (Some(start), Some(ready), Some(at)) =
            (t.decode_started, t.decoded_ready, t.published_at)
        else {
            return false;
        };
        let now = Instant::now();
        let Some(qpc) = qpc_us() else {
            return false;
        };
        let us = |time| qpc.saturating_sub(now.saturating_duration_since(time).as_micros() as u64);
        let id = if marked {
            identifier(&published.planes[0])
                .map(i64::from)
                .unwrap_or(-1)
        } else {
            -1
        };
        drop(state);
        count += 1;
        batch.push((pts, us(start), us(ready), us(at), id));
        if batch.len() == 256 {
            if let Err(e) = flush(&mut output, &mut batch) {
                write_error = Some(e);
                return false;
            }
        }
        true
    })?;
    if let Some(e) = write_error {
        return Err(e);
    }
    if !finished {
        return Err(io::ErrorKind::InvalidData.into());
    }
    flush(&mut output, &mut batch)?;
    writeln!(output, "end,{count}")?;
    output.flush()
}

fn flush(output: &mut impl Write, batch: &mut Vec<(u64, u64, u64, u64, i64)>) -> io::Result<()> {
    for (pts, start, ready, pub_at, id) in batch.drain(..) {
        writeln!(output, "{pts},{start},{ready},{pub_at},{id}")?;
    }
    output.flush()
}

#[test]
fn validates_marker_and_checksum() {
    let mut y = vec![16; 455 * 2400];
    assert_eq!(identifier(&y), None);
    for id in [0u32, 1, 40, 131071] {
        let word = (11 << 21) | (id << 4) | (!id & 15);
        for i in 0..25 {
            let x = 454 * 2400 + 288 + (1824 * (2 * i + 1) + 25) / 50;
            y[x - 7..x + 7].fill(if word & (1 << (24 - i)) != 0 { 235 } else { 16 });
        }
        assert_eq!(identifier(&y), Some(id));
    }
    y[454 * 2400 + 315..454 * 2400 + 335].fill(128);
    assert_eq!(identifier(&y), None);
}
