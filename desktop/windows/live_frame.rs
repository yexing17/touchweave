//! Latest frame lookup for a single session. An expired source never supplies a fallback frame.
use super::*;
use std::sync::Weak;

pub(crate) struct LiveFrame {
    owner: Weak<Shared>,
    epoch: u64,
}
impl Session {
    pub(crate) fn live_frame(&self, epoch: u64) -> LiveFrame {
        LiveFrame {
            owner: Arc::downgrade(&self.state),
            epoch,
        }
    }
}
impl LiveFrame {
    pub(crate) fn select(
        &self,
        seq: u64,
        initial: &Arc<Frame>,
        late: bool,
    ) -> Option<(u64, Arc<Frame>)> {
        let owner = self.owner.upgrade()?;
        let s = owner.latest.lock().ok()?;
        let current = s.frame.as_ref()?;
        if owner.canceled()
            || owner.done.load(Ordering::Acquire)
            || s.error.is_some()
            || s.epoch != self.epoch
            || current.size != initial.size
            || seq > s.count
        {
            return None;
        }
        Some(if late && s.count > seq {
            (s.count, current.clone())
        } else {
            (seq, initial.clone())
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn frame(size: Size) -> Frame {
        Frame::from_planes(size, 0, [vec![0; 4], vec![0], vec![0]])
    }
    #[test]
    fn live_frames_stay_with_owner_and_frozen_sequence() {
        let s = Session::launch(Context::default(), Instant::now(), false, |_, rx| {
            let _ = rx.recv();
            Ok(())
        });
        s.state.publish(Some(frame([2, 2])));
        let src = s.live_frame(0);
        let f = s.snapshot().1.unwrap();
        s.state.publish(Some(frame([2, 2])));
        assert_eq!(src.select(1, &f, true).unwrap().0, 2);
        assert_eq!(src.select(1, &f, false).unwrap().0, 1);
        assert!(src.select(3, &f, true).is_none());
        s.state.publish(Some(frame([4, 2])));
        assert!(src.select(1, &f, true).is_none());
        s.state.publish(None);
        s.state.publish(Some(frame([2, 2])));
        assert!(src.select(1, &f, false).is_none());
        let fresh = s.live_frame(1);
        s.cancel("closed");
        assert!(fresh.select(1, &f, true).is_none());
        drop(s);
        assert!(fresh.select(1, &f, false).is_none());
    }
}
