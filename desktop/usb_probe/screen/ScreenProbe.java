// Android 10-only temporary screen probe. No control or input channel.
package com.genymobile.scrcpy.video;

import android.media.MediaCodec;
import android.media.MediaFormat;
import android.net.LocalServerSocket;
import android.net.LocalSocket;
import android.os.Looper;
import com.genymobile.scrcpy.Options;
import com.genymobile.scrcpy.Workarounds;
import com.genymobile.scrcpy.device.Streamer;
import java.io.*;

public final class ScreenProbe {
    private static final long[][] trace=new long[1050][5];
    private static int count,kind,api;
    static void check(boolean ok) { if (!ok) throw new IllegalStateException("probe guard"); }
    static void beforeConfigure(MediaCodec codec, MediaFormat format) {
        check(format.getInteger(MediaFormat.KEY_PRIORITY)==0 && format.getInteger(MediaFormat.KEY_LATENCY)==1);
        check(format.getInteger(MediaFormat.KEY_WIDTH)==2400 && format.getInteger(MediaFormat.KEY_HEIGHT)==1080);
        String name=codec.getName();
        kind=!codec.getCodecInfo().isHardwareAccelerated()?0:"OMX.qcom.video.encoder.avc".equals(name)?1:
                "c2.qti.avc.encoder".equals(name)?2:3;
    }
    static void started(MediaCodec codec) {check(api!=0);}
    static boolean noRetry() {return true;}
    static void path(int type) {check(api==0);api=type;}
    static void packet(MediaCodec.BufferInfo info,long dequeued,long writing,long written) {
        check(count<trace.length);
        long[] r=trace[count++];r[0]=info.presentationTimeUs;r[1]=info.size;
        r[2]=dequeued;r[3]=writing;r[4]=written;
    }
    private static void clocks(DataInputStream in,DataOutputStream out) throws IOException {
        for (int i=0;i<64;i++) {
            out.writeLong(System.nanoTime());check(in.readUnsignedByte()==1);out.writeLong(System.nanoTime());
        }
    }
    private static void run(String endpoint) throws Exception {
        Looper.prepareMainLooper();
        Workarounds.apply();
        try (LocalServerSocket listener=new LocalServerSocket(endpoint);LocalSocket socket=listener.accept()) {
            check(socket.getPeerCredentials().getUid()==2000);
            socket.setSoTimeout(3000);
            DataInputStream in=new DataInputStream(socket.getInputStream());
            DataOutputStream out=new DataOutputStream(socket.getOutputStream());
            out.writeInt(0x54574331);
            clocks(in,out);
            // The host independently checks window, page identity and foreground.
            check(in.readUnsignedByte()==2);
            Options opts=Options.parse("4.0","control=false","power_on=false","audio=false","cleanup=false",
                    "video_bit_rate=24000000","max_fps=60","downsize_on_error=false");
            ScreenCapture capture=new ScreenCapture(null,opts);
            SurfaceEncoder encoder=new SurfaceEncoder(capture,
                    new Streamer(socket.getFileDescriptor(),VideoCodec.H264,true,true),opts);
            encoder.start(fatal->{});
            try {
                // A one-byte lease watchdog. It never injects events into the device.
                socket.setSoTimeout(1000);
                while (true) {
                    int code=in.read();
                    if (code==3) break;
                    check(code==2);
                }
            } finally {encoder.stop();encoder.join();}
            check(count>0);
            out.writeLong(0);out.writeInt(0);
            clocks(in,out);
            DataOutputStream sink=new DataOutputStream(new BufferedOutputStream(out));
            sink.writeInt(kind);sink.writeInt(api);sink.writeInt(count);
            for (int i=0;i<count;i++) for(long x:trace[i]) sink.writeLong(x);
            sink.flush();
        }
    }
    public static void main(String[] args) {
        int status=1;
        try {
            check(android.os.Build.VERSION.SDK_INT==29 && args.length==1 && args[0].matches("twdisp_[0-9a-f]{24}"));
            Thread guard=new Thread(()->{
                try { Thread.sleep(23000); } catch (InterruptedException ignored) {}
                System.exit(8);
            });
            guard.setDaemon(true);guard.start();
            run(args[0]);status=0;
        } catch (Throwable t) { System.err.println("TW_SCREEN_ABORT " + t.getClass().getSimpleName()); }
        finally { System.exit(status); }
    }
}
