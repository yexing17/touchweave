# Android 直连键鼠与本机触摸可行性研究（T57）

对应议题：#34（AND-01 / AND-02 / T57）。本文件只用 Android 官方公开资料做桌面研究；未操作真机，未申请或绕过平台保护，不实现后续移动端规格。无障碍服务只按官方能力与用途边界记录，不将其认定为通用键鼠映射的获准产品方案；文中的“可用 / 受限 / 不可行 / 证据不足”均为研究结论，不代表产品支持。

查证日期：2026-12-26。文内 `[n]` 为可点击的官方链接（引用定义见第八节）。

## 一、T57 证据验收矩阵（先列矩阵，后查证）

运行时结果在未做真机证据前一律标为“未测”。本矩阵同时作为后续真机验收记录口径；原始日志只留本机，公开摘要须脱敏。

| 编号 | 场景 / 前置 | 操作 | 观察点与通过条件 | 所需脱敏证据 | 当前结论 |
|---|---|---|---|---|---|
| T57-01 | 版本与设备能力基线 | 记录 Android 版本/API、设备代号与构建号；读取 `InputDevice` 列表的 source、键盘类型、外部设备标记、描述符（本地用） | 每台设备均有按 API 版本分层的能力记录；公开材料不含序列号、IMEI、账号等敏感信息 | 版本/API、input source 位掩码、设备数量与外接标记 | 未测 |
| T57-02 | USB 键鼠接入 | 接入 USB 键盘/鼠标，聚焦自研接收页，记录设备增删改与事件；再拔出并重连 | 焦点页收到事件且 source 正确；拔出后活动触点为 0、按下键集合清空；重连可复现且无残留 | 事件序列摘要、设备 add/remove 记录、活动触点计数 | 未测 |
| T57-03 | 蓝牙 HID 键鼠接入 | 在系统设置配对蓝牙键鼠（不在应用内扫描），重复 T57-02 观察 | 未向应用授予蓝牙权限的焦点页仍可收到系统分发的键鼠事件；若因版本/机型不同，如实记录；断开后清零 | 配对方式、应用权限清单、事件序列 | 未测 |
| T57-04 | 键盘事件完整性 | W/A/S/D/Q/E/R/Alt/方向/空格短按、长按、交错按下与松开 | 每次 DOWN 有对应 UP（系统取消时带 `FLAG_CANCELED`）；长按重复与短按可区分；交错松键不丢键、不卡键 | keyCode/action/repeatCount/metaState/deviceId/scanCode 摘要 | 未测 |
| T57-05 | 鼠标 / 触控板事件 | 移动、悬停、左右键、滚轮、拖动；观察 `onGenericMotionEvent` | source 与动作符合官方定义；触控板通常报 `SOURCE_MOUSE`；坐标/滚动方向与设备一致 | action/source/坐标或滚动量/按钮状态 | 未测 |
| T57-06 | 指针捕获（API 26+） | 用户点击后请求捕获；测试相对移动、失焦释放、显式释放、设备重配通知 | 仅获焦视图可请求成功；捕获期间收到相对增量；释放或失焦后恢复正常；无残留捕获或卡键 | 捕获回调、相对 X/Y、焦点变化、设备变更通知 | 未测 |
| T57-07 | 触摸指针追踪 | 自有页单指/双指/多指按下、移动、抬起与系统取消 | 活动 pointer ID 在 MOVE 中稳定；UP/POINTER_UP 后移除；ACTION_CANCEL 清空；停止/失焦后活动触点为 0 | pointerId/actionIndex/active pointer 集合变更 | 未测 |
| T57-08 | 前后台与焦点 | 自有页切后台、弹窗/来电打断、切应用；返回前台再操作 | 后台期间焦点页无键入/鼠标/触摸事件；回前台不重放旧按下；指针捕获被收回；无障碍全局行为单列记录 | 焦点变化时间线、前后台事件计数、回前台首事件 | 未测 |
| T57-09 | 无障碍开启、拒绝与受限状态 | 安装自研无障碍服务；确认系统设置前不能启用；观察拒绝/未启用与 Android 13+ 受限设置状态（不绕过） | 应用无法自行开启；未启用时无触摸输出；记录系统提示与版本差异 | 启用状态、系统版本、系统提示提要（本地）、结果 | 未测 |
| T57-10 | 无障碍单点 / 拖动输出 | 启用 `canPerformGestures` 的自研服务，向自研接收页派发点击与拖动 | 点击至少 DOWN/UP；拖动有连续 DOWN/MOVE/UP 且 pointer ID 一致；结束后活动触点为 0；不能仅凭 `onCompleted` 判接收成功 | `dispatchGesture` 返回与回调、接收页事件日志 | 未测 |
| T57-11 | 无障碍多指输出 | 重叠 2/3/多 stroke；运行时读取 `getMaxStrokeCount()` / `getMaxGestureDuration()`，测上限与超限 | 各指针独立按下/抬起，接收页活动触点归零；超限按平台异常/拒绝处理；记录版本差异 | 上限运行时值、stroke 配置、接收页 pointerId 集合 | 未测 |
| T57-12 | 续接与保持按下 | API 26+ 使用 `willContinue` / `continueStroke` 跨 gesture 续接并最终释放 | 续接期间接收页无提前 UP；最终有 UP；起点不匹配或低版本行为被记录 | 续接路径/时间、回调、接收页 DOWN/UP 序列 | 未测 |
| T57-13 | 中断、取消与真实输入冲突 | 派发中再次派发；物理键鼠/触摸输入；用户停用服务/`disableSelf`；拔设备；锁屏/旋转 | 每次中断后接收页活动触点为 0、无旧输入重放；分别记录派发回调与接收页实际事件及版本差异 | 触发动作时间线、回调、接收页取消/抬起事件、活动触点计数 | 未测 |
| T57-14 | 跨应用自有接收端 | 自研应用 A 的无障碍服务向自研应用 B 的前台页派发；观察未启用服务时的输出 | 仅用户启用无障碍后 B 收到触摸；未启用时无输出；全程不操作第三方应用 | 应用包边界说明、接收页事件、权限状态 | 未测 |
| T57-15 | 权限拒绝与撤销 | USB 授权拒绝/允许/拔出；Android 12+ 蓝牙权限拒绝/撤销；无障碍停用/撤销 | 拒绝不崩溃、不声称已连接；撤销后旧能力停止且不重放；已配对系统键鼠是否仍走系统输入单独记录 | 权限状态变化、应用提示、事件是否继续 | 未测 |
| T57-16 | 停止与异常退出 | 自有页 `onStop`/`onDestroy`/杀进程；`disableSelf`/系统停用服务；拔线；重开应用 | 本地活动触点/按键集合清零；重开不自动接管、不重放；无法确认手机侧抬手时如实标未测 | 停止时间、本地状态快照、重开首事件、复核记录 | 未测 |

## 二、官方资料查证证据表

资料范围：`developer.android.com`、`support.google.com/android`、`android.googlesource.com`（AOSP）公开资料；并用 Context7 的 Android Developers 文档索引交叉核对当前 API。“文档事实”指官方文字直接说明，“源码核对”指 AOSP 实现细节（可能随厂商/版本变化，需真机复核），“研究判断”指由文档推导、尚未实测。

| 编号 | 查证结论 | 版本 / API | 官方依据 | 性质 |
|---|---|---|---|---|
| E1 | Android 3.0 支持 USB/蓝牙完整键盘；Android 3.1 起用户可通过 USB 和/或 Bluetooth HID 同时接入多个外接键盘、鼠标等指向设备，多数情况无需特殊配置或驱动；鼠标支持指向、选择、拖动、滚动、悬停；硬件支持由设备厂商决定 | 3.0（API 11）键盘；3.1（API 12）键鼠与 USB Host | [1][2] | 文档事实 |
| E2 | 硬件键盘事件始终分发给当前获得焦点的 View；可在 Activity/View 的 `onKeyDown`/`onKeyUp`/`onKeyMultiple` 处理；不应依赖软键盘产生 `KeyEvent` | API 1+；硬件键盘 | [3][4][8] | 文档事实 |
| E3 | 按键序列为 `ACTION_DOWN` → 长按重复 `ACTION_DOWN`（`repeatCount > 0`）→ `ACTION_UP`；取消时 `FLAG_CANCELED`；事件带 `keyCode`、`scanCode`、`metaState`、`deviceId`、`source` | API 1+ | [8] | 文档事实 |
| E4 | 鼠标悬停/滚轮/按键走 `onGenericMotionEvent`：移动为 `ACTION_HOVER_MOVE`、滚轮为 `ACTION_SCROLL`、按键为 `ACTION_BUTTON_PRESS/RELEASE`；用 `getSource()` 区分 `SOURCE_MOUSE` 与 `SOURCE_TOUCHSCREEN`；触控板的 `MotionEvent.getSource()` 通常只返回 `SOURCE_MOUSE`（`InputDevice.getSources()` 可含 `SOURCE_TOUCHPAD`） | 3.1+；button 动作 API 23 | [2][5][9][10] | 文档事实 |
| E5 | 指针捕获 API 26+：仅当视图层级有焦点时可请求（如 `onClick`/`onWindowFocusChanged`）；捕获期间其他应用收不到鼠标事件直到释放或失焦被收回；鼠标变为相对增量；触控板按捕获模式处理；设备重配需监听 `InputDeviceListener` | API 26+ | [6][10][11][12] | 文档事实 |
| E6 | 触摸手势从 `ACTION_DOWN` 开始，到 `ACTION_UP` 或 `ACTION_CANCEL` 结束；`pointerId` 在指针活动期间稳定，index 可变；`ACTION_CANCEL` 时应视为所有指针已抬起；视图需容忍异常序列 | API 1+ | [7][9] | 文档事实 |
| E7 | `InputManager.InputDeviceListener` API 16+ 回调设备增/改/删；`InputDevice` 提供 source 位掩码、键盘类型、`getDescriptor()`（API 16，稳定标识）、`isExternal()`（API 29，USB/蓝牙等外设） | API 9 / 16 / 29 | [10][11] | 文档事实 |
| E8 | USB Host API 自 Android 3.1+；应用直接访问 USB 设备需请求权限：`requestPermission()` 弹系统对话框，结果在 `EXTRA_PERMISSION_GRANTED`；拒绝后继续通信会运行时错误；通过 intent-filter 授权时权限持续到设备断开；断开需释放接口并关闭连接 | API 12+ | [13] | 文档事实 |
| E9 | 应用主动使用蓝牙时按用途声明运行时权限：扫描需 `BLUETOOTH_SCAN`，连接已配对设备需 `BLUETOOTH_CONNECT`，广播/可发现需 `BLUETOOTH_ADVERTISE`（Android 12/API 31 起，Nearby devices 提示；Android 11 及以下为旧蓝牙权限 + 位置权限）；拒绝或撤销后应用必须检查权限并降级；面向 Android 13 的应用调用 `BluetoothAdapter.enable()/disable()` 已废弃且返回 `false` | API 31+；旧版 ≤30 | [14][15][27] | 文档事实 |
| E10 | 接收系统分发的蓝牙键鼠 `KeyEvent`/`MotionEvent` 不依赖应用申请蓝牙权限（应用未扫描/连接蓝牙设备）；此为由系统输入分发与蓝牙权限范围推导的结论，需 T57-03 实测 | Android 3.1+ | [1][2][3][14] | 研究判断，未测 |
| E11 | 无障碍服务只能由用户在系统设置中显式启用，应用不能编程化开启；服务在后台运行、生命周期由系统管理；用户可停用或服务调用 `disableSelf()`（API 24）自行停用；官方限定其用途为辅助残障用户 | API 4+；`disableSelf` API 24 | [17][18] | 文档事实 |
| E12 | Android 13+ 安装的应用可能受“受限设置”限制，需用户在系统设置中允许后才能开启无障碍等敏感设置；设备/配置文件所有者可通过 `setPermittedAccessibilityServices` 限制可启用的无障碍服务；具体提示与路径因版本/厂商而异，不绕过 | Android 13+；API 21+ | [16][26] | 文档事实 |
| E13 | `AccessibilityService.dispatchGesture()` API 24+：需在 meta-data 声明 `canPerformGestures`；向触摸屏派发手势；会取消当前任何进行中的手势（用户、本服务或其他服务）；按真实用户触摸派发，可能受放大和“探索点按”影响；返回是否派发；回调 `onCompleted` / `onCancelled`；AOSP 中连接为空时返回 `false` | API 24+ | [17][18][20][23][32] | 文档事实（返回 `false` 条件含源码） |
| E14 | `GestureDescription` 不可变，单位为屏幕像素/毫秒；上限用 `getMaxStrokeCount()` / `getMaxGestureDuration()` 查询；路径需单个 contour、非空、边界非负，`startTime >= 0`、`duration > 0`；零长度路径表示点击；超 stroke 数或总时长抛 `IllegalStateException`；`willContinue` / `continueStroke`（API 26+）可在下一个 gesture 续接，起点须匹配上段终点，续接期间指针保持按下 | API 24+；续接 API 26+ | [20][21][22][28] | 文档事实 + 源码核对 |
| E15 | AOSP 的 stroke 上限：Android 7.0–10 为 10 条，Android 11–16 为 20 条；总时长上限 60,000 ms（所查标签一致）；stroke 数上限不等于同时可用触点数，后者受设备能力限制（可用 `TouchInteractionController.getMaxPointerCount()` 查询，AOSP 注入器源码中 pointerId 映射上限为 10，仅作参考） | Android 7.0–16 标签核对 | [24][28][29][30][31][33][35] | 源码核对 |
| E16 | AOSP 注入器收到真实 `MotionEvent` 时会取消正在注入的手势（仅对进行中的 `SOURCE_MOUSE` `ACTION_HOVER_MOVE` 有特殊放行），注释称外接指针移动几乎无法完成注入手势；非续接的新派发还可能取消真实手势并发送 `ACTION_CANCEL`。采样步长：AOSP 7.1.2–10 固定 100 ms，`android-11.0.0_r1` 为 16 ms，较新 main 按目标 SDK/刷新率计算（`targetSdk <= Q` 仍 100 ms）。以上为实现细节，真机需分别记录 | AOSP 各版本标签 + main | [32][33][36] | 源码核对，非全设备保证 |
| E17 | `AccessibilityService.onKeyEvent()` API 18+：可先于系统其他部分观察按键；需 `canRequestFilterKeyEvents=true` 及 `FLAG_REQUEST_FILTER_KEY_EVENTS`；事件为副本，返回 `true` 会消费该事件、不传给应用；必须保持 down/up 序列完整 | API 18+ | [18][19] | 文档事实 |
| E18 | `AccessibilityService.onMotionEvent()` 与 `setMotionEventSources()` API 34+：可观察通用 `MotionEvent`，源可含鼠标、触控板等；所选源的 MotionEvent **不会再发给系统其余部分**；若任一已启用服务请求触摸探索模式，`onMotionEvent` 收不到触摸屏事件；官方建议优先用 `TouchInteractionController` | API 34+ | [18][19] | 文档事实 |
| E19 | `TouchInteractionController` API 33+：仅在启用 `FLAG_REQUEST_TOUCH_EXPLORATION_MODE`（且声明 `canRequestTouchExplorationMode`）时接收触摸屏 motion；用于触摸探索/辅助手势，不是通用键鼠监听或后台注入通道；可查询 `getMaxPointerCount()` | API 33+ | [24] | 文档事实 |
| E20 | 普通第三方应用没有跨应用注入任意按键/触摸的公开权限路径：`UiAutomation.injectInputEvent()` API 18 属于 UI 测试自动化能力；AOSP `InputManager.injectInputEvent()` 为 `@hide` 且要求 `INJECT_EVENTS` 权限。公开可用的跨应用触摸输出路径是用户启用的无障碍 `dispatchGesture` | API 18+ / AOSP | [25][34] | 文档事实 + 源码核对 |

**版本要点（证据表中的 API 级别汇总）：** 3.0/11 外接键盘；3.1/12 外接键鼠、鼠标悬停/滚轮、USB Host；4.1/16 `InputDeviceListener`/`getDescriptor()`；4.3/18 `onKeyEvent` 键过滤、`UiAutomation`；7.0/24 `dispatchGesture`/`GestureDescription`/`disableSelf`；8.0/26 指针捕获、`SOURCE_MOUSE_RELATIVE`、续接；10/29 `isExternal()`；11/30 stroke 上限升至 20、`setDisplayId()`；12/31 蓝牙运行时权限、`FLAG_SEND_MOTION_EVENTS`；13/33 受限设置、`TouchInteractionController`；14/34 `onMotionEvent`/`setMotionEventSources`；15–16/35–36 仅核对 AOSP stroke 上限仍为 20 条 / 60,000 ms，其余未逐版本核对。

## 三、可行性结论（按场景）

| 场景 | 结论 | 依据与边界 | 未测 |
|---|---|---|---|
| 自有测试页 + USB/蓝牙 HID 键鼠（前台焦点） | **可用（平台文档支持；真机未测）** | Android 3.1+ 支持外接键鼠；键盘事件给焦点 View，鼠标通用 motion 事件按指针位置分发；指针捕获 API 26+ 提供相对移动；系统分发的键鼠事件无需应用申请蓝牙/USB 权限（E10 为判断） | T57-01–08、13、15、16；多设备/布局/硬件差异 |
| 自有测试页 + 触摸与多指 | **可用（平台基础能力；真机未测）** | `MotionEvent` 手势生命周期与稳定 pointer ID；`ACTION_CANCEL` 清空 | T57-07、16；同时触点数上限 |
| 自有应用后台捕获键鼠 | **不可行（按焦点分发模型）** | 键盘事件只给当前焦点 View；指针捕获仅对获焦视图可请求且失焦被收回；后台窗口不在焦点序列 | 实际后台切换/OEM 边界时序 |
| 跨应用（不同包，仍为自研接收端）键盘观察 | **受限（仅用户启用无障碍 + 键过滤能力）** | `onKeyEvent` API 18+，需 `canRequestFilterKeyEvents` 与用户启用，可消费事件；Android 13+ 受受限设置、设备策略限制；普通应用无此能力；不作为通用键鼠映射的获准方案 | T57-09、13、14；安全窗口/输入法/厂商行为 |
| 跨应用鼠标/触控板观察 | **受限且证据不足** | `onMotionEvent` API 34+ 需 `setMotionEventSources`，且会截走所选源事件不再下发；`TouchInteractionController` 仅触摸屏且要求触摸探索模式 | 与触摸探索、其他无障碍服务共存 |
| 跨应用触摸输出（点击、滑动、预设多指手势） | **受限可用（仅平台授权的无障碍能力；真机未测）** | `dispatchGesture` API 24+，需用户启用的无障碍服务 + `canPerformGestures`；手势不可变、预设路径/时长，stroke 上限 10（7–10）/20（11+）、总时长 60 s；采样步长见 E16；新派发与真实输入会取消进行中手势；受放大/探索点按影响；仅代表官方能力，不代表产品批准 | T57-10–15；目标是否真正接收、延迟/平滑、多指稳定性、取消时序 |
| 物理鼠标实时驱动跨应用连续触摸（低延迟拖动/保持） | **受限，证据不足；按 AOSP 实现不利** | `GestureDescription` 为不可变预设路径；AOSP 注入器收到真实 `MotionEvent` 会取消注入手势（注释称外接指针移动几乎无法完成手势）；指针捕获也只在本应用获焦时工作 | 未测；若继续须先真机验证冲突/取消频率 |
| 普通第三方应用跨应用注入按键/触摸 | **不可行（公开权限路径不存在；不绕过）** | `UiAutomation` 属测试自动化；`InputManager.injectInputEvent` 为 `@hide` + `INJECT_EVENTS`，不适用于普通应用（E20） | 不适用（明确不做绕过或测试步骤） |
| 无障碍服务自动启用或静默提权 | **不可行且不在范围** | 必须用户手动启用；Android 13+ 受限设置；设备管理员可限制 | 不适用 |

**AND-02 研究结论：** 自有测试页上的物理键鼠接入与触摸追踪有官方文档依据，但**未做真机验证**；跨应用路径只有用户显式授权的无障碍能力，触摸输出受“预设手势、取消语义、采样粒度、用户控制”限制，实时物理鼠标驱动触摸证据不足。当前总体判定为**受限 / 证据不足**，不据此宣称产品支持；若继续，应先按 T57 矩阵在自有测试页取真机证据，再另立移动端规格（本文件不实施）。

## 四、权限、前后台、拒绝/撤销与停止/断开行为

| 路径 | 提示、拒绝或撤销 | 停止 / 断开 / 前后台 | 未测点 |
|---|---|---|---|
| 自有页普通键鼠/触摸事件 | 无运行时权限弹窗；由系统输入分发与焦点决定；无焦点即收不到 | 仅前台获焦窗口接收；失焦/`onStop`/销毁后不再接收；本地活动集合应清零；设备拔出经 `InputDeviceListener` 通知；指针捕获失焦被收回 | 失焦/停用/拔出时的零触点时序（T57-02、06–08、16） |
| 应用直接访问 USB（`UsbManager`） | `requestPermission()` 系统对话框；拒绝后继续通信会运行时错误；应提示未授权 | 断开时释放接口并关闭连接；intent 授权持续到设备断开 | 拒绝后重试、不同厂商 USB Host 支持（T57-15） |
| 应用主动发起蓝牙扫描/连接 | Android 12+ 按用途申请 Nearby devices 运行时权限；≤11 旧蓝牙 + 位置权限；拒绝/撤销后不能操作，应降级 | 用户可随时撤销；应用每次操作前检查权限；系统设置配对 HID 由系统处理 | 无蓝牙权限时已配对系统键鼠是否仍可进自有页（T57-03）；旧版权限组合（T57-15） |
| 无障碍服务与 `dispatchGesture` | 用户手动在系统设置启用；Android 13+ 受限设置、设备管理员可阻止；未启用/被拒绝时服务未绑定，无法调用；AOSP 中连接为空返回 `false` | 用户停用或 `disableSelf()` 会停止服务；普通后台应用无键鼠事件，已启用服务可在后台派发；触摸探索模式开启时 `onMotionEvent` 不收触摸屏 | 设备断开、服务生命周期、派发回调、接收端活动触点是否归零分别记录；不保证收到 `onCancelled`、`ACTION_CANCEL` 或最终抬手（T57-09–16） |

## 五、自有测试页验证办法（仅方案，不含真机操作）

1. **范围与组件**：只使用自研测试套件，不操作任何第三方应用。接收端为自研前台 Activity（全屏自定义 View，显式请求焦点；Android 9+ 不自动分配初始焦点 [3]）；发送端为自研无障碍服务，声明 `BIND_ACCESSIBILITY_SERVICE` 与 `android:canPerformGestures="true"`；如仅观察官方键过滤能力边界，可另建配置声明 `android:canRequestFilterKeyEvents="true"`，不将其作为通用键鼠映射方案 [17][18][19]。跨应用测试使用两个自研包（A 服务 → B 接收页），仅跨越自有应用边界。
2. **接收页记录**：本地写 JSONL（不写入公开仓库），字段含相对时间戳、事件类型、`source`、`deviceId`、`pointerId`/`actionIndex`/`actionMasked`、坐标、按键 `keyCode`/`action`/`repeatCount`/`metaState`/`scanCode`、应用前后台/焦点状态；同时显示活动 pointer ID 集合与按下键集合。发送端另行记录 `dispatchGesture` 返回值与回调，与接收端按时间对齐。
3. **输入设备快照**：启动时用 `InputDevice.getDeviceIds()`/`getDevice(id)` 记录 `sources`、`getKeyboardType()`、`isExternal()`、描述符（仅本地），并注册 `InputManager.InputDeviceListener` 记录增/改/删 [10][11]。
4. **自有页物理键鼠用例**：覆盖 T57-02–08；键盘记录 down/up/repeat/取消标志，鼠标记录 hover/button/scroll/absolute，指针捕获记录相对增量、失焦收回、设备重配通知，触摸记录 pointer ID 稳定性与 UP/CANCEL 后清零 [3][6][7][8][9]。
5. **无障碍触摸输出用例**：派发前查询并记录 `getMaxStrokeCount()`/`getMaxGestureDuration()`；分别派发点击、拖动、2/3/多指重叠 stroke、上限与超限、`willContinue`/`continueStroke` 续接。点击允许仅 DOWN/UP，拖动才要求连续 MOVE；同时记录发送端回调与接收端 DOWN/MOVE/UP/CANCEL 及活动触点 [20][21][22][23]。
6. **取消与异常用例**：覆盖 T57-13/16：派发中再次派发、真实键鼠/触摸介入、停用服务、`disableSelf()`、设备拔出、切后台/锁屏/旋转；把设备断开、服务生命周期、派发回调、接收端触点归零分别记录，不预设必然收到 `onCancelled`/`ACTION_CANCEL` 或最终抬手 [18][33]。
7. **判定口径**：`onCompleted` 只证明平台完成注入，不证明目标应用接收或处理；通过须以接收页日志与活动触点为准。每项记录正常与异常路径；出现残留触点、无法确认抬手或版本差异时标“未测/失败”，并保留原始日志。
8. **脱敏与保存**：公开摘要只保留 Android 版本/API、设备代号、构建摘要、连接方式（USB/蓝牙）、事件序列摘要、pointer 集合变化与结论；不公开序列号、IMEI、账号、原始屏幕截图或个人设备名。原始日志与录屏只留本机。

### 浏览器离线键鼠观察页（T57 补充夹具，不是原生测试应用）

仓库内 `desktop/fixtures/t57-input-test.html` 是仅在本机浏览器运行的独立离线观察页（行为测试 `t57-input-test.test.mjs`、无头浏览器测试 `t57-input-test.browser.test.mjs`，复用 `browser-harness.mjs`；不是 Android 原生接收页）。它只用于补充 T57 中“系统已连接 HID 键鼠在浏览器页面可见什么”的页面侧证据：

- **离线与隐私**：单 HTML、内联 CSS/JS，CSP `default-src 'none'`；无外部请求/脚本，无 Cookie/localStorage/sessionStorage/IndexedDB，无权限或网络 API。页面没有 `<input>`/`<textarea>`/`contenteditable`，从不读取可打印 `event.key`、剪贴板或输入法文本；事件仅保留在内存最近 300 条，导出时才生成只读文本，刷新即清空。仅记录白名单物理键码（`KeyW/KeyA/KeyS/KeyD/KeyQ/KeyE/KeyR/AltLeft/AltRight/Arrow*/Space`）的 down/up/repeat/修饰键与浏览器键码，忽略其他键与 `isComposing` 合成事件；只在用户点「开始记录」且页面获焦时观察。鼠标只观察 `pointerType=mouse` 且从测试区开始的按下：悬停移动仅在测试区或已按住指针时记录，忽略 touch/pen 与工具栏悬停；窗口级监听与 pointer capture 让区外松开仍能清零。
- **停止、取消与本地清零**：`keyup`/`pointerup` 只代表浏览器收到真实抬键事件；`pointercancel` 是浏览器取消。主动停止（`local_stop`，按钮「停止并撤销观察」；撤销仅指停止本页观察，不涉及 Android 权限撤销）、失焦（`local_blur`）、页面隐藏（`local_hidden`）、`pagehide`（`local_pagehide`）都会先释放本页持有的 pointer capture，再清除本地活动按键/鼠标状态、停止记录并记录清理前后数量，不伪装成收到抬起，不自动恢复；重新开始必须再点「开始记录」，停止后的旧事件不记录，重新开始后迟到的 `keyup` 标为 `orphan=1`。
- **人工用法（自有设备）**：把该单文件复制到自有设备并以浏览器打开（不放到公开位置、不需要服务器），用系统设置连接键鼠后点「开始记录」，测试白名单按键、拖动/左右键/滚轮、停止并撤销观察、切到其他应用再返回；需留存时点「文本」仅在本机复制，公开前脱敏。
- **复核命令（无头、无需手机）**：

```text
node desktop/fixtures/t57-input-test.test.mjs
node desktop/fixtures/t57-input-test.browser.test.mjs
```

无头脚本找不到 Chromium/Edge 时以退出码 2 明确报告跳过；浏览器脚本使用 `desktop/target/fixture-browser-*` 临时 profile 并在结束清理。自动化只验证页面自身行为（Node VM 行为；无头 Chromium 的 568×320/640×360 布局、真实键盘/鼠标/滚轮、主动停止、导出对话框与切换到第二标签页后的真实失焦清零），不是手机证据。

| 页面可观察项 | 对 T57 的用途 | 浏览器可观测边界 |
|---|---|---|
| 白名单键 down/up、repeat、修饰键、浏览器 `code`/`keyCode`/`location` | 辅助 T57-04：系统已连接 HID 键盘时检查 DOM 按键配对序列 | 不是 Android `KeyEvent`：无原生 action/repeatCount/metaState/deviceId/scanCode/`FLAG_CANCELED`/source；不能证明全部按键或系统取消路径 |
| 鼠标/触控板 pointer 事件、`buttons` 掩码、滚轮 delta、坐标 | 辅助 T57-05：检查浏览器对测试区内悬停、拖动、左右键、滚轮的分发 | 无 `onGenericMotionEvent`、无 `SOURCE_MOUSE`/`SOURCE_TOUCHPAD` 区分；仅接受 `pointerType=mouse`，不覆盖 pen；无头 Chromium 实测中同一指针的 chorded 按键按下/抬起表现为 `pointermove` + `buttons` 掩码变化而非独立 `pointerdown/up`；坐标/滚轮量受浏览器缩放影响 |
| `blur`、`visibilitychange`、`pagehide` 与清理前后计数 | 辅助 T57-08/16：记录页面失焦/隐藏时间线、活动集合归零、回前台不自动恢复且不重放旧按下 | 只覆盖浏览器页面生命周期；不等于 Android `onPause`/`onStop`、系统指针捕获收回或设备端抬手 |
| `pointercancel`、主动停止/失焦/隐藏清零、迟到的 `orphan=1` | 辅助 T57-13/16：观察浏览器取消、主动停止、本地清零语义与停止后不记录后续事件 | 无法观察系统/无障碍取消、服务生命周期、锁屏/旋转或真实拔线；本地清零不等于手机/系统侧已释放 |
| 系统已连接 HID 是否在页面产生事件 | 仅辅助 T57-02/03：人工观察系统配对/接入后页面是否收到白名单键鼠事件 | 页面无法区分 USB/蓝牙/设备来源，无法观察设备 add/remove、`InputDevice` 描述符或 `isExternal()`；不能声称实际接入或断开已验证 |
| 外部操作前后页面是否仍收到事件 | 仅辅助 T57-15：作为外部拒绝/撤销/断开动作前后的可见性旁证 | 页面不申请、不读取、不验证 USB/蓝牙/无障碍或运行时权限，无权限弹窗/拒绝/撤销状态；不能证明原生权限路径 |

**不覆盖的 T57 项**：T57-01（版本与 `InputDevice` 基线）、T57-06（Android 指针捕获相对移动）、T57-07（触摸多指追踪，仍用既有 `m0-touch-test.html`，本页忽略 touch）、T57-09–12/14（无障碍服务、手势输出、跨应用）及 T57-15 的原生权限验证均不在本页能力内，保持“未测”。本页只作页面侧补充证据，不能替代真机原生接收页；第一节矩阵仍为“未测”，不据此宣称产品支持。

## 六、限制、未测项与后续决定

- **未测**：本文未操作真机；T57-01 至 T57-16 运行时结果全部未测；所有“可用/受限”仅为文档或源码层面的可行性判断。
- **版本与硬件差异**：Android 3.1+ 外接键鼠支持取决于设备硬件与厂商；AOSP stroke 上限 7.0–10 为 10、11–16 为 20，且不等于同时可用触点数；注入步长与取消行为随版本/目标 SDK/刷新率变化，必须运行时读取并真机复核 [2][28][31][32][36]。
- **权限与策略**：无障碍必须用户手动开启；Android 13+ 受限设置具体触发条件、厂商 UI、设备管理员策略会改变路径 [16][26]；不尝试绕过，不把无障碍能力当作默认产品或通用键鼠映射方案。
- **触摸输出限制**：`dispatchGesture` 是预设手势而非任意实时指针通道；会取消现有手势，真实输入会取消注入手势；受放大/探索点按影响；`willContinue`/`continueStroke` 语义与发送端/接收端实际时序未测 [17][20][21][22][33]。
- **跨应用观察限制**：`onKeyEvent` 可观察/消费全局按键但需用户授权键过滤能力；`onMotionEvent`/`setMotionEventSources` 会截走所选源事件；`TouchInteractionController` 依赖触摸探索模式；均未实测 [18][19][24]。
- **后续决定**：如要继续 Android 独立模式，先以自有测试页执行 T57 矩阵并取得各版本真机证据，再决定是否另立移动端规格；在此之前保持输入来源、动作语义与输出适配分离，不改变桌面选型与发布结论。

## 七、参考链接

[1]: https://developer.android.com/about/versions/android-3.0-highlights "Android 3.0 Platform Highlights"
[2]: https://developer.android.com/about/versions/android-3.1-highlights "Android 3.1 Platform Highlights"
[3]: https://developer.android.com/develop/ui/views/touch-and-input/input-events "Input events overview"
[4]: https://developer.android.com/develop/ui/views/touch-and-input/keyboard-input/commands "Handle keyboard actions"
[5]: https://developer.android.com/develop/ui/views/touch-and-input/input-compatibility-on-large-screens "Input compatibility on large screens"
[6]: https://developer.android.com/develop/ui/views/touch-and-input/gestures/movement "Track touch and pointer movements"
[7]: https://developer.android.com/develop/ui/views/touch-and-input/gestures/multi "Multi-touch gestures"
[8]: https://developer.android.com/reference/android/view/KeyEvent "KeyEvent API reference"
[9]: https://developer.android.com/reference/android/view/MotionEvent "MotionEvent API reference"
[10]: https://developer.android.com/reference/android/view/InputDevice "InputDevice API reference"
[11]: https://developer.android.com/reference/android/hardware/input/InputManager.InputDeviceListener "InputManager.InputDeviceListener"
[12]: https://developer.android.com/reference/android/view/View "View API reference"
[13]: https://developer.android.com/develop/connectivity/usb/host "USB host overview"
[14]: https://developer.android.com/develop/connectivity/bluetooth/bt-permissions "Bluetooth permissions"
[15]: https://developer.android.com/training/permissions/requesting "Request runtime permissions"
[16]: https://support.google.com/android/answer/12623953 "Android Help: Learn about restricted settings"
[17]: https://developer.android.com/guide/topics/ui/accessibility/service "Create your own accessibility service"
[18]: https://developer.android.com/reference/android/accessibilityservice/AccessibilityService "AccessibilityService API reference"
[19]: https://developer.android.com/reference/android/accessibilityservice/AccessibilityServiceInfo "AccessibilityServiceInfo API reference"
[20]: https://developer.android.com/reference/android/accessibilityservice/GestureDescription "GestureDescription API reference"
[21]: https://developer.android.com/reference/android/accessibilityservice/GestureDescription.Builder "GestureDescription.Builder API reference"
[22]: https://developer.android.com/reference/android/accessibilityservice/GestureDescription.StrokeDescription "GestureDescription.StrokeDescription API reference"
[23]: https://developer.android.com/reference/android/accessibilityservice/AccessibilityService.GestureResultCallback "GestureResultCallback API reference"
[24]: https://developer.android.com/reference/android/accessibilityservice/TouchInteractionController "TouchInteractionController API reference"
[25]: https://developer.android.com/reference/android/app/UiAutomation "UiAutomation API reference"
[26]: https://developer.android.com/reference/android/app/admin/DevicePolicyManager "DevicePolicyManager API reference"
[27]: https://developer.android.com/about/versions/13/behavior-changes-13 "Android 13 behavior changes"
[28]: https://android.googlesource.com/platform/frameworks/base/+/refs/heads/main/core/java/android/accessibilityservice/GestureDescription.java "AOSP GestureDescription (main)"
[29]: https://android.googlesource.com/platform/frameworks/base/+/refs/tags/android-10.0.0_r1/core/java/android/accessibilityservice/GestureDescription.java "AOSP GestureDescription (android-10.0.0_r1)"
[30]: https://android.googlesource.com/platform/frameworks/base/+/refs/tags/android-11.0.0_r1/core/java/android/accessibilityservice/GestureDescription.java "AOSP GestureDescription (android-11.0.0_r1)"
[31]: https://android.googlesource.com/platform/frameworks/base/+/refs/tags/android-16.0.0_r1/core/java/android/accessibilityservice/GestureDescription.java "AOSP GestureDescription (android-16.0.0_r1)"
[32]: https://android.googlesource.com/platform/frameworks/base/+/refs/heads/main/core/java/android/accessibilityservice/AccessibilityService.java "AOSP AccessibilityService (main)"
[33]: https://android.googlesource.com/platform/frameworks/base/+/refs/heads/main/services/accessibility/java/com/android/server/accessibility/MotionEventInjector.java "AOSP MotionEventInjector (main)"
[34]: https://android.googlesource.com/platform/frameworks/base/+/refs/heads/main/core/java/android/hardware/input/InputManager.java "AOSP InputManager (main)"
[35]: https://android.googlesource.com/platform/frameworks/base/+/refs/tags/android-7.0.0_r1/core/java/android/accessibilityservice/GestureDescription.java "AOSP GestureDescription (android-7.0.0_r1)"
[36]: https://android.googlesource.com/platform/frameworks/base/+/refs/tags/android-11.0.0_r1/core/java/android/accessibilityservice/AccessibilityService.java "AOSP AccessibilityService (android-11.0.0_r1)"
