import asyncio
from base64 import b64encode
from ipaddress import IPv4Address
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urljoin, urlsplit

import aiohttp
from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.message_components import File, Reply, Video
from astrbot.api.star import Context, Star

from .color import StitchError
from .stitch import stitch

MAX_BYTES = 60 * 1024 * 1024
QQ_DOMAINS = ("qq.com", "qq.com.cn", "qpic.cn", "gtimg.cn")
VIDEO_SUFFIXES = {".mp4", ".mov", ".m4v"}


def encode_attachment(path: Path) -> str:
    return "base64://" + b64encode(path.read_bytes()).decode("ascii")


def is_qq_download(url: str, *, attachment: bool) -> bool:
    try:
        parsed = urlsplit(url)
        host, port = parsed.hostname or "", parsed.port
    except ValueError:
        return False
    if parsed.username is not None:
        return False
    if parsed.scheme == "https" and port in (None, 443):
        return any(host == domain or host.endswith("." + domain) for domain in QQ_DOMAINS)
    # OneBot private attachments can use a signed QQ file gateway at a public IPv4 address.
    if not attachment or parsed.scheme != "http" or port not in (None, 80):
        return False
    if not parsed.path.startswith("/asn.com/"):
        return False
    try:
        address = IPv4Address(host)
        query = parse_qs(parsed.query, max_num_fields=16)
    except ValueError:
        return False
    return address.is_global and not address.is_multicast and {"openid", "rkey", "rkeycodec"} <= query.keys()


async def download_video(url: str, path: Path, *, attachment: bool = False) -> None:
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=45)) as session:
        for _ in range(4):
            if not is_qq_download(url, attachment=attachment):
                raise StitchError("QQ 没有提供可用的录屏下载链接，请重新发送录屏。")
            async with session.get(url, allow_redirects=False) as response:
                if response.status in (301, 302, 303, 307, 308) and response.headers.get("Location"):
                    url = urljoin(url, response.headers["Location"])
                    continue
                response.raise_for_status()
                if response.content_length and response.content_length > MAX_BYTES:
                    raise StitchError("录屏超过 60 MB，请先裁短再发。")
                size = 0
                with path.open("wb") as output:
                    async for chunk in response.content.iter_chunked(256 * 1024):
                        size += len(chunk)
                        if size > MAX_BYTES:
                            raise StitchError("录屏超过 60 MB，请先裁短再发。")
                        output.write(chunk)
                return
        raise StitchError("QQ 视频下载链接跳转太多，请重发录屏。")


class Main(Star):
    def __init__(self, context: Context, config: dict | None = None):
        super().__init__(context)
        self.settings = config if config is not None else {}
        self.busy = asyncio.Lock()

    @filter.command("长图", alias={"scrollshot"})
    async def scrollshot(self, event: AstrMessageEvent):
        """在机器人私聊中引用一条竖屏录屏，然后发送 /长图。"""
        if not event.is_private_chat():
            return
        event.stop_event()
        if not event.is_admin():
            await event.send(event.plain_result("录屏转长图仅对机器人管理员开放。"))
            return

        components = event.get_messages()
        quoted = [item for part in components if isinstance(part, Reply) for item in part.chain or []]
        media = next(
            (
                item for item in [*components, *quoted]
                if isinstance(item, Video)
                or (isinstance(item, File) and Path(item.name or "").suffix.lower() in VIDEO_SUFFIXES)
            ),
            None,
        )
        if media is None:
            await event.send(event.plain_result("请引用一条竖屏录屏后发送 /长图。"))
            return
        if self.busy.locked():
            await event.send(event.plain_result("正在处理上一段录屏，请稍后重试。"))
            return

        async with self.busy:
            try:
                await event.send(event.plain_result("已收到录屏，正在拼接长图…"))
                with TemporaryDirectory(prefix="astrbot-scrollshot-") as directory:
                    source = Path(directory) / "source.mp4"
                    url = media.url or (media.file if isinstance(media, Video) else "")
                    await download_video(url, source, attachment=isinstance(media, File))
                    png = Path(directory) / "长图.png"
                    heic = png.with_suffix(".heic")
                    if self.settings.get("prefer_heic", False):
                        result = heic
                    elif self.settings.get("enable_avif", True):
                        result = png.with_suffix(".avif")
                    else:
                        result = png
                    await asyncio.to_thread(stitch, source, result, png_fallback=png)
                    if result != png:
                        if not result.is_file():
                            result = heic if heic.is_file() else png
                        await event.bot.call_action(
                            "upload_private_file", user_id=int(event.get_sender_id()),
                            file=await asyncio.to_thread(encode_attachment, result), name=result.name,
                        )
                    else:
                        await event.send(event.image_result(str(result)))
            except StitchError as error:
                await event.send(event.plain_result(str(error)))
            except (aiohttp.ClientError, TimeoutError):
                await event.send(event.plain_result("QQ 录屏下载失败或超时，请重发视频后再试。"))
            except Exception as error:
                logger.warning("录屏转长图失败：%s", type(error).__name__)
                await event.send(event.plain_result("处理录屏或发送长图失败，请裁短录屏后再试。"))
