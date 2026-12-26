//! Diagnostics-only bounded timing summaries for the local pipeline.
//!
//! Each segment keeps only its most recent `WINDOW_SAMPLES` samples in memory as
//! integer microseconds. No frame content, key values, device data, or per-frame
//! disk writes are involved. A fresh recorder belongs to each device session;
//! freezing, video epoch changes, and trace windows clear or isolate samples.

use std::{
    collections::{BTreeMap, VecDeque},
    sync::Mutex,
    time::{Duration, Instant},
};

pub const WINDOW_SAMPLES: usize = 240;
const PENDING_LIMIT: usize = 16;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Segment {
    /// Video packet fully read -> FFmpeg decode call returned a decoded frame
    /// (including plane copy). Not a PTS-matched packet-to-frame claim.
    DecodeCall,
    /// Decoded frame ready -> published as the session's latest frame.
    DecodedToPublish,
    /// Published frame -> wgpu prepare callback for that same frame starts.
    PublishToPrepare,
    /// wgpu prepare callback starts -> paint callback starts for that frame.
    PrepareToPaint,
    /// Published frame -> wgpu paint callback starts for that same frame.
    PublishToPaint,
    /// Armed egui input dispatch starts -> one resulting touch's control socket
    /// `write_all` returns Ok. Not key-to-phone or game response.
    ArmedInputToControlWrite,
    /// Oldest mapped non-repeat key message in the batch received by the own
    /// window message hook -> armed egui dispatch starts. Not per-key and not
    /// key-to-phone; no key values are stored.
    OldestMappedMessageToDispatch,
}

impl Segment {
    const COUNT: usize = 7;

    fn index(self) -> usize {
        match self {
            Segment::DecodeCall => 0,
            Segment::DecodedToPublish => 1,
            Segment::PublishToPrepare => 2,
            Segment::PrepareToPaint => 3,
            Segment::PublishToPaint => 4,
            Segment::ArmedInputToControlWrite => 5,
            Segment::OldestMappedMessageToDispatch => 6,
        }
    }
}

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct SegmentSummary {
    pub samples: u64,
    pub p50_us: Option<u64>,
    pub p95_us: Option<u64>,
    pub max_us: Option<u64>,
}

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct LatencyReport {
    pub decode_call: SegmentSummary,
    pub decoded_to_publish: SegmentSummary,
    pub publish_to_prepare: SegmentSummary,
    pub prepare_to_paint: SegmentSummary,
    pub publish_to_paint: SegmentSummary,
    pub armed_input_to_control_write: SegmentSummary,
    pub oldest_mapped_message_to_dispatch: SegmentSummary,
}

struct Rings([VecDeque<u64>; Segment::COUNT]);

impl Default for Rings {
    fn default() -> Self {
        Self(std::array::from_fn(|_| VecDeque::new()))
    }
}

impl Rings {
    fn push(&mut self, segment: Segment, us: u64) {
        let queue = &mut self.0[segment.index()];
        if queue.len() == WINDOW_SAMPLES {
            queue.pop_front();
        }
        queue.push_back(us);
    }

    fn clear(&mut self) {
        for queue in &mut self.0 {
            queue.clear();
        }
    }

    fn report(&self) -> LatencyReport {
        LatencyReport {
            decode_call: summarize(&self.0[Segment::DecodeCall.index()]),
            decoded_to_publish: summarize(&self.0[Segment::DecodedToPublish.index()]),
            publish_to_prepare: summarize(&self.0[Segment::PublishToPrepare.index()]),
            prepare_to_paint: summarize(&self.0[Segment::PrepareToPaint.index()]),
            publish_to_paint: summarize(&self.0[Segment::PublishToPaint.index()]),
            armed_input_to_control_write: summarize(
                &self.0[Segment::ArmedInputToControlWrite.index()],
            ),
            oldest_mapped_message_to_dispatch: summarize(
                &self.0[Segment::OldestMappedMessageToDispatch.index()],
            ),
        }
    }
}

fn micros(duration: Duration) -> u64 {
    duration.as_micros().min(u64::MAX as u128) as u64
}

fn summarize(samples: &VecDeque<u64>) -> SegmentSummary {
    if samples.is_empty() {
        return SegmentSummary::default();
    }
    let mut sorted: Vec<u64> = samples.iter().copied().collect();
    sorted.sort_unstable();
    let n = sorted.len() as u64;
    let nearest_rank = |percent: u64| -> u64 {
        let rank = (percent * n).div_ceil(100).max(1);
        sorted[(rank - 1) as usize]
    };
    SegmentSummary {
        samples: n,
        p50_us: Some(nearest_rank(50)),
        p95_us: Some(nearest_rank(95)),
        max_us: sorted.last().copied(),
    }
}

#[derive(Clone, Copy)]
struct Pending {
    published_at: Instant,
    prepare_at: Instant,
    in_trace: bool,
}

struct State {
    paused: bool,
    trace_on: bool,
    window_start: Instant,
    trace_start: Option<Instant>,
    recent: Rings,
    trace: Rings,
    pending: BTreeMap<u64, Pending>,
    last_painted_seq: u64,
}

impl State {
    fn new() -> Self {
        Self {
            paused: false,
            trace_on: false,
            window_start: Instant::now(),
            trace_start: None,
            recent: Rings::default(),
            trace: Rings::default(),
            pending: BTreeMap::new(),
            last_painted_seq: 0,
        }
    }

    fn clear_window(&mut self) {
        let now = Instant::now();
        self.window_start = now;
        if self.trace_on {
            self.trace_start = Some(now);
        }
        self.recent.clear();
        self.trace.clear();
        self.pending.clear();
        self.last_painted_seq = 0;
    }
}

pub struct LatencyRecorder {
    state: Mutex<State>,
}

impl Default for LatencyRecorder {
    fn default() -> Self {
        Self::new()
    }
}

impl LatencyRecorder {
    pub fn new() -> Self {
        Self {
            state: Mutex::new(State::new()),
        }
    }

    /// Summary of the most recent samples for the current session window.
    pub fn report(&self) -> LatencyReport {
        self.state.lock().unwrap().recent.report()
    }

    /// Clear both the recent and trace windows without changing pause/trace mode.
    pub fn reset(&self) {
        self.state.lock().unwrap().clear_window();
    }

    /// Pause collection while frozen and discard any mixed samples.
    pub fn set_paused(&self, paused: bool) {
        let mut state = self.state.lock().unwrap();
        state.paused = paused;
        state.clear_window();
    }

    /// Start a fresh bounded trace window; recent samples stay intact.
    pub fn start_trace(&self) {
        let mut state = self.state.lock().unwrap();
        state.trace_on = true;
        state.trace_start = Some(Instant::now());
        state.trace.clear();
        for pending in state.pending.values_mut() {
            pending.in_trace = false;
        }
    }

    /// Stop the trace window and return what was collected while it was active.
    pub fn stop_trace(&self) -> LatencyReport {
        let mut state = self.state.lock().unwrap();
        state.trace_on = false;
        state.trace_start = None;
        let report = state.trace.report();
        state.trace.clear();
        for pending in state.pending.values_mut() {
            pending.in_trace = false;
        }
        report
    }

    /// Record a completed segment only if its start belongs to the current
    /// window (and, for trace, to the active trace window). Samples that began
    /// before a reset/freeze/trace start are rejected rather than mixed in.
    pub fn record_span(&self, segment: Segment, started_at: Instant, finished_at: Instant) {
        let Some(elapsed) = finished_at.checked_duration_since(started_at) else {
            return;
        };
        let us = micros(elapsed);
        let mut state = self.state.lock().unwrap();
        if state.paused || started_at < state.window_start {
            return;
        }
        state.recent.push(segment, us);
        if let (true, Some(trace_start)) = (state.trace_on, state.trace_start) {
            if started_at >= trace_start {
                state.trace.push(segment, us);
            }
        }
    }

    /// First prepare of `seq` for the frame published at `published_at`.
    pub fn record_prepare(&self, seq: u64, published_at: Instant, prepare_at: Instant) {
        if seq == 0 {
            return;
        }
        let mut state = self.state.lock().unwrap();
        if state.paused || seq <= state.last_painted_seq || state.pending.contains_key(&seq) {
            return;
        }
        if published_at < state.window_start || prepare_at < state.window_start {
            return;
        }
        let Some(elapsed) = prepare_at.checked_duration_since(published_at) else {
            return;
        };
        let us = micros(elapsed);
        state.recent.push(Segment::PublishToPrepare, us);
        let in_trace = state.trace_on
            && state
                .trace_start
                .is_some_and(|start| published_at >= start && prepare_at >= start);
        if in_trace {
            state.trace.push(Segment::PublishToPrepare, us);
        }
        if state.pending.len() >= PENDING_LIMIT {
            if let Some(oldest) = state.pending.keys().next().copied() {
                state.pending.remove(&oldest);
            }
        }
        state.pending.insert(
            seq,
            Pending {
                published_at,
                prepare_at,
                in_trace,
            },
        );
    }

    /// First paint callback for `seq` after its prepare; duplicates are ignored.
    pub fn record_paint(&self, seq: u64, paint_at: Instant) {
        if seq == 0 {
            return;
        }
        let mut state = self.state.lock().unwrap();
        if state.paused || seq <= state.last_painted_seq {
            return;
        }
        let Some(pending) = state.pending.get(&seq).copied() else {
            return;
        };
        if pending.published_at < state.window_start || pending.prepare_at < state.window_start {
            return;
        }
        let (Some(prepare_elapsed), Some(total_elapsed)) = (
            paint_at.checked_duration_since(pending.prepare_at),
            paint_at.checked_duration_since(pending.published_at),
        ) else {
            return;
        };
        state.pending.remove(&seq);
        state.last_painted_seq = seq;
        let prepare_us = micros(prepare_elapsed);
        let total_us = micros(total_elapsed);
        state.recent.push(Segment::PrepareToPaint, prepare_us);
        state.recent.push(Segment::PublishToPaint, total_us);
        if pending.in_trace
            && state.trace_on
            && state
                .trace_start
                .is_some_and(|start| pending.published_at >= start && pending.prepare_at >= start)
        {
            state.trace.push(Segment::PrepareToPaint, prepare_us);
            state.trace.push(Segment::PublishToPaint, total_us);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn rec_span(recorder: &LatencyRecorder, segment: Segment, duration: Duration) {
        let start = Instant::now();
        recorder.record_span(segment, start, start + duration);
    }

    #[test]
    fn summary_uses_nearest_rank_and_bounded_window() {
        let recorder = LatencyRecorder::new();
        assert_eq!(recorder.report().decode_call, SegmentSummary::default());
        for us in 1..=300u64 {
            rec_span(&recorder, Segment::DecodeCall, Duration::from_micros(us));
        }
        let summary = recorder.report().decode_call;
        assert_eq!(summary.samples, WINDOW_SAMPLES as u64);
        // Last 240 samples are 61..=300.
        assert_eq!(summary.p50_us, Some(180));
        assert_eq!(summary.p95_us, Some(288));
        assert_eq!(summary.max_us, Some(300));

        let small = LatencyRecorder::new();
        for us in [40u64, 10, 30, 20] {
            rec_span(&small, Segment::DecodedToPublish, Duration::from_micros(us));
        }
        let summary = small.report().decoded_to_publish;
        assert_eq!(summary.samples, 4);
        assert_eq!(summary.p50_us, Some(20));
        assert_eq!(summary.p95_us, Some(40));
        assert_eq!(summary.max_us, Some(40));
    }

    #[test]
    fn prepare_paint_pairs_same_frame_and_ignores_duplicates_or_old_sequences() {
        let recorder = LatencyRecorder::new();
        let base = Instant::now();
        recorder.record_prepare(1, base, base + Duration::from_micros(4));
        recorder.record_prepare(1, base, base + Duration::from_micros(9));
        recorder.record_paint(1, base + Duration::from_micros(10));
        recorder.record_paint(1, base + Duration::from_micros(50));
        let report = recorder.report();
        assert_eq!(report.publish_to_prepare.samples, 1);
        assert_eq!(report.publish_to_prepare.max_us, Some(4));
        assert_eq!(report.prepare_to_paint.max_us, Some(6));
        assert_eq!(report.publish_to_paint.max_us, Some(10));

        recorder.record_prepare(3, base, base + Duration::from_micros(1));
        recorder.record_paint(3, base + Duration::from_micros(2));
        recorder.record_prepare(2, base, base + Duration::from_micros(1));
        recorder.record_paint(2, base + Duration::from_micros(2));
        let report = recorder.report();
        assert_eq!(report.publish_to_paint.samples, 2);
        assert_eq!(report.publish_to_paint.p50_us, Some(2));
        assert_eq!(report.publish_to_paint.max_us, Some(10));
    }

    #[test]
    fn trace_window_pause_and_reset_stay_separate() {
        let recorder = LatencyRecorder::new();
        let base = Instant::now();
        rec_span(&recorder, Segment::DecodeCall, Duration::from_micros(100));
        rec_span(
            &recorder,
            Segment::ArmedInputToControlWrite,
            Duration::from_micros(7),
        );
        recorder.record_prepare(1, base, base + Duration::from_micros(1));
        recorder.start_trace();
        recorder.record_paint(1, base + Duration::from_micros(9));
        rec_span(&recorder, Segment::DecodeCall, Duration::from_micros(200));
        let trace = recorder.stop_trace();
        assert_eq!(trace.decode_call.samples, 1);
        assert_eq!(trace.decode_call.max_us, Some(200));
        assert_eq!(trace.publish_to_prepare.samples, 0);
        assert_eq!(trace.prepare_to_paint.samples, 0);
        assert_eq!(trace.armed_input_to_control_write.samples, 0);

        rec_span(&recorder, Segment::DecodeCall, Duration::from_micros(300));
        let recent = recorder.report().decode_call;
        assert_eq!(recent.samples, 3);
        assert_eq!(recent.p50_us, Some(200));

        recorder.start_trace();
        rec_span(&recorder, Segment::DecodeCall, Duration::from_micros(400));
        recorder.set_paused(true);
        rec_span(&recorder, Segment::DecodeCall, Duration::from_micros(500));
        assert_eq!(recorder.report().decode_call.samples, 0);
        assert_eq!(recorder.stop_trace().decode_call.samples, 0);

        recorder.set_paused(false);
        rec_span(&recorder, Segment::DecodeCall, Duration::from_micros(600));
        recorder.start_trace();
        rec_span(&recorder, Segment::DecodeCall, Duration::from_micros(700));
        recorder.reset();
        assert_eq!(recorder.report().decode_call.samples, 0);
        assert_eq!(recorder.stop_trace().decode_call.samples, 0);
    }

    #[test]
    fn samples_started_before_reset_or_trace_window_are_rejected() {
        let recorder = LatencyRecorder::new();
        let before = Instant::now()
            .checked_sub(Duration::from_millis(2))
            .expect("test clock");
        recorder.set_paused(true);
        recorder.set_paused(false);
        let resume = Instant::now();
        // A frame published before resume but first prepared after resume must
        // not enter the new stats window.
        recorder.record_prepare(9, before, resume);
        recorder.record_paint(9, resume + Duration::from_micros(5));
        let report = recorder.report();
        assert_eq!(report.publish_to_prepare.samples, 0);
        assert_eq!(report.prepare_to_paint.samples, 0);
        assert_eq!(report.publish_to_paint.samples, 0);
        recorder.record_span(Segment::ArmedInputToControlWrite, before, resume);
        assert_eq!(recorder.report().armed_input_to_control_write.samples, 0);

        let before_trace = Instant::now();
        std::thread::sleep(Duration::from_millis(1));
        recorder.start_trace();
        let after_trace = Instant::now() + Duration::from_micros(20);
        recorder.record_span(Segment::DecodeCall, before_trace, after_trace);
        recorder.record_span(
            Segment::DecodeCall,
            after_trace,
            after_trace + Duration::from_micros(30),
        );
        assert_eq!(recorder.report().decode_call.samples, 2);
        let trace = recorder.stop_trace();
        assert_eq!(trace.decode_call.samples, 1);
        assert_eq!(trace.decode_call.max_us, Some(30));
    }
}
