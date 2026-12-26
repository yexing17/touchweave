# TouchWeave M0 · 技术样机

仅限本地验证。保留旧客户端，使用独立目录。无需启动 Mask。示例画面与手机无关，使用示例验证不会向手机发事件。

## 如何试用

完整解压后运行 `touchweave-m0.exe`。点击「打开演示」可在不连接手机的情况下看测试视频。点「调整键位」冻结画面并拖动八个键帽，也可以在输入框测试中文。恢复直播后点击「开始试键」。按住 Q 和左方向，再按住空格并按右方向，观察按压高亮、当前按住列表和最后一条触摸。F12 或 Esc 停止，返回设备页结束视频。

正常启动会列出本机 ADB 已知的 USB 和无线设备，不自动打开设备。选择「选择并投屏」才部署官方手机端服务并建立连接，选择「确认布局并接管」后按键会真实发送到所选手机。首次建议在独立触摸测试界面操作。先核对键帽位置，避免在其他页面接管。断开或画面变化后检查触点状态。若只需要演示，使用 `--offline` 启动以跳过扫描。

M0 使用临时八点布局和固定 QWE、方向键、空格、R、Alt。W 仅显示状态。本轮不会导入、保存或修改原客户端的方案，返回设备页后临时位置清空。尚无无线配对向导、自动恢复个人标定或可发布的跨平台安装包。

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
```

`--list` 只打印设备数量。`--smoke` 自动运行离线演示，将首页和预览回读为程序旁的 `home.ppm` 和 `smoke.ppm` 后退出。`--probe` 只读回离线首页，`--bench` 从内存中的测试流解码。Windows GUI 的标准输出需由调用程序捕获。`verify.py` 使用后两种模式，在 `desktop/target/measurements.json` 记录单次预热及 20 组数据。首页计时从进入主函数算起，GPU 回读包含截图等待。解码测试计入动态库加载和 YUV 平面复制，不含文件读取、网络和 GPU 显示。进程总耗时含退出清理。

协议参照 [scrcpy 4.0](https://github.com/Genymobile/scrcpy/blob/v4.0/doc/develop.md)。使用控制与视频双通道，关闭音频、剪贴板同步和主动亮屏。样机仅处理 8 位 YUV420P，着色器暂用 BT.601 限幅，未验证其他色域。解码器使用固定 FFmpeg 8 ABI，升级动态库时需重核前缀结构与版本。
