# TouchWeave

**Android 真机投屏与输入映射工具。** 为不同应用组合触控模块，自定义键位和屏幕布局，按需分享其中一部分或整套控制方案。

> Mirror your Android device on a PC. Build, customize and share reusable controls for your apps and games.

**项目状态**　开源原型，采用 [Apache-2.0](LICENSE) 许可。`develop` 分支已实现通用模块引擎、本地方案库、截图标定、文件导入导出和 Windows 编辑界面。已完成首轮 USB 真机验证，无线延迟与完整技巧对照仍待验收。可从 [GitHub Releases](https://github.com/yexing17/touchweave/releases) 获取 Windows 标准版和单文件版构建包。

**标准版** `TouchWeave.exe` 可直接离线编辑和试键。使用真机时请另行启动 [Scrcpy Mask v0.9.0 Windows x64](https://github.com/AkiChase/scrcpy-mask/releases/tag/v0.9.0)。如需只带一个 EXE 换电脑，可在构建电脑上按下文制作单文件版。

## 一套方案可以分开用

| 想做什么 | 支持的分享内容 |
|---|---|
| 把两个按键控制同一手指的操作借给另一个应用 | **单个模块**，在目标方案中重新选择键和触摸位置 |
| 换成习惯的键位，保留自己的屏幕位置 | **按键绑定**，按模块和输入名称对齐 |
| 沿用别人排好的触摸位置，保留自己的键盘手感 | **屏幕布局**，导入后在本机确认偏移 |
| 给另一位用户一套可继续修改的起点 | **完整控制方案**，附带模块、绑定和公共布局，排除设备信息与本机校准 |

第一套示例是[《QQ 飞车手游》经典键位](docs/examples/qqspeed.md)，另一套[阅读器翻页示例](docs/examples/packs.md)只需要两个触摸位置。两套都只是 JSON 数据，由同一个通用引擎执行。

## 单文件版 · Windows x64

把 `bin\portable\TouchWeave.exe` 单独复制到目标电脑，双击即可打开。适用于标准 Windows 10 1903 及以上版本和 Windows 11 x64，使用[系统预装的 .NET Framework 4.8 或 4.8.1](https://learn.microsoft.com/dotnet/framework/get-started/system-requirements)。无需另装 .NET SDK、Mask、ADB、VC++ 运行库或 Node.js。投屏需要可用的图形驱动。精简系统可能缺少系统组件。

1. 第一次打开默认选中「经典 QWE」，含 R 复位和 Alt 技能。可以直接「离线预览」。
2. 用数据线接入手机，在手机上允许这台电脑调试。点「刷新设备」自动准备投屏服务，选择设备后点「连接投屏」。也可按下文走无线配对。USB 识别仍取决于 Windows 上适配手机的驱动和手机端授权。
3. 手机横屏后点「读取截图」，逐项检查八个目标，再点「启用真机」。模板坐标仅供参考。已有自定义方案可从旧电脑导出分享包，在新电脑导入并重新确认位置。

程序不从网络下载依赖。首次使用投屏功能时优先复用已运行的本机 Mask，否则自动将内置组件释放到 `%LOCALAPPDATA%\TouchWeave\mask-0.9.0`（约 64 MiB）并启动。Mask 可能打开本机控制网页并尝试联网检查更新，离线时可忽略更新检查。关闭 TouchWeave 后 Mask 仍可独立运行。已有 Mask 配置继续生效，若改过端口请同步调整「本机端口」。

单文件版的方案库和连接信息在 `%LOCALAPPDATA%\TouchWeave`，Mask 自身设置在 `%APPDATA%\com.akichase.scrcpy-mask`。只复制 EXE 即可换电脑，个人配置留在原电脑。

### 本地制作单文件版

在 Windows x64 上使用 Windows PowerShell 5.1 和下文的构建环境。将 [Scrcpy Mask v0.9.0 Windows x64 原版 ZIP](https://github.com/AkiChase/scrcpy-mask/releases/tag/v0.9.0) 放在 `bin\mask-0.9.0-download\scrcpy-mask-windows-x64.zip`。将环境变量 `TOUCHWEAVE_VC_X64` 设为有权使用的微软签名 x64 `vcruntime140.dll` 完整路径，然后执行 `build.cmd portable`。脚本会核对上游 ZIP 摘要、DLL 签名和架构，输出 EXE 和 SHA-256。个人使用的离线副本不纳入 Git，公开分发前请查阅[第三方清单](THIRD_PARTY_NOTICES.md)。

## 从源码构建与试键

使用 Windows 桌面环境和 .NET Framework 4.8。构建脚本调用系统的 C# 编译器。打开项目目录中的命令提示符：

```bat
build.cmd
bin\TouchWeave.exe
```

首次打开可点「加入示例」选择「横屏阅读器」或「经典 QWE」，再点「离线预览」直接试键。离线模式只记录预期触点，不连接手机。`bin\SpeedKeys.exe` 保留旧原型的固定角色界面，用于对照旧 `profile.json`。

在可交互桌面运行 `build.cmd test`，检查旧原型 15 项、通用规格 166 项和界面 18 项。`node mock-test.mjs` 检查旧通道的模拟配对、连接、投屏与触摸收发。制作单文件版后，运行 `powershell -NoProfile -File Packaging\Test-Portable.ps1` 检查内置组件、ADB、模板和缓存修复。

## 通用模块与编辑

内置模块类型：

| 类型 | 功能 | 输入 | 目标 | 最大触点 |
|---|---|---|---|---:|
| `contact@1` | 点击、按住、松开 | `press` | `point` | 1 |
| `state@1` | 只显示按住状态，不产生触摸 | `press` | — | 0 |
| `axisPair@1` | 双向控制，支持 `repress`、`slide`、`modified` | `first`、`second`，`modified` 另需 `modifier` | `first`、`second` | 1 |

### 首次连接：USB 有线或无线

**USB 有线优先**（首次调试推荐）：

1. 手机打开开发者选项和 USB 调试，用数据线连接电脑，在手机上允许这台电脑调试。可用 `bin\mask-0.9.0\assets\platform-tools\adb.exe devices -l` 确认序列号（例如 `USBEXAMPLE01`）状态为 `device`。
2. 单文件版可跳过此步。普通源码版从 [Scrcpy Mask v0.9.0 官方发布页](https://github.com/AkiChase/scrcpy-mask/releases/tag/v0.9.0) 单独获取 Windows x64 包，完整解压并启动 `scrcpy-mask.exe`。保持 Web 服务仅在本机监听，默认端口 `27799`；只控制一台手机。
3. 在 TouchWeave 点「刷新设备」，从列表选择 USB 序列号（会自动勾选「已有/USB」），或直接填写序列号后点「连接投屏」。确认 Mask 显示的是目标手机。无需配对码，也无需填写端口。
4. 在手机上进入横屏应用，点「读取截图」。切到「截图与标定」页，确认有效内容区域后选择标定目标：点「确认公共位置」接受归一化映射，或在预览图上点击实际按钮中心进行本机重新标定。宽高比相对参考偏差超过 2% 时必须手动重标。
5. 回到「模块与键位」页配置后点「启用真机」。控制器变为置顶条，保持其获得焦点；F12 / Esc、失焦、断线或画面旋转会停止发送并尝试抬起活动触点。

**无线调试**（Android 11+ 原生配对；Android 10 无配对入口）：

1. 手机打开开发者选项 → 无线调试。需要配对时，在手机点「使用配对码配对设备」，把弹窗的 **IPv4:配对端口** 和六位码填入 TouchWeave 的「配对地址」「配对码」，点「配对」。
2. 回到无线调试主页面，把 **IPv4:连接端口** 填入「ADB 连接地址」，不要勾选「已有/USB」，点「连接投屏」。若手机已被识别成其他序列号，可点「刷新设备」选择已授权目标（会自动勾选「已有/USB」）。
3. Android 10 等没有原生无线调试配对的设备：先用 USB 执行 `adb -s <序列号> tcpip 5555`，再 `adb connect <手机局域网IP>:5555`，然后在 TouchWeave 点「刷新设备」选择 `IP:5555`（走「已有/USB」路径）。

无线调试重开后连接端口可能变化；Android 10 重启后可能需要重新执行 `adb tcpip 5555`。换设备、换布局或改变方向后需要重新确认标定，即使分辨率相同。地址和 Mask 端口保存在本地连接文件 `touchweave-library.json.connection.json`，不进入分享包。

### 编辑、导入与导出

- **改键**：点击绑定行按钮后直接按键盘键或鼠标按钮；Esc 取消。个人改键、显示名、启停覆盖和本机校准默认保留在本地。
- **另存个人方案**：只有点「另存个人方案」才会把本地有效配置生成新的公共方案和新 ID，可再导出分享。
- **分享导出**：可导出选中模块、按键绑定、屏幕布局或完整方案为 `.touchweave.json`。导出前显示预览；只含公共基线，不含设备、连接和本机校准。
- **导入分享包**：先解析并显示预览、冲突、缺失模块、失效校准和差异，再确认应用。缺失模块会阻止导入；键位冲突会列出，应用后须重绑或停用。更新支持版本比较、个人修改保留和撤销。
- **迁移旧配置**：选择旧的 `profile.json` 进入迁移预览，原文件不变；旧像素坐标仅写入本地标定草稿，逐项确认或补标后才可启用。

## 项目文档

- [通用规格与实现边界](SPEC.md) · [控制模块与输入引擎](docs/specs/modules.md) · [分享格式与导入规则](docs/specs/sharing.md)
- [旧版原型规格](docs/prototype.md) · [测试手册](docs/TESTING.md) · [开发与开源计划](ROADMAP.md)
- [贡献指南](CONTRIBUTING.md) · [安全说明](SECURITY.md) · [第三方清单](THIRD_PARTY_NOTICES.md)
