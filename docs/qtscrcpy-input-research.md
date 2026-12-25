# 《QQ 飞车手游》安卓真机投屏与手动竞速操作选型

## 建议和适用范围

这是[首个应用示例](examples/qqspeed.md)的调研，保留方案比较与原始出处。当前原型选用 Scrcpy Mask v0.9.0 和本机 SpeedKeys 控制器，优先验证手机无线调试直连。QtScrcpy 作为可选对照。后续是否修改宿主源码取决于真机结果。最新范围以[项目规格](../SPEC.md)和[验收手册](TESTING.md)为准。

这里按国服安卓真机、Windows、单人手动竞速来评估。每次转向、点喷、松漂和刹车都由玩家决定，范围不含自动连招、跑图、道具赛全道具和特定赛车专属机制。下文把能发出输入、客户端能识别、玩家能反复做成分开看。已核对公开资料与源代码，未用目标手机跑游戏。**没有证据足以保证全部高阶技巧在当前版本都能稳定触发。**

## 一、先确定输入需求

[制作人郑磊在 2018 年的演讲实录](https://m.youxiguancha.com/sixiangguandian/50561.html)解释过，手游把端游侧身时的三键操作改成按方向和漂移后快速滑到反向。[游戏日报的侧身教程](https://game.xiaomi.com/viewpoint/1359077112_1648007730873_13)也明确写了保持漂移、方向手指不抬。两份材料都描述了有效指法，没有公开当前客户端的唯一识别算法。先实测独立按键能否达到相同效果。不要把端游三键同按直接当作手游判定条件。

| 技巧或动作 | 需要手动表达的输入 | 用原版 QtScrcpy 的第一轮试法 | 证据及仍须验证的地方 |
|---|---|---|---|
| 双喷、小漂双喷、空喷、落地喷、氮气延续 | 分开控制方向、漂移、小喷的按下和抬起，在可用窗口点喷 | 独立点按，关闭自动小喷后验证 | [技巧目录](https://wiki.biligame.com/qqspeed/竞速技巧详解)和[指法整理](https://www.taptap.cn/moment/384892738899804220)。发出小喷不代表当时游戏允许使用 |
| CW、CWW、最佳 CWW、WCW、WCWW | C 代表氮气，W 代表小喷。含再次点击、前置漂移或额外小喷条件 | 氮气和小喷分别独立按下松开 | [炫点操作表](https://wiki.biligame.com/qqspeed/炫点)。检查两次小喷之间有松开，不使用固定间隔 |
| 断位双喷、快速出弯 | 方向反打，漂移键连点或第二下保持，按需要接喷 | 每次松、按分别发送，别把漂移做成按下即双击 | [新手上路](https://wiki.biligame.com/qqspeed/新手上路)、[炫点](https://wiki.biligame.com/qqspeed/炫点)。验证反打不会误出侧身 |
| 甩尾、弹射甩尾、牵引甩尾、U 甩 | 漂移持续，同向轻点后再按，第二下由手指决定时长，可再补同向 | 方向用独立按键，避免先从摇杆中心起滑 | [二次按向与双刹示范](https://www.bilibili.com/video/BV1V4411N7wB/)、[玩家整理](https://www.taptap.cn/moment/384892738899804220)。进阶变体具体时机需验证 |
| 停滞漂移、重刹断氮、轻刹和双刹弹射 | 漂移中单点或保持刹车，双刹时独立连点，方向节奏不受影响 | 给刹车独立的键与触点，测试同时按住方向、漂移时双刹 | [双刹教学](https://game.xiaomi.com/viewpoint/1359077112_1685926201719_100)、[炫点](https://wiki.biligame.com/qqspeed/炫点)。两次刹车都应完整抵达 |
| 进阶氮气出弯、进阶断氮出弯 | 保持漂移，方向松开再按，视需要双刹，出弯接氮气与小喷 | 先试独立氮气、小喷指法。若稳定性差，再对照氮气滑到小喷 | [企鹅号指法转载](https://news.17173.com/z/qqfcsy/content/12252019/234827657.shtml)与[露手教学的文字说明](https://www.bilibili.com/video/BV1V4411N7wB/)描述滑键，不能推出只认滑键 |
| 侧身、侧身进阶、瞬侧 | 重点验证方向触点连续跨键及迅速回拉，漂移触点保持 | 比较独立点按、固定滑动和玩家实时横滑，尤其比较回拉 | [制作人讲解](https://m.youxiguancha.com/sixiangguandian/50561.html)直接覆盖普通侧身。[瞬侧教学索引](https://www.bilibili.com/video/BV1vK411X7zE/)仅作复核入口，瞬侧具体判定待实测 |
| 甩尾断位、双刹甩断、断鸟、侧鸟、弹翼甩尾及其他变体 | 逐项录下成功手搓的触点变化再比对，检查是否有额外按钮或跨键滑动 | 列入验收，暂不标记通过 | [社区竞速目录](https://wiki.biligame.com/qqspeed/竞速技巧详解)列有名称。公开文字未充分说明每项输入，不能从名称推导出全部步骤 |

## 二、哪些方案值得做

| 方案 | 选择理由 | 放弃或升级的条件 |
|---|---|---|
| QtScrcpy 原版键位 | 最快验证独立方向、漂移、氮气、小喷、刹车，源码核对见附录 | 需要在按住期间临时决定横滑、停留或回拉，固定动作不能满足时升级 |
| Scrcpy Mask 内置映射 | 有可视化键位、滑动和脚本。可先做两个方向的独立短滑测试 | [方向盘](https://github.com/AkiChase/scrcpy-mask/blob/v0.9.0/src/mask/mapping/direction_pad.rs#L299-L344)从锚点起触，[左右同时按回中](https://github.com/AkiChase/scrcpy-mask/blob/v0.9.0/src/mask/mapping/direction_pad.rs#L460-L505)。单条[脚本的状态](https://github.com/AkiChase/scrcpy-mask/blob/v0.9.0/scripts-help-zh.md)不能直接供其他映射读取，不宜由多个脚本争用一个手指 |
| **Scrcpy Mask 加独立小程序** | [Windows 发行包](https://github.com/AkiChase/scrcpy-mask/releases/tag/v0.9.0)及 [Apache 2.0 许可](https://github.com/AkiChase/scrcpy-mask/blob/v0.9.0/LICENSE)。已有[外部控制接口](https://github.com/AkiChase/scrcpy-mask-external-control/blob/main/API-zh.md)，无需修改投屏项目就能验证手动触点规则 | 多一层进程通信。若测出卡顿或断线后残留，在宿主内做释放保护或将输入模块移入宿主。没有实测前不宣称更快 |
| QtScrcpy 二次开发 | 需要单一程序、现有 Qt 界面或直接管理触点生命周期时合适 | 只扩展按键解析和输入转换，方向组维护一个活跃触点，复用现有发送路径。需要维护 C++ 构建与上游版本，先验证滑动需求再投入 |
| 官方 scrcpy 加自研客户端 | [UHID](https://github.com/Genymobile/scrcpy/blob/master/doc/keyboard.md)可模拟物理键盘，若游戏原生识别可省掉触摸转换 | 未确认当前国服真机有覆盖竞速的原生键盘方案。[原版控制协议](https://github.com/Genymobile/scrcpy/blob/master/doc/develop.md)要求同版服务端，不保证跨版本兼容。已有上层接口时无需自己维护协议 |

### 为什么外部控制方案有可行性

- [消息定义和转换](https://github.com/AkiChase/scrcpy-mask/blob/v0.9.0/src/web/ws.rs#L63-L120)保留触点编号、坐标和参考宽高。[事件枚举](https://github.com/AkiChase/scrcpy-mask/blob/v0.9.0/src/scrcpy/constant.rs#L343-L350)支持 Down、Up、Move。[发送前](https://github.com/AkiChase/scrcpy-mask/blob/v0.9.0/src/scrcpy/connection.rs#L97-L146)按宽高缩放，[序列化](https://github.com/AkiChase/scrcpy-mask/blob/v0.9.0/src/scrcpy/control_msg.rs#L158-L177)保留编号。输入控制器只需要把按键变化变成有序的触摸事件。
- [安卓端参考源码](https://github.com/AkiChase/scrcpy-mask-server/blob/38bc68bb4d0b2eefa3754c502e9356f72218fc1f/server/src/main/java/com/genymobile/scrcpy/control/Controller.java#L520-L568)按外部 ID 查找触点并转换多指按下、抬起。未核实该提交与发行包二进制完全一致。[Android 官方说明](https://developer.android.com/develop/ui/views/touch-and-input/gestures/multi)保证同一活动触点的 ID 稳定，数组下标会变。外部 ID 与安卓本地编号无需数值相同，抬起后编号也可复用，判断连续性要同时看有没有抬起。
- [本机默认地址](https://github.com/AkiChase/scrcpy-mask/blob/v0.9.0/src/config.rs#L24-L26)为回环地址，建议保持。首版只连一台受控手机并停用重复键位。[外部消息分发](https://github.com/AkiChase/scrcpy-mask/blob/v0.9.0/src/web/ws.rs#L234-L253)走广播通道，无单条触摸的目标设备字段。[主控制连接](https://github.com/AkiChase/scrcpy-mask/blob/v0.9.0/src/scrcpy/controller.rs#L156-L179)和[附加控制连接](https://github.com/AkiChase/scrcpy-mask/blob/v0.9.0/src/scrcpy/controller.rs#L305-L324)会订阅同一发送通道。[断开处理](https://github.com/AkiChase/scrcpy-mask/blob/v0.9.0/src/web/ws.rs#L169-L194)未显示补发抬手。不要依赖断网后仍能送出抬起，也不要把写入成功当成游戏已收到。

## 三、手动键位与换向规则

经典布局为 Q 漂移、W 持续按住、E 氮气、↑ 小喷、← 和 → 控制方向、↓ 刹车，空格控制横滑。W 默认只记录按下状态，也可启用独立触摸。桌面版支持点选改键与截图标定。若有额外氮气槽、主动技能或复位键，按实际界面另设独立键。菜单仍用鼠标。[历史设置参考](https://news.bluestacks.cn/archives/1011.html)建议单侧方向、显示刹车、关闭自动小喷。以目前手机实际设置为准，固定横屏后按游戏画面标定坐标，去掉投屏黑边。

- 普通反打时先结束原方向，再在另一侧落指。按住空格时，若原方向仍按着，后按的方向接管同一触点，通过 Move 送到另一侧。按空格本身不产生触摸。两方向都松开就立即抬手，绝不为等待下一键而延迟松手。
- 例如保持 Q、→ 和空格，按 ← 再松 ←，方向触点依次为右按下、移至左、移回右。漂移触点始终不受影响。保持 ← 时先松 → 则继续向左。只在普通点喷不满足需求时再考虑给氮气到小喷增加类似的手动滑动选择。
- 每个独立动作有自己的触点，过滤系统长按重复，保留真实的短按和再次按下。用一条有序连接发送。失焦、重新标定、切模式和主动退出前抬起所有活跃触点。掉线后停用输入并清空本地状态，确认手机无残留后才重新接管，禁止回放旧动作。

### 怎么判断是映射问题，还是操作问题

| 现象 | 先查什么 | 下一步 |
|---|---|---|
| 侧身做不出，但独立点按正常 | 比较保持漂移时手搓成功与键盘换向的轨迹，尤其是方向触点有无抬起 | 方向起点放在真实按钮内，横滑先试直接移动到另一端，再试经过中间点。若游戏认可直接换向，保留更简单的方案 |
| 甩尾偶尔变成长按 | 同向两次按键间是否收到松开，按住漂移是否影响方向键 | 比对实体键盘、PC 收到的事件和安卓触点，不按视频帧合并短按 |
| 氮气后少一次喷 | 氮气和小喷实际按钮是否变位，第二次小喷前是否已松开，第一喷是否满足触发条件 | 在同一出弯位置比较分按和手动滑按，先确认有可用氮气和小喷 |
| 刹车和漂移在切窗口后仍按住 | 是否收到键盘抬起，失焦时通道是否还通 | 另设紧急释放键，在连接正常时释放所有触点。若连接已断，停止输入并复核手机状态 |

### 远程 ADB 连接

日常使用只需手机无线调试和本机 Mask。按[首次无线直连](../README.md)分别填写配对和连接地址。模拟接口测试已通过，尚无无线真机延迟数据。

另有一个独立实验脚本 [remote-adb.ps1](../remote-adb.ps1)，用于手机连在另一台电脑上时访问那台电脑的 ADB Server。参数 `Destination` 指定 SSH 目标，`RemoteAdbPort` 默认 5037，`ControllerPort` 默认 27798。脚本尝试从本机 5037 转到远端服务，再把远端控制端口转回本机以配合 [Mask 的反向连接](https://github.com/AkiChase/scrcpy-mask/blob/v0.9.0/src/web/device.rs#L133-L142)。需要两端端口空闲、远端 ADB 已授权以及仅回环监听的双向转发。`-CheckOnly` 只解析参数，未验证实际视频回传。手机直接无线调试无需执行此脚本。

## 四、怎样决定是否需要改源码

1. **硬件和触点。** 检查 W+Q+→+↓、W+Q+←+↑、W+Q+→+空格+← 以及镜像组合。用 SpeedKeys 离线试键逐步检查每次按下、松开，再用安卓开发者选项的[指针位置](https://developer.android.com/studio/debug/dev-options#input)看轨迹。需要精确核实触点时在独立测试应用记录 MotionEvent，避免仅凭画面猜测。离线试键无法证明触摸已送达手机。
2. **对照侧身和断位。** 在允许的练习环境中固定车、赛道、入弯位置、速度范围、帧率和辅助设置。先保证手搓可复现。左右各试 20 次，分别记录手搓、独立点击、固定划动和手动横滑的成功数、误触数。比较游戏技巧提示和车身轨迹。普通键位效果已接近手搓就停止开发。只有横滑明显改善侧身且普通反打不受影响，才保留双模式。20 次是首轮筛查建议，不是统计保证。
3. **核对连续输入。** 再测双刹弹射、进阶出弯、甩断和瞬侧。检查短按有没有丢失、漂移是否意外松开、双刹是否少一次、氮气和小喷分按是否与滑按效果一致。每项记录具体失误环节。对未核实的变体逐项补录，不套用固定毫秒参数。
4. **拆分延迟。** 同一键盘控制手机，交替看手机屏和 PC 屏，另用高帧率相机同时拍键盘、手机与显示器。分别记录按键到手机响应、手机到电脑画面的帧差，比较中位数和慢的几次。若看手机稳定、看电脑失败，先降投屏分辨率并检查视频链路。若连手机上的触点都缺失，再查输入队列和键盘冲突。
5. **异常处理。** 在独立触摸测试环境试失焦、退出、横竖屏切换、拔线和异常结束。出现残留触点或漏抬手应停止用于游戏，再决定在宿主层补释放或改用 QtScrcpy 内置输入。不要只在正常退出时验收。

[虎牙与官方合办的一次活动](https://blog.huya.com/news/31113)明确禁止物理外设、模拟器和宏，该条款只说明那次活动的要求。未核实普通排位对具体投屏映射的许可，手动映射也不能推定获准。参赛、冲榜和排位分别确认当前规则。

---

## 附录 · QtScrcpy 源码核对

核对 [QtScrcpy v4.2.1](https://github.com/barry-ran/QtScrcpy/releases/tag/v4.2.1) 主仓库 `f90e2259` 和它指向的 [QtScrcpyCore 子模块 `9e388b8a`](https://github.com/barry-ran/QtScrcpyCore/tree/9e388b8aa48e4e1c2cfdef408ef00c4c6b45c921)。桌面端直接分发[预编译手机服务](https://github.com/barry-ran/QtScrcpyCore/blob/9e388b8aa48e4e1c2cfdef408ef00c4c6b45c921/src/third_party/scrcpy-server)。包内版本信息指向 [scrcpy 4.1 的 `fa57d7c6`](https://github.com/Genymobile/scrcpy/commit/fa57d7c6b47139797a8e103f87719740718887d4)，以下把对应的安卓代码作为参考，未做可复现构建核对。

### 第一个值得试的零改码方案

保留 ←、→ 独立点按，另用两枚不冲突的备用键单独测试方向盘。把 `centerPos` 放在左右方向键中间，左右偏移分别对准按钮中心。方向盘的另外两个方向用未占用的按键。起漂时先按一侧备用键，再按住另一侧，松开前一侧，最后抬手。反向也测一次。独立方向组和备用方向组分开操作，避免多出一根手指。**如果从中间落指无法激活方向键，立刻改用从真实方向按钮起触的对照组。** 也可用从左到右、从右到左的固定拖动各做一轮，核对是否只有按住终点和连续回拉时才失败。

### 对二次开发有影响的代码

- **多指和点按。** [按键分发](https://github.com/barry-ran/QtScrcpyCore/blob/9e388b8aa48e4e1c2cfdef408ef00c4c6b45c921/src/device/controller/inputconvert/inputconvertgame.cpp#L64-L140)在常规游戏映射路径过滤系统自动重复。[普通点击](https://github.com/barry-ran/QtScrcpyCore/blob/9e388b8aa48e4e1c2cfdef408ef00c4c6b45c921/src/device/controller/inputconvert/inputconvertgame.cpp#L395-L417)按下时分配触点、松开时释放。桌面[触点上限](https://github.com/barry-ran/QtScrcpyCore/blob/9e388b8aa48e4e1c2cfdef408ef00c4c6b45c921/src/device/controller/inputconvert/inputconvertgame.h#L10)和安卓参考实现的[指针表](https://github.com/Genymobile/scrcpy/blob/fa57d7c6b47139797a8e103f87719740718887d4/server/src/main/java/com/genymobile/scrcpy/control/PointersState.java#L12-L68)均为 10。方向、漂移、刹车、小喷、氮气这五路输入没有耗尽该上限。游戏能否同时接收仍需实测。
- **重复定义不能切换指法。** [键位查找](https://github.com/barry-ran/QtScrcpyCore/blob/9e388b8aa48e4e1c2cfdef408ef00c4c6b45c921/src/device/controller/inputconvert/keymap/keymap.cpp#L328-L413)只取一个节点。把 A 同时配置为点按和方向盘，不能让空格决定用哪一种。`KMT_CLICK_TWICE` 在按下和松开时各点一次，无法保留第二次按住的手感。双刹等动作先用两次独立的 `KMT_CLICK` 实际按键。
- **固定拖动的说明与代码有差异。** [键位文档](https://github.com/barry-ran/QtScrcpy/blob/f90e2259ea6745c30fc242f501a0210771288f8a/docs/KeyMapDes_zh.md#L41-L64)描述了松键抬手。该版本的 [KMT_DRAG 实现](https://github.com/barry-ran/QtScrcpyCore/blob/9e388b8aa48e4e1c2cfdef408ef00c4c6b45c921/src/device/controller/inputconvert/inputconvertgame.cpp#L447-L520)只在按下时启动，轨迹走完自动抬起。新拖动会中止仍在运行的前一次拖动。用它能试固定滑动，但很难根据弯道临时停在终点，或原指立即回拉。
- **方向盘能保持同一指。** [KMT_STEER_WHEEL](https://github.com/barry-ran/QtScrcpyCore/blob/9e388b8aa48e4e1c2cfdef408ef00c4c6b45c921/src/device/controller/inputconvert/inputconvertgame.cpp#L319-L391)从中心落指，将多个方向偏移相加，按键变化时重算移动轨迹。直到方向键都抬起才结束。因此等距左右同按会把目标设回中心。与侧身所需的“手指从有效按钮开始，后按方向立即接管”存在差别。[方向盘状态](https://github.com/barry-ran/QtScrcpyCore/blob/9e388b8aa48e4e1c2cfdef408ef00c4c6b45c921/src/device/controller/inputconvert/inputconvertgame.h#L91-L108)由各方向盘节点共用，建议只放一个测试节点。
- **响应时序。** 桌面通过[投递控制消息](https://github.com/barry-ran/QtScrcpyCore/blob/9e388b8aa48e4e1c2cfdef408ef00c4c6b45c921/src/device/controller/controller.cpp#L23-L42)和[发送路径](https://github.com/barry-ran/QtScrcpyCore/blob/9e388b8aa48e4e1c2cfdef408ef00c4c6b45c921/src/device/controller/controller.cpp#L316-L338)转发输入。安卓参考实现[在注入时取时间并转换为多指事件](https://github.com/Genymobile/scrcpy/blob/fa57d7c6b47139797a8e103f87719740718887d4/server/src/main/java/com/genymobile/scrcpy/control/Controller.java#L512-L620)。电脑按键节奏和实际收到的节奏可能有差异，需分开测量。
- **失焦与切换。** 在[视频窗体事件](https://github.com/barry-ran/QtScrcpy/blob/f90e2259ea6745c30fc242f501a0210771288f8a/QtScrcpy/ui/videoform.h#L57-L74)、[切换映射模式](https://github.com/barry-ran/QtScrcpyCore/blob/9e388b8aa48e4e1c2cfdef408ef00c4c6b45c921/src/device/controller/inputconvert/inputconvertgame.cpp#L715-L735)与[重载配置](https://github.com/barry-ran/QtScrcpyCore/blob/9e388b8aa48e4e1c2cfdef408ef00c4c6b45c921/src/device/controller/controller.cpp#L66-L80)中未发现针对全部活动触点的统一释放。系统是否补发松开要靠真机测试。

### 如果最终选择改 QtScrcpy

在 `QtScrcpyCore` 的 `keymap.cpp` 解析一个可选的双方向按钮组，记录两处坐标、两个方向键和滑动修饰键。在 `inputconvertgame.cpp` 的普通映射分发前处理这组按键。保持实例内的方向按下顺序、当前触点、最后坐标，复用已有触点分配和发送路径。每次真实松按都保留，移动去重按设备和触点分别处理，避免现有[共享坐标过滤](https://github.com/barry-ran/QtScrcpyCore/blob/9e388b8aa48e4e1c2cfdef408ef00c4c6b45c921/src/device/controller/inputconvert/inputconvertgame.cpp#L181-L208)影响别的手指。视频窗体失焦、切换模式和更换映射时主动结束触摸，再清空状态。保留普通点击和现有摇杆行为，避免影响其他游戏。
