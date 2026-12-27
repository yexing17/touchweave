//! Built only in a throwaway copy of the pinned renderer. One window / render thread.
use std::{
    cell::RefCell,
    sync::OnceLock,
    time::{Duration, Instant},
};

#[derive(Default)]
struct Trace {
    active: Option<(Instant, [u64; 11])>,
    samples: Vec<[u64; 11]>,
    dropped: usize,
    failed: usize,
}
thread_local! { static TRACE: RefCell<Trace> = RefCell::new(Trace::default()); }
static OPTIONS: OnceLock<(bool, u64)> = OnceLock::new();

pub fn options() -> (bool, u64) {
    *OPTIONS.get_or_init(|| {
        let late = std::env::var("TW_LAB_LATE").as_deref() == Ok("1");
        let delay = match std::env::var("TW_LAB_WAIT_MS").as_deref() {
            Ok("16") => 16,
            Ok("32") => 32,
            _ => 0,
        };
        (late, delay)
    })
}

pub fn selected(seq: u64, published: Option<Instant>, enabled: bool) {
    TRACE.with_borrow_mut(|trace| {
        trace.active = published.filter(|_| enabled && seq > 0).map(|published| {
            let mut row = [0; 11];
            row[0] = seq;
            row[1] = published.elapsed().as_micros() as u64;
            (published, row)
        });
    });
}
fn mark(field: usize, seq: Option<u64>) {
    TRACE.with_borrow_mut(|trace| {
        if let Some((at, row)) = &mut trace.active {
            if seq.is_some_and(|v| v != row[0]) {
                trace.active = None;
                return;
            }
            row[field] = at.elapsed().as_micros() as u64;
        }
    });
}
pub fn prepare(seq: u64, published: Option<Instant>) {
    if options().0 {
        TRACE.with_borrow_mut(|trace| {
            if let (Some((origin, row)), Some(at)) = (&mut trace.active, published) {
                row[10] = at.saturating_duration_since(*origin).as_micros() as u64;
                row[0] = seq;
                row[1] = origin.elapsed().as_micros() as u64;
            }
        });
    }
    mark(2, Some(seq));
}
pub fn before_acquire() {
    let delay = options().1;
    if delay > 0 && TRACE.with_borrow(|t| t.active.is_some()) {
        std::thread::sleep(Duration::from_millis(delay));
    }
    mark(3, None);
}
pub fn after_acquire(success: bool) {
    mark(4, None);
    if !success {
        TRACE.with_borrow_mut(|t| {
            if t.active.is_some() {
                t.failed += 1;
            }
            t.active = None;
        });
    }
}
pub fn paint(seq: u64) {
    mark(5, Some(seq));
}
pub fn submit() {
    mark(6, None);
}
pub fn submitted() {
    mark(7, None);
}
pub fn present() {
    mark(8, None);
}
pub fn presented() {
    mark(9, None);
    TRACE.with_borrow_mut(|trace| {
        let Some((_, row)) = trace.active.take() else {
            return;
        };
        // Skip redraws of the same video frame.
        if row[2] == 0 || row[5] == 0 {
            return;
        }
        if trace.samples.len() < 32768 {
            trace.samples.push(row);
        } else {
            trace.dropped += 1;
        }
    });
}
pub fn dump() {
    let (late, delay) = options();
    println!("tw-profile,{},{}", u8::from(late), delay);
    TRACE.with_borrow(|t| {
        for r in &t.samples {
            println!(
                "tw-frame,{},{},{},{},{},{},{},{},{},{},{}",
                r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8], r[9], r[10]
            );
        }
        println!("tw-end,{},{},{}", t.samples.len(), t.dropped, t.failed);
    });
}
