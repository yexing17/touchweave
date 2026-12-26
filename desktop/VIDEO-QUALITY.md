# M0 视频码率选择（PERF-04 辅助入口）

2026-12-27 · 分支 `ticket/6-quality`（基线 `2d1898d`）· 仅离线验证

**结论：在 M0 设备选择页提供 H.264 8/16/24/32 Mbps 选项，按会话冻结并传给实际 scrcpy-server。默认仍为 8 Mbps；不更改视频调度、输入或离线演示路径，不预设动态模糊根因，不判定 PERF-04/PERF-05 通过。**

## 界面与行为

- 正常设备选择页在设备列表上方显示「视频码率」卡片，标注固定 `H.264 · 60 fps`。
- USB 与无线各自独立选择 `8 Mbps（默认）`、`16 Mbps`、`24 Mbps`、`32 Mbps`，初始均为 8 Mbps。
- 点击「选择并投屏」时按该设备连接方式读取已有选择，并冻结到本次会话；更改选项不会改动已启动会话，界面注明「更改后需重选设备生效，当前会话保持启动时的码率」。
- 「恢复默认 8 Mbps」按钮和 8 Mbps 选项均可用于回退；设备卡片显示该设备将使用的连接方式、H.264 60 fps 与码率。
- 仅离线模式隐藏该卡片；离线演示、键位/输入和多设备列表逻辑不变。本轮默认值仍为 8 Mbps，待真机数据后再决定是否调整默认。

## 传给 scrcpy-server 的参数

| 选项 | `video_bit_rate` |
|---|---|
| 8 Mbps（默认） | `8000000` |
| 16 Mbps | `16000000` |
| 24 Mbps | `24000000` |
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

- 新增 `adb::tests::fake_adb_receives_h264_60fps_and_selected_video_bitrate`：用 `rustc` 编译现有 `desktop/tests/fixtures/fake_adb.rs`，实际运行假 ADB 启动链路并依次传入四档码率，从 `state/invocations.log` 核对 scrcpy-server 启动行恰含一个对应 `video_bit_rate=<bps>`，且包含 `video_codec=h264`、`max_fps=60`。
- 结果：Rust 测试 79 项通过（debug 与 release 均含原 `--include-ignored` 回环用例）；clippy 无问题（debug 与 release `--all-targets`）；格式检查通过；Python 53 项通过；三组 Node 夹具测试通过。
- 未连接或操作真实手机、真实 ADB 或前台 GUI/交互窗口；夹具在 `desktop/target/m0-win64` 本地暂存，未入库。

## 边界

本变更仅验证选项选择、按会话冻结及启动参数传递。真实 8/16/24/32 Mbps 动态清晰度与帧稳定性、USB/无线差异、官方 scrcpy 对照、30 分钟连续运行及软解/硬解/降档仍属 T58/T59 真机待测项；不宣称已解决用户反馈的动态严重模糊或掉帧。
