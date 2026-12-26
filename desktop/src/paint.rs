use crate::latency::LatencyRecorder;
use crate::video::Frame;
use eframe::egui;
use egui_wgpu::{wgpu::*, CallbackResources, CallbackTrait, ScreenDescriptor};
use std::sync::{
    atomic::{AtomicBool, AtomicU64, Ordering},
    Arc,
};
use std::time::Instant;

// Upload three 8-bit planes. Avoid an RGB conversion and full-size CPU texture per redraw.
const SHADER: &str = r#"
@group(0) @binding(0) var s: sampler;
@group(0) @binding(1) var y: texture_2d<f32>;
@group(0) @binding(2) var u: texture_2d<f32>;
@group(0) @binding(3) var v: texture_2d<f32>;
struct Vertex { @builtin(position) pos:vec4f, @location(0) uv:vec2f }
@vertex fn vs(@builtin(vertex_index) i:u32)->Vertex {
    let uv=vec2f(f32((i<<1u)&2u),f32(i&2u));
    return Vertex(vec4f(uv*vec2f(2.,-2.)+vec2f(-1.,1.),0.,1.),uv);
}
@fragment fn fs(in:Vertex)->@location(0) vec4f {
    let l=1.16438*(textureSample(y,s,in.uv).r-16./255.);
    let a=textureSample(u,s,in.uv).r-128./255.;
    let b=textureSample(v,s,in.uv).r-128./255.;
    return vec4f(l+1.596*b,l-0.392*a-0.813*b,l+2.017*a,1.);
}
"#;
struct Resources {
    pipeline: RenderPipeline,
    bind: BindGroup,
    planes: [Texture; 3],
    last: Arc<Frame>,
}
impl Resources {
    fn new(d: &Device, format: TextureFormat, frame: Arc<Frame>) -> Self {
        let shader = d.create_shader_module(ShaderModuleDescriptor {
            label: Some("YUV420"),
            source: ShaderSource::Wgsl(SHADER.into()),
        });
        let pipeline = d.create_render_pipeline(&RenderPipelineDescriptor {
            label: Some("TouchWeave video"),
            layout: None,
            vertex: VertexState {
                module: &shader,
                entry_point: Some("vs"),
                buffers: &[],
                compilation_options: Default::default(),
            },
            fragment: Some(FragmentState {
                module: &shader,
                entry_point: Some("fs"),
                targets: &[Some(format.into())],
                compilation_options: Default::default(),
            }),
            primitive: Default::default(),
            depth_stencil: None,
            multisample: Default::default(),
            multiview: None,
            cache: None,
        });
        let sampler = d.create_sampler(&SamplerDescriptor {
            mag_filter: FilterMode::Linear,
            min_filter: FilterMode::Linear,
            ..Default::default()
        });
        let planes: [Texture; 3] = std::array::from_fn(|i| {
            let [width, height] = frame.size.map(|v| if i == 0 { v } else { v.div_ceil(2) });
            d.create_texture(&TextureDescriptor {
                label: None,
                size: Extent3d {
                    width,
                    height,
                    depth_or_array_layers: 1,
                },
                mip_level_count: 1,
                sample_count: 1,
                dimension: TextureDimension::D2,
                format: TextureFormat::R8Unorm,
                usage: TextureUsages::COPY_DST | TextureUsages::TEXTURE_BINDING,
                view_formats: &[],
            })
        });
        let views = planes
            .each_ref()
            .map(|t| t.create_view(&Default::default()));
        let bind = d.create_bind_group(&BindGroupDescriptor {
            label: None,
            layout: &pipeline.get_bind_group_layout(0),
            entries: &[
                BindGroupEntry {
                    binding: 0,
                    resource: BindingResource::Sampler(&sampler),
                },
                BindGroupEntry {
                    binding: 1,
                    resource: BindingResource::TextureView(&views[0]),
                },
                BindGroupEntry {
                    binding: 2,
                    resource: BindingResource::TextureView(&views[1]),
                },
                BindGroupEntry {
                    binding: 3,
                    resource: BindingResource::TextureView(&views[2]),
                },
            ],
        });
        Self {
            pipeline,
            bind,
            planes,
            last: frame,
        }
    }
}
#[derive(Default)]
pub struct PaintStats {
    last_seq: AtomicU64,
    painted: AtomicU64,
    skipped: AtomicU64,
}
impl PaintStats {
    /// Drop previous counters and treat the next painted frame as the new baseline.
    pub fn restart(&self) {
        self.last_seq.store(u64::MAX, Ordering::Release);
        self.painted.store(0, Ordering::Release);
        self.skipped.store(0, Ordering::Release);
    }
    /// Count a decoded frame only when the paint callback draws a newer sequence.
    pub fn record(&self, seq: u64) -> bool {
        if seq == 0 {
            return false;
        }
        let mut last = self.last_seq.load(Ordering::Acquire);
        loop {
            if last == u64::MAX {
                match self.last_seq.compare_exchange_weak(
                    u64::MAX,
                    seq,
                    Ordering::AcqRel,
                    Ordering::Acquire,
                ) {
                    Ok(_) => {
                        self.painted.fetch_add(1, Ordering::Relaxed);
                        return true;
                    }
                    Err(actual) => {
                        last = actual;
                        continue;
                    }
                }
            }
            if seq <= last {
                return false;
            }
            match self.last_seq.compare_exchange_weak(
                last,
                seq,
                Ordering::AcqRel,
                Ordering::Acquire,
            ) {
                Ok(_) => {
                    self.painted.fetch_add(1, Ordering::Relaxed);
                    self.skipped.fetch_add(seq - last - 1, Ordering::Relaxed);
                    return true;
                }
                Err(actual) => last = actual,
            }
        }
    }
    pub fn painted(&self) -> u64 {
        self.painted.load(Ordering::Relaxed)
    }
    pub fn skipped(&self) -> u64 {
        self.skipped.load(Ordering::Relaxed)
    }
    /// Read-only sequence of the most recently drawn frame (0 before any paint,
    /// `u64::MAX` after `restart()` until the next paint).
    pub fn last_seq(&self) -> u64 {
        self.last_seq.load(Ordering::Acquire)
    }
}
pub struct VideoPaint {
    pub frame: Arc<Frame>,
    pub format: TextureFormat,
    pub shown: Arc<AtomicBool>,
    pub ctx: egui::Context,
    pub seq: u64,
    pub stats: Arc<PaintStats>,
    pub latency: Option<Arc<LatencyRecorder>>,
}
impl CallbackTrait for VideoPaint {
    fn prepare(
        &self,
        d: &Device,
        q: &Queue,
        _: &ScreenDescriptor,
        _: &mut CommandEncoder,
        res: &mut CallbackResources,
    ) -> Vec<CommandBuffer> {
        if let Some(r) = res.get::<Resources>() {
            if Arc::ptr_eq(&r.last, &self.frame) {
                return vec![];
            }
        }
        let prepare_at = self.latency.as_ref().map(|_| Instant::now());
        if res
            .get::<Resources>()
            .is_none_or(|r| r.last.size != self.frame.size)
        {
            res.insert(Resources::new(d, self.format, self.frame.clone()));
        }
        let r = res.get_mut::<Resources>().unwrap();
        for (t, p) in r.planes.iter().zip(&self.frame.planes) {
            q.write_texture(
                t.as_image_copy(),
                p,
                TexelCopyBufferLayout {
                    offset: 0,
                    bytes_per_row: Some(t.width()),
                    rows_per_image: None,
                },
                t.size(),
            );
        }
        r.last = self.frame.clone();
        if let (Some(recorder), Some(prepare_at), Some(published_at)) =
            (&self.latency, prepare_at, self.frame.timing.published_at)
        {
            recorder.record_prepare(self.seq, published_at, prepare_at);
        }
        vec![]
    }
    fn paint(
        &self,
        _: egui::PaintCallbackInfo,
        pass: &mut RenderPass<'static>,
        res: &CallbackResources,
    ) {
        let paint_at = self.latency.as_ref().map(|_| Instant::now());
        let r = res.get::<Resources>().unwrap();
        pass.set_pipeline(&r.pipeline);
        pass.set_bind_group(0, &r.bind, &[]);
        pass.draw(0..3, 0..1);
        self.stats.record(self.seq);
        if let (Some(recorder), Some(paint_at)) = (&self.latency, paint_at) {
            recorder.record_paint(self.seq, paint_at);
        }
        if !self.shown.swap(true, Ordering::AcqRel) {
            self.ctx.request_repaint();
        }
    }
}
impl VideoPaint {
    pub fn clear(state: &egui_wgpu::RenderState) {
        state
            .renderer
            .write()
            .callback_resources
            .remove::<Resources>();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn paint_stats_counts_distinct_drawn_frames_and_skips() {
        let stats = PaintStats::default();
        assert_eq!((stats.painted(), stats.skipped()), (0, 0));
        assert!(!stats.record(0));
        assert_eq!((stats.painted(), stats.skipped()), (0, 0));

        assert!(stats.record(1));
        assert_eq!((stats.painted(), stats.skipped()), (1, 0));
        assert!(!stats.record(1), "duplicate paint of the same frame");
        assert_eq!((stats.painted(), stats.skipped()), (1, 0));

        assert!(stats.record(4));
        assert_eq!((stats.painted(), stats.skipped()), (2, 2));
        assert!(
            !stats.record(3),
            "older frames cannot be painted after a newer one"
        );
        assert_eq!((stats.painted(), stats.skipped()), (2, 2));

        assert!(stats.record(5));
        assert_eq!((stats.painted(), stats.skipped()), (3, 2));

        stats.restart();
        assert_eq!((stats.painted(), stats.skipped()), (0, 0));
        assert!(stats.record(50));
        assert_eq!((stats.painted(), stats.skipped()), (1, 0));
        assert!(stats.record(52));
        assert_eq!((stats.painted(), stats.skipped()), (2, 1));
        assert!(!stats.record(51));
        assert_eq!((stats.painted(), stats.skipped()), (2, 1));
    }
}
