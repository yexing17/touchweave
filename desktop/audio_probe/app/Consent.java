package dev.touchweave.audiometer;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.*;
import android.media.projection.MediaProjectionManager;
import android.os.Bundle;
import android.widget.*;

public final class Consent extends Activity {
    private String target, ticket;
    private int uid, seconds;
    private TextView message;

    static ApplicationInfo resolve(PackageManager pm, String target) throws Exception {
        ApplicationInfo app = pm.getApplicationInfo(target, 0);
        String[] owners = pm.getPackagesForUid(app.uid);
        if (app.uid < 10000 || owners == null || owners.length != 1 || !target.equals(owners[0])
                || app.uid == android.os.Process.myUid()) throw new SecurityException();
        return app;
    }
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        target = getIntent().getStringExtra("target");
        ticket = getIntent().getStringExtra("ticket");
        seconds = getIntent().getIntExtra("seconds", 0);
        if (ticket == null || !ticket.matches("[a-f0-9]{32}") || target == null
                || !target.matches("[A-Za-z][A-Za-z0-9_]*(\\.[A-Za-z0-9_]+)+")
                || (seconds != 12 && seconds != 1800)) { finish(); return; }
        String label;
        try {
            ApplicationInfo app = resolve(getPackageManager(), target);
            uid = app.uid;
            label = app.loadLabel(getPackageManager()).toString();
        } catch (Exception e) { finish(); return; }
        ScrollView scroll = new ScrollView(this);
        LinearLayout panel = new LinearLayout(this);
        panel.setOrientation(LinearLayout.VERTICAL);
        panel.setPadding(48, 48, 48, 48);
        message = new TextView(this);
        message.setTextSize(18);
        message.setText("仅转发此应用的游戏和媒体声音\n" + label + "\n" + target +
                "\n\n手机可能继续发声。系统将请求录音和投射权限。不会使用麦克风、读取屏幕或保存声音。授权后请回到目标应用。可从通知栏停止。\n");
        panel.addView(message);
        Button start = new Button(this);
        start.setText(seconds == 12 ? "允许本次测试 12 秒" : "允许本次播放，最长 30 分钟");
        start.setOnClickListener(v -> {
            if (!hasWindowFocus()) return;
            start.setEnabled(false);
            if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) project();
            else requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, 1);
        });
        panel.addView(start);
        Button cancel = new Button(this);
        cancel.setText("取消并返回");
        cancel.setOnClickListener(v -> finish());
        panel.addView(cancel);
        scroll.addView(panel);
        setContentView(scroll);
    }
    private void project() {
        startActivityForResult(getSystemService(MediaProjectionManager.class).createScreenCaptureIntent(), 2);
    }
    @Override public void onRequestPermissionsResult(int code, String[] names, int[] grants) {
        if (code == 1 && grants.length == 1 && grants[0] == PackageManager.PERMISSION_GRANTED) project();
        else finish();
    }
    @Override protected void onActivityResult(int code, int result, Intent data) {
        if (code == 2 && result == RESULT_OK && data != null) {
            startForegroundService(new Intent(this, Stream.class).putExtra("ticket", ticket)
                    .putExtra("target", target).putExtra("uid", uid).putExtra("seconds", seconds).putExtra("grant", data));
        }
        finish();
    }
}
