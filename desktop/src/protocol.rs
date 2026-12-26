//! scrcpy v4.0, H.264 + control, audio=false, send_device_meta=false.
use std::io::{self, Read};

pub type Size = [u32; 2];
pub const MAX_PACKET: usize = 16 << 20;
#[derive(Debug, PartialEq)]
pub enum Packet {
    Session(Size),
    Config(Vec<u8>),
    Video { pts: u64, key: bool, data: Vec<u8> },
}

pub fn codec(r: &mut impl Read) -> io::Result<()> {
    let mut tag = [0; 4];
    r.read_exact(&mut tag)?;
    if &tag != b"h264" {
        return Err(io::Error::other("需要 scrcpy 4.0 H.264 视频流"));
    }
    Ok(())
}

pub fn packet(r: &mut impl Read) -> io::Result<Packet> {
    let mut h = [0; 12];
    r.read_exact(&mut h)?;
    let flags = u64::from_be_bytes(h[..8].try_into().unwrap());
    let n = u32::from_be_bytes(h[8..].try_into().unwrap());
    if h[0] & 128 != 0 {
        let size = [flags as u32, n];
        if !size.iter().all(|v| (2..=8192).contains(v)) {
            return Err(io::Error::other("画面尺寸无效"));
        }
        return Ok(Packet::Session(size));
    }
    if n == 0 || n as usize > MAX_PACKET {
        return Err(io::Error::other("视频包长度无效"));
    }
    let mut data = vec![0; n as usize];
    r.read_exact(&mut data)?;
    if flags & (1 << 62) != 0 {
        Ok(Packet::Config(data))
    } else {
        Ok(Packet::Video {
            pts: flags & ((1 << 61) - 1),
            key: flags & (1 << 61) != 0,
            data,
        })
    }
}

#[derive(Clone, Copy, Debug, PartialEq)]
#[repr(u8)]
pub enum Action {
    Down,
    Up,
    Move,
}
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Touch {
    pub id: u64,
    pub action: Action,
    pub xy: Size,
    pub size: Size,
}
impl Touch {
    pub fn wire(self) -> [u8; 32] {
        let mut p = [0; 32];
        p[0] = 2;
        p[1] = self.action as u8;
        p[2..10].copy_from_slice(&self.id.to_be_bytes());
        for i in 0..2 {
            p[10 + 4 * i..14 + 4 * i].copy_from_slice(&self.xy[i].to_be_bytes());
            p[18 + 2 * i..20 + 2 * i].copy_from_slice(&(self.size[i] as u16).to_be_bytes());
        }
        if self.action != Action::Up {
            p[22..24].fill(255);
        }
        p
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn split_stream_and_rotation() {
        struct Slow<'a>(&'a [u8]);
        impl Read for Slow<'_> {
            fn read(&mut self, b: &mut [u8]) -> io::Result<usize> {
                self.0.read(&mut b[..1])
            }
        }
        let mut bytes = b"h264".to_vec();
        for (a, b, d) in [
            (1u64 << 63 | 2400, 1080u32, &b""[..]),
            (1 << 62, 2, b"ab"),
            (1 << 61 | 789, 1, b"c"),
            (1 << 63 | 1080, 2400, b""),
        ] {
            bytes.extend(a.to_be_bytes());
            bytes.extend(b.to_be_bytes());
            bytes.extend(d);
        }
        let mut r = Slow(&bytes);
        codec(&mut r).unwrap();
        assert_eq!(packet(&mut r).unwrap(), Packet::Session([2400, 1080]));
        assert_eq!(packet(&mut r).unwrap(), Packet::Config(b"ab".to_vec()));
        assert_eq!(
            packet(&mut r).unwrap(),
            Packet::Video {
                pts: 789,
                key: true,
                data: vec![99]
            }
        );
        assert_eq!(packet(&mut r).unwrap(), Packet::Session([1080, 2400]));
        assert!(packet(&mut r).is_err());
    }
    #[test]
    fn reject_invalid() {
        assert!(codec(&mut &b"h265"[..]).is_err());
        for n in [0u32, 1, 0x40000000] {
            let mut b = [0; 12];
            b[8..].copy_from_slice(&n.to_be_bytes());
            assert!(packet(&mut &b[..]).is_err());
        }
    }
    #[test]
    fn touch_v4() {
        let t = Touch {
            id: 0x1234567887654321,
            action: Action::Down,
            xy: [100, 200],
            size: [1080, 1920],
        };
        assert_eq!(
            t.wire(),
            [
                2, 0, 0x12, 0x34, 0x56, 0x78, 0x87, 0x65, 0x43, 0x21, 0, 0, 0, 100, 0, 0, 0, 200,
                4, 56, 7, 128, 255, 255, 0, 0, 0, 0, 0, 0, 0, 0
            ]
        );
        assert_eq!(
            &Touch {
                action: Action::Up,
                ..t
            }
            .wire()[22..],
            [0; 10]
        );
    }
}
