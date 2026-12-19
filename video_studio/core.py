from __future__ import annotations

import os
import random
import re
import subprocess
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, TYPE_CHECKING

import cv2

if TYPE_CHECKING:
    from PySide6.QtGui import QImage


VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".wmv", ".flv", ".ts"}


@dataclass
class VideoInfo:
    path: str
    duration: float
    width: int
    height: int
    fps: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def is_video_file(path: str) -> bool:
    return Path(path).suffix.lower() in VIDEO_EXTENSIONS


def probe_video(path: str) -> VideoInfo:
    cap = cv2.VideoCapture(path)
    if not cap.isOpened():
        raise RuntimeError(f"فایل ویدیو قابل خواندن نیست: {path}")
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    fps = float(cap.get(cv2.CAP_PROP_FPS) or 0)
    frame_count = float(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    cap.release()
    if width <= 0 or height <= 0:
        raise RuntimeError(f"ابعاد ویدیو تشخیص داده نشد: {path}")
    if not (1 <= fps <= 240):
        fps = 30.0
    duration = frame_count / fps if frame_count > 0 else 0.0
    if duration <= 0:
        raise RuntimeError(f"مدت ویدیو تشخیص داده نشد: {path}")
    return VideoInfo(path=path, duration=duration, width=width, height=height, fps=fps)


def extract_thumbnail(path: str, duration: float | None = None) -> "QImage":
    from PySide6.QtGui import QImage
    cap = cv2.VideoCapture(path)
    if not cap.isOpened():
        return QImage()
    if duration and duration > 0:
        ts = min(max(duration * 0.18, 0.5), max(duration - 0.15, 0.0))
        cap.set(cv2.CAP_PROP_POS_MSEC, ts * 1000)
    ok, frame = cap.read()
    if not ok:
        cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
        ok, frame = cap.read()
    cap.release()
    if not ok or frame is None:
        return QImage()
    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
    h, w, ch = rgb.shape
    return QImage(rgb.data, w, h, ch * w, QImage.Format.Format_RGB888).copy()


def _even(value: float, minimum: int = 2) -> int:
    r = max(minimum, int(round(value)))
    return r if r % 2 == 0 else r - 1


def normalize_crop(crop: dict[str, float]) -> dict[str, float]:
    x = max(0.0, min(99.0, float(crop.get("x", 0))))
    y = max(0.0, min(99.0, float(crop.get("y", 0))))
    w = max(1.0, min(100.0 - x, float(crop.get("width", 100))))
    h = max(1.0, min(100.0 - y, float(crop.get("height", 100))))
    return {"x": x, "y": y, "width": w, "height": h}


# ─────────────────────────────────────────────────────────────
# FILTER BUILDERS
# ─────────────────────────────────────────────────────────────

def _scale_and_pad(
    label: str,
    in_w: int,
    in_h: int,
    out_w: int,
    out_h: int,
) -> str:
    """Scale video to fit inside out_w×out_h, maintaining aspect ratio.
    Pad with black bars to fill the area. NO ZOOM."""
    return (
        f"[{label}:v]scale={out_w}:{out_h}:force_original_aspect_ratio=decrease,"
        f"pad={out_w}:{out_h}:(ow-iw)/2:(oh-ih)/2,setsar=1[{label}]"
    )


def build_overlay_filter(
    settings: dict[str, Any],
) -> str:
    """Filter for overlay/replacement mode.
    - Base video: scaled to fill output (may crop edges, that's normal)
    - Replacement: scaled to fit INSIDE crop area (decrease + pad, NO ZOOM)
    """
    out_w = _even(float(settings["output_width"]))
    out_h = _even(float(settings["output_height"]))
    crop = normalize_crop(settings.get("crop", {}))
    cx = _even(out_w * crop["x"] / 100, 0)
    cy = _even(out_h * crop["y"] / 100, 0)
    cw = _even(out_w * crop["width"] / 100)
    ch = _even(out_h * crop["height"] / 100)
    cx = min(cx, max(0, out_w - cw))
    cy = min(cy, max(0, out_h - ch))

    return (
        f"[0:v]scale={out_w}:{out_h}:force_original_aspect_ratio=increase,"
        f"crop={out_w}:{out_h},setsar=1[base];"
        f"[1:v]scale={cw}:{ch}:force_original_aspect_ratio=decrease,"
        f"pad={cw}:{ch}:(ow-iw)/2:(oh-ih)/2,setsar=1[repl];"
        f"[base][repl]overlay={cx}:{cy}:eof_action=repeat:shortest=0,"
        f"format=yuv420p[vout]"
    )


def build_vstack_filter(
    settings: dict[str, Any],
) -> str:
    """Filter for vertical stack (top/bottom) mode.
    Both videos maintain aspect ratio, letterboxed in their half.
    NO ZOOM, NO OVERLAY.
    """
    out_w = _even(float(settings["output_width"]))
    out_h = _even(float(settings["output_height"]))
    split_pct = float(settings.get("split_ratio", 60))
    top_h = _even(out_h * split_pct / 100)
    bot_h = _even(out_h * (100 - split_pct) / 100)

    return (
        f"[0:v]{_scale_and_pad('top', out_w, top_h, out_w, top_h)};"
        f"[1:v]{_scale_and_pad('bot', out_w, bot_h, out_w, bot_h)};"
        f"[top][bot]vstack=inputs=2:shortest=0,format=yuv420p[vout]"
    )


def build_optimized_ffmpeg_command(
    ffmpeg_path: str,
    source_path: str,
    replacement_path: str,
    output_path: str,
    info: VideoInfo,
    settings: dict[str, Any],
) -> list[str]:
    """Build FFmpeg command. Chooses filter based on mode."""
    mode = settings.get("mode", "overlay")
    preset = str(settings.get("preset", "veryfast"))
    crf = max(18, min(28, int(settings.get("crf", 23))))
    fps = max(1, min(120, int(settings.get("fps", 30))))

    if mode == "topbottom":
        filter_complex = build_vstack_filter(settings)
    else:
        filter_complex = build_overlay_filter(settings)

    return [
        ffmpeg_path,
        "-hide_banner", "-loglevel", "error", "-y",
        "-i", source_path,
        "-stream_loop", "-1",
        "-i", replacement_path,
        "-filter_complex", filter_complex,
        "-map", "[vout]",
        "-map", "0:a?",
        "-map_metadata", "0",
        "-c:v", "libx264",
        "-preset", preset,
        "-crf", str(crf),
        "-pix_fmt", "yuv420p",
        "-threads", "0",
        "-r", str(fps),
        "-c:a", "aac",
        "-b:a", "128k",
        "-t", f"{info.duration:.6f}",
        "-movflags", "+faststart",
        "-progress", "pipe:1",
        "-nostats",
        output_path,
    ]


# Backward compat
build_ffmpeg_command = build_optimized_ffmpeg_command


def safe_output_path(folder: str, source_path: str, reserved: set[str] | None = None) -> str:
    folder_path = Path(folder)
    folder_path.mkdir(parents=True, exist_ok=True)
    stem = Path(source_path).stem
    candidate = folder_path / f"{stem}_edited.mp4"
    suffix = 2
    reserved_keys = reserved if reserved is not None else set()
    while candidate.exists() or str(candidate).casefold() in reserved_keys:
        candidate = folder_path / f"{stem}_edited_{suffix}.mp4"
        suffix += 1
    result = str(candidate)
    reserved_keys.add(result.casefold())
    return result


def build_assignments(
    source_paths: list[str],
    replacement_paths: list[str],
    mode: str = "random",
    manual_assignments: dict[str, str] | None = None,
    rng: Any = None,
) -> dict[str, str]:
    """Assign each source a replacement/secondary video."""
    manual = manual_assignments or {}
    chooser = rng or random
    plan: dict[str, str] = {}

    if not replacement_paths:
        return {s: "" for s in source_paths}

    for idx, source in enumerate(source_paths):
        selected = manual.get(source, "")
        if mode == "random":
            plan[source] = chooser.choice(replacement_paths)
        elif mode == "manual":
            plan[source] = selected if selected in replacement_paths else ""
        else:  # cycle
            plan[source] = replacement_paths[idx % len(replacement_paths)]
    return plan


def ffmpeg_executable() -> str:
    try:
        import imageio_ffmpeg
        path = imageio_ffmpeg.get_ffmpeg_exe()
        if path and os.path.isfile(path):
            return path
    except Exception as exc:
        raise RuntimeError(f"FFmpeg پیدا نشد: {exc}") from exc
    raise RuntimeError("FFmpeg پیدا نشد.")


def format_duration(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"


def display_name(path: str, max_len: int = 26) -> str:
    name = Path(path).name
    if len(name) <= max_len:
        return name
    suffix = Path(name).suffix
    truncate_to = max(1, max_len - len(suffix) - 3)
    return name[:truncate_to] + "..." + suffix
