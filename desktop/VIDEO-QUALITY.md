# M0 视频码率与投屏分辨率选择（PERF-04 辅助入口）

2026-12-27 · 分支 `ticket/6-resolution`（基线 `23a63e0`；码率选项来自 `ticket/6-quality`）· 仅离线验证

**结论：设备选择页提供 H.264 8/16/24/32 Mbps 与独立投屏分辨率选项，按会话冻结并传给实际 scrcpy-server。USB 默认 24 Mbps、无线默认 8 Mbps 不变；分辨率默认「原生」不改变已有清晰度，可选「长边 ≤1600 低延迟」，仅在官方 server 启动参数追加 `max_size=1600`。未改视频调度、按键逻辑或离线演示路径，不判定 PERF-04/PERF-05 通过。**

## 码率默认取舍与证据边界

协调者提供的 POCO 真机单机预实验（2400×1080 高复杂度源）显示：8/24/32 Mbps 的移动细节区相对同帧截图 SSIM 约 0.71/0.93/0.95，码流缺号约 2.1/2.7/3.7%。因此码率默认保留 USB 24 Mbps、无线 8 Mbps。该数据仅为单机预实验，不是完整 T58/T59 验收证据；24 Mbps 是当前取舍，不据此判定 PERF-04 通过，也不宣称解决了动态模糊。8 Mbps 随时可选，便于回退和分码率对照。

## 投屏分辨率与延迟取舍

同条件 POCO 真机 USB 24 Mbps / H.264 / 最高 60 FPS 短测，唯一变量为 scrcpy-server `max_size`（2400 原生 → 1600 → 2400），手机 rAF 到 PC 收包末字节 P50 如下（记录在本地未入库的 `desktop/target/latency-20261227-011531/res-*/summary.txt`）：

| 轮次 | `max_size` | 解析视频尺寸 | 动态内容 | 静态内容 |
|---|---:|---|---:|---:|
| res-2400-a | 2400 | 2400×1080 | 74.73 ms | 46.99 ms |
| res-1600 | 1600 | 1600×720 | 53.89 ms | 39.94 ms |
| res-2400-b | 2400 | 2400×1080 | 76.29 ms | 45.58 ms |

该短测只覆盖单台 USB 真机、每组 40 次翻转、内存内收包时间戳，不代表桌面解码/呈现延迟、30 分钟稳定性或 T58/T59 达标。取舍：长边 ≤1600 可降低这一段链路的延迟，但动态画面的小字与细节会变软；默认保持原生，随时可恢复。分辨率只通过官方 scrcpy-server 的会话参数生效，不修改手机系统分辨率、DPI 或其他硬件设置。

## 界面与行为

- 正常设备选择页在设备列表上方显示默认收起的紧凑「视频码率与投屏分辨率」区域；收起时显示 `H.264 · 最高 60 FPS` 与当前选择（USB/无线 Mbps 与分辨率），点击展开。
- 展开后 USB 与无线各自独立选择 8/16/24/32 Mbps，选项按钮名称带连接方式与码率（例如 `USB 24 Mbps（推荐）`、`无线 8 Mbps（默认）`），方便 UIA 定位；并有独立的「投屏分辨率」行：`原生（默认）` 与 `长边 ≤1600 低延迟`。
- 注明「原生保持设备原分辨率，不改变已有清晰度；长边 ≤1600 可降低延迟，但小字会变软。分辨率更改后需重选设备生效，当前会话保持启动时的分辨率。」码率注明「8 Mbps 随时可选，卡顿可改回；更改后需重选设备生效，当前会话保持启动时的码率」。
- 「恢复默认」同时恢复 USB 24 Mbps、无线 8 Mbps 和分辨率原生；按钮悬停与默认说明同步显示上述默认值。设备卡片显示将使用的连接方式、`H.264 · 最高 60 FPS` 与码率。
- 仅离线模式隐藏该区域；离线演示、键位/输入和多设备列表逻辑不变。无窗口 egui 布局检查覆盖 720×470 与 1110×680 下两种分辨率的收起状态和 720×470 展开状态，收起时首屏仍能完整看到设备选择按钮与离线演示入口，展开无横向溢出。

## 传给 scrcpy-server 的参数

| 码率选项 | `video_bit_rate` |
|---|---|
| 8 Mbps（无线默认，USB 可随时回退） | `8000000` |
| 16 Mbps | `16000000` |
| 24 Mbps（USB 默认/推荐） | `24000000` |
| 32 Mbps | `32000000` |

| 投屏分辨率 | 启动参数 |
|---|---|
| 原生（默认） | 不追加 `max_size`（官方 server 默认 `max_size=0`，原启动行不变） |
| 长边 ≤1600 低延迟 | 追加恰一个 `max_size=1600` |

`video_codec=h264` 与 `max_fps=60` 保持不变；分辨率仅使用官方 scrcpy-server 会话参数，不调用 `wm size`、`settings` 或 `setprop`。未改视频接收、解码、呈现调度或按键逻辑；触摸坐标仍按原有归一化位置映射到实际视频帧尺寸，控制消息的 `size` 字段写实际视频帧尺寸。`Tunnel::open_with_video` 接收码率与分辨率，既有 `Tunnel::open_with_bitrate` / `Tunnel::open` 保留并默认原生。

## 诊断 CLI（可选入口）

`--cli <session> status` 的 `data.max_size` 报告当前会话分辨率档（原生 `0`、低延迟 `1600`；无活动会话为 `null`）。`--cli <session> select <transport-id> [--max-size 0|1600]` 可显式指定本次会话分辨率；不传时沿用 GUI 当前选择，显式参数不改写 GUI 选择。

## 离线验证

```text
cargo test -j 4 --locked --manifest-path desktop/Cargo.toml -- --include-ignored
cargo clippy --locked --manifest-path desktop/Cargo.toml --all-targets -- -D warnings
cargo fmt --manifest-path desktop/Cargo.toml -- --check
python -I -m unittest discover -s desktop/tests -p "test_*.py"
node desktop/fixtures/m0-touch-test.test.mjs
node desktop/fixtures/motion.test.mjs
node desktop/fixtures/motion.browser.test.mjs
```

- `adb::tests::fake_adb_receives_max_size_1600_and_native_omits_it`：假 ADB 依次以「长边 ≤1600 → 原生」开启会话，核对低延迟启动行恰含一个 `max_size=1600`，原生完全省略 `max_size`；`video_codec=h264`、`max_fps=60`、`video_bit_rate=24000000` 均不变，且调用记录无 `wm`/`settings`/`setprop`/`surfaceflinger`。
- `adb::tests::fake_adb_receives_h264_60fps_and_selected_video_bitrate`：假 ADB 核对四档码率启动行。
- `main::resolution_defaults_to_native_and_labels_and_reset_are_explicit`、`main::video_bitrate_defaults_and_follows_device_transport`：覆盖默认原生、按钮名称、`0/1600` 映射与恢复默认同时复位分辨率及两档码率。
- `main::same_layout_normalizes_to_actual_video_frame_and_wire_control_packet`：同一归一化键位在 2400×1080 与 1600×720 下映射到同一相对位置，控制包 `size` 字段严格写实际视频帧尺寸。
- `main::quality_panel_stays_compact_and_device_selection_remains_visible`：无窗口 egui 检查 720×470 与 1110×680 下收起的当前选择与设备选择按钮/离线入口，展开无横向溢出。
- `diag_cli::select_explicit_max_size_applies_only_to_that_session_and_status_reports_native_zero`：核对 `status.data.max_size`（原生 `0`、无会话 `null`）与 `select ... --max-size 1600` 仅作用于本次会话。
- 未连接或操作真实手机、真实 ADB、前台 GUI/交互窗口或测量分支；夹具与测试 DLL 仅从工作区 `desktop/target/` 本地暂存读取，未入库。

## 边界

本变更仅验证选项选择、按会话冻结及启动参数传递。1600 档的实测仅支持上述单机 USB 短链路收包延迟取舍，未覆盖桌面实际呈现延迟、画质 SSIM/可读率、无线、长时间运行与软解/硬解/降档；真实 8/16/24/32 Mbps 动态清晰度与帧稳定性、官方 scrcpy 对照及软解/硬解仍属 T58/T59 真机待测项，不构成验收通过结论。
