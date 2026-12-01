import argparse
import math
from pathlib import Path

import cv2
import numpy as np

if __package__:
    from .color import HDR_TRANSFERS, PRIMARIES, StitchError, hdr_frames, probe, save_avif, tag_hdr_png
else:
    from color import HDR_TRANSFERS, PRIMARIES, StitchError, hdr_frames, probe, save_avif, tag_hdr_png

MAX_SECONDS = 60
MAX_ROWS = 18_000
SAMPLE_FPS = 12


def frames(
    path: Path, selected: set[int] | None = None, *,
    sample_fps: int = SAMPLE_FPS, extra: frozenset[int] = frozenset(),
):
    capture = cv2.VideoCapture(str(path), cv2.CAP_FFMPEG, [cv2.CAP_PROP_N_THREADS, 2])
    try:
        fps = capture.get(cv2.CAP_PROP_FPS)
        if not capture.isOpened() or not math.isfinite(fps) or not 1 <= fps <= 120:
            raise StitchError("无法读取录屏，请使用 iPhone 原录屏或 MP4。")
        limit = math.ceil(fps * (MAX_SECONDS + 0.5))
        frame_count = capture.get(cv2.CAP_PROP_FRAME_COUNT)
        if frame_count > limit:
            raise StitchError("请把录屏裁到 60 秒以内。")
        if max(capture.get(cv2.CAP_PROP_FRAME_WIDTH), capture.get(cv2.CAP_PROP_FRAME_HEIGHT)) > 4096:
            raise StitchError("录屏尺寸过大，请先缩小再试。")

        step = max(1, round(fps / sample_fps))
        for index in range((limit if selected is None else max(selected)) + 1):
            if not capture.grab():
                return
            if index == limit:
                raise StitchError("请把录屏裁到 60 秒以内。")
            should_read = index in selected if selected is not None else (
                index % step == 0 or index == frame_count - 1 or index in extra
            )
            if should_read:
                ok, frame = capture.retrieve()
                if not ok:
                    raise StitchError("录屏有无法解码的画面，请重新导出。")
                yield index, frame
    finally:
        capture.release()


def narrow_gray(frame: np.ndarray, height: int) -> np.ndarray:
    # Keep the vertical pixel resolution so small rounding errors do not accumulate.
    width = frame.shape[1]
    center = frame[:, width // 12 : width - width // 12]
    return cv2.cvtColor(cv2.resize(center, (80, height), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)


def offset(previous: np.ndarray, current: np.ndarray) -> int | None:
    height = len(current)
    window = height // 8
    matches = []
    for anchor in (height // 8, height // 5, height // 3, height // 2, height * 5 // 8):
        template = current[anchor : anchor + window]
        if template.std() < 4:
            continue
        low = max(height // 12, anchor - height // 3)
        high = min(height * 11 // 12, anchor + height // 2 + window)
        scores = cv2.matchTemplate(previous[low:high], template, cv2.TM_CCOEFF_NORMED).ravel()
        peak = int(scores.argmax())
        best = scores[peak]
        margin = max(5, height // 225)
        scores[max(0, peak - margin) : peak + margin + 1] = -1
        if best >= 0.83 and best - scores.max() >= 0.025:
            matches.append(low + peak - anchor)

    groups = [[match for match in matches if abs(match - candidate) <= 2] for candidate in matches]
    agreeing = max(groups, key=lambda group: (len(group), abs(group[0]) > 2), default=[])
    if len(agreeing) >= 2 and (abs(agreeing[0]) > 2 or cv2.absdiff(previous, current).mean() <= 2):
        return agreeing[len(agreeing) // 2]
    if float(cv2.absdiff(previous, current).mean()) <= 0.65:
        return 0
    return None


class AlignmentError(StitchError):
    pass


def find_positions(source: Path, sample_fps: int, extra: frozenset[int] = frozenset()):
    pieces = {}
    previous = None
    lowest = highest = position = 0
    first_index = last_index = 0
    prior_index = stride = 0
    directions = set()
    misses = 0
    for index, frame in frames(source, sample_fps=sample_fps, extra=extra):
        stride = max(stride, index - prior_index)
        prior_index = index
        if previous is None:
            original_shape = frame.shape[:2]
            original_height, original_width = original_shape
            if original_height <= original_width or min(original_shape) < 120:
                raise StitchError("请发送竖屏录屏。")
            width = min(original_width, 1080)
            height = round(original_height * width / original_width)
            if height > 2880:
                raise StitchError("录屏尺寸过大，请先缩小再试。")
            row_error = np.zeros(height)
            row_count = np.zeros(height)
        elif frame.shape[:2] != original_shape:
            raise StitchError("录屏中途切换了屏幕方向，请裁剪后重试。")

        current = narrow_gray(frame, height)
        if previous is None:
            previous = current
            continue
        shift = offset(previous, current)
        if shift is None:
            misses += 1
            if misses > round(sample_fps * 0.6):
                raise AlignmentError("有一段画面无法对齐。请只录同一页，放慢滚动，避开切页和大块动图。")
            continue
        misses = 0
        if abs(shift) <= 1:
            continue

        if abs(shift) >= 4:
            directions.add(shift > 0)
            old = slice(max(0, shift), min(height, height + shift))
            new = slice(max(0, -shift), min(height, height - shift))
            difference = cv2.absdiff(previous[old], current[new]).mean(axis=1)
            row_error[old] += difference
            row_error[new] += difference
            row_count[old] += 1
            row_count[new] += 1
        previous = current
        position += shift
        if position < lowest:
            pieces[index] = (position, lowest, position)
            lowest, first_index = position, index
        elif position > highest:
            pieces[index] = (highest, position, position)
            highest, last_index = position, index
        if height + highest - lowest > MAX_ROWS:
            raise StitchError("结果会超过 18000 像素高，请分两段录制。")

    if misses > round(sample_fps / 6):
        raise AlignmentError("录屏结尾无法对齐，请裁掉切页画面，并在滚动结束后停半秒。")
    if highest - lowest < 12:
        raise StitchError("没检测到可拼接的滚动，请从页面上方往下滑一段。")

    # A fixed bar leaves a residual after the surrounding scrolling content is aligned.
    row_error /= np.maximum(row_count, 1)
    backward = max(end - position for _, end, position in pieces.values())
    forward = max(position - start for start, _, position in pieces.values())
    candidates = np.arange(max(height // 4, forward), min(height * 3 // 4, height - backward) + 1)
    if not candidates.size:
        raise AlignmentError("有一段画面无法对齐，请放慢滚动后重试。")
    prefix = np.r_[0, row_error.cumsum()]
    pad = max(1, height // 100)
    lo = np.maximum(0, candidates - forward - pad)
    hi = np.minimum(height, candidates + backward + pad)
    cost = (prefix[hi] - prefix[lo]) / (hi - lo) + abs(candidates / height - 0.6) * 8
    seam = int(candidates[cost.argmin()])
    # On a reversal the exact turning point may lie between the sampled frames.
    refine = frozenset()
    if len(directions) > 1 and stride > 1:
        refine = frozenset(
            index for anchor in (first_index, last_index)
            for index in range(max(0, anchor - stride), anchor + stride + 1)
        )
    return (width, height, lowest, highest, first_index, last_index, pieces, seam), refine


def stitch(source: Path, target: Path, *, color: dict | None = None) -> tuple[int, int]:
    color = probe(source) if color is None else color
    transfer = color.get("color_transfer")
    hdr = transfer in HDR_TRANSFERS
    primary = color.get("color_primaries")
    if hdr and primary not in PRIMARIES:
        if color.get("color_space") == "bt2020nc" and primary in (None, "unknown"):
            primary = "bt2020"
        else:
            raise StitchError("录屏的 HDR 色域无法识别，请发送 iPhone 原始录屏文件。")

    sample_fps = SAMPLE_FPS
    try:
        layout, refine = find_positions(source, sample_fps)
    except AlignmentError:
        sample_fps = 30
        layout, refine = find_positions(source, sample_fps)
    if refine:
        layout, _ = find_positions(source, sample_fps, extra=refine)
    width, height, lowest, highest, first_index, last_index, pieces, seam = layout
    canvas = np.empty((height + highest - lowest, width, 3), dtype=np.uint16 if hdr else np.uint8)
    selected = {first_index, last_index, *pieces}
    missing = selected.copy()
    render_frames = hdr_frames(source, selected, width, height, color) if hdr else frames(source, selected)
    for index, frame in render_frames:
        if frame.shape[:2] != (height, width):
            frame = cv2.resize(frame, (width, height), interpolation=cv2.INTER_AREA)
        if index == first_index:
            canvas[:seam] = frame[:seam]
        if index == last_index:
            canvas[seam + highest - lowest :] = frame[seam:]
        if index in pieces:
            start, end, position = pieces[index]
            canvas[seam + start - lowest : seam + end - lowest] = frame[seam + start - position : seam + end - position]
        missing.remove(index)

    if missing:
        raise StitchError("录屏文件未能完整读出，请重新发送。")
    success, png = cv2.imencode(".png", canvas, [cv2.IMWRITE_PNG_COMPRESSION, 3])
    if not success:
        raise StitchError("生成 PNG 失败。")
    png = png.tobytes()
    if target.suffix.lower() == ".avif":
        save_avif(png, target, primary if hdr else "bt709", transfer if hdr else "iec61966-2-1")
    else:
        target.write_bytes(tag_hdr_png(png, primary, transfer) if hdr else png)
    return width, canvas.shape[0]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="从竖屏滚动录屏生成 PNG 或 AVIF 长图。")
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    if args.source.resolve() == args.target.resolve():
        parser.error("输入和输出路径必须不同。")
    if args.target.suffix.lower() not in (".png", ".avif"):
        parser.error("输出扩展名必须是 .png 或 .avif。")
    try:
        print("%d x %d" % stitch(args.source, args.target))
    except StitchError as error:
        parser.exit(1, f"{error}\n")
