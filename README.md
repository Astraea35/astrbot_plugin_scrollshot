# AstrBot 录屏转长图

在 QQ 私聊中引用一段滚动录屏并发送 `/长图`，机器人会将同一页面拼成一张 SDR 长图。支持来回滚动和自动选择接缝。默认导出 AVIF，超过 4352 像素高时改用 HEIC，HEIC 编码失败则发送 PNG。也可以设置优先导出 HEIC。

从 [GitHub Releases](../../releases/latest) 下载插件 ZIP，在 AstrBot 的「插件 → 安装插件 → 从文件安装」上传。需要 OpenCV、FFmpeg 和 FFprobe。HEIC 导出需要 `pillow-heif`。完整用法见[插件说明](astrbot_plugin_scrollshot/README.md)。

在仓库根目录运行回归测试。

```sh
python -m unittest discover -s tests -v
```
