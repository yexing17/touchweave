# M0 · 单窗口桌面客户端验证记录

2026-12-26 · Windows 10 x64 · Rust 1.101.0 GNU release · eframe 0.31.1 · wgpu 24 / Vulkan · FFmpeg 8 软件解码 · 官方 scrcpy 4.0 协议

**结论：Windows 离线视频、绘制和多指控制链路可以继续开发。真机、稳定性和跨平台运行仍待验证，保留 C# 客户端作为日常版本。**

## 可复核证据

- [构建与试用](README.md) · [Windows 本地验证包](target/m0-win64.zip) · [设备首页](target/home-release.png) · [视频与虚拟键](target/smoke-release.png) · [原始测量](target/measurements.json)。生成物只保留在本机，清理构建目录后按说明重新生成。
- 归档 SHA-256 为 `dd5475ecc26958acd28ccdd628172cb2ccb9c36edd45534a331ff000a6176da7`。新目录解压、校验并运行设备列表、120 帧离线解码和窗口 GPU 回读均成功。主程序与测速使用的可执行文件一致。退出检查无样机进程残留。
- 包含主程序、ADB 与 Windows 支持库、官方设备端服务、三份 FFmpeg 动态库、演示视频和说明。压缩 13.19 MiB，展开 29.44 MiB，低于拟定的 20 / 50 MiB 预算。既有单文件版约 24.97 MiB，比较的是本地交付文件。样机功能较少，不据此承诺正式版尺寸。未完成分发许可核对，仅作本地验证。
- Windows 环境能通过打包的 ADB 枚举到一台已授权设备。扫描后停留在选择阶段，未安装或启动手机端服务，未操作手机。验证时桌面会话断开，仍能创建窗口并通过 GPU 读回 1110×680 画面。截图可见中文和八个键帽。预览中的色条来自合成视频。

## 实测数据

独立进程预热一次，再逐次运行 20 组首页探针和 20 组解码探针。各组均完整返回。P95 使用排序后第 19 个样本。重启进程保留系统缓存，未重启 Windows。首页探针禁用设备扫描。计时起点为 Rust 主函数入口，排除进程加载和用户实际点击等待。

| 指标 | 中位数 | P95 | 限制 |
|---|---:|---:|---|
| 首次首页更新 | 415.5 ms | 457 ms | 界面构建，未证明可以接收实体按键 |
| 首页 GPU 回读完成 | 540 ms | 632 ms | 包含截图等待，不能据此判定 600 ms 热启动可交互目标通过 |
| 首页探针进程总时间 | 2735 ms | 2833 ms | 包含退出，后续需区分窗口关闭、驱动释放和会话环境影响 |
| 内存流首帧解码 | 10.75 ms | 13.90 ms | 已读入内存，含动态库加载、软件解码与平面复制 |

2400×1080、60 fps 合成动态视频共 180 帧。20 次均解出 180 帧，吞吐中位数 197.35 fps，最低 175.9 fps。未限速解码不衡量实时呈现。新目录首次运行另一个 960×432 演示流时，首次解码为 175.8 ms。打包后离线窗口演示的首个视频更新约 1.02 s，窗口调度和设备传输需单独测量。

## 回归和问题

- 10 项 Rust 测试通过。覆盖设备列表与同名设备、分包与旋转、坏包、32 字节触摸消息、接管前零输入、重复与交错松键、普通反打和同指横滑、中文输入法合成事件、模拟设备双通道收发和断线停发。
- 模拟设备发送实际 H.264 数据，在包头中间停顿 220 ms。接收端确认接管前零触摸，接管后收到两次按下、两次同指移动、两次抬手。另一用例在双指按住时断开控制端，旧发送端关闭且旧画面清除。未在真实设备确认触点释放。
- 初次模拟测试遇到相邻解码依赖未加载，已改用指定库目录。另一次在空闲读取时收尾耗时约 120 s。增加可中断读取并保留部分包头后，完整 10 项约 0.52 s，正常回环停止用例要求低于 2 s。
- Rust 格式检查和 Windows 全目标 Clippy 严格检查通过。Linux x64 与 macOS Apple Silicon 的 `cargo check` 通过，仅验证目标代码，未链接或运行。macOS 依赖 `block 0.1.6` 有未来编译器兼容警告。旧版现有核心测试程序 203 项和本机模拟 Mask 测试通过。

## USB 真机补测 · 2026-12-26

Windows 10 x64 远程桌面会话断开，POCO F2 Pro（lmi，Android 10）横屏，游戏停在大厅省电遮罩。使用手动指定的 USB 设备，通过实际窗口的辅助功能接口点击「选择并投屏」。发布包主程序与当前 release 构建逐字节一致。已有独立 Mask 进程保持原样，初始无投屏隧道。未启动游戏操作或更改手机设置。

| 规格 | 本轮观察 | 结论 |
|---|---|---|
| T29、T30 | 唯一设备自动列出，选择前转发数为 0。选中后自动部署官方服务并显示 2400×1080，不需要截图或逐点确认 | USB 发现和预览通过。未验证个人方案恢复和接管 |
| T31、T32 | 主窗口切换预览、定格和恢复直播。独立取证副本回读 GPU，画面与 ADB 对照内容一致，八个键帽可见。系统窗口截图全黑，不能用来判断视频是否有效 | 单窗口显示通过。编辑时后台仍解码，未验证实体拖动和全屏 |
| T35 | 返回设备列表后本次转发从 1 回到 0，第一次退出后的临时服务文件数为 0。再次选择仍为仅预览。桌面断开期间接管按钮禁用 | 正常退出与重选通过。未模拟拔线或验证活动触点释放 |
| T39 | 原版三次选机到界面读取首个可用解码帧分别为 2018、2023、2022 ms。独立取证副本为 2027 ms，单列 | 仅作为首帧更新样本，未测实际显示时间，不计为 P95 达标 |

取证副本在 50.557 s 内解码计数从 7 到 581，绘制回调从 0 到 50，平均每秒 11.35 个解码帧和 0.99 次绘制调用。该时段包含定格检查，且手机省电、桌面断开，不能用于评定 60 fps 连续动态画面。真实桌面需区分视频包到达、解码、绘制和显示器实际呈现。取证副本已退出，交付时原版样机保持预览。

本地证据包括[验收条件](target/usb-20261226/check.md)、[窗口 GPU 回读](target/usb-20261226/gpu.png)、[手机对照](target/usb-20261226/usb-state.png)、[窗口状态](target/usb-20261226/usb.log)和[取证计数](target/usb-20261226/gpu.log)。计数列依次是选机后毫秒、累计解码帧、定格、接管、累计绘制回调。图片已裁剪，仍仅供本机查看。

## M0.3 测量工具与未测项 · 2026-12-26

新增离线结果处理工具 `desktop/perf_report.py`，把 `touchweave.perf.v1` 样本按旧/新、USB/无线、冷/暖/首装分组，输出有效样本数、失败数、中位数、P95、PERF-03 预算检查、同条件新旧差值、30 分钟动态画面检查（持续时长、源规格、序列覆盖与实际呈现、接收/解码/呈现/丢帧、资源、延迟/积压趋势、残留触点/隧道）以及缺组、缺基准和降档清单。`verify.py` 增加 `--suite-out` / `--report`，校验首次/首页/解码必要字段与 `-n > 0`，单次探针失败写入 `failures` 后继续并返回非零；离线探针样本固定标记 `offline_probe`，只作预实验整理，不计入 T39/T42 验收。`desktop/tests/test_perf_report.py` 的 27 项合成夹具测试在 Python 3.8 与 3.14 下通过；完整可运行示例见 `desktop/tests/fixtures/synthetic-example.json`（`synthetic=true`，不可验收）。用既有离线探针数据回放可得到预实验分组，`--strict` 返回 1，验收状态为 `untested` 且 `acceptance_eligible=false`。本轮改动限于独立 Python 工具、`verify.py` 适配、测试与文档，未改动 Rust 会话、输入或 `main.rs` 入口，不影响失焦/停用/重新接管的事件释放语义。

仍未测：交互式正常桌面的 T39/T42 冷启动、热启动、首装、USB 与无线分组（每组至少 20 个有效样本）、同机同源旧版对照、2400×1080 60 fps 持续 30 分钟动态呈现、按键到手机与手机到桌面的统一时钟/高速相机延迟、硬解与降档、CPU/GPU/内存/缓存与残留隧道实测。本环境无前台桌面和可用旧版基线，未操作手机；合成夹具满足阈值不代表真机通过。上述缺口需在具备交互桌面与目标手机的环境按 `README.md`「性能测量与结果处理」步骤补测。

## 仍待验证

1. 交互式桌面确认中文输入法候选、实体 Alt 短按、预览焦点、全屏、失焦停止与缩放。当前 Alt 依赖帧内修饰键状态，快速点按可能遗漏。连接阶段取消可能等待 ADB 子命令超时。
2. 在允许的触摸测试页核对实际视频色彩、坐标和多指操作。分开测 USB 和无线、按键到手机、手机到桌面，补足冷启动、30 分钟呈现帧率、掉帧与资源占用。不得用模拟结果代替真机报告。
3. 实测平台硬解和 Linux、macOS 的运行与打包。现阶段仅交付 Windows x64 本地样机。旧库迁移、个人布局恢复与完整编辑属于后续阶段。

## M0.2 生命周期合成验证 · 2026-12-26（#5）

**结论（仅合成回环与隔离假 ADB）**：连接与首帧取消、迟到响应隔离、停止队列语义、正常释放、失联停发、重连仅预览、自有资源清理与旧会话停止门控的合成路径通过；隔离假 ADB 子进程驱动的真实 `Tunnel::open` 取消与清理回归通过。会话 Drop 不再同步等待 ADB 子进程或套接字清理；清理在工作线程继续。未在真实手机、真实 ADB 或可交互桌面复核：手机端是否残留触点、实际抬手反馈、其他工具的真实 ADB 进程/转发以及真实窗口返回耗时均未测，T24、T35、T41 不整体标记通过。

### 环境、构建与操作

- 环境：Windows 10 x64，当前桌面会话断开，未连接或操作手机；Rust 1.101.0 release；离线 GPU 回读使用 wgpu Vulkan；FFmpeg 8 仅用于既有回环视频用例。
- 构建：基线 `5831591` 加本议题改动，本议题提交时全套 26 项通过；合并集成分支后全套 65 项（单元 44、集成 8、合成 13）通过。补入隔离假 ADB 子进程链路回归后，在 `ticket/5-live`（基线 `7557c54`）独立 target 复测全套 75 项通过（单元 49、集成 13、合成 13，含原 2 项 ignored 回环；其中集成 `service_version_ci` 按既有方式包含 `adb.rs`，因此也执行同一组 adb 测试）：`cargo test --offline --locked -j 4 --target-dir target/live5-target -- --include-ignored --test-threads=1`。`cargo clippy --offline --locked -j 4 --target-dir target/live5-target --all-targets -- -D warnings` 与 `cargo fmt -- --check` 通过。
- 合成入口：本机回环 TCP 双通道、伪首帧、可阻塞/可控放行的写入端、可控延迟门与长命令子进程（`ping -n 30` 模拟阻塞 ADB）；测试目录使用不存在的隔离路径，不调用真实 ADB 设备操作。`wait_background` 在窗口关闭后最多等待 10 s 以覆盖最坏路径（短转发 2 s、按唯一 socket 名查列 2 s、移除自有转发 2 s、删除远端文件 2 s），返回值超时会向标准错误报告；正常路径立即返回。
- 计时口径：下表微秒/毫秒是测试线程用 `Instant` 包住 `Session` 的 `Drop`、`stop`、`cancel` 调用或从取消/停止请求到清理完成（`Shared.done`）测得的耗时；不是实际交互窗口的返回/绘制耗时，后者因桌面断开未测。清理耗时从取消、停止或 Drop 之前起算，包含对端读取与线程收尾，不把读取 EOF 之后的尾段当总耗时。

### 用例记录

| 用例/场景 | 操作与条件 | 预期 | 合成实测与证据 | 结论 |
|---|---|---|---|---|
| T24/T41 延迟连接、迟到首帧取消 | 首帧前排队一次按下后 Drop；取消后放行“迟到连接”再尝试发布帧、进入双通道泵 | Drop 立即返回；取消信号可见；迟到帧拒绝；排队输入 0 字节 | `first_frame_cancel_rejects_late_frame_and_queued_touch`：Drop 2 µs；迟到发布 false；控制端 0 字节；Drop 到清理完成 2.4 ms。`tunnel_open_canceled_before_start_skips_files_and_adb`：取消在文件/ADB 前返回 7 µs | 合成通过 |
| T24/T41 失焦、Esc、F12 等待期取消 | 等待画面时触发取消（`Session::cancel`），再放行迟到连接与迟到首帧；主窗口判定将失焦/Esc/F12 映射为取消等待（离线演示不取消以保持离屏冒烟） | 错误立即可见；迟到结果不恢复预览；无控制写入与排队发送 | `cancel_while_waiting_rejects_late_preview_and_sends_nothing`：同步取消 11 µs；Drop 3 µs；取消到清理完成 2.3 ms；迟到发布 false；控制端 0 字节。`focus_loss_and_preview_state_gate_takeover`：失焦/Esc/F12 均触发停止，`interrupt_action` 在无首帧时均为 `CancelPending` | 合成通过（实际窗口失焦未测） |
| T24/T41 阻塞 ADB 子命令取消 | ADB 子命令阻塞 30 s，80 ms 后取消 | 杀子进程并尽快返回，不等待 8 s 总超时 | `active_command_is_killed_and_cancel_returns_promptly`：总耗时 82.4 ms（含预定 80 ms 延迟），取消标志后 2.1–11.5 ms 返回，错误类型 `Interrupted` | 合成通过 |
| T35/T41 停止排队与阻塞发送端 | 阻塞写入端在第二触点 Move 时卡住；期间排队第三触点并发出停止，再放行写入 | 只对真正写入过的活动触点各发一次抬手；未写入的排队触点丢弃；不重放 | `blocked_sender_stop_releases_only_actually_sent_contacts`：写入合计 96 字节 = Down + Move + 1 次合成 Up；第三触点 0 字节；停止应用代数 1；仅 1 个活动触点被释放 | 合成通过 |
| T35/T41 正常停止排空 | 已发送 Down 且对端读到后调用 `stop`，等待 Up 并 Drop | 实际活动触点恰好一次 Up；Drop 不阻塞；无重复抬手 | `normal_stop_releases_active_once_without_blocking_drop`：停止请求到对端读到 Up 29 µs；Drop 2 µs；停止请求到清理/EOF 完成 59.6 ms（含 50 ms 读超时收尾），之后无重复字节；既有 `loopback_video_and_touch` 仍验证 6 事件 192 字节 | 合成通过 |
| T35 旧回调失效、切机隔离 | 旧会话发送 Down 并读到后 `stop` + Drop，立即建新会话；旧控制端核对 Up 与 EOF；新控制端观察 120 ms；旧状态再尝试发布 | 旧触点只释放一次；新设备零输入；旧回调失效；新预览不受影响 | `switch_device_releases_sent_contacts_and_never_replays_to_new_peer`：旧 Drop 2 µs，旧停止到完成 61.1 ms；旧端收到一次 Up 后 EOF；新端 120 ms 0 字节；旧发布 false；新会话 epoch 0、帧在、计数 1、无错误；新 Drop 8 µs、到清理完成 47.7 ms | 合成通过 |
| T35/T41 持键断线、重连预览 | 旧会话已发 Down 后关闭控制端模拟拔线；本地尝试补发抬手并等待迟到回调；新建重连会话观察 150 ms，再显式发一次新 Down | 失联后本地停发、帧清除并报错；旧抬手/回调不重放；重连只预览、无自动输入 | `disconnect_while_held_stops_sending_and_reconnect_stays_preview`：28 µs 检测失联；帧空且错误在；旧 Drop 5 µs、Drop 后清理 62.5 ms；重连 150 ms 读到 0 字节，预览 epoch 0/帧在/计数 1/无错误；显式新按下送达；重连 Drop 4 µs、清理 32.7 ms | 合成通过（手机残留未测） |
| T35 旋转/旧 epoch 排队 | 首帧后推进会话 epoch（模拟方向/尺寸变化），再投递旧 epoch 按下 | 旧 epoch 触摸被拒绝、零写入、错误提示 | `stale_epoch_touch_is_rejected_without_writing`：报“视频会话已改变”，控制端 0 字节，会话取消；协议层 `split_stream_and_rotation` 仍通过 | 合成通过 |
| T41 反复进入退出 | 连续 20 次创建待连接会话并 Drop，分别等待清理完成 | 每次返回不等待清理；20 次后台清理都结束 | `repeated_enter_exit_cleanup_stays_off_ui_thread`：最大 Drop 3 µs，平均清理 7.8 ms，20 次完成 | 合成通过 |
| T24/T35 旧会话停止门控 | 旧会话连接含首帧，停止/清理后台延迟 150 ms；新接管判定要求旧停止释放已完成 | 旧停止释放完成前禁止新接管，且不阻塞 UI Drop | `session_watch_stays_pending_until_background_stop_ends`：Drop 10 µs，停止完成前 `watch.finished()==false`，150 ms 后台结束后为 true；`can_take_over` 在 `settled=false` 时为 false | 合成通过 |
| T24/T35/T41 自有资源清理 | 核对已推包/已获端口清理计划、按唯一 `scrcpy_<sid>` 远端 socket 名筛选 `forward --list`、自有长命令子进程回收；测试目录为不存在的隔离路径 | 只杀自有子进程，只移除自有端口/远端文件；按唯一 socket 名回收未知端口的自有转发；不执行 `kill-server`；不影响其他转发 | `cleanup_plan_targets_only_own_forward_and_remote_file`：精确为 `-t 42 forward --remove tcp:34567` 与 `-t 42 shell rm -f /data/local/tmp/tw-own.jar`；`owned_forward_list_matches_only_unique_socket_and_serial`：仅匹配本 serial + 本 socket 的两项，忽略其他 serial、其他 socket 与非匹配行；`tunnel_drop_kills_its_server_child_promptly`：Drop 1.1 ms 且子进程管道 EOF | 合成通过（真实 ADB 未执行） |
| T24/T35/T41 假 ADB 子进程真实链路 | 用 `rustc` 编译隔离临时目录中的可控 `fake_adb`，以已校验官方 `scrcpy-server` 驱动真实 `Tunnel::open`；假 ADB 落盘模拟远端文件、转发表与调用日志，覆盖 push/forward 已产生副作用但回执迟到时取消、forward 超时未知端口回收、握手期取消与正常 Drop，同时预置同机无关转发 | 取消/超时返回错误且不挂起；仅清理本次远端文件与自有转发（serial + 唯一 socket 或已知端口）；不执行 `kill-server`；无关转发保持原样；服务子进程被终止 | 5 项测试通过（见下）；红测发现 `owned_forwards` 忽略 serial，会对其他设备同名 socket 转发发出 `-t 42 forward --remove tcp:49999`，最小修复为 `Tunnel` 保存设备 serial 并按 serial + socket 过滤后复测通过 | 合成通过（仅隔离假 ADB；真实 ADB 与真机未执行） |
| 桌面离屏可运行性 | 发布 exe `--probe` 与 `--smoke`（离线演示，无手机） | 建窗、GPU 回读与关闭后后台清理不挂起 | `--probe` 总 3.60 s（`home_gpu_ms=616`）；`--smoke` 总 6.89 s（Vulkan，`rendered=1110x680 first_update_ms=1013 decoded=246`，无错误输出） | 离屏冒烟通过，非交互/真机 |

### 假 ADB 子进程真实链路回归（2026-12-26，本轮补充）

- 环境与隔离：`bin/live5`（`ticket/5-live` @ `7557c54`），独立 `target/live5-target`；`desktop/target/m0-win64` 仅本地复制已暂存的官方 `scrcpy-server`、FFmpeg 动态库与 `demo.twv`，不提交二进制、不调用真实 ADB、不启动 GUI、不操作手机。假 ADB 源在 `desktop/tests/fixtures/fake_adb.rs`，测试在 `desktop/src/adb.rs`。
- 定向命令：`source bin/m0-tools/env.sh` 后在 `bin/live5/desktop` 执行 `cargo test --offline --locked -j 4 --target-dir target/live5-target --bins fake_adb -- --test-threads=1 --nocapture`。
- 实测（`--test-threads=1`）：
  - `fake_adb_push_cancel_after_side_effect_cleans_remote_and_spares_forwards`：push 已写入模拟远端文件并延迟 5 s 回执，取消后约 368 ms 返回 `Interrupted`，`push-returned` 标记不存在（迟到的 push 回执未到达），`shell rm -f` 清除远端文件，未调用 forward，预置转发不变。
  - `fake_adb_forward_late_result_after_cancel_removes_own_port_and_remote_file`：forward 已创建并延迟 0.8 s 返回端口，取消后端口仍迟到，打开约 1.20 s 返回 `Interrupted`；按本次端口执行 `forward --remove tcp:45678` 与 `shell rm -f`，未触碰 `tcp:41001`/`tcp:41002` 无关转发。
  - `fake_adb_forward_timeout_reclaims_unknown_port_and_spares_other_device_forward`：forward 2 s 超时后按 `forward --list` 回收未知端口（约 2.53 s 返回超时错误）；`FAKE123 tcp:45678` 被移除，同机 `FAKE123 tcp:41002`、`OTHER_DEV tcp:41001` 及 `OTHER_DEV tcp:49999`（同名 socket）保留。
  - `fake_adb_cancel_during_handshake_kills_server_and_cleans_tunnel` 与 `fake_adb_normal_open_drop_cleans_own_resources`：握手期取消和正常打开后 Drop 均终止假服务子进程（心跳文件 300 ms 后不再变化）、删除远端文件与自有转发，保留无关转发，全程无 `kill-server`。
- 发现与最小修复（红测在前）：旧 `owned_forwards` 只比对远端 socket 名，忽略 `forward --list` 第一列 serial；当另一设备存在同名 socket 转发时，清理会额外发出 `-t 42 forward --remove tcp:49999`（红测日志记录该调用）。修复后 `Tunnel` 保存所选设备 serial，按 serial 与唯一 socket 双重过滤；原单元用例扩展为同时验证 serial 过滤。
- 未测：真实 ADB server、真实手机、真实拔线/重连、手机端触点释放与真实窗口返回耗时。**实际拔线仍属未测。**

### 剩余真机步骤（未测）

1. 在可交互 Windows 桌面与授权测试手机（USB、无线分开）通过实际窗口操作：在延迟握手/等待首帧时分别点返回、切换设备、切窗失焦、旋转、关闭窗口；记录实际窗口返回与绘制耗时、真实清理耗时，核对本次 `adb forward`（含未知端口按唯一 socket 回收）、临时 `scrcpy-server` 与自有子进程清除，同时核对其他工具进程与转发保持不变。
2. 接管中按住 Q/方向/空格等键实拔数据线并重连：分别记录桌面本地立即停发、错误与残留风险提示、旧队列丢弃、重新选择后只进入只读预览且不自动重放；在手机端触摸测试页单独取证残留触点与真实抬手，未取得手机证据前“实际抬手”保持未测。
3. 复核连接后失焦/最小化、持键旋转、反复进入退出时的真机触摸反馈；当前仅有窗口事件/接管判定、停止代际释放与旧输入释放的合成验证，不能据此宣称手机端已释放。
4. 用真实 ADB server 与测试手机验证 push/forward/握手各阶段取消、未知端口转发列表回收、窗口关闭时后台清理与进程退出等待（含 10 s 超时告警）；当前已用隔离假 ADB 子进程验证真实 `Tunnel::open` 的取消/清理副作用与 serial+socket 过滤，但真实 ADB server、真机、实际拔线/重连与窗口交互仍未测。
5. Linux/macOS 实机运行与交互输入（#4）另行验收；本轮未改输入映射逻辑。仅“发出消息”不表示手机触摸已验证。
