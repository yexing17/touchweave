use super::*;
use crate::alt::AltEdge;
use crate::input::Button::*;
use crate::protocol::{Action, Touch};
use eframe::egui::{Event, Key, Modifiers, PointerButton, Pos2, RawInput};

const SIZE: [u32; 2] = [2400, 1080];
const TARGETS: [(Bind, [u32; 2]); 8] = [
    (Left, [336, 852]),
    (Right, [624, 852]),
    (Q, [2015, 820]),
    (E, [1967, 593]),
    (Boost, [1775, 691]),
    (Brake, [1775, 917]),
    (Reset, [240, 529]),
    (Alt, [1655, 820]),
];

fn modifiers(alt: bool) -> Modifiers {
    if alt {
        Modifiers::ALT
    } else {
        Modifiers::NONE
    }
}

fn key_press(key: Key, pressed: bool, alt: bool) -> Event {
    Event::Key {
        key,
        physical_key: None,
        pressed,
        repeat: false,
        modifiers: modifiers(alt),
    }
}

fn key_repeat(key: Key, alt: bool) -> Event {
    Event::Key {
        key,
        physical_key: None,
        pressed: true,
        repeat: true,
        modifiers: modifiers(alt),
    }
}

fn step_focus(ctx: &egui::Context, focused: bool, events: Vec<Event>, alt: bool) {
    let _ = ctx.run(
        RawInput {
            events,
            modifiers: modifiers(alt),
            focused,
            ..Default::default()
        },
        |_| {},
    );
}

fn step(ctx: &egui::Context, events: Vec<Event>, alt: bool) {
    step_focus(ctx, true, events, alt);
}

fn frame_ordered(
    ctx: &egui::Context,
    input: &mut Input,
    events: Vec<Event>,
    alt_now: bool,
    edges: &[AltEdge],
) -> Vec<Touch> {
    step(ctx, events, alt_now);
    dispatch_frame(input, ctx, edges, true, SIZE, &DEFAULTS)
}

fn frame(
    ctx: &egui::Context,
    input: &mut Input,
    events: Vec<Event>,
    alt_now: bool,
    edges: &[bool],
) -> Vec<Touch> {
    let edges: Vec<_> = edges
        .iter()
        .map(|&down| AltEdge {
            after_keys: 0,
            down,
        })
        .collect();
    frame_ordered(ctx, input, events, alt_now, &edges)
}

fn armed_context() -> (egui::Context, Input) {
    let ctx = egui::Context::default();
    step(&ctx, vec![], false);
    let mut input = Input::default();
    input.arm(arm_blocked(&ctx));
    (ctx, input)
}

fn actions(touches: &[Touch]) -> Vec<Action> {
    touches.iter().map(|t| t.action).collect()
}

fn button_for(t: Touch) -> Bind {
    TARGETS
        .iter()
        .find_map(|(b, xy)| (*xy == t.xy).then_some(*b))
        .expect("known layout target")
}

#[test]
fn alt_tap_between_frames_is_not_lost() {
    let (ctx, mut input) = armed_context();
    step(&ctx, vec![], false);
    // Snapshot-only egui path sees neither a Key event nor a held modifier.
    assert!(dispatch_frame(&mut input, &ctx, &[], true, SIZE, &DEFAULTS).is_empty());
    // The ordered capture queue still delivers the tap between frames.
    let tap = [
        AltEdge {
            after_keys: 0,
            down: true,
        },
        AltEdge {
            after_keys: 0,
            down: false,
        },
    ];
    let out = dispatch_frame(&mut input, &ctx, &tap, true, SIZE, &DEFAULTS);
    assert_eq!(actions(&out), vec![Action::Down, Action::Up]);
    assert_eq!(out[0].id, out[1].id);
    assert_eq!(button_for(out[0]), Alt);
    assert_eq!(button_for(out[1]), Alt);
    assert!(input.stop().is_empty());
}

#[test]
fn alt_tap_between_frames_keeps_other_contacts() {
    let (ctx, mut input) = armed_context();
    let out = frame(
        &ctx,
        &mut input,
        vec![
            key_press(Key::ArrowLeft, true, false),
            key_press(Key::Q, true, false),
        ],
        false,
        &[],
    );
    assert_eq!(actions(&out), vec![Action::Down, Action::Down]);
    let left_id = out[0].id;
    let q_id = out[1].id;
    assert_ne!(left_id, q_id);
    let tap = frame(&ctx, &mut input, vec![], false, &[true, false]);
    assert_eq!(actions(&tap), vec![Action::Down, Action::Up]);
    assert_eq!(tap[0].id, tap[1].id);
    assert_ne!(tap[0].id, left_id);
    assert_ne!(tap[0].id, q_id);
    assert!(input.held(Left) && input.held(Q));
    let release = frame(
        &ctx,
        &mut input,
        vec![
            key_press(Key::ArrowLeft, false, false),
            key_press(Key::Q, false, false),
        ],
        false,
        &[],
    );
    assert_eq!(actions(&release), vec![Action::Up, Action::Up]);
    assert!(input.stop().is_empty());
}

#[test]
fn alt_edges_keep_same_frame_order_with_mapped_keys() {
    for (after, order) in [
        (0, vec![Alt, Left, Q]),
        (1, vec![Left, Alt, Q]),
        (2, vec![Left, Q, Alt]),
    ] {
        let (ctx, mut input) = armed_context();
        let press = [AltEdge {
            after_keys: after,
            down: true,
        }];
        let out = frame_ordered(
            &ctx,
            &mut input,
            vec![
                key_press(Key::ArrowLeft, true, after == 0),
                key_press(Key::Q, true, true),
            ],
            true,
            &press,
        );
        assert_eq!(
            out.iter().map(|t| button_for(*t)).collect::<Vec<_>>(),
            order,
            "press order after {after}"
        );
        assert!(actions(&out).iter().all(|a| *a == Action::Down));
        let release = [AltEdge {
            after_keys: after,
            down: false,
        }];
        let out = frame_ordered(
            &ctx,
            &mut input,
            vec![
                key_press(Key::ArrowLeft, false, after > 0),
                key_press(Key::Q, false, after == 2),
            ],
            false,
            &release,
        );
        assert_eq!(
            out.iter().map(|t| button_for(*t)).collect::<Vec<_>>(),
            order,
            "release order after {after}"
        );
        assert!(actions(&out).iter().all(|a| *a == Action::Up));
        assert!(input.stop().is_empty());
    }
}

#[test]
fn all_mapped_keys_match_literal_targets_with_fast_repeats() {
    let (ctx, mut input) = armed_context();
    let out = frame(
        &ctx,
        &mut input,
        vec![key_press(Key::W, true, false), key_repeat(Key::W, false)],
        false,
        &[],
    );
    assert!(out.is_empty());
    assert!(input.held(W));
    let out = frame(
        &ctx,
        &mut input,
        vec![
            key_press(Key::Space, true, false),
            key_repeat(Key::Space, false),
        ],
        false,
        &[],
    );
    assert!(out.is_empty());
    assert!(input.held(Space));
    let out = frame(
        &ctx,
        &mut input,
        vec![
            key_press(Key::W, false, false),
            key_press(Key::Space, false, false),
        ],
        false,
        &[],
    );
    assert!(out.is_empty());
    assert!(!input.held(W) && !input.held(Space));
    for (key, target) in [
        (Key::E, [1967, 593]),
        (Key::R, [240, 529]),
        (Key::ArrowUp, [1775, 691]),
        (Key::ArrowDown, [1775, 917]),
        (Key::Q, [2015, 820]),
        (Key::ArrowLeft, [336, 852]),
        (Key::ArrowRight, [624, 852]),
    ] {
        let down = frame(
            &ctx,
            &mut input,
            vec![key_press(key, true, false), key_repeat(key, false)],
            false,
            &[],
        );
        assert_eq!(down.len(), 1, "{key:?}");
        assert_eq!(down[0].action, Action::Down);
        assert_eq!(down[0].xy, target, "{key:?}");
        let up = frame(
            &ctx,
            &mut input,
            vec![key_press(key, false, false)],
            false,
            &[],
        );
        assert_eq!(up.len(), 1, "{key:?}");
        assert_eq!(up[0].action, Action::Up);
        assert_eq!(up[0].xy, target, "{key:?}");
        assert_eq!(up[0].id, down[0].id, "{key:?}");
    }
    assert!(input.stop().is_empty());
}

#[test]
fn t19_interleaved_release_orders() {
    let (ctx, mut input) = armed_context();
    let mut out = Vec::new();
    out.extend(frame(
        &ctx,
        &mut input,
        vec![key_press(Key::ArrowLeft, true, false)],
        false,
        &[],
    ));
    out.extend(frame(
        &ctx,
        &mut input,
        vec![key_press(Key::Q, true, false)],
        false,
        &[],
    ));
    out.extend(frame(&ctx, &mut input, vec![], true, &[true]));
    out.extend(frame(
        &ctx,
        &mut input,
        vec![key_press(Key::ArrowLeft, false, true)],
        true,
        &[],
    ));
    out.extend(frame(
        &ctx,
        &mut input,
        vec![key_press(Key::Q, false, true)],
        true,
        &[],
    ));
    out.extend(frame(&ctx, &mut input, vec![], false, &[false]));
    assert_eq!(
        actions(&out),
        vec![
            Action::Down,
            Action::Down,
            Action::Down,
            Action::Up,
            Action::Up,
            Action::Up
        ]
    );
    assert_eq!(
        out.iter().map(|t| button_for(*t)).collect::<Vec<_>>(),
        vec![Left, Q, Alt, Left, Q, Alt]
    );
    for i in 0..3 {
        assert_eq!(out[i].id, out[i + 3].id);
    }
    assert_eq!(out.iter().map(|t| t.id).collect::<HashSet<_>>().len(), 3);
    assert!(input.stop().is_empty());
    for b in [Left, Q, Alt] {
        assert!(!input.held(b));
    }

    // Reverse release order: Alt first, then Q, then Left.
    let (ctx, mut input) = armed_context();
    let mut out = Vec::new();
    for (key, pressed) in [(Key::ArrowLeft, true), (Key::Q, true)] {
        out.extend(frame(
            &ctx,
            &mut input,
            vec![key_press(key, pressed, false)],
            false,
            &[],
        ));
    }
    out.extend(frame(&ctx, &mut input, vec![], true, &[true]));
    out.extend(frame(&ctx, &mut input, vec![], false, &[false]));
    for (key, pressed) in [(Key::Q, false), (Key::ArrowLeft, false)] {
        out.extend(frame(
            &ctx,
            &mut input,
            vec![key_press(key, pressed, false)],
            false,
            &[],
        ));
    }
    // Alt was released first, so modifiers stay clear for the remaining keys.
    assert_eq!(
        out.iter().map(|t| button_for(*t)).collect::<Vec<_>>(),
        vec![Left, Q, Alt, Alt, Q, Left]
    );
    for button in [Left, Q, Alt] {
        let downs: Vec<_> = out
            .iter()
            .filter(|t| t.action == Action::Down && button_for(**t) == button)
            .collect();
        let ups: Vec<_> = out
            .iter()
            .filter(|t| t.action == Action::Up && button_for(**t) == button)
            .collect();
        assert_eq!((downs.len(), ups.len()), (1, 1));
        assert_eq!(downs[0].id, ups[0].id);
    }
    assert!(input.stop().is_empty());
}

#[test]
fn t19_alt_first_repeats_and_stop_keys() {
    let (ctx, mut input) = armed_context();
    let mut out = Vec::new();
    out.extend(frame(&ctx, &mut input, vec![], true, &[true]));
    out.extend(frame(
        &ctx,
        &mut input,
        vec![key_press(Key::ArrowLeft, true, true)],
        true,
        &[],
    ));
    out.extend(frame(
        &ctx,
        &mut input,
        vec![key_repeat(Key::ArrowLeft, true)],
        true,
        &[],
    ));
    out.extend(frame(
        &ctx,
        &mut input,
        vec![key_press(Key::Q, true, true), key_repeat(Key::Q, true)],
        true,
        &[],
    ));
    out.extend(frame(
        &ctx,
        &mut input,
        vec![
            key_press(Key::ArrowLeft, false, true),
            key_press(Key::Q, false, true),
        ],
        true,
        &[],
    ));
    out.extend(frame(&ctx, &mut input, vec![], false, &[false]));
    assert_eq!(
        out.iter().map(|t| button_for(*t)).collect::<Vec<_>>(),
        vec![Alt, Left, Q, Left, Q, Alt]
    );
    assert_eq!(
        actions(&out),
        vec![
            Action::Down,
            Action::Down,
            Action::Down,
            Action::Up,
            Action::Up,
            Action::Up
        ]
    );
    assert!(input.stop().is_empty());

    for stop_key in [Key::Escape, Key::F12] {
        let (ctx, mut input) = armed_context();
        let mut active = Vec::new();
        active.extend(frame(
            &ctx,
            &mut input,
            vec![key_press(Key::ArrowLeft, true, false)],
            false,
            &[],
        ));
        active.extend(frame(
            &ctx,
            &mut input,
            vec![key_press(Key::Q, true, false)],
            false,
            &[],
        ));
        active.extend(frame(&ctx, &mut input, vec![], true, &[true]));
        assert_eq!(active.len(), 3);
        step(&ctx, vec![key_press(stop_key, true, false)], false);
        assert!(stop_requested(&ctx));
        let releases = input.stop();
        assert_eq!(releases.len(), 3);
        assert!(releases.iter().all(|t| t.action == Action::Up));
        let mut released: Vec<_> = releases.iter().map(|t| t.id).collect();
        let mut expected: Vec<_> = active.iter().map(|t| t.id).collect();
        released.sort_unstable();
        expected.sort_unstable();
        assert_eq!(released, expected);
        assert!(input.stop().is_empty());
        assert!(!input.armed());
        step(&ctx, vec![key_press(Key::ArrowLeft, true, false)], false);
        assert!(dispatch_frame(&mut input, &ctx, &[], true, SIZE, &DEFAULTS).is_empty());
    }
}

#[test]
fn t19_takeover_blocks_keys_and_alt_already_down() {
    let ctx = egui::Context::default();
    step(&ctx, vec![key_press(Key::Q, true, true)], true);
    let blocked = arm_blocked(&ctx);
    assert!(blocked.contains(&Q) && blocked.contains(&Alt));
    let mut input = Input::default();
    input.arm(blocked);
    let out = frame(
        &ctx,
        &mut input,
        vec![key_repeat(Key::Q, true)],
        true,
        &[true],
    );
    assert!(out.is_empty());
    let out = frame(
        &ctx,
        &mut input,
        vec![key_press(Key::Q, false, false)],
        false,
        &[false],
    );
    assert!(out.is_empty());
    let out = frame(
        &ctx,
        &mut input,
        vec![key_press(Key::Q, true, false)],
        false,
        &[],
    );
    assert_eq!(actions(&out), vec![Action::Down]);
    assert_eq!(button_for(out[0]), Q);
    let out = frame(
        &ctx,
        &mut input,
        vec![key_press(Key::Q, false, false)],
        false,
        &[],
    );
    assert_eq!(actions(&out), vec![Action::Up]);
    assert!(input.stop().is_empty());
}

#[test]
fn t20_w_state_is_visible_with_zero_touch() {
    let (ctx, mut input) = armed_context();
    let out = frame(
        &ctx,
        &mut input,
        vec![key_press(Key::W, true, false)],
        false,
        &[],
    );
    assert!(out.is_empty());
    assert!(input.held(W));
    let out = frame(
        &ctx,
        &mut input,
        vec![key_repeat(Key::W, false)],
        false,
        &[],
    );
    assert!(out.is_empty());
    assert!(input.held(W));
    let down = frame(
        &ctx,
        &mut input,
        vec![key_press(Key::Q, true, false)],
        false,
        &[],
    );
    assert_eq!(actions(&down), vec![Action::Down]);
    assert_eq!(button_for(down[0]), Q);
    assert!(input.held(Q) && input.held(W));
    let up = frame(
        &ctx,
        &mut input,
        vec![key_press(Key::Q, false, false)],
        false,
        &[],
    );
    assert_eq!(actions(&up), vec![Action::Up]);
    assert_eq!(up[0].id, down[0].id);
    assert_eq!(button_for(up[0]), Q);
    assert!(!input.held(Q) && input.held(W));
    let out = frame(
        &ctx,
        &mut input,
        vec![key_press(Key::W, false, false)],
        false,
        &[],
    );
    assert!(out.is_empty());
    assert!(!input.held(W));
    assert!(input.stop().is_empty());
}

#[test]
fn t37_matches_old_core_for_slide_reversal_and_repeats() {
    let (ctx, mut input) = armed_context();
    step(
        &ctx,
        vec![
            key_press(Key::ArrowRight, true, false),
            key_press(Key::Space, true, false),
            key_press(Key::ArrowLeft, true, false),
            key_press(Key::ArrowLeft, false, false),
            key_press(Key::ArrowRight, false, false),
            key_press(Key::Space, false, false),
        ],
        false,
    );
    let out = dispatch_frame(&mut input, &ctx, &[], true, SIZE, &DEFAULTS);
    assert_eq!(
        actions(&out),
        vec![Action::Down, Action::Move, Action::Move, Action::Up]
    );
    assert!(out.iter().all(|t| t.id == out[0].id));
    assert_eq!(
        out.iter().map(|t| button_for(*t)).collect::<Vec<_>>(),
        vec![Right, Left, Right, Right]
    );
    assert!(input.stop().is_empty());

    let (ctx, mut input) = armed_context();
    step(
        &ctx,
        vec![
            key_press(Key::ArrowRight, true, false),
            key_press(Key::ArrowLeft, true, false),
            key_press(Key::ArrowRight, false, false),
            key_press(Key::ArrowLeft, false, false),
        ],
        false,
    );
    let out = dispatch_frame(&mut input, &ctx, &[], true, SIZE, &DEFAULTS);
    assert_eq!(
        actions(&out),
        vec![Action::Down, Action::Up, Action::Down, Action::Up]
    );
    assert_eq!(
        out.iter().map(|t| button_for(*t)).collect::<Vec<_>>(),
        vec![Right, Right, Left, Left]
    );
    assert!(input.stop().is_empty());

    let (ctx, mut input) = armed_context();
    let down = frame(
        &ctx,
        &mut input,
        vec![key_press(Key::Q, true, false), key_repeat(Key::Q, false)],
        false,
        &[],
    );
    assert_eq!(actions(&down), vec![Action::Down]);
    let up = frame(
        &ctx,
        &mut input,
        vec![key_press(Key::Q, false, false)],
        false,
        &[],
    );
    assert_eq!(actions(&up), vec![Action::Up]);
    assert_eq!(down[0].id, up[0].id);
    assert!(input.stop().is_empty());
}

#[test]
fn t37_mouse_side_buttons_are_not_mapped_in_m0() {
    let (ctx, mut input) = armed_context();
    step(
        &ctx,
        vec![
            Event::PointerButton {
                pos: Pos2::new(100., 100.),
                button: PointerButton::Extra1,
                pressed: true,
                modifiers: Modifiers::NONE,
            },
            Event::PointerButton {
                pos: Pos2::new(1000., 100.),
                button: PointerButton::Extra1,
                pressed: false,
                modifiers: Modifiers::NONE,
            },
            Event::PointerButton {
                pos: Pos2::new(100., 100.),
                button: PointerButton::Extra2,
                pressed: true,
                modifiers: Modifiers::NONE,
            },
            Event::PointerButton {
                pos: Pos2::new(1000., 100.),
                button: PointerButton::Extra2,
                pressed: false,
                modifiers: Modifiers::NONE,
            },
        ],
        false,
    );
    assert!(dispatch_frame(&mut input, &ctx, &[], true, SIZE, &DEFAULTS).is_empty());
    assert!(!input.held(Left) && !input.held(Right) && !input.held(Q));
    assert!(input.stop().is_empty());
}

#[test]
fn t37_focus_loss_releases_once_and_rearm_blocks_held_keys() {
    let (ctx, mut input) = armed_context();
    let down = frame(
        &ctx,
        &mut input,
        vec![key_press(Key::Q, true, false)],
        false,
        &[],
    );
    assert_eq!(actions(&down), vec![Action::Down]);
    step_focus(&ctx, false, vec![Event::WindowFocused(false)], false);
    assert!(stop_requested(&ctx));
    let up = input.stop();
    assert_eq!(actions(&up), vec![Action::Up]);
    assert_eq!(up[0].id, down[0].id);
    assert!(input.stop().is_empty());
    step_focus(&ctx, true, vec![Event::WindowFocused(true)], false);
    let blocked = arm_blocked(&ctx);
    assert!(blocked.contains(&Q), "held key must be re-pressed");
    input.arm(blocked);
    let out = frame(
        &ctx,
        &mut input,
        vec![key_repeat(Key::Q, false)],
        false,
        &[],
    );
    assert!(out.is_empty());
    let out = frame(
        &ctx,
        &mut input,
        vec![key_press(Key::Q, false, false)],
        false,
        &[],
    );
    assert!(out.is_empty());
    let out = frame(
        &ctx,
        &mut input,
        vec![key_press(Key::Q, true, false)],
        false,
        &[],
    );
    assert_eq!(actions(&out), vec![Action::Down]);
    let out = frame(
        &ctx,
        &mut input,
        vec![key_press(Key::Q, false, false)],
        false,
        &[],
    );
    assert_eq!(actions(&out), vec![Action::Up]);
    assert!(input.stop().is_empty());
}

#[test]
fn t40_synthetic_takeover_slide_and_stop_zero_contacts() {
    let ctx = egui::Context::default();
    let mut input = Input::default();
    step(&ctx, vec![key_press(Key::Q, true, true)], true);
    assert!(dispatch_frame(
        &mut input,
        &ctx,
        &[AltEdge {
            after_keys: 0,
            down: true
        }],
        true,
        SIZE,
        &DEFAULTS
    )
    .is_empty());
    step(&ctx, vec![key_press(Key::Q, false, false)], false);
    assert!(arm_blocked(&ctx).is_empty());
    input.arm([].into());
    let out = frame(
        &ctx,
        &mut input,
        vec![key_press(Key::W, true, false)],
        false,
        &[],
    );
    assert!(out.is_empty());
    assert!(input.held(W));
    let slide = frame(
        &ctx,
        &mut input,
        vec![
            key_press(Key::ArrowRight, true, false),
            key_press(Key::Space, true, false),
            key_press(Key::ArrowLeft, true, false),
        ],
        false,
        &[],
    );
    assert_eq!(actions(&slide), vec![Action::Down, Action::Move]);
    assert!(slide.iter().all(|t| t.id == slide[0].id));
    let back = frame(
        &ctx,
        &mut input,
        vec![
            key_press(Key::ArrowLeft, false, false),
            key_press(Key::ArrowRight, false, false),
            key_press(Key::Space, false, false),
        ],
        false,
        &[],
    );
    assert_eq!(actions(&back), vec![Action::Move, Action::Up]);
    assert!(back.iter().all(|t| t.id == slide[0].id));
    let q = frame(
        &ctx,
        &mut input,
        vec![key_press(Key::Q, true, false)],
        false,
        &[],
    );
    assert_eq!(actions(&q), vec![Action::Down]);
    let alt = frame(&ctx, &mut input, vec![], true, &[true]);
    assert_eq!(actions(&alt), vec![Action::Down]);
    assert_ne!(alt[0].id, q[0].id);
    let releases = input.stop();
    assert_eq!(releases.len(), 2);
    assert!(releases.iter().all(|t| t.action == Action::Up));
    assert!(input.stop().is_empty());
    for b in BUTTONS.into_iter().chain([Bind::Space, Bind::W]) {
        assert!(!input.held(b));
    }
}

#[test]
fn touch_fixture_is_offline_fullscreen_and_event_driven() {
    let fixtures = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("fixtures");
    let path = fixtures.join("m0-touch-test.html");
    let html = std::fs::read_to_string(&path).expect("standalone touch fixture exists");
    for forbidden in [
        "http://",
        "https://",
        "fetch(",
        "XMLHttpRequest",
        "WebSocket",
        "sendBeacon",
        "localStorage",
        "sessionStorage",
        "indexedDB",
        "document.cookie",
    ] {
        assert!(
            !html.contains(forbidden),
            "fixture must not contain {forbidden:?}"
        );
    }
    for required in [
        "Content-Security-Policy",
        "default-src 'none'",
        "position: fixed",
        "inset: 0",
        "pointer-events: none",
        "pointerdown",
        "pointermove",
        "pointerup",
        "pointercancel",
        "touch-action: none",
        "pointerId",
        "seq",
        "全屏",
        "文本",
        "清空记录",
        "活动触点",
        "已归零",
        "requestFullscreen",
    ] {
        assert!(html.contains(required), "fixture must contain {required:?}");
    }
    let node = std::env::var_os("NODE").unwrap_or_else(|| "node".into());
    for script in ["m0-touch-test.test.mjs", "m0-touch-test.browser.test.mjs"] {
        let output = std::process::Command::new(&node)
            .arg(fixtures.join(script))
            .output()
            .expect("Node.js is required for fixture tests");
        assert!(
            output.status.success(),
            "{script} failed:\n{}\n{}",
            String::from_utf8_lossy(&output.stdout),
            String::from_utf8_lossy(&output.stderr)
        );
    }
}
