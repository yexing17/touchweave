package dev.touchweave.audiometer;

import android.app.*;
import android.content.Intent;
import android.media.*;
import android.media.projection.*;
import android.net.*;
import android.os.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;

public final class Stream extends Service {
    private static final int RATE = 48000, FRAMES = 960;
    private final Handler main = new Handler(Looper.getMainLooper());
    private volatile boolean stopped;
    private volatile LocalServerSocket server;
    private volatile LocalSocket peer;
    private volatile AudioRecord active;
    private MediaProjection projection;
    private final Runnable expire = this::stopSelf;

    @Override public IBinder onBind(Intent request) { return null; }
    @Override public int onStartCommand(Intent request, int flags, int id) {
        if (request == null || "stop".equals(request.getAction())) {
            stopped = true;
            stopSelf();
            return START_NOT_STICKY;
        }
        if (projection != null || stopped) return START_NOT_STICKY;
        String ticket = request.getStringExtra("ticket");
        String target = request.getStringExtra("target");
        int uid = request.getIntExtra("uid", -1);
        int seconds = request.getIntExtra("seconds", 0);
        Intent grant = request.getParcelableExtra("grant");
        NotificationManager nm = getSystemService(NotificationManager.class);
        nm.createNotificationChannel(new NotificationChannel("audio", "USB 应用音频", NotificationManager.IMPORTANCE_LOW));
        PendingIntent stop = PendingIntent.getService(this, 0, new Intent(this, Stream.class).setAction("stop"), PendingIntent.FLAG_IMMUTABLE);
        startForeground(1, new Notification.Builder(this, "audio").setContentTitle("TouchWeave 正在转发应用声音")
                .setContentText(target).setSmallIcon(android.R.drawable.ic_media_play).setOngoing(true)
                .addAction(new Notification.Action.Builder(null, "停止", stop).build()).build());
        try {
            if (Consent.resolve(getPackageManager(), target).uid != uid) throw new SecurityException();
            projection = getSystemService(MediaProjectionManager.class).getMediaProjection(Activity.RESULT_OK, grant);
            projection.registerCallback(new MediaProjection.Callback() {
                @Override public void onStop() { stopped = true; stopSelf(); }
            }, main);
            main.postDelayed(expire, 8000);
            new Thread(() -> connect(ticket, uid, seconds), "usb-app-audio").start();
        } catch (Exception e) { stopSelf(); }
        return START_NOT_STICKY;
    }
    @Override public void onDestroy() {
        stopped = true;
        main.removeCallbacksAndMessages(null);
        AudioRecord reader = active;
        try { if (reader != null) reader.stop(); } catch (IllegalStateException ignored) {}
        try { if (peer != null) peer.close(); } catch (IOException ignored) {}
        try { if (server != null) server.close(); } catch (IOException ignored) {}
        if (projection != null) projection.stop();
        super.onDestroy();
    }
    private void connect(String ticket, int uid, int seconds) {
        try (LocalServerSocket listener = new LocalServerSocket("tw_app_" + ticket.substring(0, 16))) {
            server = listener;
            if (stopped) return;
            try (LocalSocket socket = listener.accept()) {
                peer = socket;
                if (stopped || socket.getPeerCredentials().getUid() != 2000) return;
                socket.setSoTimeout(1500);
                DataInputStream input = new DataInputStream(socket.getInputStream());
                byte[] hello = new byte[32];
                input.readFully(hello);
                if (!Arrays.equals(hello, ticket.getBytes(StandardCharsets.US_ASCII)) || stopped) return;
                main.removeCallbacks(expire);
                main.postDelayed(expire, seconds * 1000L + 2000);
                DataOutputStream out = new DataOutputStream(socket.getOutputStream());
                out.writeBytes("APP1");
                out.writeInt(RATE);
                out.writeInt(FRAMES);
                out.writeInt(seconds * 50);
                out.writeInt(uid);
                out.flush();
                if (input.read() != 1 || stopped) return;
                capture(out, uid, seconds * 50);
            }
        } catch (Exception ignored) {
            // Host treats any early EOF as cancellation. Never log data, identities or grants.
        } finally { stopSelf(); }
    }
    private void capture(DataOutputStream out, int uid, int count) throws IOException {
        AudioPlaybackCaptureConfiguration policy = new AudioPlaybackCaptureConfiguration.Builder(projection)
                .addMatchingUid(uid).addMatchingUsage(AudioAttributes.USAGE_GAME)
                .addMatchingUsage(AudioAttributes.USAGE_MEDIA).build();
        AudioFormat fmt = new AudioFormat.Builder().setSampleRate(RATE).setChannelMask(AudioFormat.CHANNEL_IN_STEREO)
                .setEncoding(AudioFormat.ENCODING_PCM_16BIT).build();
        AudioRecord record = new AudioRecord.Builder().setAudioPlaybackCaptureConfig(policy)
                .setAudioFormat(fmt).setBufferSizeInBytes(FRAMES * 4 * 8).build();
        try {
            active = record;
            if (record.getChannelCount() != 2 || record.getSampleRate() != RATE || stopped) return;
            record.startRecording();
            if (record.getRecordingState() != AudioRecord.RECORDSTATE_RECORDING) return;
            byte[] pcm = new byte[FRAMES * 4];
            for (int i = 0; i < count && !stopped; i++) {
                int offset = 0;
                while (offset < pcm.length && !stopped) {
                    int n = record.read(pcm, offset, pcm.length - offset, AudioRecord.READ_BLOCKING);
                    if (n <= 0) return;
                    offset += n;
                }
                if (stopped || getSystemService(KeyguardManager.class).isDeviceLocked()
                        || !getSystemService(PowerManager.class).isInteractive()) return;
                out.writeInt(i);
                out.writeLong(System.nanoTime());
                out.write(pcm);
            }
            if (!stopped) { out.writeBytes("END1"); out.flush(); }
        } finally {
            active = null;
            record.release();
        }
    }
}
