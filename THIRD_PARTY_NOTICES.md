# 第三方组件清单

TouchWeave 自有代码采用 [Apache-2.0](LICENSE) 许可。普通源码构建不捆绑投屏组件。`build.cmd portable` 供个人在本机制作离线副本，原样保留上游包中的组件与声明。第三方组件遵循各自的许可。公开发布二进制前须另行核对各组件及其传递依赖的再分发条款。

| 项目 | 关系与证据 | 发布处理 |
|---|---|---|
| [Scrcpy Mask v0.9.0](https://github.com/AkiChase/scrcpy-mask/releases/tag/v0.9.0) | 独立投屏和控制服务。上游仓库提供 [Apache-2.0 许可](https://github.com/AkiChase/scrcpy-mask/blob/v0.9.0/LICENSE) 和[外部接口文档](https://github.com/AkiChase/scrcpy-mask-external-control/blob/main/API-zh.md) | 单文件版内含 Windows x64 原版程序与资源。Copyright (C) 2024 AkiChase，Apache-2.0，许可全文见同目录 `LICENSE`。上游程序启动时会尝试检查更新 |
| Microsoft Visual C++ v14 Runtime | 单文件版在 Mask 旁放置经签名验证的 x64 `vcruntime140.dll` | 遵守 [Microsoft 许可及分发条件](https://learn.microsoft.com/cpp/windows/redistributing-visual-cpp-files)，使用有权使用的运行库制作本地副本，更新 DLL 后应重新打包 |
| [scrcpy-mask-server](https://github.com/AkiChase/scrcpy-mask-server) 与 [scrcpy](https://github.com/Genymobile/scrcpy) | 手机端服务来自 Mask 的发行包。开发机上游包内文件名为 `scrcpy-mask-server-v4.0` | 单文件版保留上游包内的手机端服务。[Apache-2.0](https://github.com/AkiChase/scrcpy-mask-server/blob/main/LICENSE)，Copyright (C) 2018 Genymobile，Copyright (C) 2018–2024 Romain Vimont |
| [Android SDK Platform-Tools](https://developer.android.com/tools/releases/platform-tools) | 本地 Mask 包内 `assets/platform-tools/source.properties` 标识 37.0.0，含 ADB、Windows 动态库和 `NOTICE.txt` | 保留上游包原结构。公开 TouchWeave 时不复制这些二进制，不能单凭 ADB 源码许可推断发行包授权 |
| [QtScrcpy](https://github.com/barry-ran/QtScrcpy) 与 [QtScrcpyCore](https://github.com/barry-ran/QtScrcpyCore) | 仅作[技术调研](docs/qtscrcpy-input-research.md)与方案比较 | 当前构建不依赖这两个项目 |
| .NET Framework、Node.js、Windows OpenSSH | 分别用于 Windows 程序、模拟测试、可选的异地转发实验 | 由系统或开发者提供，不随包分发 |

《QQ 飞车手游》名称仅说明适用的操作场景。项目没有获得游戏厂商背书的声明。请勿把游戏安装包、商标图案、音视频或个人截图作为默认发行资源。
