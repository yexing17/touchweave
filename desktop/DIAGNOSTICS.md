# TouchWeave M0 · 本地诊断 CLI

独立、只读优先的本地诊断通道，用于在不接管输入、不访问真机的条件下观察会话状态、计数和显式截图。**默认关闭**：不带 `--diagnostics` 时不创建目录、不启动线程、不监听。

单文件 `touchweave-m0.exe` 同时提供 GUI 控制端与纯 stdio 客户端，打包无需新增可执行文件。

## 调用方式

```text
# 1. 显式开启诊断的 GUI（可加 --offline 使用合成演示，不扫描 ADB）
touchweave-m0.exe --diagnostics <session-name> [--offline]

# 2. 同一 GUI 的第二次及后续命令调用（在 GUI、ADB、输入钩子初始化前退出）
touchweave-m0.exe --cli <session-name> [--timeout-ms <100..60000>] <command> [args]
```

- `<session-name>`：1–32 位 ASCII 字母/数字/`_`/`-`，首字符为字母或数字；同一会话仅允许一个 GUI 实例。
- `--cli` 必须出现；默认超时 2000 ms。
- 离线演示启动后 `devices` 包含 `transport_id = "demo"`，用 `select demo` 进入只读预览。

| 命令 | 行为 |
| --- | --- |
| `devices` | 返回当前会话脱敏设备列表（仅 `transport_id`、`connection`、`status`、`offline`、`selectable`；不含设备名/序列号）。 |
| `status` | 只读状态：`state`、`generation`、当前设备、码率（Mbps）、`max_size` 分辨率档（原生 `0`、长边 ≤1600 为 `1600`，无活动会话为 `null`）、视频 epoch、解码/独立绘制/跳过计数、前台显示帧就绪、错误、trace 状态；新增 `instance`、`requested`、`environment`、`qpc_us`（见下文「实例、请求值与运行环境」）。 |
| `metrics` | 只读计数快照：解码帧、独立绘制回调帧、跳过帧、播放 epoch、会话代次、`paint_independent_of_decode: true`、`instance`、`qpc_us`；含当前会话近 240 个样本的分段时延 `latency`。 |
| `select <transport-id> [--max-size 0\|1600]` | 必须精确匹配当前列表中的唯一在线目标；复用现有选机入口并进入只读预览。不传 `--max-size` 时沿用 GUI 当前分辨率选择；显式 `0`（原生）或 `1600`（长边 ≤1600）仅作用于本次会话，不改写 GUI 选择。不修改前台保护，不自动接管，不发送任何键鼠/触摸。存在未确认的释放/收尾残留警告时返回 `residual_check_required`，拒绝选择或重开，不能由 CLI 绕过。 |
| `stop` | 停止已激活的输入会话（等同停止输入，不注入新事件）。幂等。 |
| `back` | 停止当前会话并返回设备页。幂等。若存在未确认的释放/收尾残留警告，返回首页后仍保留警告并继续阻止选择/重开，直至用户在 GUI 明确确认已检查手机无残留触点。 |
| `capture` | 显式将**当前已绘制帧**保存到固定私有目录的 `captures/current.ppm`；不接受路径参数。 |
| `trace-start` | 启动只读有界时间线：250 ms 间隔、最多 240 个采样点，满额自动停止；返回 `instance` 与 `started_qpc_us`（Windows 共享 QPC 微秒；不可用为 `null`）。 |
| `trace-stop` | 停止并返回时间线（含采样点、原因、时长、`stopped_at_ms`、`started_qpc_us`/`stopped_qpc_us`、`instance`）及 trace 窗口的分段时延 `latency`；采样点含 `instance_id`、`generation`、`focused`/`minimized`/`remote_session`（未知为 `"unknown"`）。已自动停止的时间线可重复读取；从未启动则返回 `trace_not_active`。 |
| `close` | 写入成功响应后请求关闭被诊断的 GUI。 |

## 输出、退出码与超时

stdout 固定为**单行纯 ASCII JSON**（非 ASCII 以 `\uXXXX` 转义，Python `subprocess`/PowerShell 可直接捕获），固定信封字段顺序：

```json
{"schema":"touchweave.diag.v1","ok":true,"command":"status","session":"demo","data":{},"error":null}
```

失败时 `ok=false`、`data=null`、`error={"code":"...","message":"..."}`。常见拒绝码：`unknown_target`、`ambiguous_target`、`target_not_ready`、`no_displayed_frame`、`trace_active`、`trace_not_active`、`bad_arguments`、`unknown_command`、`busy`、`expired`、`residual_check_required`。

| 退出码 | 含义 |
| --- | --- |
| 0 | 成功 |
| 2 | 用法/参数错误（不访问 IPC） |
| 3 | 超时（GUI 未启动或未在超时内响应） |
| 4 | 诊断端点不可用或 IO 错误 |
| 5 | 请求已到达 GUI 但被拒绝（含上述拒绝码） |
| 6 | 响应协议错误 |

过期请求不会迟到执行：服务端与 GUI 线程均检查 `expires_at_ms`。队列有界（16），GUI 每帧最多处理 8 条。

## 隐私与安全边界

- 本地通信仅使用当前用户私有目录的原子请求/响应文件，无网络端口、无命名管道、无远端入口：
  - Windows：`%LOCALAPPDATA%\TouchWeave\diagnostics\s-<session>\`
  - Unix：`$XDG_RUNTIME_DIR/touchweave-diagnostics/s-<session>\`（回退 `$HOME/.local/state/touchweave/diagnostics/`，目录权限 0700 且校验属主）
- 会话锁 `server.lock` 使用系统文件锁；崩溃后锁自动释放，重新启动时清理残留 `req-`/`resp-`/`tmp-` 文件。
- 请求与响应文件大小有上限；请求 ID 与会话名严格校验；不读取请求指定的任何路径。
- 错误输出不转发会话原始错误文本，仅返回 `{"code":"session_error","message":"video session stopped"}`。
- `capture` 只接受显式命令且仅在 `frame_shown` 为真、当前帧序号等于已绘制序号（`PaintStats::last_seq`）且帧存在时成功；首帧尚未绘制前返回 `no_displayed_frame`。启动和普通查询不采集画面。
- 诊断命令集合不含任何按键、鼠标、触摸、自动接管或前台保护修改；`select` 只复用现有选机并落到只读预览。
- 新增状态/环境/时间线字段不包含路径、序列号、画面或键值；`process_name` 仅为当前可执行文件名（非完整路径），GPU 仅记录类别而非型号/序列号。报告工具只输出白名单字段。
- `diag_report.py` 的 `sample` 集合与 `report` 报告均按字段和值白名单落盘：CLI 返回的未知/新增字段不会进入集合；`process_name` 去目录取基名，`start_id` 仅接受 `PID-微秒` 数字形状，环境/请求/状态等枚举仅保留小写安全 token（合法未来值保留，路径、私标记或原始文本归一为 `"unknown"`），错误仅保留形状校验后的 `code`，PresentMon 原始行/单元格/交换链地址/应用路径/CSV 路径均不外泄。

## 实例、请求值与运行环境

用于区分实际 GUI 实例（非外层启动器）并在报告中标记未知值：

- `instance`：`pid`（实际运行诊断端点的 GUI 进程）、`process_name`（可执行文件名，不含目录）、`started_at_ms`（实际时间毫秒）、`start_id`（`PID-启动微秒`，用于同一实例跨命令核对与重启/PID 复用区分）。`status`、`metrics`、`trace-start`、`trace-stop` 都返回；每个 trace 采样点带 `instance_id`。
- `status.requested` 记录当前会话的 `bitrate_mbps` 和 `max_size`，无活动会话时两者为 `null`。默认图形配置为 `renderer=wgpu`、`backend=auto`、`present_mode=auto_vsync`、`max_frame_latency=2`、`max_frame_latency_source=wgpu_default`。指定 `--presentation` 时将来源标为 `explicit_request`，后端和队列值随所选预设变化。这是请求值，实际排队深度未知。
- `status.environment`：`backend`（实际 wgpu 后端）、`gpu_class`（`discrete_gpu` / `integrated_gpu` / `virtual_gpu` / `cpu` / `other`）、`refresh_hz`（仅当能对应到本窗口所在显示器时填写）、`window_size`/`display_size`（物理像素二元数组）、`scale`/`native_scale`（三位小数字符串）、`focused`、`minimized`、`fullscreen`、`remote_session`、`session_class`（`local` / `remote_active` / `remote_disconnected`）。无法读取或平台不支持时明确为字符串 `"unknown"`；例如非 Windows、未找到窗口或显示器查询失败。
- `status.qpc_us` / `metrics.qpc_us` 与 trace 的 `started_qpc_us`/`stopped_qpc_us`：Windows `QueryPerformanceCounter` 微秒（非 Windows 或失败为 `null`），用于和 PresentMon `--qpc_time_ms` 的 `CPUStartQPCTime` 共享时钟窗口对齐。

### Windows 呈现实验

启动诊断时可以附加一次 `--presentation vulkan-2`、`--presentation vulkan-1` 或 `--presentation dx12-2`。后缀表示最大帧延迟请求值，三种预设都使用自动垂直同步。DX12 仅在启用 `dx12-experiment` 的 Windows 构建中提供。预设非法、重复、缺少诊断会话或使用未编入的 DX12 时退出码为 2。后端初始化失败会退出，禁止把静默换后端作为有效对照。

```text
touchweave-m0.exe --offline --diagnostics test-v1 --presentation vulkan-1
touchweave-m0.exe --cli test-v1 status
touchweave-m0.exe --cli test-v1 select demo
touchweave-m0.exe --cli test-v1 close
```

用 `status.environment.backend` 核对实际后端。`gpu_class` 相同仍可能对应不同显卡。实验仅影响这次进程，不增加热切换和输入命令。关闭实例，下次去掉 `--presentation` 即恢复该构建的默认选择。正式构建、实验构建及验证边界见 [软件验收记录](USB-SOFTWARE.md)。

## 分段时延（仅 `--diagnostics`，内存有界，无每帧写盘）

`metrics.latency` 汇总当前会话最近最多 240 个样本；`trace-stop.latency` 汇总本次 trace 窗口（含自动停止）的样本，重复读取保持不变。每个字段为 `{"samples","p50_us","p95_us","max_us"}`（最近秩分位，微秒，无样本为 `null`）。选机时新建记录器；视频 epoch 变化及进入/退出冻结会清空并拒绝起点早于新窗口的样本，绝不混合设备、代次或冻结样本。仅 `--diagnostics` 开启时采样。

| 段 | 精确边界 |
| --- | --- |
| `decode_call` | 视频包负载读完（`protocol::packet` 返回）→ FFmpeg decode 调用返回解码帧（含平面拷贝）；FFmpeg 可能缓冲输出，不宣称输入包与输出帧 PTS 对应 |
| `decoded_to_publish` | 解码帧对象就绪 → 发布为会话最新帧 |
| `publish_to_prepare` | 发布 → 同一帧首次进入 wgpu `prepare` 回调 |
| `prepare_to_paint` | 同一帧 `prepare` 回调开始 → `paint` 回调开始 |
| `publish_to_paint` | 同一帧发布 → `paint` 回调开始 |
| `armed_input_to_control_write` | 已接管时 egui 输入派发开始 → 每个产生触点的控制 socket `write_all` 成功返回；不采集键值或画面 |
| `oldest_mapped_message_to_dispatch` | Windows 自有窗口消息钩子收到的本批最早一条已映射、非重复按键消息（可用 `GetTickCount` 与 `MSG.time` 回绕安全差值校正）→ 已接管 egui 输入派发起点；每批一个样本，仅 armed 且 `--diagnostics` 时记录，不保存键值，不是逐键延迟 |

`paint` 段止于 wgpu `paint` 回调开始，并非绘制完成或屏幕实际显示；输入段止于本机 socket 写完，且 `oldest_mapped_message_to_dispatch` 只到本机 egui 派发，均不是按键到手机响应。停用、重新接管与冻结会清除上述输入等待状态。离线演示的合成节奏不计入 `decode_call`/`decoded_to_publish`；各段样本数可因跳帧不同。

## 采样与 PresentMon 报告入口（`desktop/diag_report.py`）

此前 `bin/` 下未跟踪的一键脚本不随包；现在把可复用的采样与报告入口放在被跟踪的 `desktop/diag_report.py`（纯 Python 标准库，兼容 Python 3.8+），不新增网络监听，不修改会话传输或编码路径。

```text
# 一次启动外层/内层 GUI（自动会话名），在后台用同一 --cli 轮询采样并导出；
# 不选机、不接管、不截图、不关闭窗口、不切窗。用户在 GUI 中手动选机后自动等待首帧。
python -I desktop/diag_report.py sample --exe "C:\path\TouchWeave-M0.exe" [--offline] \
  --wait-ready 120 --duration 30 --out collection.json --report-out report.json
# 附加到已运行的 --diagnostics 会话（不启动新窗口）
python -I desktop/diag_report.py sample --exe "C:\path\TouchWeave-M0.exe" --attach --session <name> \
  --duration 30 --out collection.json --report-out report.md --report-format markdown
# 可选采集 PresentMon：仅针对 CLI 返回的实际 GUI PID，独立会话名，不停止其他采集器
python -I desktop/diag_report.py sample ... --presentmon-exe "C:\path\PresentMon.exe" --presentmon-dir outdir
# 离线导入已有 PresentMon CSV 生成 JSON/Markdown 分段报告
python -I desktop/diag_report.py report --collection collection.json \
  --presentmon-csv PresentMon.csv --format markdown --out report.md
python -I desktop/diag_report.py report --status status.json --metrics metrics.json \
  --trace-stop trace-stop.json --presentmon-csv PresentMon.csv --format json
```

- `sample` 只发送 `status` / `metrics` / `trace-start` / `trace-stop`；记录 `touchweave.diag.collection.v1`（`status_before`、`status_after`、`metrics_polls`、`trace`、实例观察与白名单错误码）。写盘前逐层白名单化 `status`/`metrics`/`trace-start`/`trace-stop`/实例/时延段，丢弃 CLI 额外字段与未识别设备字段；不调用 `select`/`capture`/`stop`/`back`/`close`。GUI 只启动一次；后续全部为本机文件 IPC 子进程，不激活/切换窗口。
- `sample --presentmon-exe ...` 调用 `--process_id <GUI PID> --timed <s> --terminate_after_timed --output_file <csv> --no_console_stats --qpc_time_ms --session_name <唯一名>`；不使用 `--stop_existing_session`/`--terminate_existing_session`。每次运行在 `--presentmon-dir` 下独占创建新的归属子目录（否则用独立临时目录），CSV 文件名包含完整安全会话名（最长 32）与随机后缀，不使用 `session[:24]` 截断命名，也绝不 `unlink`/覆盖/删除既有用户文件；相同前 24 字符的会话不会碰撞。工具缺失、权限不足、提前退出或超时仅在集合/报告中标记（`tool_missing`/`tool_permission_denied`/`incomplete`），不阻断 CLI 采样或投屏，也不改退出码；CSV 路径不写入集合或报告。
- `report` 输入集合或单条 CLI JSON 信封；输出 `touchweave.diag.report.v1`，固定分节：`program`（七段回调统计，跟踪窗口优先，缺样本给 `missing_reason`）、`presentmon`（呈现模式、提交到显示等待、显示时长、未显示行、显示变化间隔等）、`correlation`、`layers`、`physical_display`、`limitations`。报告缺失/不可读/权限不足的 PresentMon 时仍生成并返回 0（仅集合输入本身无效返回 2）。

### PresentMon CSV 规则

- 接受官方列名（大小写不敏感）：`Application`、`ProcessID`、`SwapChainAddress`、`PresentRuntime`（兼容旧 `Runtime`）、`PresentMode`、`CPUStartQPCTime`/`CPUStartTime`/`CPUStartDateTime`/`TimeInSeconds`、`MsUntilDisplayed`、`DisplayedTime`、`MsBetweenDisplayChange`、`MsInPresentAPI`、`MsBetweenPresents`、`MsRenderPresentLatency`、`DisplayLatency` 等。
- 支持 UTF-8 BOM、UTF-16 BOM、空单元格、`NA`、小数逗号（如 `12,5`）及千分位格式、引号内逗号、重复表头行与完全重复数据行（去重并计数）、多进程/多窗口与截断/畸形行（计数并标记不完整，保留已解析行）。
- 进程过滤：`ProcessID` 必须等于 CLI 报告的 GUI `instance.pid`，`Application` 基名（不区分大小写）必须等于 `instance.process_name`；外层启动器、其他 PID/旧进程与错误应用行全部计入排除计数。同一 GUI 进程存在多个 `SwapChainAddress` 时无显式 `--swapchain` 选择则拒绝给总览（`ambiguous_swapchain`），输出只用 `swapchain_1` 等别名，不回显原始地址。
- 时间窗口对齐：列优先级固定为 `CPUStartQPCTime`（需有效共享 QPC 窗口 `started_qpc_us`/`stopped_qpc_us`）→ `CPUStartDateTime`（需可验证墙钟窗口 `started_at_ms`/`ended_at_ms`）→ 相对时间 `CPUStartTime`/`TimeInSeconds`（需可信采集起点：采样集合记录或显式 `--presentmon-start-qpc-us`/`--presentmon-start-ms`）。CSV 同时有 `CPUStartQPCTime` 与 `CPUStartDateTime` 但集合无 QPC 窗口边界时，回退到有效墙钟窗口并记录 `window.fallback_reason="window_qpc_bounds_unknown"`；两者都无有效界时明确 `applied=false` 与 `window_qpc_and_datetime_bounds_unknown`（不限定，不声称同一窗口）。显式 `--presentmon-start-ms` 优先于集合元数据并强制相对时间走墙钟锚点；同时给出两个显式起点覆盖报 `conflicting_start_overrides`，显式 `--presentmon-start-ms` 搭配绝对 QPC/DateTime 列报 `presentmon_start_ms_conflicts_with_time_column`，绝不静默忽略。窗口外/无效时间行分别计数并排除；按输入行序检测到的倒退时间行同样计入 `window.non_monotonic_rows` 并从所有统计与分位数中排除（不排序掩盖、不纳入分位数）；无时基/无窗口时仅作 `unscoped` 呈现记录汇总，不声称同一窗口或归因。

### 分段、缺失与归因边界

- `program.segments`：每个七段指标 `samples`、`p50_us`、`p95_us`、`max_us`、`status`、`missing_reason`（`no_samples_in_window`/`latency_unavailable`/`missing_segment`）。`paint` 仅到绘制回调开始，不是 GPU 完成或屏幕点亮。
- `program.sampling_bounds`：明确单窗口边界，`scope` 为 `trace_window` / `recent_session_ring` / `none`，`max_samples_per_segment=240`，`drops_tracked=false`、`cross_window_p95_averaged=false`、`long_run_aggregate=false`。程序分位数只来自单个有界窗口（trace 窗口，或最近 ≤240 样本环）；更早样本、冻结/恢复/重置/代次或 epoch 变化清除的样本、trace 满额自动停止后的样本都不计入，CLI 不跟踪被覆盖/丢弃条数，也从不平均多个窗口的 P95。`metrics` 汇总标注 `latency_source=recent_metrics`（`scope=recent_session_ring`），不冒充全程统计；本工具不实现长测汇总。
- `presentmon.sections`：`present_mode`/`present_runtime`（白名单归类，未知归 `other`/`Other`）；`submit_to_display_wait`（`MsUntilDisplayed`，提交到系统报告显示）；`display_duration`（`DisplayedTime`）；`display_change_interval`（`MsBetweenDisplayChange`）；`present_api_duration`（`MsInPresentAPI`）；`between_presents`（`MsBetweenPresents`）；`gpu_completion_wait`（`MsRenderPresentLatency`，Present 到 GPU 完成）；`display_latency`（`DisplayLatency`，帧起点到显示，和 `MsUntilDisplayed` 不同）；`undisplayed`（未显示行数与比例）；`anomalies`（负值等异常样本，保留计数/数值但不进分位数）。`DisplayedTime` 逐行判定显示状态：有效非负数值为已显示，`NA`/`N/A` 为未显示，空/无效/负值或缺少整列为未知。显示结果类指标（`MsUntilDisplayed`、`DisplayedTime`、`MsBetweenDisplayChange`、`DisplayLatency`）仅统计已确认显示的帧；其余（包括 `NA` 或等价缺失）不进入任何分位数并单列 `missing.not_displayed`。非显示类 CPU/API 区间（`MsInPresentAPI`、`MsBetweenPresents`、`MsRenderPresentLatency`）保留所有行的合法数值样本，未显示行的缺失单元格单列 `not_displayed`，不误删合法区间。每个数值指标分别给出 `samples`、`min/p50/p95/max` 与缺失原因计数：`not_displayed`、`empty`、`na`、`invalid`、`negative`、`missing_column`。`undisplayed` 的分母为可确认显示状态的已显示+未显示行；若没有任何有效 `DisplayedTime` 状态（例如全为空/无效），`status="not_measured"`、`reason="no_valid_displayed_time"`、`denominator_rows=0`、`ratio=null`，不再给出 `measured, rows=0, ratio=0.0`；全部为 `NA` 时按已确认未显示计 `ratio=1.0`；部分未知时 `status="partial"` 并记录 `unknown_rows`。
- `correlation.mode` 固定为 `aggregate_same_window_only`：程序帧与 PresentMon 行没有共享帧/Present 标识，不按时间接近把单行认领给程序帧（`per_frame_pairing=false`、`paired_samples=0`）。仅当实例一致性确认了有效相同的 `start_id`、代次未变化、PresentMon 完整可用、交换链唯一/已选、共享时基窗口有效、且程序侧确在 `trace_window` 内有 latency 样本时才标记 `same_window_aggregate=true`；否则拒绝归因并给原因（`instance_mismatch`/`instance_missing`/`instance_start_id_unknown`/`instance_inconsistent`、`generation_changed`、`presentmon_partial`/`presentmon_not_measured`、`swapchain_unavailable`、`timebase_unknown`、`program_not_measured`、`program_recent_ring_only`）。`metrics` 的最近 240 样本环（`recent_metrics`/`recent_session_ring`）只是独立窗口，绝不当作同窗口样本或同窗口归因。实例一致性要求集合/观测与每个 trace 样本都有合法且相同的 `start_id`（`PID-启动微秒` 形状）；任一侧缺失、形状非法或为 `unknown` 均不认定 consistent（`instance_start_id_unknown`），仅 `pid`+`process_name` 不足以确认；旧 CLI 缺 `start_id` 时仍生成报告并保留可识别字段，但明确未知/不能确认且拒绝归因。报告说明未来做逐帧归因所需条件（共享唯一标识 + 同一有界时钟 + 完整代次匹配）。
- `physical_display.measured` 恒为 `false`：PresentMon 是操作系统/驱动报告的呈现与显示计时，不是独立物理屏幕点亮证据；粗粒度统计不给出物理显示结论。`program_paint_callback`、`system_present_api`、`gpu_completion`、`system_reported_display`、`physical_display` 在 `layers` 中分列。
- 隐私：报告只输出白名单字段；不输出原始 CSV 行/单元格、交换链地址、应用路径、CSV/可执行路径、CLI 原始错误文本；错误只保留经白名单形状校验的 `code`（如 `timeout`、`trace_active`、`permission_denied`）。

## 离线验证

```text
cargo test --manifest-path desktop/Cargo.toml --test diag_cli -- --test-threads=1
cargo test --manifest-path desktop/Cargo.toml --test diag_subprocess -- --test-threads=1
cargo clippy --manifest-path desktop/Cargo.toml --all-targets -- -D warnings
python -I -m unittest discover -s desktop/tests -p "test_diag_report.py"
```

`diag_cli` 通过假 GUI Host 与临时目录覆盖成功/负面路径、选择唯一性、脱敏、锁、超时/过期、显式截图、只读有界时间线、实例/请求值/环境未知标记与 trace 焦点/远程/代次/QPC 字段；`diag_subprocess` 只运行无窗口 CLI 用法/帮助路径；`test_diag_report.py` 用合成记录覆盖 PresentMon 解析/过滤/分段/未显示/缺失原因/重复行/多交换链/时基与权限/不完整 CSV/实例与代次拒绝归因/采样器后台导出和错误不阻断。真实 `--offline` 冒烟需用户在空闲桌面窗口环境执行。

## 真实离线端到端验证（2026-12-27）

在独立构建目录中启动自有 `touchweave-m0.exe --offline --diagnostics e2e-offline-*` 窗口，仅用 `--cli` 客户端按序验证，全程未访问真机/ADB、未发送任何键鼠或触摸事件、未修改前台保护：

- `devices`：`offline=true`，仅返回脱敏的 `transport_id=demo` 条目。
- `select demo`：`readonly_preview=true`、`state=preview`、`input_armed=false`、`generation=1`。
- `status`/`metrics`：视频会话 960×432 就绪，`displayed_frame_ready=true`，解码与独立绘制计数随调用增长（`paint_independent_of_decode=true`）。
- `capture`：显式写出 `%LOCALAPPDATA%\TouchWeave\diagnostics\s-e2e-offline-*\captures\current.ppm`，PPM 头为 `P6 960 432`，1244175 字节，非空帧；采集前 `captures/` 不存在。
- `trace-start` → 等待 → `trace-stop`：同一 GUI 进程（PID 不变）返回有界采样（3 点，含 `decoded_frames`/`painted_frames`/`skipped_frames`/`generation`），`stopped_reason=requested`。
- `stop`/`back`：`input_armed=false`，返回 `state=home`、`current_device=null`。
- `close`：先返回 `closing=true`，随后自有窗口正常退出（退出码 0）；会话目录无残留 `req-`/`resp-`/`tmp-` 文件，窗口已关闭。

本轮仅验证 `--offline` 合成演示路径；真机、真实接管与跨平台运行仍按仓库既有口径单列未测。

## T62 离线采样与 PresentMon 报告验证（2026-12-27）

- **Rust**：`cargo test` 全量 131 通过、2 忽略（含 `diag_cli` 33 项新增实例/请求值/环境 unknown/焦点/最小化/远程/QPC/代次断言）；`cargo clippy --all-targets -- -D warnings`、`cargo fmt --check` 通过。
- **Python**：`desktop/tests/test_diag_report.py` 11 项通过，覆盖合成 PresentMon 官方字段 CSV（BOM、空/NA、小数逗号、重复行/重复表头、多进程/多窗口/错应用、未显示、负值异常、缺失列、截断、权限/缺失、时基/窗口/实例/代次拒绝归因）、采样器后台流程/无禁用命令/错误不阻断/CLI 子进程参数与脱敏。
- **真实离线窗口冒烟**：用本次构建的内层 EXE 与根目录 `m0-test-13fa13d` 运行资产在 `bin/t38` 的忽略目录启动单一 `--offline --diagnostics` 会话；`desktop/diag_report.py sample --offline --duration 5` 后台采样，测试线程仅用现有 `--cli ... select demo --max-size 0` 进入演示预览，未切窗、未点击、未采图、未操作手机；最后仅对本会话调用 `close`，自有 PID 正常退出。
- **实录结果**：同一 `start_id` 跨 status/metrics/trace 一致，`generation=1`；环境为 `backend=vulkan`、`gpu_class=integrated_gpu`、`refresh_hz=60`、`window_size=[1110,680]`、`display_size=[1920,1080]`、`scale="1.000"`、`focused=false`、`minimized=false`、`remote_session=true`、`session_class="remote_disconnected"`。`requested` 为 8 Mbps / 原生 / wgpu / auto / auto_vsync / 请求最大帧延迟 2（wgpu 默认）；`program` 的 `publish_to_prepare`/`prepare_to_paint`/`publish_to_paint` 各 5 样本（离线演示不记 `decode_call`/`decoded_to_publish`），输入相关及未接管段 0 样本并给 `missing_reason`；`presentmon` 因工具缺失为 `not_measured (tool_missing)`，采集与报告仍成功导出且不含路径；`correlation` 拒绝同一窗口归因，`physical_display.measured=false`。
- **边界**：当时为断开 RDP 会话（`remote_disconnected`、窗口 `focused=false`），样本仅用于保护/离线路径与工具链路验证，不代表正常本地前台呈现效果、物理屏幕结果或真机/真实 PresentMon 采集；真实 PresentMon 采集与前景呈现仍为未测。

## T71 隐私、旧格式兼容与采样边界（2026-12-27）

- **隐私白名单**：`test_diag_report.py` 用合成设备/CLI 数据植入私有标记（额外设备序列号/名称、私路径、键值记录、迁移目录、CLI/PresentMon 额外字段、原始 CSV 单元格/交换链地址/未知枚举），校验 `collect` 写出的集合与 JSON/Markdown 报告均不包含标记与目录路径；`process_name` 保留基名，私标记/路径/非法形状值归一为 `"unknown"`，合法小写未来 token（如 `webgpu_next`/`session_lost`）保留。默认路径仍只发送 `status`/`metrics`/`trace-start`/`trace-stop`，无 `capture`/`select`/`stop`/`back`/`close` 命令。
- **旧 CLI JSON 兼容**：合成旧版 `--cli` 信封（无 `instance`/`requested`/`environment`/`qpc_us` 与 trace 新字段）经 `report --status/--metrics/--trace-stop` 及 `sample` 消费成功；旧字段含义、退出码与超时保持，缺项明确为 `"unknown"`/缺测原因，未知新增字段被安全忽略（不进入集合/报告）。
- **采样边界**：覆盖 trace 满 240 样本自动停止（`limit_reached`）、提前 `trace-stop`、旧格式无 `stopped_at_ms` 的窗口回退、无 trace 时 `recent_metrics` 仅标 `recent_session_ring`、长测不做聚合/不平均多窗口 P95、丢样不虚报；Rust `diag_cli`/`latency` 覆盖 trace 240 上限、冻结/恢复与重置清零、跨代次样本隔离、超时/拒绝码与实例/实例 ID 追踪。
- **未测项**：真实 Windows 前台窗口与真实 PresentMon 采集、真机/ADB、长时（≥30 分钟）实采汇总、非 Windows 平台；本轮未操作手机、GUI 或 GitHub。

## #37/#38/#39/#40 审查修复（#36，2026-12-27）

- **双屏分析**：有效时间（`t_ms+scan_offset_ms`）单调校验拒绝倒退输入；遮挡/无法辨识/未知帧不再覆盖新鲜样本或收紧首次可见下界；阈值用未舍入精确值；负差保留在分位数/分母但按不确定性外、不确定性内轻微扫描边界、正点估计跨零分类并保守不评级。
- **诊断报告**：`same_window_aggregate` 要求程序侧 `trace_window` 有样本（`program_not_measured`/`program_recent_ring_only`）；窗口内时间倒退行计数并从分位数排除；显示类指标的未显示/未知帧排除并单列 `missing.not_displayed`，非显示 CPU/API 区间保留；`sample` 的 PresentMon CSV 使用独占运行目录/唯一名且不删除旧文件；实例一致性要求有效相同 `start_id`；QPC 无界回退 DateTime、缺失界明确未限定，显式 `--presentmon-start-ms` 优先级/冲突报错。
- **桌面状态机**：`Opening`/`Fallback` 快照同时 `count>0` 且 `error=Some` 时先走失败/回退，不把断线配置当稳定；`Releasing` 等收尾失败保留持久残留警告，阻止 `back`/`select`/diag `select` 清错或未确认重开，`residual_check_required` 拒绝，确认后才解除；成功路径不阻塞；全屏退出入口在 workspace/切换视图/首页共用，未改前台保护与固定停止入口。
- **验证**：Python 全量 111 项通过（较基线新增 21 项；dual-screen 30 项、diag-report 28 项及既有套件）；Rust `cargo test -- --test-threads=1 --include-ignored` 151 项通过、fmt/clippy 通过；#39 真实离线窗口已通过证据脱敏保存在本机忽略目录 `desktop/target/t39-window-pass-20261227-132700/`，记录见 `T39-VERIFICATION.md`。本轮 RDP 会话断开，C3 的 `--offline` 真实窗口全屏切换/返回 UIA 复跑未测（仅共享入口布局/状态与既有测试），不绕过前台保护。
