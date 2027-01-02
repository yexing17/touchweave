# #36 Windows 低延迟真机测试包

## AUD-02 · USB 应用声音集成测试版

本地包 `bin/TouchWeave-Audio-21b95f26e22d-Win64.exe`，14,258,688 字节，SHA-256 为 `095b787ce745f25227162209ab312f08e440977baf64d4d99b4485df9520ce2c`。配套 `bin/TouchWeave-AppAudio-7d4be867.apk`，摘要 `7d4be86728df5c2052e882763f152462f1c6f4909bf4c07876655e4b7592c3ec`。两个文件均为本地实验版本。APK 使用一次性本地测试签名。PC 只检查已安装的 APK，无安装、授权或卸载自动化。

[操作说明](TEST-BUILD.txt) · [Android 10 采集边界和单应用验证](../audio_probe/README.md)。USB 手选设备后在只读预览里点击「电脑播放手机声音」。等待授权期间禁止接管，等待可取消。每次最多播放 30 分钟。仅支持 Android 10 主用户下拥有独立 UID 的一个应用。已授权范围跟随选定的应用，即使用户暂时切到其他前台也不会改为采集其他应用。停止采集请关闭音频或从手机通知停止。静音仅控制电脑播放器。音量初始 70%，每次调整 10%。

应用侧授权页可能改变画面方向。同一设备同一次会话内的旋转保留应用音频，输入和画面仍执行原来的失效处理。切换视频会话、返回设备、视频错误、退出会取消音频。独立线程检查 ADB 目标、APK 摘要、前台包名、返回 UID、帧序和时间。Windows 使用 WinMM 默认输出，PCM 块长 20 ms，最多 9 个未确认块，满时跳过当前块，静音时立即清空待播放声音。没有为了音频阻塞视频。切换系统输出后可关闭并重新开启。当前尚未验证热切换、弱网和长时漂移。

初版窗口回归曾超时，等待已改为 180 秒。中间版 `3d500f82c5e2` 能独立关闭声音但约 6 秒出现 23 次队列重置（包含一次静音）。对相同 RDP 输出发送无声 PCM，4 块就清空的两轮只完成 242/250 和 246/250 块。12 块上限两轮完成 250/250，通常尚有 6 块未回执。最终版移除因回执积压而整队重置的逻辑。回执数不能推出真实音画延迟。

最终包普通和离线模式切换、冻结恢复与缓存 11/11 通过。首次普通模式回归因窗口失焦中止，恢复后单独复跑通过。Rust 强制重编主测试 96 项，其他套件 34、2、22、13 项通过（含复用 ADB 模块时重复执行的音频测试）。严格 Clippy 和 Python 171 项通过。真机主动授权后执行 `verify_modes.ps1 -Exe "$EXE" -AudioUsb "$USB_TRANSPORT" -AudioTest Revoke`，只读画面持续更新，70% → 60% → 静音 → 恢复 → 70%，采样时 305 块已完成、0 块积压丢弃。手机端停止后投屏仍在。退出本轮后无助手投射、服务或转发。首次 Back 验证因手机不在目标应用前台未启动。回到游戏后的一轮在取消静音按钮中断，正常退出时确认无残留。将已单独通过的音量检查从 Back 用例分离，再跑 `-AudioTest Back`。在 207 块完成、0 块积压丢弃时直接返回设备页，通过。测试脚本仅点击客户端窗口，不触摸游戏，不保存音频或画面。

## AUD-00 · 上一版默认配置

`0.1.0-exp36.1` 单文件 `bin/TouchWeave-LowLatency-7412a76991f3-Win64.exe`，14,241,792 字节，SHA-256 为 `feb83efcdb4da20463e88c5a31a7e0153d3cd2a026a52fc502607fb7df752cf5`。普通双击默认「低延迟 · Vulkan」Immediate，USB 默认 24 Mbps、原生尺寸、H.264、最高 60 FPS。稳定模式仍可用 `--mode stable` 启动。音频自检见 [AUD-01](../audio_probe/README.md)，独立运行，不在 EXE 内。

已用实际单文件验证普通启动和离线诊断启动，均按低延迟 → 稳定 → DX12 → 低延迟完成切换。离线四轮冻结、恢复、全屏、试键和停止通过，最后一轮最小化后未自动接管。包内资源与解包缓存 11/11 一致，生成源码 Rust 测试 155 项和严格 Clippy 通过。新包真机 USB 在活动 RDP 上验证四轮，均为手选只读预览、原生 2400×1080、24 Mbps。未传 `--mode` 时实际后端 Vulkan，请求 Immediate，解码 416 帧、独立绘制 411 帧。显式 stable、immediate、late 三组均符合设置。结果在 `desktop/target/live-aud00-01/usb/`，下方表格属于旧包。

## 历史构建与共用架构

本机测试构建 `0.1.0-exp36`，包名中的 `e70858e99a97` 是客户端、演示素材、启动器模板和说明文件组合摘要的前 12 位。不是 Git 提交号。单文件输出 `bin/TouchWeave-LowLatency-e70858e99a97-Win64.exe`，14,241,792 字节，SHA-256 为 `8c0e2f707f1af760126708053ec15c3f92c4b373e64eed30091ef147bc2b7e61`。本地自测，不对外发布。

旧包普通双击默认 Vulkan 自动同步。当前版本用法见 [测试版说明](TEST-BUILD.txt)。设备页可选低延迟 Vulkan Immediate 或 DX12 延后取帧。更换模式时回到设备页，等旧会话清理完成。重开图形窗口时共用已解除输入的 Windows 消息捕获对象，防止事件循环重用造成 Alt 钩子失联。后端初始化报错时尝试一次稳定模式，切换后仍需手动选机和主动接管。运行期间保留码率、分辨率以及上次选定目标的临时布局，重新选择其他目标会回到默认布局。未导入或迁移个人库，不持久保存测试校准。

`live_build.py` 仅在新目录生成实验源码和独立 Cargo 清单，核对缓存中的 egui-wgpu 0.31.1 源码摘要。DX12 先获取交换链图像，再由绘制回调从同一会话选择新帧。冻结、取消、代次和尺寸变化受检查。实际绘制的图像用于下一次诊断和冻结。Immediate 启动前查询当前 Surface 支持情况。未启用 `timing-probe`，没有人工等待、逐帧日志、诊断手机服务或屏幕计时测试页。稳定客户端、已有版本和 Cargo 原始依赖不变。

对照实验构建可选 `--lto`（`off/false`、`thin`、`fat/true`）、`--codegen-units`、`--opt-level`、`--variant-label`，或对应的 `TW_BUILD_LTO` / `TW_BUILD_CODEGEN_UNITS` / `TW_BUILD_OPT_LEVEL` / `TW_BUILD_VARIANT_LABEL` 环境变量；覆盖只写入生成的独立 `Cargo.toml` 的 `[profile.release]`，默认 `baseline` 与现有产物命名不变。非基线变体在 staging 写入 `build-variant.json`，`build.py` 据此（或 `--variant-label`）在默认输出名附加 `-<variant>` 并记录到 `build-info.json`。未实际执行变体编译对照。

## 本机复跑

依赖 Windows x64、.NET Framework 4.x 编译器、Rust、Python、上一轮已准备的完整 `desktop/target/m0-win64/` 资源、带 DX12 依赖的本地 Cargo 缓存与固定的 `bin/m0-tools/upstream/scrcpy-win64-v4.0.zip`。下面从工作区根目录运行，输出目录必须是新路径。

```bash
python -B -I desktop/windows/live_build.py --dep "$CARGO_HOME"/registry/src/*/egui-wgpu-0.31.1 --dest desktop/target/live-next --target desktop/target/shipping-cache
ID=$(python -I -c 'from pathlib import Path;import hashlib;print(hashlib.sha256(b"".join(Path(f).read_bytes() for f in ["desktop/target/live-next/stage/touchweave-m0.exe","desktop/target/live-next/stage/demo.twv","desktop/windows/Launcher.cs.in","desktop/windows/TEST-BUILD.txt"])).hexdigest()[:12])')
EXE="bin/TouchWeave-Audio-$ID-Win64.exe"
python -B -I -X utf8 desktop/windows/build.py --version-dir desktop/target/live-next/stage --sha "$ID" --readme desktop/windows/TEST-BUILD.txt --work-dir desktop/target/live-next/package --out "$EXE" --description 'TouchWeave USB Audio - Windows x64 private test' --app-version 0.1.0-aud02
powershell.exe -NoProfile -File desktop/windows/verify_modes.ps1 -Exe "$EXE"
powershell.exe -NoProfile -File desktop/windows/verify_modes.ps1 -Exe "$EXE" -Normal
python -B -I desktop/windows/verify_usb.py --exe "$EXE" --adb desktop/target/m0-win64/adb.exe --transport "$USB_TRANSPORT" --out desktop/target/live-next/usb
```

USB 复测需先选定一台已解锁的 Android 10 USB 设备，在系统桌面启动。沿用 [自有测试页和焦点约束](../ANDROID-SCREEN-TIMING.md)。若已有投屏需明确加 `--allow-concurrent`，本机保留原 8 Mbps 投屏并分开记录；测试页面进入横屏时点按一次，无应用接管或游戏操作。脚本通过已启用的诊断 CLI 明确选择指定传输号，不会在正常 GUI 中自动选机。不要同时运行其他占用前台的测试。

## 最终包验证

活动 32 Hz RDP，手选 USB，原生 2400×1080，H.264 请求 24 Mbps。三次分别从同一单文件启动，都经过未连接首页、只读预览、24 次编号变化、返回首页及关闭。解码与绘制数字为两次状态快照间的计数，不是独立物理显示帧率。

| 模式 | 实际后端 | 同步请求 | 解码帧 | 独立绘制帧 |
|---|---|---|---:|---:|
| 稳定 | Vulkan | AutoVsync | 423 | 230 |
| 低延迟 | Vulkan | Immediate | 417 | 417 |
| 延后取帧 | DX12 | AutoVsync | 426 | 226 |

本地真机记录在 `desktop/target/live36-05/usb/`。确认包内 11 个文件的哈希与版本目录一致，中文空格路径首次解包与二次加载均正常。原有四个包的校验值未改变。真机实验构建 Rust 155 项与严格 Clippy 通过，Python 158 项通过。早期因独立目录缺少 `key-combo-layout.tsv` 导致的三项测试失败已补齐夹具重新验收。物理同屏时差、真实游戏操控、撕裂以及不同显卡上的兼容性仍待验证。未启用高通实验参数，未更改正式默认值。
