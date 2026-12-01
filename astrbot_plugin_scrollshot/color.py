import json
import struct
import subprocess
import zlib
from pathlib import Path
from threading import Timer

import numpy as np


class StitchError(ValueError):
    pass


HDR_TRANSFERS = {"smpte2084": 16, "arib-std-b67": 18}
PRIMARIES = {"bt709": 1, "bt2020": 9, "smpte431": 11, "smpte432": 12}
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


def hdr_frames(source: Path, selected: set[int], width: int, height: int, color: dict):
    # Use the same decoded frame indices as OpenCV, but keep the original HDR signal at 16 bits.
    select = "+".join(f"eq(n,{index})" for index in sorted(selected))
    matrix = color.get("color_space")
    if matrix in ("bt2020nc", "bt709", "smpte170m", "bt470bg"):
        matrix_option = f":in_color_matrix={matrix}"
    elif color.get("color_primaries") == "bt2020" and matrix in (None, "unknown"):
        matrix_option = ":in_color_matrix=bt2020"
    else:
        matrix_option = ""
    filters = f"select='{select}',scale={width}:{height}:flags=area+accurate_rnd:out_range=pc{matrix_option},format=bgr48le"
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
            frame_bytes = width * height * 6
            for index in sorted(selected):
                data = process.stdout.read(frame_bytes)
                if len(data) != frame_bytes:
                    raise StitchError("HDR 画面解码失败或超时，请裁短录屏后再试。")
                yield index, np.frombuffer(data, dtype="<u2").reshape(height, width, 3)
            if process.wait() != 0:
                raise StitchError("HDR 画面解码失败，请重新导出录屏。")
        finally:
            timer.cancel()
            if process.poll() is None:
                process.kill()


def tag_hdr_png(data: bytes, primary: str, transfer: str) -> bytes:
    # PNG cICP belongs immediately after IHDR. PNG is RGB (matrix 0), full range.
    chunk = b"cICP" + bytes((PRIMARIES[primary], HDR_TRANSFERS[transfer], 0, 1))
    return data[:33] + struct.pack(">I", 4) + chunk + struct.pack(">I", zlib.crc32(chunk)) + data[33:]


def save_avif(png: bytes, target: Path, primary: str, transfer: str) -> None:
    hdr = transfer in HDR_TRANSFERS
    matrix = "bt2020nc" if primary == "bt2020" else "bt709"
    pixel_format = "yuv420p10le" if hdr else "yuv420p"
    filters = (
        f"scale=out_color_matrix={matrix}:out_range=tv,format={pixel_format},"
        f"setparams=range=limited:color_primaries={primary}:color_trc={transfer}:colorspace={matrix}"
    )
    run([
        "ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "image2pipe", "-c:v", "png", "-i", "pipe:0",
        "-filter_threads", "2", "-vf", filters, "-frames:v", "1", *AVIF_ARGS,
        "-threads", "4", "-f", "avif", str(target),
    ], timeout=120, input_bytes=png)
