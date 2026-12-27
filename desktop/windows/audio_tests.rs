use super::*;

#[test]
fn accepts_only_unambiguous_package_names() {
    for (window, expected) in [
        (
            "mCurrentFocus=Window{abc u0 a.example/.Test}",
            Some("a.example"),
        ),
        ("mCurrentFocus=Window{abc u10 a.example/.Test}", None),
        ("mCurrentFocus=Window{abc u0 a.example;cmd/.Test}", None),
        (
            "mCurrentFocus=Window{abc u0 com.android.systemui/.Test}",
            None,
        ),
        ("mCurrentFocus=null", None),
    ] {
        assert_eq!(package(window), expected);
    }
}
#[test]
fn only_accepts_current_uid_duration_and_format() {
    let mut h = [0; 20];
    h[..4].copy_from_slice(b"APP1");
    for (word, v) in h[4..]
        .as_chunks_mut::<4>()
        .0
        .iter_mut()
        .zip([48000, 960, COUNT, 10100])
    {
        word.copy_from_slice(&v.to_be_bytes());
    }
    assert_eq!(validate(&h, 10100), Ok(()));
    assert_eq!(validate(&h, 10101), Err(INVALID));
    for i in 0..20 {
        let mut m = h;
        m[i] ^= 1;
        assert!(validate(&m, 10100).is_err());
    }
}
struct Tiny<'a>(&'a [u8]);
impl Read for Tiny<'_> {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        let n = buf.len().min(7);
        self.0.read(&mut buf[..n])
    }
}
#[test]
fn fragmented_stream_checks_length_order_and_timestamp() {
    let mut msg = vec![0; BYTES + 12];
    msg[3] = 9;
    msg[11] = 12;
    assert_eq!(block(&mut Tiny(&msg), 9, 11).unwrap().0, 12);
    assert_eq!(block(&mut Tiny(&msg), 8, 11), Err(INVALID));
    assert_eq!(block(&mut Tiny(&msg), 9, 12), Err(INVALID));
    assert_eq!(
        block(&mut Tiny(&msg[..msg.len() - 1]), 9, 11),
        Err(CONNECTION)
    );
}
#[test]
fn gain_preserves_stereo_and_detects_silence_before_muting() {
    let mut pcm = [0, 128, 255, 127, 0, 0, 0, 0];
    assert!(scale(&mut pcm, 50));
    assert_eq!(pcm, [0, 192, 255, 63, 0, 0, 0, 0]);
    assert!(scale(&mut pcm, 0));
    assert_eq!(pcm, [0; 8]);
    assert!(!scale(&mut [255; BYTES], 100));
    assert!(!scale(&mut [0; BYTES], 100));
}
#[test]
fn disabled_by_default_and_cancel_separate_from_later_sessions() {
    let mut p = Player::default();
    assert!(p.job.is_none());
    let shared = Arc::new(Shared {
        cancel: AtomicBool::new(false),
        gain: AtomicU8::new(70),
        status: Default::default(),
    });
    let other = shared.clone();
    let handle = thread::spawn(move || {
        while !other.stopped() {
            thread::yield_now();
        }
        other.check()
    });
    p.job = Some(Job {
        shared: shared.clone(),
        handle,
    });
    assert!(p.pending());
    shared.status.lock().unwrap().ready = true;
    assert!(!p.pending());
    p.stop();
    assert!(p.pending());
    drop(p);
    assert!(shared.stopped());
    assert!(!Player::default().pending());
}

#[test]
fn jitter_and_delayed_device_returns_do_not_flush_the_queue() {
    for pending in 0..9 {
        assert_eq!(queue_action(pending, 70, 70), QueueAction::Submit);
    }
    assert_eq!(queue_action(9, 70, 70), QueueAction::Skip);
    assert_eq!(queue_action(9, 70, 0), QueueAction::Mute);
    assert_eq!(queue_action(1, 0, 0), QueueAction::Submit);
    assert_eq!(queue_action(2, 0, 70), QueueAction::Submit);
}
