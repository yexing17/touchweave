use crate::protocol::{Action, Size, Touch};
use eframe::egui::Key;
use std::collections::HashSet;

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum Button {
    Left,
    Right,
    Q,
    E,
    Boost,
    Brake,
    Reset,
    Alt,
    Space,
    W,
}
use Button::*;
pub const BUTTONS: [Button; 8] = [Left, Right, Q, E, Boost, Brake, Reset, Alt];
pub const DEFAULTS: [[f32; 2]; 8] = [
    [0.14, 0.79],
    [0.26, 0.79],
    [0.84, 0.76],
    [0.82, 0.55],
    [0.74, 0.64],
    [0.74, 0.85],
    [0.1, 0.49],
    [0.69, 0.76],
];
impl Button {
    pub fn name(self) -> &'static str {
        match self {
            Left => "←",
            Right => "→",
            Boost => "↑",
            Brake => "↓",
            Q => "Q",
            E => "E",
            Alt => "Alt",
            Reset => "R",
            W => "W",
            Space => "Space",
        }
    }
    pub fn key(key: Key) -> Option<Self> {
        Some(match key {
            Key::ArrowLeft => Left,
            Key::ArrowRight => Right,
            Key::ArrowUp => Boost,
            Key::ArrowDown => Brake,
            Key::Q => Q,
            Key::E => E,
            Key::R => Reset,
            Key::W => W,
            Key::Space => Space,
            _ => return None,
        })
    }
    fn steer(self) -> bool {
        matches!(self, Left | Right)
    }
}

#[derive(Default)]
pub struct Input {
    armed: bool,
    held: HashSet<Button>,
    blocked: HashSet<Button>,
    active: Vec<(Button, Touch)>,
}
impl Input {
    pub fn arm(&mut self, already_down: HashSet<Button>) {
        self.blocked = already_down;
        self.armed = true;
    }
    pub fn armed(&self) -> bool {
        self.armed
    }
    pub fn held(&self, b: Button) -> bool {
        self.held.contains(&b)
    }
    pub fn stop(&mut self) -> Vec<Touch> {
        self.armed = false;
        self.held.clear();
        self.active
            .drain(..)
            .map(|(_, t)| Touch {
                action: Action::Up,
                ..t
            })
            .collect()
    }
    pub fn change(
        &mut self,
        b: Button,
        down: bool,
        size: Size,
        layout: &[[f32; 2]; 8],
    ) -> Vec<Touch> {
        let mut events = vec![];
        if !self.armed {
            return events;
        }
        if down {
            if self.blocked.contains(&b) || !self.held.insert(b) {
                return events;
            }
        } else {
            self.blocked.remove(&b);
            if !self.held.remove(&b) {
                return events;
            }
        }
        if matches!(b, Space | W) {
            return events;
        }
        let mut target = Some(b);
        let old = self
            .active
            .iter()
            .position(|(key, _)| *key == b || (b.steer() && key.steer()));
        if !down {
            if !old.is_some_and(|i| self.active[i].0 == b) {
                return events;
            }
            target = if b.steer() {
                Some(if b == Left { Right } else { Left }).filter(|k| self.held(*k))
            } else {
                None
            };
        }
        let slide = b.steer() && self.held(Space) && target.is_some() && old.is_some();
        let mut moving = None;
        if let Some(i) = old {
            let (_, t) = self.active.remove(i);
            if slide {
                moving = Some(t.id);
            } else {
                events.push(Touch {
                    action: Action::Up,
                    ..t
                });
            }
        }
        if let Some(key) = target {
            let id = moving.unwrap_or_else(|| {
                (1..=10)
                    .find(|i| self.active.iter().all(|(_, t)| t.id != *i))
                    .unwrap()
            });
            let uv = layout[BUTTONS.iter().position(|k| *k == key).unwrap()];
            let xy = std::array::from_fn(|i| (uv[i] * (size[i] - 1) as f32).round() as u32);
            let t = Touch {
                id,
                xy,
                size,
                action: if slide { Action::Move } else { Action::Down },
            };
            self.active.push((key, t));
            events.push(t);
        }
        events
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    fn feed(i: &mut Input, seq: &[(Button, bool)]) -> Vec<Touch> {
        seq.iter()
            .flat_map(|&(b, d)| i.change(b, d, [2400, 1080], &DEFAULTS))
            .collect()
    }
    #[test]
    fn no_takeover_or_replay() {
        let mut i = Input::default();
        assert!(feed(&mut i, &[(Q, true)]).is_empty());
        i.arm([Q].into());
        assert!(feed(&mut i, &[(Q, true), (Q, false), (W, true), (W, true)]).is_empty());
        assert!(i.held(W));
        assert_eq!(feed(&mut i, &[(Q, true), (Q, true)]).len(), 1);
        assert_eq!(i.stop().len(), 1);
        assert!(!i.held(W));
        assert!(i.stop().is_empty());
        assert!(feed(&mut i, &[(Q, true)]).is_empty());
    }
    #[test]
    fn multi_slide_and_release() {
        let mut i = Input::default();
        i.arm(Default::default());
        let out = feed(
            &mut i,
            &[
                (Q, true),
                (Left, true),
                (Space, true),
                (Right, true),
                (Right, false),
                (Alt, true),
                (Left, false),
                (Q, false),
                (Alt, false),
            ],
        );
        use Action::*;
        assert_eq!(
            out.iter().map(|t| t.action).collect::<Vec<_>>(),
            [Down, Down, Move, Move, Down, Up, Up, Up]
        );
        assert_ne!(out[0].id, out[1].id);
        assert_eq!(out[1].xy, out[3].xy);
        assert_ne!(out[1].xy, out[2].xy);
        for j in [2, 3, 5] {
            assert_eq!(out[j].id, out[1].id);
        }
        assert!(i.stop().is_empty());
    }
    #[test]
    fn normal_reversal() {
        let mut i = Input::default();
        i.arm(Default::default());
        let out = feed(
            &mut i,
            &[(Right, true), (Left, true), (Right, false), (Left, false)],
        );
        use Action::*;
        assert_eq!(
            out.iter().map(|t| t.action).collect::<Vec<_>>(),
            [Down, Up, Down, Up]
        );
    }
}
