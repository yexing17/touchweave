//! Minimal FFmpeg 8 ABI. Only read the public prefixes of library-allocated objects.
use crate::protocol::{self, Packet, Size};
use libloading::Library;
use std::{
    ffi::c_void,
    io::{self, Read},
    path::Path,
    ptr,
};

type Ptr = *mut c_void;
type Free = unsafe extern "C" fn(*mut Ptr);
#[repr(C)]
struct FramePrefix {
    data: [*const u8; 8],
    stride: [i32; 8],
    extended: Ptr,
    width: i32,
    height: i32,
    samples: i32,
    format: i32,
}
#[repr(C)]
struct PacketPrefix {
    buf: Ptr,
    pts: i64,
    dts: i64,
    data: *mut u8,
}

pub struct Frame {
    pub size: Size,
    pub pts: u64,
    pub planes: [Vec<u8>; 3],
}
struct Decoder {
    ctx: Ptr,
    frame: Ptr,
    packet: Ptr,
    free_ctx: Free,
    free_frame: Free,
    free_packet: Free,
    packet_alloc: unsafe extern "C" fn(Ptr, i32) -> i32,
    unref: unsafe extern "C" fn(Ptr),
    send: unsafe extern "C" fn(Ptr, Ptr) -> i32,
    receive: unsafe extern "C" fn(Ptr, Ptr) -> i32,
    _codec: Library,
    _util: Library,
}
impl Drop for Decoder {
    fn drop(&mut self) {
        unsafe {
            (self.free_packet)(&mut self.packet);
            (self.free_frame)(&mut self.frame);
            (self.free_ctx)(&mut self.ctx);
        }
    }
}
impl Decoder {
    fn new(dir: &Path) -> io::Result<Self> {
        #[cfg(windows)]
        let names = ["avutil-60.dll", "avcodec-62.dll"];
        #[cfg(target_os = "macos")]
        let names = ["libavutil.60.dylib", "libavcodec.62.dylib"];
        #[cfg(not(any(windows, target_os = "macos")))]
        let names = ["libavutil.so.60", "libavcodec.so.62"];
        // Use only binaries staged alongside the executable, never the working directory.
        unsafe {
            let load = |name: &str| -> io::Result<Library> {
                let path = dir.join(name);
                #[cfg(windows)]
                {
                    use libloading::os::windows::{
                        Library as WinLib, LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR,
                        LOAD_LIBRARY_SEARCH_SYSTEM32,
                    };
                    WinLib::load_with_flags(
                        path,
                        LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32,
                    )
                    .map(Into::into)
                    .map_err(io::Error::other)
                }
                #[cfg(not(windows))]
                Library::new(path).map_err(io::Error::other)
            };
            let util = load(names[0])?;
            let codec = load(names[1])?;
            macro_rules! sym {
                ($lib:ident,$name:literal,$ty:ty) => {
                    *$lib
                        .get::<$ty>($name.as_bytes())
                        .map_err(io::Error::other)?
                };
            }
            type Version = unsafe extern "C" fn() -> u32;
            if sym!(util, "avutil_version", Version)() >> 16 != 60
                || sym!(codec, "avcodec_version", Version)() >> 16 != 62
            {
                return Err(io::Error::other("解码库版本不匹配"));
            }
            let dec = sym!(
                codec,
                "avcodec_find_decoder_by_name",
                unsafe extern "C" fn(*const u8) -> Ptr
            )(c"h264".as_ptr().cast());
            if dec.is_null() {
                return Err(io::Error::other("缺少 H.264 解码器"));
            }
            let mut d = Self {
                ctx: ptr::null_mut(),
                frame: ptr::null_mut(),
                packet: ptr::null_mut(),
                free_ctx: sym!(codec, "avcodec_free_context", Free),
                free_frame: sym!(util, "av_frame_free", Free),
                free_packet: sym!(codec, "av_packet_free", Free),
                packet_alloc: sym!(
                    codec,
                    "av_new_packet",
                    unsafe extern "C" fn(Ptr, i32) -> i32
                ),
                unref: sym!(codec, "av_packet_unref", unsafe extern "C" fn(Ptr)),
                send: sym!(
                    codec,
                    "avcodec_send_packet",
                    unsafe extern "C" fn(Ptr, Ptr) -> i32
                ),
                receive: sym!(
                    codec,
                    "avcodec_receive_frame",
                    unsafe extern "C" fn(Ptr, Ptr) -> i32
                ),
                _codec: codec,
                _util: util,
            };
            d.ctx = (*d
                ._codec
                .get::<unsafe extern "C" fn(Ptr) -> Ptr>(b"avcodec_alloc_context3")
                .map_err(io::Error::other)?)(dec);
            d.packet = (*d
                ._codec
                .get::<unsafe extern "C" fn() -> Ptr>(b"av_packet_alloc")
                .map_err(io::Error::other)?)();
            d.frame = (*d
                ._util
                .get::<unsafe extern "C" fn() -> Ptr>(b"av_frame_alloc")
                .map_err(io::Error::other)?)();
            if d.ctx.is_null() || d.frame.is_null() || d.packet.is_null() {
                return Err(io::Error::other("解码器分配失败"));
            }
            if (*d
                ._codec
                .get::<unsafe extern "C" fn(Ptr, Ptr, Ptr) -> i32>(b"avcodec_open2")
                .map_err(io::Error::other)?)(d.ctx, dec, ptr::null_mut())
                < 0
            {
                return Err(io::Error::other("无法打开解码器"));
            }
            Ok(d)
        }
    }
    fn decode(&mut self, data: &[u8], size: Size, pts: u64) -> io::Result<Option<Frame>> {
        // av_new_packet allocates the padding FFmpeg requires. The frame stays valid
        // until receive_frame is called again. Copy only active Y/U/V pixels by row.
        unsafe {
            if (self.packet_alloc)(self.packet, data.len() as i32) < 0 {
                return Err(io::Error::other("视频包分配失败"));
            }
            let packet = &mut *self.packet.cast::<PacketPrefix>();
            ptr::copy_nonoverlapping(data.as_ptr(), packet.data, data.len());
            packet.pts = pts as i64;
            let rc = (self.send)(self.ctx, self.packet);
            (self.unref)(self.packet);
            if rc < 0 {
                return Err(io::Error::other(format!("H.264 输入错误 {rc}")));
            }
            let mut latest = None;
            loop {
                let rc = (self.receive)(self.ctx, self.frame);
                if rc == if cfg!(target_os = "macos") { -35 } else { -11 } {
                    return Ok(latest);
                }
                if rc < 0 {
                    return Err(io::Error::other(format!("H.264 解码错误 {rc}")));
                }
                let f = &*self.frame.cast::<FramePrefix>();
                if f.format != 0 || [f.width as u32, f.height as u32] != size {
                    return Err(io::Error::other("仅支持与会话尺寸相符的 YUV420P 视频"));
                }
                let mut planes = [vec![], vec![], vec![]];
                for (i, plane) in planes.iter_mut().enumerate() {
                    let step = if i == 0 { 1 } else { 2 };
                    let [w, h] = size.map(|v| v.div_ceil(step) as usize);
                    if f.data[i].is_null() || f.stride[i] < w as i32 {
                        return Err(io::Error::other("无效视频平面"));
                    }
                    plane.reserve(w * h);
                    for y in 0..h {
                        plane.extend_from_slice(std::slice::from_raw_parts(
                            f.data[i].add(y * f.stride[i] as usize),
                            w,
                        ));
                    }
                }
                latest = Some(Frame { size, pts, planes });
            }
        }
    }
}

pub fn stream(
    input: &mut impl Read,
    dir: &Path,
    mut notify: impl FnMut(Size, Option<Frame>) -> bool,
) -> io::Result<()> {
    protocol::codec(input)?;
    let mut decoder = None;
    let mut config = Vec::new();
    let mut size = [0, 0];
    loop {
        match protocol::packet(input)? {
            Packet::Session(s) => {
                size = s;
                config.clear();
                decoder = None;
                if !notify(s, None) {
                    return Ok(());
                }
            }
            Packet::Config(data) => {
                if config.len() + data.len() > protocol::MAX_PACKET {
                    return Err(io::Error::other("视频配置过长"));
                }
                config.extend(data);
            }
            Packet::Video { pts, key, data } => {
                if size[0] == 0 {
                    return Err(io::Error::other("缺少视频尺寸"));
                }
                if decoder.is_none() {
                    if !key {
                        continue;
                    }
                    decoder = Some(Decoder::new(dir)?);
                }
                let payload = if config.is_empty() {
                    data
                } else {
                    config.extend(data);
                    std::mem::take(&mut config)
                };
                if let Some(frame) = decoder.as_mut().unwrap().decode(&payload, size, pts)? {
                    if !notify(size, Some(frame)) {
                        return Ok(());
                    }
                }
            }
        }
    }
}
