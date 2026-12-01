# 录屏转长图

在 QQ 私聊给机器人发竖屏录屏，再引用那条视频并发送 `/长图`。HDR 录屏请把 iPhone 导出的原始 MOV 或 MP4 **作为文件**发送，再引用文件。插件只响应机器人管理员的私聊。

插件设置里的「导出 AVIF 长图」默认开启。AVIF 使用 libaom、CRF 18、cpu-used 1、静态图编码和行级多线程。识别到 HLG 或 PQ 时保留源色域和传递曲线，输出 10 位 HDR AVIF。关闭 AVIF 后输出 PNG，HDR PNG 为 16 位。AVIF 和 HDR PNG 通过 QQ 文件发送，可下载原文件查看。

录制时先停半秒，平稳滚动同一个页面，结束时再停半秒。录屏允许向上、向下和回滚，重看同一段内容不会重复拼接。如果录进了控制中心或切到其他界面，发之前先剪掉那几秒。切页、大块动图或大量重复的画面可能无法可靠对齐。支持最长 60 秒、最大 60 MB 的视频，输出上限为 18000 像素高。

在 AstrBot 的「插件 → 安装插件 → 从文件安装」上传 ZIP。也可以把 `astrbot_plugin_scrollshot` 放进 AstrBot 的 `data/plugins` 后加载。依赖 `opencv-python-headless`、FFmpeg 和 FFprobe。FFmpeg 需支持 libaom-av1。

也可以在本地运行，不必把录屏发给 QQ。已有 OpenCV 时，在工作区运行这条命令。

```powershell
python .\astrbot_plugin_scrollshot\stitch.py .\录屏.mov .\长图.png
python .\astrbot_plugin_scrollshot\stitch.py .\录屏.mov .\长图.avif
```
