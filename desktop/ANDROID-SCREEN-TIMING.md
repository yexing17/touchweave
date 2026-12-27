# Android 真实屏幕采集与合成计时

2026-12-27 · #36 / T61A、T67 的分段诊断 · Android 10、USB、无 Windows 前台、无外接测量设备

## 结论

本机 Chrome 自有测试页持续移动边缘纹理时，同一次变色从浏览器绘制时间戳到电脑收齐视频包的中位耗时，比静止背景增加 **32.53～35.18 ms**。四对相邻对照均复现，约两个 60 Hz 刷新周期。在编码出队时已经能观察到 **32.52～34.86 ms** 的增量。写包开始到主机收齐的中位数只变化 −0.11～+0.19 ms。

独立的系统追踪支持把本机这条视频路径的 PTS 用作镜像缓冲区入队附近的时间标记。追踪中，输出目标画面的那一轮系统刷新，从 `handlePageFlip` 开始到镜像入队的中位耗时约 3.32～3.82 ms。运动组新增的两个刷新周期主要出现在这轮处理开始之前。**现有记录还分不开浏览器内部绘制与交帧等待、应用提交后等待系统选取画面的时间**。也没有观察两块屏幕各自首次点亮同一画面的时刻。

本轮保留原来运行的 8 Mbps 投屏。所有新实验都处于并发投屏条件。只使用自有页面，不运行游戏、不接管键鼠。不能把这批数值当作游戏实际延迟、输入响应、单会话基线、手机显示到电脑显示的时间差或 Windows 的呈现收益。保留原默认配置。

## 实验设置

- 历史复放使用 `usb_timing.py` 重新读取三轮原生采集目录 `res-2400-a/b/c`。每轮静态和运动各 40 个事件。以超过三个 60 Hz 周期作为复现信号，三次运动中位数为 74.73、76.29、57.43 ms，静态为 46.99、45.58、45.15 ms。该信号仅用于重现等待，未定义产品等级。
- 独立测试页每 240 ms 翻转背景一次，叠加 17 位事件编号、固定前导和低四位反码。每轮从 0 开始，只使用对应编号首次出现的视频包。用编号区分同色的多次变色。静止和保持帧仍有输入视频包，不能把重复编号计作新增事件。没有把每一个浏览器渲染帧都编号。
- 真实屏幕诊断构建基于固定版本的官方 scrcpy 4.0 `ScreenCapture`、`SurfaceEncoder` 和 `Streamer`。本机实测使用 SurfaceControl、直接输出到编码输入 Surface，无额外 OpenGL 中转，拒绝降尺寸、旋转、重建和滤镜。诊断显示设为非安全显示，排除受保护内容。H.264、2400×1080、24 Mbps 上限、最高 60 FPS。实际编码器 `OMX.qcom.video.encoder.avc`，未启用厂商低延迟参数。首批八轮按收到的视频包字节数和时间计得 0.64～2.96 Mbps。
- 页面样式写入后取下次 `requestAnimationFrame` 的时间戳和回调开始时间。rAF 时间戳是浏览器动画时基，早于实际呈现，不能充当输入、应用提交或手机显示时刻。设备记录视频 PTS、编码出队返回、写包前后和包长，主机记录接收块返回时刻。视频仅暂存于内存，离线读取编号并核对视频包数量、顺序、时间戳与长度。离线解码耗时不计入到包延迟。
- 测量前后分别对浏览器与电脑做 40 轮、对 Android 单调时钟与电脑做 64 轮四时间戳校准。见 [软件校时规则](USB-SOFTWARE.md)。设备与页面之间采用两条校时界相加，保守估计模型内误差。表中每项在每轮内对逐事件差值独立计算，未相加分位数或平均 P95。每组按 ABBA、BAAB 交错，比较 00 与 01、03 与 02、05 与 04、06 与 07。每次重启独立采集进程并核验保留的另一投屏会话。

## 正式对照一　静止背景与持续移动背景

八轮均为 40/40，静态指背景纹理静止，编号和底色仍在更新。每列单位 ms，除最后一列外均为 P50。最后一列顺序为 P50 / P95 / 最大值。用于统计的起点均为 rAF 或表头标明的时刻。

| 轮次 | rAF 至 PTS | PTS 至编码出队 | rAF 至编码出队 | 写包开始至收齐 | rAF 至收齐 |
|---|---:|---:|---:|---:|---|
| 00 静态 | 27.95 | 14.37 | 42.41 | 1.41 | 44.44 / 57.43 / 67.35 |
| 01 背景移动 | 61.01 | 14.50 | 75.61 | 1.35 | 76.97 / 82.77 / 94.08 |
| 02 背景移动 | 61.66 | 14.51 | 76.38 | 1.51 | 78.62 / 94.98 / 107.99 |
| 03 静态 | 26.79 | 14.53 | 41.62 | 1.32 | 43.44 / 58.00 / 58.84 |
| 04 背景移动 | 60.75 | 13.86 | 73.70 | 1.17 | 75.55 / 81.32 / 95.11 |
| 05 静态 | 27.46 | 14.19 | 41.18 | 1.29 | 42.72 / 50.12 / 62.77 |
| 06 静态 | 27.57 | 14.32 | 41.67 | 1.39 | 43.05 / 55.81 / 59.09 |
| 07 背景移动 | 61.15 | 15.61 | 76.53 | 1.38 | 78.23 / 84.86 / 94.48 |

四对 rAF 至 PTS 的增量为 +33.06、+34.87、+33.29、+33.58 ms，相应的两轮合计校时界约为 5.79、5.06、6.00、5.08 ms。PTS 至出队仅变化 −0.33～+1.29 ms。其中还包括编码输入等待和出队调度。rAF 时间戳到回调实际开始的各轮中位数为 1.25～1.55 ms。该组未独立计数边缘像素变化，第二组和系统追踪组加了该检查。

## 正式对照二　改变浏览器的移动方式

在同一页面和同一投屏设置下，保持纹理、显示区、速度与变色频率，比较 CSS `background-position` 移动背景与 `transform` 平移加宽的图层。平移组将纹理向外扩展一个完整重复周期以避免露底。每个事件保持期间都检查视频左侧纹理的亮度变化，两种方式各 160/160 个事件检测到移动。该检查仅验证持续运动，未作像素级画质认证。

| 轮次 | rAF 至 PTS P50 | PTS 至编码出队 P50 | rAF 至收齐 P50 / P95 / 最大值（ms） |
|---|---:|---:|---|
| 00 背景移动 | 59.01 | 13.45 | 74.64 / 85.71 / 90.74 |
| 01 图层平移 | 42.97 | 16.03 | 65.10 / 93.15 / 99.06 |
| 02 图层平移 | 45.58 | 13.22 | 60.96 / 80.15 / 81.81 |
| 03 背景移动 | 59.44 | 14.66 | 75.86 / 84.98 / 95.78 |
| 04 图层平移 | 44.72 | 14.53 | 61.51 / 94.69 / 99.11 |
| 05 背景移动 | 58.85 | 13.66 | 73.95 / 86.33 / 93.95 |
| 06 背景移动 | 58.90 | 13.40 | 74.91 / 85.78 / 95.22 |
| 07 图层平移 | 42.11 | 12.91 | 58.06 / 81.58 / 89.88 |

图层平移组到包 P50 降低 9.54、14.89、12.44、16.86 ms。两对 P95 分别增加 7.43 和 8.37 ms。说明页面更新方式会影响观测结果，长尾收益不稳定。这是测试源的变化，没有修改被投屏应用或正式客户端。

## 独立机制验证　系统图形追踪

用内置 `atrace` 只取 `gfx` 事件，在每组 40 次变色中采约 5 秒。系统图形追踪会改变负载，背景移动这一轮全程到包 P50 为 91.53 ms，高于无追踪对照。以下只检验时序关系，不计入前面两组。每组仅 21 个变色事件处于追踪内。

1. 核对时钟为 `boot`。在每次采集前后各用 80 组 `System.nanoTime()` 夹住 `SystemClock.elapsedRealtimeNanos()`，取偏移区间交集。三次半宽为 0.13～0.208 微秒。图形记录本身为整微秒精度。图形缓冲写入数、保留数和实际记录行数须相等。
2. 仅在 SurfaceFlinger 主线程中解析 `handleMessageRefresh → doComposition → queueBuffer` 的实际调用区间。要求该轮存在先行的 `handlePageFlip` 和锁存调用。不得把任意图层的首个锁存时间当作 Chrome 提交时间。
3. PTS 经时钟校准后必须落在唯一入队调用内，且距入口不超过 50 微秒，另计时钟界及一微秒量化余量。多候选、同一区间被重复使用、时间倒退或无匹配都拒绝。此关联阈值根据短测分布设定，用于本机机制核验。两个投屏共用系统合成，筛选后相邻入队入口最小间隔为 1,740 微秒。把视频时钟分别错开 ±1,000 微秒，三组均为零匹配。
4. 追踪窗口按首个合格入队入口到末个合格入队返回定义。在窗内的 859 个视频包中，858 个满足条件。静态组有一个视频包不满足条件且不涉及首个变色包。63 次变色均由可见编号、对应包和本轮唯一入队区间关联。系统未记录可直接读取的投屏会话 ID，这一关联依据时间区间与错位对照。

| 场景 | 窗内包匹配 | PTS 减入队入口 P50（微秒） | rAF 至对应周期 handlePageFlip（ms） | handlePageFlip 至入队（ms） | 目标 doComposition 入口至入队（ms） | 入队至编码出队（ms） |
|---|---|---:|---:|---:|---:|---:|
| 静态 | 281/282 | 5.00 | 22.32 | 3.82 | 2.48 | 12.64 |
| 背景移动 | 292/292 | 7.00 | 72.48 | 3.49 | 2.45 | 13.65 |
| 图层平移 | 285/285 | 4.97 | 38.87 | 3.32 | 2.32 | 12.12 |

表中最后四项为配对变色事件的中位数。`handlePageFlip` 是本轮系统开始检查可用图层缓冲的标记，无法确定同一内容在更早周期是否已经提交、被跳过或仍在排队。`TX - ChromeChildSurface` 计数也没有变色编号。故不能把 rAF 到 `handlePageFlip` 全算在某一方，更不能把此时刻当作手机发光时间。

## 如何复跑

构建工具链和官方 v4.0 源码校验沿用 [合成源实验](USB-SOFTWARE.md)。在仓库根目录运行。仅适用于本次已解锁的 Android 10 设备、原生竖屏 1080×2400、Chrome 和可识别的系统桌面。`USB_TRANSPORT` 是手选的唯一 USB 传输号。默认拒绝已有投屏，只有明确允许共存且单列结果时才加 `--allow-concurrent`。本轮保留已有会话，所有正式测量都使用该选项。

```bash
python -B -I desktop/usb_probe/build.py --screen --src "$SCRCPY_SOURCE/server/src/main" --platform "$ANDROID_HOME/platforms/android-36" --tools "$ANDROID_HOME/build-tools/36.0.0" --out desktop/target/screen-build
python -B -I desktop/usb_screen_probe.py --adb desktop/target/m0-win64/adb.exe --transport "$USB_TRANSPORT" --probe desktop/target/screen-build/screen-probe.jar --scene series --out desktop/target/screen-series
python -B -I desktop/usb_screen_probe.py --adb desktop/target/m0-win64/adb.exe --transport "$USB_TRANSPORT" --probe desktop/target/screen-build/screen-probe.jar --scene animation --out desktop/target/screen-animation
python -B -I desktop/usb_screen_report.py desktop/target/screen-series/*.trace.json desktop/target/screen-animation/*.trace.json --out desktop/target/screen-results.json
```

`pilot` 为 12 次事件的短测，`static`、`motion`、`transform` 各跑单轮。采集时启动仅限本机的短时回环页面，经独立 USB 反向转发在手机上打开。预备阶段在前台自有页中央点按一次请求横屏。测量期间无触摸，未启动控制通道。页面失焦、不可见或心跳超时停止接收，未通过末尾前台检查的轮次丢弃。停止采集后只在测试页仍活动时返回原启动器。Chrome 可能保留已结束的本机测试标签页。不会清空浏览记录或其他应用数据。

本机原始数据在被忽略的 `desktop/target/` 下。`screen36-abba03/` 与 `screen36-animation01/` 为两组正式测量，`screen36-plain-final.json` 为无追踪复算。`screen36-gfx03/` 保存本次独立追踪的私有原始证据。`--gfx` 需要同名前缀的解压后 `.ftrace`、时钟类型 `.clock` 与包含两次偏移界 `boot` 的 `.trace.json`，只在本机分析。原始系统追踪可能包含其他图层和进程信息，不应上传。常规运行不启用系统追踪。

```bash
python -B -I desktop/usb_screen_report.py --gfx desktop/target/screen36-gfx03/*.trace.json --out desktop/target/screen-gfx-replay.json
python -B -I -m unittest discover -s desktop/tests -p 'test_usb_screen_probe.py'
```

## 失败与保护检查

- 旧 `--latency` 图层记录在测试期间没有持续更新，排除。临时原生测试包正常安装请求被设备以 `INSTALL_FAILED_USER_RESTRICTED` 拒绝，未安装、未更改权限。浏览器外观引导遮挡期间未采集。等待窗口焦点稳定后才开始测试。
- 早期跨轮测试 `screen36-static-motion/` 和 `screen36-abba02/` 排除。旧结束标记曾使后续轮在新配置包到达时提前结束，现要求本轮已读取实际视频包、本轮测试页已开始并结束。已做失败复现、回归和两组完整重测。
- Perfetto 返回 133 且未产生可用文件。首轮未压缩的系统追踪不完整，不参与结果。后续用 `atrace -t 5 -b 8192 -z gfx` 短时采集，去掉输出通道对换行的转换后，三份压缩流均通过解压校验和逐行核对。采集前确认系统追踪未开启且缓冲为空，结束后恢复原 `local` 时钟和 1408 KB 缓冲，追踪标志为零。
- 新探针 SHA-256 为 `5378a5e45cb2f0e46ea03442b896f2bd99a722fea5ddcc783eff219fee28c886`，复编结果一致。合成源探针重新构建摘要保持不变，正式版服务校验未动。程序退出后复核了手机前台、插电常亮、既有服务与转发，未发现本轮临时进程、文件或转发残留。

## 参考实现

[Android 10 系统刷新](https://android.googlesource.com/platform/frameworks/native/+/android-10.0.0_r1/services/surfaceflinger/SurfaceFlinger.cpp) · [虚拟显示入队](https://android.googlesource.com/platform/frameworks/native/+/android-10.0.0_r1/services/surfaceflinger/DisplayHardware/VirtualDisplaySurface.cpp) · [Surface 时间戳](https://android.googlesource.com/platform/frameworks/native/+/android-10.0.0_r1/libs/gui/Surface.cpp) · [图层事务计数](https://android.googlesource.com/platform/frameworks/native/+/android-10.0.0_r1/services/surfaceflinger/Layer.cpp) · [scrcpy 屏幕采集路径](https://github.com/Genymobile/scrcpy/blob/v4.0/server/src/main/java/com/genymobile/scrcpy/video/ScreenCapture.java) · [浏览器绘制时间戳](https://developer.mozilla.org/en-US/docs/Web/API/Window/requestAnimationFrame)
