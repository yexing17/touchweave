# 第三方组件清单 · 开源准备稿

此表记录开发机原型使用或参考的组件，不授予 TouchWeave 代码许可，也不代表已完成第三方二进制再分发审核。首版计划由使用者单独获取外部工具。

| 项目 | 关系与证据 | 发布处理 |
|---|---|---|
| [Scrcpy Mask v0.9.0](https://github.com/AkiChase/scrcpy-mask/releases/tag/v0.9.0) | 独立投屏和控制服务。上游仓库提供 [Apache-2.0 许可](https://github.com/AkiChase/scrcpy-mask/blob/v0.9.0/LICENSE) 和[外部接口文档](https://github.com/AkiChase/scrcpy-mask-external-control/blob/main/API-zh.md) | 只链接上游。分发其二进制及内含组件前另行逐项核对 |
| [scrcpy-mask-server](https://github.com/AkiChase/scrcpy-mask-server) 与 [scrcpy](https://github.com/Genymobile/scrcpy) | 手机端服务来自 Mask 的发行包。开发机上游包内文件名为 `scrcpy-mask-server-v4.0` | 不提取或随 TouchWeave 打包。如有修改或再分发，核对实际对应版本、许可证及声明 |
| [Android SDK Platform-Tools](https://developer.android.com/tools/releases/platform-tools) | 本地 Mask 包内 `assets/platform-tools/source.properties` 标识 37.0.0，含 ADB、Windows 动态库和 `NOTICE.txt` | 保留上游包原结构。公开 TouchWeave 时不复制这些二进制，不能单凭 ADB 源码许可推断发行包授权 |
| [QtScrcpy](https://github.com/barry-ran/QtScrcpy) 与 [QtScrcpyCore](https://github.com/barry-ran/QtScrcpyCore) | 仅作[技术调研](docs/qtscrcpy-input-research.md)与方案比较 | 当前构建不依赖这两个项目 |
| .NET Framework、Node.js、Windows OpenSSH | 分别用于 Windows 程序、模拟测试、可选的异地转发实验 | 由系统或开发者提供，不随包分发 |

《QQ 飞车手游》名称仅说明适用的操作场景。项目没有获得游戏厂商背书的声明。请勿把游戏安装包、商标图案、音视频或个人截图作为默认发行资源。
