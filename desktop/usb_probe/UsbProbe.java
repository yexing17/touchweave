// Independent synthetic Surface source for the pinned scrcpy v4.0 encoder.
// No display capture, audio, control socket, activity or persistent device state.
package com.genymobile.scrcpy.video;

import android.media.MediaCodec;
import android.media.MediaFormat;
import android.net.LocalServerSocket;
import android.net.LocalSocket;
import android.opengl.*;
import android.view.Surface;
import com.genymobile.scrcpy.Options;
import com.genymobile.scrcpy.device.Streamer;
import com.genymobile.scrcpy.model.Size;
import java.io.*;
import java.nio.*;
import java.util.concurrent.*;
import static android.opengl.EGL14.*;
import static android.opengl.GLES20.*;

public final class UsbProbe extends SurfaceCapture {
    private static final String QTI = "vendor.qti-ext-enc-low-latency.enable";
    private static final int W = 2400, H = 1080, N = 180;
    private static final long[][] source = new long[N][3];
    private static final long[][] output = new long[N + 64][5];
    private static final CountDownLatch ready = new CountDownLatch(1);
    private static volatile boolean success;
    private static int packets, encoderKind, reported = -1;
    private static boolean qti;
    private final int scene;
    private Thread producer;

    UsbProbe(int scene) { this.scene = scene; }
    protected void init(VideoConstraints unused) {}
    protected boolean applyNewVideoConstraints(VideoConstraints ignored) { return false; }
    public void release() {}
    public Size getSize() { return new Size(W, H); }
    public boolean isClosed() { return true; }
    public void start(Surface surface) {
        producer = new Thread(() -> {
            try {
                check(ready.await(3, TimeUnit.SECONDS));
                generate(surface);
                success = true;
            } catch (Exception e) {
                System.err.println("synthetic source failed: " + e.getClass().getSimpleName());
            } finally {
                getCaptureControl().reset(CaptureControl.RESET_REASON_TERMINATED);
            }
        }, "synthetic-source");
        producer.start();
    }
    public void stop() {
        try { producer.join(1500); } catch (InterruptedException e) { Thread.currentThread().interrupt(); }
    }

    static void beforeConfigure(MediaCodec codec, MediaFormat format) {
        check(format.getInteger(MediaFormat.KEY_PRIORITY) == 0 && format.getInteger(MediaFormat.KEY_LATENCY) == 1);
        boolean hardware = codec.getCodecInfo().isHardwareAccelerated();
        String name = codec.getName();
        encoderKind = !hardware ? 0 : "OMX.qcom.video.encoder.avc".equals(name) ? 1
                : "c2.qti.avc.encoder".equals(name) ? 2 : 3;
        if (qti) {
            if (encoderKind != 1 && encoderKind != 2) throw new IllegalArgumentException("unsupported encoder");
            format.setInteger(QTI, 1);
        }
    }
    static void started(MediaCodec codec) {
        if (qti) {
            try { reported = codec.getOutputFormat().getInteger(QTI, -1); }
            catch (RuntimeException ignored) { reported = -1; }
        }
        ready.countDown();
    }
    static boolean noRetry() { return true; }
    static void packet(MediaCodec.BufferInfo info, long dequeued, long writing, long written) {
        check(packets < output.length);
        long[] row = output[packets++];
        row[0] = info.presentationTimeUs;
        row[1] = info.size;
        row[2] = dequeued;
        row[3] = writing;
        row[4] = written;
    }
    private static void check(boolean ok) {
        if (!ok) throw new IllegalStateException("invalid probe state");
    }
    private static int shader(int kind, String code) {
        int s = glCreateShader(kind);
        glShaderSource(s, code);
        glCompileShader(s);
        int[] status = new int[1];
        glGetShaderiv(s, GL_COMPILE_STATUS, status, 0);
        check(status[0] != 0);
        return s;
    }
    private void generate(Surface surface) throws InterruptedException {
        EGLDisplay d = eglGetDisplay(EGL_DEFAULT_DISPLAY);
        check(eglInitialize(d, new int[2], 0, new int[2], 0));
        EGLConfig[] configs = new EGLConfig[1];
        int[] attributes = {EGL_RED_SIZE,8,EGL_GREEN_SIZE,8,EGL_BLUE_SIZE,8,EGL_RENDERABLE_TYPE,
                EGL_OPENGL_ES2_BIT,0x3142,1,EGL_NONE}; // EGL_RECORDABLE_ANDROID
        check(eglChooseConfig(d, attributes, 0, configs, 0, 1, new int[1], 0) && configs[0] != null);
        EGLContext ctx = eglCreateContext(d, configs[0], EGL_NO_CONTEXT, new int[]{EGL_CONTEXT_CLIENT_VERSION,2,EGL_NONE},0);
        EGLSurface target = eglCreateWindowSurface(d, configs[0], surface, new int[]{EGL_NONE},0);
        try {
            check(eglMakeCurrent(d, target, target, ctx));
            int program = glCreateProgram();
            glAttachShader(program, shader(GL_VERTEX_SHADER, "attribute vec2 v;void main(){gl_Position=vec4(v,0.,1.);}"));
            // Same 16 px/frame trajectory for the two moving loads. Top strip carries the 17-bit source id.
            glAttachShader(program, shader(GL_FRAGMENT_SHADER,
                    "precision highp float; uniform float scene,frame; void main(){" +
                    "vec2 p=gl_FragCoord.xy; float x=p.x-(scene>0.5?16.*frame:0.);" +
                    "float a=mod(floor(x/96.)+floor(p.y/96.),2.);" +
                    "float b=mod(floor(x/3.)+floor(p.y/5.)+floor(mod(x,73.)/7.),2.);" +
                    "float c=scene>1.5?0.35*a+0.65*b:a;" +
                    "float cell=floor((p.x-640.)/100.);" +
                    "if(p.y>=900.&&p.y<1020.&&cell>=0.&&cell<17.&&mod(p.x-640.,100.)<88.)" +
                    "c=mod(floor(frame/exp2(16.-cell)),2.);gl_FragColor=vec4(c,c,c,1.);}"));
            glLinkProgram(program);
            int[] ok = new int[1];
            glGetProgramiv(program, GL_LINK_STATUS, ok, 0);
            check(ok[0] != 0);
            glUseProgram(program);
            glViewport(0,0,W,H);
            int v = glGetAttribLocation(program,"v"), id = glGetUniformLocation(program,"frame");
            glUniform1f(glGetUniformLocation(program,"scene"),scene);
            FloatBuffer vertices = ByteBuffer.allocateDirect(24).order(ByteOrder.nativeOrder()).asFloatBuffer();
            vertices.put(new float[]{-1,-1,3,-1,-1,3}).position(0);
            glEnableVertexAttribArray(v);
            glVertexAttribPointer(v,2,GL_FLOAT,false,0,vertices);
            long next = System.nanoTime();
            for (int i=0; i<N; i++) {
                long wait = next - System.nanoTime();
                if (wait > 0) TimeUnit.NANOSECONDS.sleep(wait);
                source[i][0] = System.nanoTime();
                glUniform1f(id,i);
                glDrawArrays(GL_TRIANGLES,0,3);
                check(glGetError() == GL_NO_ERROR);
                long pts = System.nanoTime() / 1000;
                source[i][1] = pts;
                check(EGLExt.eglPresentationTimeANDROID(d,target,pts*1000));
                check(eglSwapBuffers(d,target));
                source[i][2] = System.nanoTime();
                next = Math.max(next + 16666667, source[i][0] + 15000000);
            }
        } finally {
            eglMakeCurrent(d,EGL_NO_SURFACE,EGL_NO_SURFACE,EGL_NO_CONTEXT);
            eglDestroySurface(d,target);
            eglDestroyContext(d,ctx);
            eglTerminate(d);
        }
    }
    private static void clocks(DataInputStream in, DataOutputStream out) throws IOException {
        for (int i=0; i<64; i++) {
            long begin = System.nanoTime();
            out.writeLong(begin);
            check(in.readUnsignedByte() == 1);
            out.writeLong(System.nanoTime());
        }
    }
    public static void main(String[] args) throws Exception {
        check(args.length == 3 && args[0].matches("twbench_[0-9a-f]{24}") && args[1].matches("[012]")
                && args[2].matches("baseline|qti"));
        qti = args[2].equals("qti");
        // Also bound lifetime if ADB disconnects before accept() or during a codec call.
        Thread guard = new Thread(() -> {
            try { Thread.sleep(18000); } catch (InterruptedException ignored) {}
            System.exit(8);
        });
        guard.setDaemon(true);
        guard.start();
        try (LocalServerSocket listener = new LocalServerSocket(args[0]); LocalSocket s = listener.accept()) {
            s.setSoTimeout(3000);
            DataInputStream in = new DataInputStream(s.getInputStream());
            DataOutputStream out = new DataOutputStream(s.getOutputStream());
            out.writeInt(0x54574231);
            clocks(in,out);
            Options opts = Options.parse("4.0","video_bit_rate=24000000","max_fps=60","downsize_on_error=false",
                    "control=false","power_on=false","audio=false","cleanup=false");
            SurfaceEncoder encoder = new SurfaceEncoder(new UsbProbe(Integer.parseInt(args[1])),
                    new Streamer(s.getFileDescriptor(), VideoCodec.H264, true, true), opts);
            encoder.start(fatal -> {});
            encoder.join();
            check(success && packets > 0);
            out.writeLong(0); // zero length marks the end of the framed H.264 stream
            out.writeInt(0);
            clocks(in,out);
            DataOutputStream trace = new DataOutputStream(new BufferedOutputStream(out));
            trace.writeInt(encoderKind);
            trace.writeInt(reported);
            trace.writeInt(N);
            trace.writeInt(packets);
            for (long[] row : source) for (long x : row) trace.writeLong(x);
            for (int i=0; i<packets; i++) for (long x : output[i]) trace.writeLong(x);
            trace.flush();
        }
    }
}
