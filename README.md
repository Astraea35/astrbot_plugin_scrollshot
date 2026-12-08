# AstrBot 录屏转长图

在 AstrBot 的「插件 → 安装插件」填入仓库地址 `https://github.com/Astraea35/astrbot_plugin_scrollshot`。也可从 [GitHub Releases](../../releases/latest) 下载插件 ZIP，再在面板选「从文件安装」。

在 QQ 私聊给机器人发竖屏录屏，再引用那条视频并发送 `/长图`。支持引用视频或 MOV、MP4 文件。插件只响应机器人管理员的私聊。

所有长图均为 SDR。HLG 或 PQ 录屏会先把高光映射到 SDR，再导出 8 位图片。默认开启「导出 AVIF 长图」，超过 4352 像素高时自动改用 HEIC。开启「优先导出 HEIC 长图」后，所有高度直接导出 HEIC。AVIF、HEIC 以及 HEIC 编码失败后回退的 PNG 都以 QQ 文件发送。关闭这两个选项后，以聊天图片发送 PNG。

录制时先停半秒，平稳滚动同一个页面，结束时再停半秒。录屏允许向上、向下和回滚，重看同一段内容不会重复拼接。如果录进了控制中心或切到其他界面，发之前先剪掉那几秒。切页、大块动图或大量重复的画面可能无法可靠对齐。支持最长 60 秒、最大 60 MB 的视频，输出上限为 18000 像素高。

依赖 `opencv-python-headless`、`pillow-heif`、FFmpeg 和 FFprobe。AVIF 导出需要 libaom-av1，HDR 输入需要 zscale 和 tonemap。命令行导出超过 4352 像素高的长图时，请指定 HEIC 或 PNG 路径。

也可以在本地安装 `requirements.txt` 里的依赖后直接运行命令。

```powershell
python .\stitch.py .\录屏.mov .\长图.png
python .\stitch.py .\录屏.mov .\长图.avif
python .\stitch.py .\录屏.mov .\长图.heic
```

在仓库根目录运行回归测试。

```sh
python -m unittest discover -s tests -v
```
