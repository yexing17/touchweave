//! T64 offline comparison only. A weak reference cannot extend a disconnected session.
use super::*;
use std::sync::Weak;

pub(crate) struct LateFrame {
    owner: Weak<Shared>,
    epoch: u64,
}

impl Session {
    pub(crate) fn late_frame(&self, epoch: u64, frozen: bool) -> Option<LateFrame> {
        (self.demo && !frozen).then(|| LateFrame {
            owner: Arc::downgrade(&self.state),
            epoch,
        })
    }
}

impl LateFrame {
    pub(crate) fn newer(&self, seq: u64, size: Size) -> Option<(u64, Arc<Frame>)> {
        let owner = self.owner.upgrade()?;
        let state = owner.latest.lock().ok()?;
        let frame = state.frame.as_ref()?;
        if owner.canceled()
            || state.error.is_some()
            || state.epoch != self.epoch
            || frame.size != size
            || state.count <= seq
        {
            return None;
        }
        Some((state.count, frame.clone()))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn frame() -> Frame {
        Frame::from_planes([2, 2], 0, [vec![0; 4], vec![0], vec![0]])
    }
    #[test]
    fn late_choice_is_scoped_to_live_session_epoch_and_size() {
        let mut session = Session::launch(Context::default(), Instant::now(), true, |_, rx| {
            let _ = rx.recv();
            Ok(())
        });
        session.state.publish(Some(frame()));
        assert!(session.late_frame(0, true).is_none());
        let late = session.late_frame(0, false).unwrap();
        assert!(late.newer(1, [2, 2]).is_none());
        session.state.publish(Some(frame()));
        assert_eq!(late.newer(1, [2, 2]).unwrap().0, 2);
        assert!(late.newer(1, [4, 2]).is_none());
        session.state.publish(None);
        session.state.publish(Some(frame()));
        assert!(late.newer(1, [2, 2]).is_none());
        let fresh = session.late_frame(1, false).unwrap();
        session.demo = false;
        assert!(session.late_frame(1, false).is_none());
        session.cancel("closed");
        assert!(fresh.newer(1, [2, 2]).is_none());
        drop(session);
        assert!(fresh.newer(1, [2, 2]).is_none());
    }
}
