//! Windows PCM output. Owned and driven exclusively by the audio worker.
use super::{Result, BYTES};
use std::{collections::VecDeque, mem::size_of, ptr};
use windows_sys::Win32::Media::Audio::*;

const SIZE: u32 = size_of::<WAVEHDR>() as u32;
const LOST: &str = "电脑输出中断，请检查声音设备后重试";

// WinMM owns these pointers until unprepare succeeds. Never move the allocations
// or read driver-owned fields. Use unprepare itself to check completion.
struct Pending {
    header: *mut WAVEHDR,
    data: *mut [u8; BYTES],
}
impl Pending {
    fn release(&self, device: HWAVEOUT) -> u32 {
        // SAFETY: both pointers are unique live Box allocations kept in the queue.
        unsafe { waveOutUnprepareHeader(device, self.header, SIZE) }
    }
    unsafe fn free(self) {
        // SAFETY: ownership has returned from WinMM or prepare failed.
        unsafe {
            drop(Box::from_raw(self.header));
            drop(Box::from_raw(self.data));
        }
    }
}

pub(super) struct Output {
    device: HWAVEOUT,
    queued: VecDeque<Pending>,
    pub completed: u64,
}
impl Output {
    pub fn open() -> Result<Self> {
        let format = WAVEFORMATEX {
            wFormatTag: WAVE_FORMAT_PCM as u16,
            nChannels: 2,
            nSamplesPerSec: 48000,
            nAvgBytesPerSec: 192000,
            nBlockAlign: 4,
            wBitsPerSample: 16,
            cbSize: 0,
        };
        let mut device = ptr::null_mut();
        // SAFETY: synchronous open, no callback, format lives through the call.
        if unsafe { waveOutOpen(&mut device, WAVE_MAPPER, &format, 0, 0, 0) } != 0 {
            return Err("没有可用的电脑音频输出");
        }
        Ok(Self {
            device,
            queued: VecDeque::new(),
            completed: 0,
        })
    }
    pub fn reap(&mut self) -> Result<usize> {
        while let Some(block) = self.queued.front() {
            match block.release(self.device) {
                0 => {
                    // SAFETY: unprepare just returned ownership for the front block.
                    unsafe {
                        self.queued.pop_front().unwrap().free();
                    }
                    self.completed += 1;
                }
                WAVERR_STILLPLAYING => break,
                _ => return Err(LOST),
            }
        }
        Ok(self.queued.len())
    }
    pub fn reset(&mut self) -> Result<()> {
        // SAFETY: owned handle. Do not count discarded sound as played.
        if unsafe { waveOutReset(self.device) } != 0 {
            return Err(LOST);
        }
        while let Some(block) = self.queued.front() {
            if block.release(self.device) != 0 {
                return Err(LOST);
            }
            unsafe {
                self.queued.pop_front().unwrap().free();
            }
        }
        Ok(())
    }
    pub fn submit(&mut self, pcm: [u8; BYTES]) -> Result<()> {
        let data = Box::into_raw(Box::new(pcm));
        let header = Box::into_raw(Box::new(WAVEHDR {
            lpData: data.cast(),
            dwBufferLength: BYTES as u32,
            ..Default::default()
        }));
        let pending = Pending { header, data };
        // SAFETY: pointers are stable. Store prepared blocks even on a failed write.
        unsafe {
            if waveOutPrepareHeader(self.device, header, SIZE) != 0 {
                pending.free();
                return Err(LOST);
            }
            self.queued.push_back(pending);
            if waveOutWrite(self.device, header, SIZE) != 0 {
                return Err(LOST);
            }
        }
        Ok(())
    }
}
impl Drop for Output {
    fn drop(&mut self) {
        // Never free memory still held by a failed driver.
        let _ = self.reset();
        unsafe {
            waveOutClose(self.device);
        }
    }
}
