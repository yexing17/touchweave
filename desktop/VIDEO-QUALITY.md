# M0 视频码率选择（PERF-04 辅助入口）

2026-12-27 · 分支 `ticket/6-quality`（基线 `432e1bb`）· 仅离线验证

**结论：设备选择页提供 H.264 8/16/24/32 Mbps 选项，按会话冻结并传给实际 scrcpy-server。当前把 USB 默认设为 24 Mbps，无线默认保留 8 Mbps；8 Mbps 始终可选作回退与对照。未改视频调度、输入或离线演示路径，不判定 PERF-04/PERF-05 通过。**

## 当前默认取舍与证据边界

协调者提供的 POCO 真机单机预实验（2400×1080 高复杂度源）显示：8/24/32 Mbps 的移动细节区相对同帧截图 SSIM 约 0.71/0.93/0.95，码流缺号约 2.1/2.7/3.7%。因此本轮将 USB 默认码率设为 24 Mbps，无线默认保留 8 Mbps。

该数据仅为单机预实验，不是完整 T58/T59 验收证据；24 Mbps 是当前取舍，不据此判定 PERF-04 通过，也不宣称解决了动态模糊。8 Mbps 随时可选，便于回退和分码率对照。

## 界面与行为

- 正常设备选择页在设备列表上方显示默认收起的紧凑「视频码率」区域；标题显示 `H.264 · 最高 60 FPS`、`USB 推荐 24 Mbps · 无线默认 8 Mbps` 和当前选择，点击「视频码率」展开。
- 展开后 USB 与无线各自独立选择 8/16/24/32 Mbps，选项按钮名称带连接方式与码率（例如 `USB 24 Mbps（推荐）`、`无线 8 Mbps（默认）`），方便 UIA 定位；注明「8 Mbps 随时可选，卡顿可改回；更改后需重选设备生效，当前会话保持启动时的码率」。
- 「恢复默认」把 USB 恢复为 24 Mbps、无线恢复为 8 Mbps；设备卡片显示将使用的连接方式、`H.264 · 最高 60 FPS` 与码率。
- 仅离线模式隐藏该区域；离线演示、键位/输入和多设备列表逻辑不变。无窗口 egui 布局检查覆盖 720×470 与 1110×680，默认收起时首屏仍能完整看到设备选择按钮与离线演示入口。
- USB 识别不依赖 Windows 可能缺失的 `usb:` 字段：有 `usb:` 字段时优先采用，否则按序列号区分 USB 与 `IP:port` / `_adb-tls-connect` 无线设备。

## 传给 scrcpy-server 的参数

| 选项 | `video_bit_rate` |
|---|---|
| 8 Mbps（无线默认，USB 可随时回退） | `8000000` |
| 16 Mbps | `16000000` |
| 24 Mbps（USB 默认/推荐） | `24000000` |
| 32 Mbps | `32000000` |

`video_codec=h264` 与 `max_fps=60` 保持不变；未改视频接收、解码、呈现调度或输入路径。`Tunnel::open_with_bitrate` 接收选定的 `VideoBitrate`，既有测试入口 `Tunnel::open` 保留并委托给 8 Mbps。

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

- `adb::tests::fake_adb_receives_h264_60fps_and_selected_video_bitrate`：用 `rustc` 编译现有 `desktop/tests/fixtures/fake_adb.rs`，实际运行假 ADB 启动链路并依次传入四档码率，从 `state/invocations.log` 核对 scrcpy-server 启动行恰含一个对应 `video_bit_rate=<bps>`，且包含 `video_codec=h264`、`max_fps=60`。
- `adb::tests::usb_detection_does_not_require_windows_missing_usb_field`：覆盖无 `usb:` 字段的 Windows USB 行、含 `usb:` 字段行、`IP:port` 与 `_adb-tls-connect` 无线行。
- `main::video_bitrate_defaults_and_follows_device_transport`：覆盖 USB 24 Mbps / 无线 8 Mbps 默认、USB 手选 8 Mbps、按钮名称与恢复默认。
- `main::quality_panel_stays_compact_and_device_selection_remains_visible`：无窗口 egui 检查 720×470 和 1110×680 下收起卡片不遮挡选机与离线入口，展开无横向溢出。
- 结果：Rust 测试 82 项通过（debug 与 release 均含 `--include-ignored` 回环用例）；clippy 无问题（debug 与 release `--all-targets`）；`cargo fmt --check` 通过；Python 53 项通过；三组 Node 夹具测试通过。
- 未连接或操作真实手机、真实 ADB、前台 GUI/交互窗口或测量分支；夹具在 `desktop/target/m0-win64` 本地暂存，未入库。

## 边界

本变更仅验证选项选择、按会话冻结及启动参数传递。真实 8/16/24/32 Mbps 动态清晰度与帧稳定性、USB/无线差异、官方 scrcpy 对照、30 分钟连续运行及软解/硬解/降档仍属 T58/T59 真机待测项；预实验数据来自协调者单机测试，不替代完整验收。
