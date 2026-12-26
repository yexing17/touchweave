#![allow(dead_code)]
//! Synthetic CI regression layer. Includes the production source modules by
//! path so the checks stay independent from changes to #4/#5/#6 internals.
#[path = "../src/input.rs"]
mod input;
#[path = "../src/protocol.rs"]
mod protocol;

use input::{Button, Input, DEFAULTS};
use protocol::{Action, Packet, Touch};
use std::collections::HashMap;
use std::io::{self, Read};
use std::path::PathBuf;

const WIDTH: u32 = 2400;
const HEIGHT: u32 = 1080;

fn fixture(name: &str) -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../ci/fixtures")
        .join(name)
}

#[derive(Clone)]
struct LayoutRow {
    target: String,
    uv: [f32; 2],
}

fn read_layout() -> Vec<LayoutRow> {
    let text = std::fs::read_to_string(fixture("key-combo-layout.tsv")).unwrap();
    text.lines()
        .filter(|line| !line.trim().is_empty() && !line.starts_with('#'))
        .map(|line| {
            let cols: Vec<_> = line.split('\t').collect();
            assert_eq!(cols.len(), 4, "layout row: {line}");
            if cols[2] == "-" {
                return LayoutRow {
                    target: cols[0].to_string(),
                    uv: [f32::NAN, f32::NAN],
                };
            }
            LayoutRow {
                target: cols[0].to_string(),
                uv: [cols[2].parse().unwrap(), cols[3].parse().unwrap()],
            }
        })
        .collect()
}

fn pixel(row: &LayoutRow) -> [u32; 2] {
    if row.uv[0].is_nan() {
        return [u32::MAX, u32::MAX];
    }
    [
        (row.uv[0] * (WIDTH - 1) as f32).round() as u32,
        (row.uv[1] * (HEIGHT - 1) as f32).round() as u32,
    ]
}

fn target_for_touch(touch: &Touch, layout: &[LayoutRow]) -> String {
    layout
        .iter()
        .filter(|row| !row.uv[0].is_nan())
        .find(|row| pixel(row) == touch.xy)
        .map(|row| row.target.clone())
        .unwrap_or_else(|| panic!("touch does not match synthetic layout: {:?}", touch.xy))
}

fn parse_button(name: &str) -> Button {
    match name {
        "Left" => Button::Left,
        "Right" => Button::Right,
        "Q" => Button::Q,
        "E" => Button::E,
        "Up" | "Boost" => Button::Boost,
        "Down" | "Brake" => Button::Brake,
        "R" | "Reset" => Button::Reset,
        "Alt" => Button::Alt,
        "Space" => Button::Space,
        "W" => Button::W,
        other => panic!("unknown fixture key: {other}"),
    }
}

fn read_sequences() -> Vec<(String, Vec<String>, Vec<String>)> {
    let text = std::fs::read_to_string(fixture("key-combos.tsv")).unwrap();
    text.lines()
        .filter(|line| !line.trim().is_empty() && !line.starts_with('#'))
        .map(|line| {
            let cols: Vec<_> = line.split('\t').collect();
            assert_eq!(cols.len(), 3, "combo row: {line}");
            let events = cols[1].split(',').map(str::to_string).collect();
            let expected = if cols[2].is_empty() {
                Vec::new()
            } else {
                cols[2].split(',').map(str::to_string).collect()
            };
            (cols[0].to_string(), events, expected)
        })
        .collect()
}

fn semantic(events: Vec<Touch>, layout: &[LayoutRow]) -> Vec<(String, String, u64)> {
    let action = |a: Action| match a {
        Action::Down => "Down",
        Action::Up => "Up",
        Action::Move => "Move",
    };
    events
        .into_iter()
        .map(|t| {
            (
                action(t.action).to_string(),
                target_for_touch(&t, layout),
                t.id,
            )
        })
        .collect()
}

fn assert_continuity(events: &[(String, String, u64)]) {
    let mut active: HashMap<u64, String> = HashMap::new();
    for (action, target, id) in events {
        match action.as_str() {
            "Down" => {
                assert!(!active.contains_key(id), "duplicate active pointer {id}");
                active.insert(*id, target.clone());
            }
            "Move" => {
                assert!(
                    active.contains_key(id),
                    "Move must continue an active pointer with the same id"
                );
                active.insert(*id, target.clone());
            }
            "Up" => {
                assert_eq!(
                    active.remove(id),
                    Some(target.clone()),
                    "Up must match exactly one active pointer"
                );
            }
            other => panic!("unexpected action {other}"),
        }
    }
    assert!(
        active.is_empty(),
        "all contacts must be released: {active:?}"
    );
}

#[test]
fn key_combo_sequences_match_shared_fixture_and_contact_continuity() {
    let layout = read_layout();
    let sequences = read_sequences();
    assert!(sequences.len() >= 5);
    for (name, events, expected) in sequences {
        let mut input = Input::default();
        input.arm(Default::default());
        let mut produced = Vec::new();
        for token in events {
            if token == "STOP" {
                produced.extend(semantic(input.stop(), &layout));
                assert!(!input.armed());
                continue;
            }
            let (down, key) = if let Some(k) = token.strip_prefix('+') {
                (true, k)
            } else if let Some(k) = token.strip_prefix('-') {
                (false, k)
            } else {
                panic!("bad fixture event {token} in {name}");
            };
            let button = parse_button(key);
            produced.extend(semantic(
                input.change(button, down, [WIDTH, HEIGHT], &DEFAULTS),
                &layout,
            ));
        }
        let labels: Vec<String> = produced
            .iter()
            .map(|(a, t, _)| format!("{a}:{t}"))
            .collect();
        assert_eq!(labels, expected, "sequence {name} action/target order");
        assert_continuity(&produced);
    }
}

#[test]
fn no_events_before_arm_and_blocked_keys_need_release() {
    let layout = read_layout();
    let mut input = Input::default();
    assert!(input
        .change(Button::Q, true, [WIDTH, HEIGHT], &DEFAULTS)
        .is_empty());
    input.arm([Button::Q, Button::W].into());
    assert!(input
        .change(Button::Q, true, [WIDTH, HEIGHT], &DEFAULTS)
        .is_empty());
    assert!(input
        .change(Button::W, true, [WIDTH, HEIGHT], &DEFAULTS)
        .is_empty());
    assert!(
        !input.held(Button::W),
        "blocked keys do not arm held state before release"
    );
    assert!(input
        .change(Button::Q, false, [WIDTH, HEIGHT], &DEFAULTS)
        .is_empty());
    assert!(input
        .change(Button::W, false, [WIDTH, HEIGHT], &DEFAULTS)
        .is_empty());
    assert!(input
        .change(Button::W, true, [WIDTH, HEIGHT], &DEFAULTS)
        .is_empty());
    assert!(input.held(Button::W));
    assert!(input
        .change(Button::W, false, [WIDTH, HEIGHT], &DEFAULTS)
        .is_empty());
    let events = semantic(
        input.change(Button::Q, true, [WIDTH, HEIGHT], &DEFAULTS),
        &layout,
    );
    assert_eq!(events.len(), 1);
    assert_eq!(events[0].0, "Down");
    assert_eq!(events[0].1, "drift.point");
    let stopped = semantic(input.stop(), &layout);
    assert_eq!(stopped.len(), 1);
    assert_eq!(stopped[0].0, "Up");
    assert!(input.stop().is_empty());
    assert!(input
        .change(Button::Q, true, [WIDTH, HEIGHT], &DEFAULTS)
        .is_empty());
}

struct ChunkReader<'a> {
    bytes: &'a [u8],
    chunk: usize,
    pos: usize,
}

impl<'a> ChunkReader<'a> {
    fn new(bytes: &'a [u8], chunk: usize) -> Self {
        Self {
            bytes,
            chunk,
            pos: 0,
        }
    }
}

impl Read for ChunkReader<'_> {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        if self.pos >= self.bytes.len() {
            return Ok(0);
        }
        let take = buf.len().min(self.chunk).min(self.bytes.len() - self.pos);
        buf[..take].copy_from_slice(&self.bytes[self.pos..self.pos + take]);
        self.pos += take;
        Ok(take)
    }
}

fn push_session(bytes: &mut Vec<u8>, width: u32, height: u32) {
    bytes.extend(((1u64 << 63) | width as u64).to_be_bytes());
    bytes.extend(height.to_be_bytes());
}

fn push_packet(bytes: &mut Vec<u8>, flags: u64, payload: &[u8]) {
    bytes.extend(flags.to_be_bytes());
    bytes.extend((payload.len() as u32).to_be_bytes());
    bytes.extend(payload);
}

fn synthetic_stream() -> Vec<u8> {
    let mut bytes = b"h264".to_vec();
    push_session(&mut bytes, 2400, 1080);
    push_packet(&mut bytes, 1u64 << 62, b"ab");
    push_packet(&mut bytes, (1u64 << 61) | 789, b"c");
    push_session(&mut bytes, 1080, 2400);
    bytes
}

#[test]
fn fragmented_protocol_stream_reassembles_across_chunk_boundaries() {
    let bytes = synthetic_stream();
    for chunk in [1usize, 2, 3, 5, 7, 11, 12, bytes.len()] {
        let mut reader = ChunkReader::new(&bytes, chunk);
        protocol::codec(&mut reader).unwrap();
        assert_eq!(
            protocol::packet(&mut reader).unwrap(),
            Packet::Session([2400, 1080])
        );
        assert_eq!(
            protocol::packet(&mut reader).unwrap(),
            Packet::Config(b"ab".to_vec())
        );
        assert_eq!(
            protocol::packet(&mut reader).unwrap(),
            Packet::Video {
                pts: 789,
                key: true,
                data: vec![b'c']
            }
        );
        assert_eq!(
            protocol::packet(&mut reader).unwrap(),
            Packet::Session([1080, 2400])
        );
        assert!(
            protocol::packet(&mut reader).is_err(),
            "truncated final header must fail at chunk {chunk}"
        );
    }
}

#[test]
fn reject_wrong_codec_and_invalid_protocol_lengths() {
    for tag in [&b"h265"[..], &b"H264"[..], &b"h26"[..], &b"avc1"[..]] {
        assert!(
            protocol::codec(&mut &tag[..]).is_err(),
            "codec tag {:?}",
            tag
        );
    }
    for n in [0u32, 1, protocol::MAX_PACKET as u32 + 1, 0x4000_0000] {
        let mut header = [0u8; 12];
        header[8..].copy_from_slice(&n.to_be_bytes());
        assert!(protocol::packet(&mut &header[..]).is_err(), "length {n}");
    }
    for size in [[1u32, 1080], [2400, 1], [9000, 1080], [2400, 9000]] {
        let mut header = [0u8; 12];
        header[..8].copy_from_slice(&((1u64 << 63) | size[0] as u64).to_be_bytes());
        header[8..12].copy_from_slice(&size[1].to_be_bytes());
        assert!(protocol::packet(&mut &header[..]).is_err(), "size {size:?}");
    }
}

#[test]
fn touch_wire_message_is_32_bytes_with_release_zeroing() {
    let down = Touch {
        id: 0x0102_0304_0506_0708,
        action: Action::Down,
        xy: [100, 200],
        size: [1080, 1920],
    };
    let bytes = down.wire();
    assert_eq!(bytes.len(), 32);
    assert_eq!(bytes[0], 2);
    assert_eq!(bytes[1], Action::Down as u8);
    assert_eq!(&bytes[2..10], &0x0102_0304_0506_0708u64.to_be_bytes());
    assert_eq!(&bytes[10..14], &100u32.to_be_bytes());
    assert_eq!(&bytes[14..18], &200u32.to_be_bytes());
    assert_eq!(&bytes[18..20], &1080u16.to_be_bytes());
    assert_eq!(&bytes[20..22], &1920u16.to_be_bytes());
    assert_eq!(&bytes[22..24], &[255, 255]);
    let up = Touch {
        action: Action::Up,
        ..down
    }
    .wire();
    assert_eq!(&up[22..], &[0u8; 10]);
}

struct DisconnectReader {
    bytes: Vec<u8>,
    pos: usize,
    fail_after: usize,
}

impl Read for DisconnectReader {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        if self.pos >= self.fail_after {
            return Err(io::Error::new(
                io::ErrorKind::ConnectionReset,
                "synthetic peer disconnected",
            ));
        }
        let take = buf
            .len()
            .min(self.bytes.len() - self.pos)
            .min(self.fail_after - self.pos);
        if take == 0 {
            return Err(io::Error::new(
                io::ErrorKind::ConnectionReset,
                "synthetic peer disconnected",
            ));
        }
        buf[..take].copy_from_slice(&self.bytes[self.pos..self.pos + take]);
        self.pos += take;
        Ok(take)
    }
}

#[test]
fn disconnect_mid_header_and_mid_payload_returns_error_without_partial_packets() {
    let mut stream = b"h264".to_vec();
    stream.extend((1u64 << 63 | 960).to_be_bytes());
    stream.extend(432u32.to_be_bytes());
    stream.extend((1u64 << 62).to_be_bytes());
    stream.extend(4u32.to_be_bytes());
    stream.extend(b"sps1");
    // Next video packet claims 16 bytes but only 5 arrive before the peer resets.
    stream.extend((1u64 << 61).to_be_bytes());
    stream.extend(16u32.to_be_bytes());
    stream.extend(b"half!");
    let fail_after = stream.len();
    let mut reader = DisconnectReader {
        bytes: stream,
        pos: 0,
        fail_after,
    };
    protocol::codec(&mut reader).unwrap();
    assert_eq!(
        protocol::packet(&mut reader).unwrap(),
        Packet::Session([960, 432])
    );
    assert_eq!(
        protocol::packet(&mut reader).unwrap(),
        Packet::Config(b"sps1".to_vec())
    );
    let err = protocol::packet(&mut reader).unwrap_err();
    assert_eq!(err.kind(), io::ErrorKind::ConnectionReset);

    // A cut exactly in a 12-byte header also yields an error, not a partial video event.
    let mut stream = b"h264".to_vec();
    stream.extend((1u64 << 63 | 960).to_be_bytes());
    stream.extend(432u32.to_be_bytes());
    stream.extend((1u64 << 61).to_be_bytes());
    stream.extend(16u32.to_be_bytes());
    stream.extend(b"12345");
    let fail_after = stream.len();
    let mut reader = DisconnectReader {
        bytes: stream,
        pos: 0,
        fail_after,
    };
    protocol::codec(&mut reader).unwrap();
    assert_eq!(
        protocol::packet(&mut reader).unwrap(),
        Packet::Session([960, 432])
    );
    let err = protocol::packet(&mut reader).unwrap_err();
    assert_eq!(err.kind(), io::ErrorKind::ConnectionReset);
}

#[test]
fn disconnect_stops_further_input_and_replay_requires_release() {
    let layout = read_layout();
    let mut input = Input::default();
    input.arm(Default::default());
    let mut before = Vec::new();
    for (b, down) in [(Button::Left, true), (Button::Q, true)] {
        before.extend(semantic(
            input.change(b, down, [WIDTH, HEIGHT], &DEFAULTS),
            &layout,
        ));
    }
    assert_eq!(
        before.iter().map(|e| e.0.as_str()).collect::<Vec<_>>(),
        ["Down", "Down"]
    );
    let releases = semantic(input.stop(), &layout);
    assert_eq!(releases.len(), 2);
    assert!(releases.iter().all(|e| e.0 == "Up"));
    assert_eq!(
        releases.iter().map(|e| e.1.as_str()).collect::<Vec<_>>(),
        ["steer.first", "drift.point"]
    );
    assert!(input.stop().is_empty(), "stop must be idempotent");
    assert!(
        input
            .change(Button::Left, true, [WIDTH, HEIGHT], &DEFAULTS)
            .is_empty(),
        "no replay after disconnect/stop"
    );
    input.arm([Button::Left, Button::Q].into());
    assert!(
        input
            .change(Button::Q, true, [WIDTH, HEIGHT], &DEFAULTS)
            .is_empty(),
        "keys held at reconnect must be released first"
    );
    assert!(input
        .change(Button::Q, false, [WIDTH, HEIGHT], &DEFAULTS)
        .is_empty());
    let reread = semantic(
        input.change(Button::Q, true, [WIDTH, HEIGHT], &DEFAULTS),
        &layout,
    );
    assert_eq!(reread.len(), 1);
    assert_eq!(reread[0].1, "drift.point");
}
