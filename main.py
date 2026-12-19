"""Batch Video Studio — Top + Bottom Video Combiner."""

import sys
import os
import ctypes

from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QFont
from PySide6.QtCore import Qt

# ─── Portable FFmpeg ─────────────────────────────────────────
def _bundle_ffmpeg_dir() -> str | None:
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(sys.argv[0]))
    for rel in ("ffmpeg", os.path.join("ffmpeg", "bin")):
        candidate = os.path.join(base, rel, "ffmpeg.exe")
        if os.path.isfile(candidate):
            return os.path.join(base, rel)
    return base


def _setup_portable_ffmpeg() -> None:
    fdir = _bundle_ffmpeg_dir()
    exe = os.path.join(fdir, "ffmpeg.exe")
    if os.path.isfile(exe):
        try:
            import imageio_ffmpeg
            imageio_ffmpeg.get_ffmpeg_exe = lambda: exe
        except ImportError:
            pass


def _setup_app_id() -> None:
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            "BatchVideoStudio.TopBottom.2"
        )
    except (AttributeError, OSError):
        pass


_setup_portable_ffmpeg()
_setup_app_id()

from video_studio.app import MainWindow


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Batch Video Studio")
    app.setOrganizationName("BatchVideoStudio")
    app.setApplicationVersion("2.0.0")
    app.setFont(QFont("Segoe UI", 10))
    if hasattr(app, "setHighDpiScaleFactorRoundingPolicy"):
        app.setHighDpiScaleFactorRoundingPolicy(
            Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
        )
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
