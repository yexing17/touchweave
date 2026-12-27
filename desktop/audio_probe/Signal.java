package dev.touchweave.audiocheck;

import android.net.LocalServerSocket;
import android.net.LocalSocket;
import android.os.SystemClock;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;

// The transport-only DEX contains just this class. It has no playback or capture API.
final class Signal {
    static final int RATE = 48000, BLOCK = 960, COUNT = 180;
    static final int[] HZ = {900, 1500, 1100};

    static short[] pulse(int index) {
        int frames = RATE * 2 / 5;
        short[] samples = new short[frames * 2];
        for (int i = 0; i < frames; ++i) {
            double level = Math.min(1., Math.min(i, frames - 1 - i) / 480.);
            short value = (short)(1750 * level * Math.sin(2 * Math.PI * HZ[index] * i / RATE));
            samples[2*i] = samples[2*i+1] = value;
        }
        return samples;
    }
    static DataOutputStream connect(LocalSocket client, String ticket, boolean captured) throws IOException {
        if (client.getPeerCredentials().getUid() != 2000) throw new IOException("adb only");
        client.setSoTimeout(1500);
        byte[] message = new byte[32];
        new DataInputStream(client.getInputStream()).readFully(message);
        if (!Arrays.equals(message, ticket.getBytes(StandardCharsets.US_ASCII))) throw new IOException("session");
        DataOutputStream out = new DataOutputStream(client.getOutputStream());
        out.writeBytes(captured ? "CAP1" : "GEN1");
        out.writeInt(RATE);
        out.writeInt(BLOCK);
        out.writeInt(COUNT);
        return out;
    }
    static void send(DataOutputStream out, int index, byte[] pcm) throws IOException {
        out.writeInt(index);
        out.writeLong(System.nanoTime()); // Read completion or synthetic send, never the DAC timestamp.
        out.write(pcm);
    }
    public static void main(String[] args) throws Exception {
        String ticket = args[0];
        if (!ticket.matches("[a-f0-9]{32}")) return;
        try (LocalServerSocket server = new LocalServerSocket("tw_audio_" + ticket);
             LocalSocket client = server.accept()) {
            DataOutputStream out = connect(client, ticket, false);
            short[][] pulses = {pulse(0), pulse(1), pulse(2)};
            long start = SystemClock.elapsedRealtime();
            for (int k = 0; k < COUNT; ++k) {
                int n = k / 50, j = k % 50 - 20;
                byte[] pcm = new byte[BLOCK * 4];
                if (n < 3 && j >= 0 && j < 20) {
                    for (int i = 0; i < BLOCK * 2; ++i) {
                        short s = pulses[n][j * BLOCK * 2 + i];
                        pcm[2*i] = (byte)s;
                        pcm[2*i+1] = (byte)(s >> 8);
                    }
                }
                SystemClock.sleep(Math.max(0, start + k * 20 - SystemClock.elapsedRealtime()));
                send(out, k, pcm);
            }
            out.writeInt(0);
            out.flush();
        }
    }
}
