package dev.touchweave.audiocheck;

import android.app.*;
import android.content.Intent;
import android.media.*;
import android.media.projection.*;
import android.net.LocalServerSocket;
import android.net.LocalSocket;
import android.os.*;
import java.io.*;

public final class CheckService extends Service {
    private final Handler main = new Handler(Looper.getMainLooper());
    private MediaProjection projection;
    private volatile LocalServerSocket server;
    private volatile LocalSocket peer;
    private volatile AudioRecord active;
    private volatile boolean stopped;
    private volatile int played;

    @Override public IBinder onBind(Intent request) { return null; }
    @Override public int onStartCommand(Intent request, int flags, int id) {
        if (request == null || "stop".equals(request.getAction())) {
            stopSelf();
            return START_NOT_STICKY;
        }
        if (projection != null) return START_NOT_STICKY;
        String ticket = request.getStringExtra("ticket");
        Intent grant = request.getParcelableExtra("grant");
        NotificationManager nm = getSystemService(NotificationManager.class);
        nm.createNotificationChannel(new NotificationChannel("check", "USB 音频自检", NotificationManager.IMPORTANCE_LOW));
        PendingIntent stop = PendingIntent.getService(this, 0, new Intent(this, CheckService.class).setAction("stop"), PendingIntent.FLAG_IMMUTABLE);
        startForeground(1, new Notification.Builder(this, "check").setContentTitle("TouchWeave 正在自检测试音")
                .setSmallIcon(android.R.drawable.ic_media_play).setOngoing(true)
                .addAction(new Notification.Action.Builder(null, "停止", stop).build()).build());
        try {
            projection = getSystemService(MediaProjectionManager.class).getMediaProjection(Activity.RESULT_OK, grant);
            projection.registerCallback(new MediaProjection.Callback() {
                @Override public void onStop() { stopped = true; stopSelf(); }
            }, main);
            main.postDelayed(this::stopSelf, 12000);
            new Thread(() -> runCheck(ticket), "audio-check").start();
        } catch (RuntimeException e) { stopSelf(); }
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
    private void runCheck(String ticket) {
        try (LocalServerSocket listener = new LocalServerSocket("tw_audio_" + ticket)) {
            server = listener;
            if (stopped) return;
            try (LocalSocket socket = listener.accept()) {
                peer = socket;
                if (stopped) return;
                capture(Signal.connect(socket, ticket, true));
            }
        } catch (Exception e) {
            // No audio, tokens, or exception details in logs. The host rejects incomplete runs.
        } finally { stopSelf(); }
    }
    private static AudioFormat format(int mask) {
        return new AudioFormat.Builder().setSampleRate(Signal.RATE).setChannelMask(mask)
                .setEncoding(AudioFormat.ENCODING_PCM_16BIT).build();
    }
    private void capture(DataOutputStream out) throws Exception {
        AudioPlaybackCaptureConfiguration policy = new AudioPlaybackCaptureConfiguration.Builder(projection)
                .addMatchingUid(android.os.Process.myUid()).addMatchingUsage(AudioAttributes.USAGE_GAME).build();
        AudioRecord record = new AudioRecord.Builder().setAudioPlaybackCaptureConfig(policy)
                .setAudioFormat(format(AudioFormat.CHANNEL_IN_STEREO)).setBufferSizeInBytes(Signal.BLOCK * 4 * 8).build();
        try {
            if (record.getChannelCount() != 2 || record.getSampleRate() != Signal.RATE || stopped) return;
            active = record;
            record.startRecording();
            if (record.getRecordingState() != AudioRecord.RECORDSTATE_RECORDING) return;
            Thread source = new Thread(this::tones, "test-tones");
            source.start();
            byte[] pcm = new byte[Signal.BLOCK * 4];
            for (int i = 0; i < Signal.COUNT && !stopped; ++i) {
                int n = 0;
                while (n < pcm.length && !stopped) {
                    int read = record.read(pcm, n, pcm.length - n, AudioRecord.READ_BLOCKING);
                    if (read <= 0) throw new IOException();
                    n += read;
                }
                if (stopped) return;
                Signal.send(out, i, pcm);
            }
            out.writeInt(played);
            out.flush();
        } finally {
            stopped = true;
            active = null;
            record.release();
        }
    }
    private void tones() {
        long start = SystemClock.elapsedRealtime();
        for (int i = 0; i < 3 && !stopped; ++i) {
            int policy = i == 1 ? AudioAttributes.ALLOW_CAPTURE_BY_NONE : AudioAttributes.ALLOW_CAPTURE_BY_ALL;
            short[] data = Signal.pulse(i);
            try {
                AudioTrack track = new AudioTrack.Builder().setAudioAttributes(new AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_GAME).setAllowedCapturePolicy(policy).build())
                        .setAudioFormat(format(AudioFormat.CHANNEL_OUT_STEREO)).setTransferMode(AudioTrack.MODE_STATIC)
                        .setBufferSizeInBytes(2 * data.length).build();
                try {
                    if (track.write(data, 0, data.length) != data.length) return;
                    long deadline = start + 400 + 1000 * i;
                    SystemClock.sleep(Math.max(0, deadline - SystemClock.elapsedRealtime()));
                    if (stopped) return;
                    track.play();
                    while (!stopped && SystemClock.elapsedRealtime() < deadline + 750 && track.getPlaybackHeadPosition() < data.length / 2) SystemClock.sleep(10);
                    if (track.getPlaybackHeadPosition() >= data.length / 2) played |= 1 << i;
                } finally { track.release(); }
            } catch (RuntimeException e) { return; }
        }
    }
}
