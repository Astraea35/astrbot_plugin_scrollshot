import json
import subprocess
from io import BytesIO
from pathlib import Path
from threading import Timer

import numpy as np


class StitchError(ValueError):
    pass


HDR_TRANSFERS = {"smpte2084", "arib-std-b67"}
AVIF_MAX_HEIGHT = 4352  # AVIF Baseline single-image limit at the plugin's width.
AVIF_ARGS = (
    "-c:v", "libaom-av1", "-cpu-used", "1", "-crf", "18", "-b:v", "0",
    "-still-picture", "1", "-row-mt", "1",
)
CREATE_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def run(command: list[str], timeout: int, *, input_bytes: bytes | None = None) -> bytes:
    try:
        result = subprocess.run(
            command, input=input_bytes, capture_output=True, check=True,
            timeout=timeout, creationflags=CREATE_FLAGS,
        )
    except FileNotFoundError as error:
        raise StitchError("找不到 FFmpeg 或 FFprobe，请检查机器人主机。") from error
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
        raise StitchError("读取录屏或导出长图失败，请裁短录屏后再试。") from error
    return result.stdout


def probe(source: Path) -> dict:
    with source.open("rb") as container:
        if container.read(8)[4:] != b"ftyp":
            raise StitchError("无法识别录屏格式，请发送原始 MOV 或 MP4。")
    data = run([
        "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
        "stream=color_primaries,color_transfer,color_space,color_range", "-of", "json", str(source),
    ], timeout=12)
    streams = json.loads(data).get("streams", [])
    if not streams:
        raise StitchError("录屏没有可读取的视频画面。")
    return streams[0]


def tonemapped_frames(source: Path, selected: set[int], width: int, height: int, color: dict):
    select = "+".join(f"eq(n,{index})" for index in sorted(selected))
    matrix = ":min=bt2020nc" if color.get("color_space") in (None, "unknown") and color.get("color_primaries") == "bt2020" else ""
    primaries = ":pin=bt2020" if color.get("color_primaries") in (None, "unknown") and color.get("color_space") == "bt2020nc" else ""
    # Keep screen UI near SDR white and roll off highlights in linear light.
    filters = (
        f"select='{select}',zscale=w={width}:h={height}:t=linear:npl=100{matrix}{primaries},"
        "format=gbrpf32le,zscale=p=709,tonemap=tonemap=mobius:param=0.85:peak=10,"
        "zscale=t=iec61966-2-1:r=full:dither=error_diffusion,format=gbrp,format=bgr24"
    )
    command = [
        "ffmpeg", "-nostdin", "-v", "error", "-threads", "2", "-i", str(source),
        "-map", "0:v:0", "-an", "-sn", "-dn", "-filter_threads", "2", "-vf", filters,
        "-fps_mode", "passthrough", "-frames:v", str(len(selected)), "-threads", "1",
        "-f", "rawvideo", "pipe:1",
    ]
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=CREATE_FLAGS) as process:
        timer = Timer(120, process.kill)
        timer.daemon = True
        timer.start()
        try:
            frame_bytes = width * height * 3
            for index in sorted(selected):
                data = process.stdout.read(frame_bytes)
                if len(data) != frame_bytes:
                    raise StitchError("录屏转换为 SDR 失败或超时，请检查 FFmpeg 是否支持 zscale 和 tonemap。")
                yield index, np.frombuffer(data, dtype=np.uint8).reshape(height, width, 3)
            if process.wait() != 0:
                raise StitchError("HDR 画面解码失败，请重新导出录屏。")
        finally:
            timer.cancel()
            if process.poll() is None:
                process.kill()


def save_avif(png: bytes, target: Path) -> None:
    filters = (
        "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,"
        "setparams=range=limited:color_primaries=bt709:color_trc=iec61966-2-1:colorspace=bt709"
    )
    run([
        "ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "image2pipe", "-c:v", "png", "-i", "pipe:0",
        "-filter_threads", "2", "-vf", filters, "-frames:v", "1", *AVIF_ARGS,
        "-threads", "4", "-f", "avif", str(target),
    ], timeout=120, input_bytes=png)


def encode_heic(canvas: np.ndarray) -> bytes:
    try:
        from pillow_heif import from_bytes
    except ImportError as error:
        raise StitchError("导出 HEIC 需要安装 pillow-heif。") from error

    height, width = canvas.shape[:2]
    output = BytesIO()
    try:
        from_bytes("BGR", (width, height), memoryview(canvas)).save(
            output, quality=80, chroma=420, enc_params={"preset": "fast"},
        )
    except (OSError, RuntimeError, ValueError) as error:
        raise StitchError("HEIC 编码失败，请改用 PNG。") from error
    return output.getvalue()
