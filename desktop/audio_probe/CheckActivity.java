package dev.touchweave.audiocheck;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.media.projection.MediaProjectionManager;
import android.os.Bundle;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;

public final class CheckActivity extends Activity {
    private String ticket;
    private TextView status;

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        ticket = getIntent().getStringExtra("ticket");
        if (ticket == null || !ticket.matches("[a-f0-9]{32}")) { finish(); return; }
        LinearLayout view = new LinearLayout(this);
        view.setOrientation(LinearLayout.VERTICAL);
        view.setPadding(55, 110, 55, 55);
        status = new TextView(this);
        status.setTextSize(19);
        status.setText("TouchWeave 音频自检\n\n手机将播放三段低音量测试音。电脑应收到第一段和第三段，中间一段禁止采集。\n\n系统将请求录音和屏幕投射权限。仅采集本应用的测试声音，经 USB 发送至电脑。不会打开麦克风、读取屏幕或保存声音。\n\n授权后约 4 秒完成，可随时停止。\n");
        view.addView(status);
        Button start = new Button(this);
        start.setText("开始音频自检");
        start.setOnClickListener(v -> {
            start.setEnabled(false);
            if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) project();
            else requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, 1);
        });
        view.addView(start);
        Button stop = new Button(this);
        stop.setText("停止并返回");
        stop.setOnClickListener(v -> onBackPressed());
        view.addView(stop);
        setContentView(view);
    }
    private void project() {
        startActivityForResult(getSystemService(MediaProjectionManager.class).createScreenCaptureIntent(), 2);
    }
    @Override public void onRequestPermissionsResult(int code, String[] names, int[] grants) {
        if (code == 1 && grants.length == 1 && grants[0] == PackageManager.PERMISSION_GRANTED) project();
        else status.setText("未授权，已停止。");
    }
    @Override protected void onActivityResult(int code, int result, Intent data) {
        if (code == 2 && result == RESULT_OK && data != null) {
            status.setText("等待电脑验证测试音。通知消失后可点下方按钮退出。");
            startForegroundService(new Intent(this, CheckService.class).putExtra("ticket", ticket).putExtra("grant", data));
        } else status.setText("已取消投射，未开始采集。");
    }
    @Override public void onBackPressed() {
        stopService(new Intent(this, CheckService.class));
        finish();
    }
}
