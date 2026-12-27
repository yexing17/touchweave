# AUD-01 · Android 10 USB 音频自检

[Windows 集成与复跑](../windows/README.md)

此目录用于单独验证 Android 10 的 USB PCM 传输和播放采集策略。Windows AUD-02 已整合指定应用的播放功能，默认关闭音频。不得以合成信号、静音 PCM、写入输出缓冲成功或自检助手的结果推断目标应用可听。

## 指定应用验证 · 2026-12-28

`app/` 是单独的 Android 10 辅助组件 `dev.touchweave.audiometer`。自检助手不变。指定应用助手不生成测试音，只接入用户确认的一个应用，拒绝共享 UID，只匹配 GAME 和 MEDIA。授权完成后返回原应用，电脑复核来源 UID 后才请求开始。通知栏可停止，锁屏、失去连接和授权终止时停止。目标应用的其他可采集媒体声也可能一起播放。测试和窗口客户端均不保存音频或应用名称。

在 Android 10 真机上，目标游戏大厅原有两条活动媒体音轨。用户批准 12 秒测试后，电脑收到 600/600 个 20 ms 的 48 kHz 双声道 PCM 块，Windows 完成 600/600 块。去除每声道直流偏移后，589 块在至少一个声道超过 −60 dBFS，最长连续 11.78 秒。最大相邻接收间隔 36.74 ms，仅为接收间隔。用户确认电脑上听到大厅声音且正常。结束后游戏在前台，助手投射、服务和转发均已清理。结果仅适用于该应用本次场景。脱敏计数保存在本地 `desktop/target/aud01-app1/first.json`。原始音频没有落盘。

复跑时用 `build.py --app-audio` 生成指定应用版，使用新目录。当前 Windows 测试版按 SHA-256 锁定配套 APK。新签名 APK 必须同步更新 Windows 端摘要并重建。只在用户已确认的目标应用位于前台、电脑有可用输出时运行以下限时验证，授权在手机端完成。

```bash
python -I -B desktop/audio_probe/application.py --adb "$ADB" --transport "$USB_TRANSPORT" --apk "$D/TouchWeave-AppAudio.apk" --target "$TARGET_PACKAGE" --out "$D/app.json"
```

## 两条自检路径

- `GEN1` 只运行 `Signal` 生成器。它将三个短提示音以 48 kHz 双声道 16 位小端 PCM 经 ADB 独立转发送到 Windows。无权限请求、录音、界面切换或手机播放。主机固定校验生成器摘要。它只验证传输。
- `CAP1` 需要已安装且摘要与本地一致的 `TouchWeave-AudioCheck.apk`。从解锁的 Android 10 桌面启动显式测试页，用户点「开始音频自检」，亲自处理录音及投射授权。服务只匹配本应用 UID 和 GAME 用途，不读取屏幕，不使用麦克风，停止入口在自检页和前台通知。自检会在手机播放三段短音，第一段与第三段允许采集，第二段明确禁止。服务最长约 12 秒，拒绝后不重试。未验证其他应用的音频采集兼容性。

两条路径均需明确指定 USB 设备。独立随机命名的本地套接字只接受 ADB 的 shell 对端和匹配的会话标识。每块 20 ms，共 180 块。接收器检查来源、格式、序号、单调时间戳、双声道频率、脉冲时序与中间禁止段。CAP1 还检查三个 AudioTrack 均完成播放。消息中的时间是手机读取完成或发送时刻，不能用于推断实际扬声器延迟。仅保存汇总 JSON，不保存 PCM。`--play` 使用 Windows 默认输出，打开失败时不启动采集。省略时只验证传输和信号，不播放。

## 本地复跑

使用本地 Android 36 平台、Build Tools 36、JDK、Windows x64 和 Python 3.8+。`PLATFORM` 指向有 `android.jar` 的目录，`TOOLS` 指向包含 `aapt2`、`zipalign`、`lib/d8.jar` 和 `lib/apksigner.jar` 的目录。每次新建输出目录，生成一次性本地测试签名。重新签名的文件不可覆盖旧包。保留已安装版本对应的原始 APK 用于摘要比对。

```bash
D=desktop/target/aud01-next
ADB=desktop/target/m0-win64/adb.exe
python -I -B -X utf8 desktop/audio_probe/build.py --platform "$PLATFORM" --tools "$TOOLS" --out "$D"
python -I -B desktop/audio_probe/receiver.py --adb "$ADB" --transport "$USB_TRANSPORT" --generator "$D/generator.jar" --out "$D/generator.json"
```

只在用户同意、手机解锁且位于系统桌面时正常安装。若 USB 安装受限，用户可在手机文件管理器打开已校验的 APK。若系统仍拒绝安装，停止测试。不要关闭安装保护、自动同意授权或使用 root。安装后回到手机桌面，在电脑执行以下命令，90 秒内完成手机端确认。要验证输出，在电脑有可用音频设备时追加 `--play` 并换用新报告文件名。

```bash
python -I -B desktop/audio_probe/receiver.py --adb "$ADB" --transport "$USB_TRANSPORT" --apk "$D/TouchWeave-AudioCheck.apk" --out "$D/capture.json"
```

测试结束后点「停止并返回」。自检 APK 无常驻启动项，需要时从系统应用管理卸载。仅清理本次转发和临时生成器，保留原有投屏、系统设置与用户选择的安装状态。

## 本地验证记录

- 2026-12-27，Android 10 USB，GEN1 收到 180/180 块，691,200 字节。两个声道均检出 900、1500 和 1100 Hz，首末块到达间隔 3580.25 ms，最大相邻接收间隔 29.65 ms。已验证本次临时程序、文件、转发清理。仅代表 USB 传输。原始统计在忽略目录 `desktop/target/aud01-01/gen01.json`。
- 最终自检助手 `desktop/target/aud01-02/TouchWeave-AudioCheck.apk` 的签名验证通过，SHA-256 为 `60b0a43fb5775631645898494903b8a39d2ab788daf4a3b2842225993ba8fc83`。正常 USB 安装返回 `INSTALL_FAILED_USER_RESTRICTED`，已核对手机 Download 中的手动安装副本。
- 手动安装后，已核对安装包摘要并由用户授权。CAP1 真实自检源播放完成标记为 7，三段均已播完。收到 180/180 块，共 691,200 字节，双声道各频率全程峰值均为 1749.4、70.5、1749.4。全程峰值包含其他脉冲边缘，不能当作禁止段本身的峰值。禁止音频率低于判定阈值 262.4，中间 77 至 85 号块的时域绝对峰值也全部低于阈值。手机读取完成首末间隔 3585.40 ms，电脑到达首末间隔 3585.41 ms，最大相邻接收间隔 24.37 ms。投射、自检服务及 USB 转发均确认停止。统计见 `desktop/target/aud01-02/capture01.json`，同版生成器复跑见 `gen02.json`。未测撤销中断和第三方应用。
- 初次 RDP 检查 `waveOutGetNumDevs` 返回 0，`waveOutOpen` 返回 2。随后同会话出现 1 个可用输出，成功打开默认设备。再次由用户授权，带 `--play` 运行 CAP1。收到 180/180 块，Windows 逐块报告 `WHDR_DONE` 180/180，双声道允许段检出，禁止段通过。手机首末读取间隔 3584.31 ms，电脑首末到达间隔 3584.71 ms，最大相邻接收间隔 31.72 ms。两组跨度之差不能代表单向时延。第二次结束后无活动自检投射或服务，无遗留转发。统计见 `desktop/target/aud01-02/play01.json`。需人工确认物理出声，仍未验证目标游戏、连续长时同步及撤权中断。
- 接收器离线 8 项通过，含静音、错源、漏音、截断、错误格式、乱序和播放未完成。桌面 Python 合计 166 项通过。
