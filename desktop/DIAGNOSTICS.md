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
| `status` | 只读状态：`state`、`generation`、当前设备、码率（Mbps）、`max_size` 分辨率档（原生 `0`、长边 ≤1600 为 `1600`，无活动会话为 `null`）、视频 epoch、解码/独立绘制/跳过计数、前台显示帧就绪、错误、trace 状态。 |
| `metrics` | 只读计数快照：解码帧、独立绘制回调帧、跳过帧、播放 epoch、会话代次、`paint_independent_of_decode: true`；含当前会话近 240 个样本的分段时延 `latency`。 |
| `select <transport-id> [--max-size 0\|1600]` | 必须精确匹配当前列表中的唯一在线目标；复用现有选机入口并进入只读预览。不传 `--max-size` 时沿用 GUI 当前分辨率选择；显式 `0`（原生）或 `1600`（长边 ≤1600）仅作用于本次会话，不改写 GUI 选择。不修改前台保护，不自动接管，不发送任何键鼠/触摸。 |
| `stop` | 停止已激活的输入会话（等同停止输入，不注入新事件）。幂等。 |
| `back` | 停止当前会话并返回设备页。幂等。 |
| `capture` | 显式将**当前已绘制帧**保存到固定私有目录的 `captures/current.ppm`；不接受路径参数。 |
| `trace-start` | 启动只读有界时间线：250 ms 间隔、最多 240 个采样点，满额自动停止。 |
| `trace-stop` | 停止并返回时间线（含采样点、原因、时长）及 trace 窗口的分段时延 `latency`；已自动停止的时间线可重复读取；从未启动则返回 `trace_not_active`。 |
| `close` | 写入成功响应后请求关闭被诊断的 GUI。 |

## 输出、退出码与超时

stdout 固定为**单行纯 ASCII JSON**（非 ASCII 以 `\uXXXX` 转义，Python `subprocess`/PowerShell 可直接捕获），固定信封字段顺序：

```json
{"schema":"touchweave.diag.v1","ok":true,"command":"status","session":"demo","data":{},"error":null}
```

失败时 `ok=false`、`data=null`、`error={"code":"...","message":"..."}`。常见拒绝码：`unknown_target`、`ambiguous_target`、`target_not_ready`、`no_displayed_frame`、`trace_active`、`trace_not_active`、`bad_arguments`、`unknown_command`、`busy`、`expired`。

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

## 离线验证

```text
cargo test --manifest-path desktop/Cargo.toml --test diag_cli -- --test-threads=1
cargo test --manifest-path desktop/Cargo.toml --test diag_subprocess -- --test-threads=1
cargo clippy --manifest-path desktop/Cargo.toml --all-targets -- -D warnings
```

`diag_cli` 通过假 GUI Host 与临时目录覆盖成功/负面路径、选择唯一性、脱敏、锁、超时/过期、显式截图、只读有界时间线；`diag_subprocess` 只运行无窗口 CLI 用法/帮助路径。真实 `--offline` 冒烟需用户在空闲桌面窗口环境执行。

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
