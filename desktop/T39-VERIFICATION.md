# #39 安全切换离线窗口验收摘要与 #36 补测边界

2026-12-27 · #39（T69 安全切换）离线合成演示真实窗口记录 · 基线 `integration/desktop-roadmap` `8159e00`

## 已通过的 #39 真实窗口记录

来源：根工作树 `bin/t39/desktop/target/t39-window-live-132700/`（原始日志只留在本机，不入库）。按脱敏要求复制到根忽略目录 `desktop/target/t39-window-pass-20261227-132700/`：移除本机可执行文件路径、PID 与窗口句柄，保留事件、断言快照与可执行文件摘要。

- schema：`touchweave.t39.offline-window.v1`，模式 `offline_synthetic_demo`，`real_device=false`、`phone_or_adb_used=false`。
- 启动：`started_utc=2026-12-27T05:27:01.1909813Z`，持续 `4021 ms`，EXE SHA-256 `734d08256f109e45c5fbb7f95fe8e60e872c45d7fd2ed15bd2357d8ae0939c66`。
- 窗口与清理：自启进程正常退出（`own_process_exited=true`、`completed=true`、`abort_reason=""`），退出时无按键残留（`keys_down_at_exit=[]`）；已有其他实例 PID 前后不变。脚本仅在 `GetForegroundWindow` 匹配自启窗口句柄/PID 时发送 UIA 调用和 `SendInput`，未修改前台保护或焦点设置。
- 11 条事件全部 `pass=true`：首页、打开离线演示、仅显示受支持实验配置、接管并按住 `Q+Left`、切到长边 ≤1600 后回到只读预览（原稳定配置保留、旧触点释放、无重放、重新接管才生效）、重新接管并新按键、全屏下 F12 停止、全屏下 Esc 停止、退出全屏回到 1126×719 窗口。

## 本轮 #36 的 C3 补测与未测项

#39 上述记录覆盖正常切换与全屏内停止，但未覆盖“全屏时进入切换视图/返回首页”的退出全屏入口。本轮在 workspace、切换视图与首页共用 `fullscreen_button` 入口，并保留工作区固定停止入口与失焦停止，不修改前台保护；新增 720×470 / 1110×680 离屏布局与状态测试，验证 `退出全屏` 入口与 `停止 F12` 控件均可见且无横向溢出。

**未测**：本轮 RDP 会话处于断开状态（`query user` 显示会话 2 断开），未启动新的 `--offline` 真实窗口复跑 UIA，也未绕过前台/焦点保护；该项留待可交互桌面上按同一脚本重测。真实手机、真实切换、PresentMon 真采与跨平台仍按仓库既有口径为未测。
