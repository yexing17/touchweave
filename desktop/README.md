# TouchWeave M0 · 技术样机

仅限本地验证。保留旧客户端，使用独立目录。无需启动 Mask。示例画面与手机无关，使用示例验证不会向手机发事件。

## 如何试用

完整解压后运行 `touchweave-m0.exe`。点击「打开演示」可在不连接手机的情况下看测试视频。点「调整键位」冻结画面并拖动八个键帽，也可以在输入框测试中文。恢复直播后点击「开始试键」。按住 Q 和左方向，再按住空格并按右方向，观察按压高亮、当前按住列表和最后一条触摸。F12 或 Esc 停止，返回设备页结束视频。

正常启动会列出本机 ADB 已知的 USB 和无线设备，不自动打开设备。选择「选择并投屏」才部署官方手机端服务并建立连接，选择「确认布局并接管」后按键会真实发送到所选手机。首次建议在独立触摸测试界面操作。先核对键帽位置，避免在其他页面接管。断开或画面变化后检查触点状态。若只需要演示，使用 `--offline` 启动以跳过扫描。

M0 使用临时八点布局和固定 QWE、方向键、空格、R、Alt。W 仅显示状态。本轮不会导入、保存或修改原客户端的方案，返回设备页后临时位置清空。尚无无线配对向导、自动恢复个人标定或可发布的跨平台安装包。

## 本地诊断 CLI

默认关闭、无监听。显式开启与同一 GUI 通信（单文件，无需额外客户端）：

```text
touchweave-m0.exe --diagnostics <session-name> [--offline]
touchweave-m0.exe --cli <session-name> [--timeout-ms <ms>] devices|status|metrics|select <transport-id>|stop|back|capture|trace-start|trace-stop|close
```

离线演示时 `devices` 列出 `transport_id=demo`，用 `select demo` 进入只读预览。输出单行纯 ASCII JSON，退出码 0/2/3/4/5/6（成功/用法/超时/不可用/被拒绝/协议），默认超时 2000 ms。设备列表脱敏、选择只接受当前列表唯一在线目标、`capture` 仅显式写出已绘制帧到用户私有目录固定路径 `captures/current.ppm`、`trace` 为有界只读时间线。`status`/`metrics`/`trace` 还报告实际 GUI 实例（PID/启动标识）、请求值、后端/GPU 类别/刷新率/窗口与显示尺寸/缩放/焦点/远程状态（不可读为 `"unknown"`）及 Windows QPC 时间戳。详见仓库内 `desktop/DIAGNOSTICS.md`。

全屏可从工作区、切换视图和首页共用入口退出；工作区保留固定停止入口（F12/Esc/停止按钮），失焦仍立即停止。配置切换停止/释放收尾出错时保留手机残留触点检查警告：确认前不能重新选择设备、重开或接管（诊断 `select` 返回 `residual_check_required`，`back` 不清除警告），需在界面明确确认后返回设备列表。详见 `desktop/src/main.rs` 与 `desktop/DIAGNOSTICS.md`。

可选 PresentMon 导入与后台采样导出使用被跟踪的 `desktop/diag_report.py`：`sample` 一次启动（或 `--attach`）后在后台通过 `--cli` 采样并导出采集 JSON/报告；`report` 导入 PresentMon 官方字段 CSV 生成分段报告（程序回调、系统呈现/提交到显示等待、显示时长、未显示行、显示变化间隔），缺失工具/权限或 CSV 不完整不阻断投屏与诊断。报告仅在可核实时做同一时间窗口汇总，不凭时间接近做逐帧归因，且不把 PresentMon 计时当作物理显示证据。详见 `desktop/DIAGNOSTICS.md`。

[无外设软件验收](USB-SOFTWARE.md) 包含历史变色事件复算、Android 合成编码探针、Vulkan 队列对照与可选 DX12 构建。探针使用合成画面，不读取手机屏幕。诊断预设只在本次启动生效，默认画质和同步策略不变。

## Windows x64

使用 Rust stable、FFmpeg（含 libx264，仅生成测试素材）、Python 3.8+ 以及官方 [scrcpy-win64-v4.0.zip](https://github.com/Genymobile/scrcpy/releases/tag/v4.0)。从仓库根目录执行以下命令，最后一条的参数替换为下载的压缩包位置。

```text
cargo build --manifest-path desktop/Cargo.toml --release --locked
python -I desktop/stage.py scrcpy-win64-v4.0.zip --bench
```

本地样机目录为 `desktop/target/m0-win64`，保留相邻的动态库、ADB 和服务。归档是开发测试包。公开分发前需另核各平台组件、编译选项、许可与对应源码义务。不要将生成物或个人画面提交到仓库。

## 离线复测

先运行上面的组包步骤。两项真实套接字回环测试需要已展开的 FFmpeg 及演示素材。

```text
cargo test --locked --release --manifest-path desktop/Cargo.toml -- --include-ignored
cargo clippy --locked --release --manifest-path desktop/Cargo.toml --all-targets -- -D warnings
python -I desktop/verify.py
python -I -m unittest discover -s desktop/tests -p "test_*.py"
```

`--list` 只打印设备数量。`--smoke` 自动运行离线演示，将首页和预览回读为程序旁的 `home.ppm` 和 `smoke.ppm` 后退出。`--probe` 只读回离线首页，`--bench` 从内存中的测试流解码。Windows GUI 的标准输出需由调用程序捕获。`verify.py` 使用后两种模式，在 `desktop/target/measurements.json` 记录单次预热及 20 组数据；单次探针失败会记入 `failures` 并继续余下样本，退出码为 1，失败样本保留在文件中。首页计时从进入主函数算起，GPU 回读包含截图等待。解码测试计入动态库加载和 YUV 平面复制，不含文件读取、网络和 GPU 显示。进程总耗时含退出清理。

协议参照 [scrcpy 4.0](https://github.com/Genymobile/scrcpy/blob/v4.0/doc/develop.md)。使用控制与视频双通道，关闭音频、剪贴板同步和主动亮屏。样机仅处理 8 位 YUV420P，着色器暂用 BT.601 限幅，未验证其他色域。解码器使用固定 FFmpeg 8 ABI，升级动态库时需重核前缀结构与版本。

## 性能测量与结果处理（M0.3 · T39 / T42）

`desktop/perf_report.py` 是离线结果处理工具，只读取 JSON，不调用 ADB、不操作手机、不改动 Rust 会话或输入。它把旧版/新版、USB/无线、冷暖/首装分组，计算有效样本数、失败数、中位数、P95、均值，检查 PERF-03 预算与同条件旧版差值，并显式列出缺组、缺基准、样本不足和降档。`desktop/tests/test_perf_report.py` 使用合成夹具覆盖这些规则；夹具数据即使满足阈值也只用于回归，`acceptance_eligible` 恒为 false。

### 命令

```text
# 跑合成夹具与适配测试（Python 3.8+）
python -I -m unittest discover -s desktop/tests -p "test_*.py"

# 离线探针（预实验，不是 T39/T42 真机/正常桌面证据）
python -I desktop/verify.py --suite-out desktop/target/offline-suite.json --report

# 把已有 measurements.json 适配为离线套件并出报告
python -I desktop/perf_report.py --verify desktop/target/measurements.json --format json --out desktop/target/offline-report.json
python -I desktop/perf_report.py --verify desktop/target/measurements.json --format markdown

# 处理正常桌面实测套件；--strict 仅在具验收资格且状态为 pass 时返回 0
python -I desktop/perf_report.py desktop/target/perf-suite.json --format markdown
python -I desktop/perf_report.py desktop/target/perf-suite.json --format json --out desktop/target/perf-report.json

# 可直接复制运行的合成示例（含 source / series / 降档 / 失败样本；不是验收证据）
python -I desktop/perf_report.py desktop/tests/fixtures/synthetic-example.json --format markdown
```

退出码：0 为报告生成成功；2 为输入无法读取或 schema/字段无效；`--strict` 在 `acceptance_eligible=false` 或 `acceptance_status != pass` 时返回 1。用离线探针回放时 `--strict` 返回 1，因为离线数据不具备验收资格。

### Windows 交互桌面热启动采样（`desktop/startup_probe.py`）

用于 T39/T42 的 `start_interactive` 暖启动单组补测，不替代 `verify.py` 离线探针，也不读取或操作手机。工具直接启动外层单文件 EXE（不是 `--probe`），从启动进程前计时，到 UI Automation 首页主控件（默认「打开演示」按钮启用、可见且支持调用，「仅离线」复选框启用可见，不实际点击）就绪，并在 300 ms 内通过窗口消息与 UIA 回读确认非阻塞响应为止。每次只按本次启动器 PID 和其直接子进程 PID 关闭与清理，不触碰已有实例或窗口，不调用 ADB。预热不计入样本；按有效样本目标（默认 20）最多尝试 25 次，失败样本保留在 `touchweave.perf.v1` 套件中，并以 `transport=none`、`phase=warm`、`condition=uia_home_controls_ready` 登记，不冒充 USB/无线分组。包体同时记录压缩 EXE、展开缓存、缓存与总磁盘占用（EXE + 单份展开缓存）。原始 JSON、套件和报告默认写入忽略的 `desktop/target/perf/`；公开材料只引用脱敏摘要。

```text
python -I desktop/startup_probe.py --exe "C:\absolute\path\TouchWeave-M0-7557c54-Windows-x64.exe" --samples 20 --max-attempts 25 --report --report-out desktop/target/perf/warm-start-report.md
python -I desktop/startup_probe.py --from-raw desktop/target/perf/warm-start-raw.json --suite-out desktop/target/perf/warm-start-suite.json --report
python -I desktop/perf_report.py desktop/target/perf/warm-start-suite.json --format markdown
```

Windows 助手 `desktop/uia_start_probe.cs` 由工具按需用系统 .NET Framework 4.x `csc.exe` 编译，只在交互式桌面会话运行。`--from-raw` 可在不启动 GUI 的情况下重建套件与报告；对象测试在 `desktop/tests/test_startup_probe.py`。原始 JSON 同时记录采样模式（首页路径、无参数、未连接设备）与开销口径；本轮 Windows 10 x64、32 Hz 会话实测见 [M0.3-WARM-START.md](M0.3-WARM-START.md)。

### 输入 schema · `touchweave.perf.v1`

```json
{
  "schema": "touchweave.perf.v1",
  "synthetic": false,
  "environment": {"machine": "...", "os": "...", "display_hz": 60},
  "samples": [
    {
      "build": "new", "transport": "usb", "phase": "cold",
      "metric": "start_interactive", "value": 420.0, "ok": true,
      "condition": "adb_running", "evidence": "real_desktop"
    }
  ]
}
```

- `build`：`old` / `new`。`transport`：`usb` / `wireless` / `offline` / `none`。`phase`：`first_install` / `cold` / `warm` / `steady` / `n/a`。
- 顶层 `synthetic` 必须显式为 `true` 或 `false`，`environment.display_hz` 必须显式为正数；缺失会作为输入错误拒绝，避免来源不明或刷新率未知的数据获得通过。正常桌面样本须显式声明 `evidence="real_desktop"`；缺失记为 `unspecified`，不可验收并在 `gaps` 中列出。
- `metric` 与 PERF-03 预算：
  - `start_interactive`（ms）：`cold` P95 ≤ 1500；`warm` P95 ≤ 600；`first_install` 单列，不套预算。
  - `usb_discovery`（ms）：`transport=usb` 且 `cold`/`warm` P95 ≤ 2000；必须用 `condition` 区分 `adb_running` 与 `adb_first_start`；`first_install` 单列。
  - `select_to_first_frame`（ms）：`transport=usb` 且 `cold`/`warm` P95 ≤ 2500；`first_install` 与无线组单列并报告统计。
  - `presentation_fps`（fps）：稳定段平均 ≥ 55；`duration_s ≥ 1800`；`source` 须为 2400×1080、60 fps 且 `dynamic=true`；`decode_mode` 为 `software` / `hardware` 并分组；同时要求 `series`（至少 3 个时间点、`t_s` 覆盖 ≥ 1800 s 且含 `presented_fps`）、CPU/GPU/内存、接收/解码/呈现/丢帧、`residual_touches=0`、`leaked_tunnels=0`。显式 `downgraded=true` 单独成组并以 `downgraded` 状态报告，不混入正常档；降档不能掩盖残留触点、泄漏隧道、静态源、时长不足、序列覆盖不足或趋势增长，这些问题仍判 `fail`。
  - `input_to_phone` / `phone_to_desktop`（ms）：P95 相对同条件旧版增加 ≤ 1 个显示帧（`1000 / environment.display_hz`）；`method` 须为 `unified_clock` 或 `high_speed_camera`，`game_hint_text` / `static_frame_estimate` 会被拒绝。不同 `method` 分组统计且不互相配对，旧版只接受同 `method` 基线。
  - `package_compressed` / `package_expanded`（MiB）：`variant=full_offline` 时压缩 ≤ 20、展开 ≤ 50；`resources.cache_mib`、`resources.total_disk_mib` 另列；`variant=slim` 单列不套预算且不要求旧版基线。
  - `home_update` / `home_gpu_readback` / `process_total` / `memory_first_frame_decode` / `decode_throughput_fps`：`verify.py` 离线预实验指标，只报告统计，不计入 T39/T42 验收。
- 样本字段：`ok=false` 或非数字 `value` 计入 `failure_count`，`sample_id`/`error` 保留在报告的 `failures` 中，不参与有效样本门槛；离线探针固定标记 `evidence="offline_probe"`。旧版基线若超出新预算不取消其基线资格，但旧基线缺字段、拒绝的测量方法、静态源或时长不足会标为 `baseline_insufficient`。
- 分组门槛：除 `presentation_fps`、包体和预实验指标外，每组至少 20 个有效样本才判定预算；不足为 `insufficient_samples`。无对应旧版基线为 `baseline_insufficient`（基准不足）。
- 达标口径：P95 使用排序后第 `ceil(0.95*n)` 个样本；`presentation_fps` 以稳定段均值判定，同时检查序列覆盖、实际呈现 fps、延迟/积压趋势。`series` 按时间排序后比较前三分之一与后三分之一中位数：延迟增长超过 1 个显示帧或积压增长超过 1 帧判失败。
- `synthetic=true` 或含 `offline_probe` 的样本不会成为验收证据（`acceptance_eligible=false`），报告顶部会标明。
- `verify.py` 会拒绝 `-n <= 0`，并校验首次/首页探针的 `home_ms`、`home_gpu_ms` 与解码探针的 `frames=180`、`first_ms`、`decode_fps`；缺失字段记为失败样本而不是静默丢弃。完整字段示例见 `desktop/tests/fixtures/synthetic-example.json`。

### 包体归因与变体构建（#51 · OPT-3 / OPT-01）

`desktop/package_report.py` 只做测量与归因，不删除任何组件、不改变默认功能，也不实施 FFmpeg 裁剪。输入为打包 staging 目录（`desktop/target/m0-win64` 或最终 version-dir）与最终单文件 EXE，输出 `touchweave.package.v1` JSON 报告；重复运行同一输入结果一致。推荐写入忽略目录 `desktop/target/package/package-report.json`，公开材料只保留脱敏摘要。

```text
# 归因报告（合成夹具测试见 desktop/tests/test_package_report.py；--out 自动创建父目录）
python -I desktop/package_report.py --stage desktop/target/m0-win64 --exe bin/TouchWeave-<sha>-Windows-x64.exe --build-info desktop/target/<work>/build-info.json --format json --out desktop/target/package/package-report.json
# 配套 APK / 精简包单列，不并入完整离线包预算与磁盘合计
python -I desktop/package_report.py --stage desktop/target/m0-win64 --exe bin/TouchWeave-<sha>-Windows-x64.exe --apk bin/TouchWeave-AppAudio-<id>.apk --slim bin/TouchWeave-slim-<id>.exe --out desktop/target/package/package-report.json
```

- 归因口径：找到单文件内嵌 `payload.zip` 时，以全部 zip 成员为归因清单，每个成员只归入一个组件（主程序、启动器/PE 容器、FFmpeg 各库、ADB 三件套、`scrcpy-server`、演示/媒体、文档与许可、未知文件 `other`），使用 `ZipInfo.file_size` 与 `compress_size` 精确字节；staging 目录用于交叉核对（`crosscheck` 列出仅 staging / 仅 payload / 大小不符 / README.md↔README.txt 等别名匹配），`build-variant.json`、`home.ppm`、`smoke.ppm` 等非 payload 文件不计入。`ranking` 按压缩字节占比降序。ZIP 头/中央目录/尾记录列在 `unattributed`，EXE 中其余编译启动器与 PE 容器字节列在 `launcher`（不能进一步拆分）。找不到内嵌 zip 时按 staging 逐文件 raw DEFLATE level 9 估算并估算 ZIP 头，误差不确定度在 `method.error_note` 说明并吸收在 `launcher` 剩余中；估算 payload 大于 EXE 直接报错。可选 `--build-info` 与 `build.py` 写出的 `build-info.json` 核对总字节、EXE 摘要与每文件 SHA。
- 核对与预算：`reconciliation` 要求组件展开总和等于 payload 展开总和、组件压缩总和加容器差额等于 EXE 实际大小、残差为 0；`budgets` 沿用 perf 预算格式（`value_max`，按原始字节判定压缩 ≤ 20 MiB、展开 ≤ 50 MiB，`value_bytes`/`value_mib` 并列），`cache_mib` 与 `expanded_mib` 相同、`total_disk_mib` 为 EXE + 单份展开缓存（只计一次，缓存取 payload 成员，不含运行时调试 ppm）。`compliance` 列出离线能力必需组件与许可说明是否齐全，`trimming_assessment` 仅供评估、`implemented=false`。
- 变体构建：`desktop/windows/live_build.py` 接受 `--lto`（`off/false`、`thin`、`fat/true`）、`--codegen-units`（1–256）、`--opt-level`（0–3、`s`、`z`）及 `--variant-label`，也可用环境变量 `TW_BUILD_LTO`、`TW_BUILD_CODEGEN_UNITS`、`TW_BUILD_OPT_LEVEL`、`TW_BUILD_VARIANT_LABEL`（CLI 优先）。覆盖只写入生成的独立 `Cargo.toml` 的 `[profile.release]`，不改仓库默认 profile、不预设采用结论；未覆盖时为 `baseline`，与现有输出名一致。非基线变体在 staging 写入 `build-variant.json`，`build.py` 默认输出名附加 `-<variant>`（如 `TouchWeave-<sha>-lto-fat-cgu1-optz-Windows-x64.exe`），也可用 `--variant-label` 指定并记入 `build-info.json`。机制测试见 `desktop/tests/test_build_variant.py`；本任务未实际跑完整变体编译。

### 正常桌面实测步骤（T39 / T42）

1. 固定同一台 Windows x64 参考机、系统与构建提交、手机、码率、分辨率和刷新率；在 `environment` 记录 `machine`、`os`、`display_hz`。旧版与新版分别测量，USB 与无线分别分组；每份公开材料只保留脱敏摘要。
2. 冷暖启动与首帧：`start_interactive`、`usb_discovery`、`select_to_first_frame` 按 `cold` / `warm` / `first_install` 分组，每组至少 20 个有效样本；冷启动在系统重启稳定后测，热启动在进程完全退出且保留正常缓存后测，首装单列；USB 发现另分 `adb_running` 与 `adb_first_start`。失败次数一并记录，禁止从报告中删去失败样本。可交互判定以能响应选机或离线操作为准，首帧以实际画面首次呈现为准。
3. 30 分钟动态投屏：用 2400×1080、60 fps 动态源持续至少 1800 s，记录源帧率、接收/解码/实际呈现 fps、丢帧、CPU/GPU/内存、缓存与独占资源；确认无持续延迟增长、无持续积压、`residual_touches=0`、无泄漏隧道。软解、可用硬解与降档分别成组；静态画面和游戏文字提示不能代替。
4. 双向延迟：用统一时钟或高帧率相机同时观察输入、手机和桌面，分别测按键到手机和手机到桌面；旧版与新版各至少 20 个有效样本，同机、同连接、同码率、同刷新率；不要用游戏技巧文字出现时间或静态帧估算作为投屏延迟。
5. 包体与资源：按完整离线包记录压缩与展开 MiB，另列缓存和总磁盘占用；精简包单列。重复连接/退出后核对缓存与残留隧道。
6. 运行 `perf_report.py`，查看 `groups`、`comparisons`、`sustained`、`failures` 和 `gaps`；`baseline_insufficient`、`downgraded`、`insufficient_samples`、`untested` 必须如实保留，不能宣称通过。真机/协议模拟/离线预实验分开登记。

### 当前未测项

本分支没有交互式桌面会话，也没有同机同源旧版基线；未操作手机、未采集真实 30 分钟动态投屏、真实双向延迟、硬解或资源/缓存实测。合成夹具与现有离线探针只验证工具逻辑和预实验整理，不能作为 T39/T42 通过证据。真实桌面和真机测量需在具备前台桌面与目标手机的环境中按上述步骤补测。
