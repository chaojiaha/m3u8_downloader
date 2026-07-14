import os
import platform
import shutil
import subprocess
import tempfile

from .config import FFMPEG_PATH, FFMPEG_TIMEOUT


def _find_ffmpeg() -> str:
    if FFMPEG_PATH and os.path.isfile(FFMPEG_PATH):
        return FFMPEG_PATH
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        return ffmpeg

    system = platform.system()
    candidates = []
    if system == "Windows":
        candidates = [
            r"C:\ffmpeg\bin\ffmpeg.exe",
            r"C:\Program Files\ffmpeg\bin\ffmpeg.exe",
            os.path.expanduser(r"~\scoop\shims\ffmpeg.exe"),
        ]
    elif system == "Darwin":
        candidates = [
            "/opt/homebrew/bin/ffmpeg",
            "/usr/local/bin/ffmpeg",
            os.path.expanduser("~/bin/ffmpeg"),
        ]
    else:
        candidates = [
            "/usr/bin/ffmpeg",
            "/usr/local/bin/ffmpeg",
            os.path.expanduser("~/bin/ffmpeg"),
        ]

    for path in candidates:
        if os.path.isfile(path):
            return path
    raise FileNotFoundError("ffmpeg not found. Install: winget install ffmpeg (Windows) / brew install ffmpeg (macOS)")


def merge_ts_to_mp4(
    segment_paths: list[str],
    output_dir: str,
    title: str,
    ffmpeg_path: str | None = None,
    logger=None,
) -> str:
    ffmpeg = ffmpeg_path or _find_ffmpeg()
    os.makedirs(output_dir, exist_ok=True)

    safe_title = "".join(c if c.isalnum() or c in "._- " else "_" for c in title)
    output_path = os.path.join(output_dir, f"{safe_title}.mp4")

    list_file = os.path.join(tempfile.gettempdir(), f"concat_{os.getpid()}.txt")
    with open(list_file, "w", encoding="utf-8") as f:
        for path in segment_paths:
            safe_path = path.replace("\\", "/")
            f.write(f"file '{safe_path}'\n")

    timeout = max(FFMPEG_TIMEOUT, len(segment_paths) * 2)

    try:
        cmd = [
            ffmpeg,
            "-f", "concat",
            "-safe", "0",
            "-i", list_file,
            "-c", "copy",
            "-bsf:a", "aac_adtstoasc",
            "-y",
            output_path,
        ]
        if logger:
            logger.info(f"ffmpeg command: {' '.join(cmd)}")

        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        if result.returncode != 0:
            if logger:
                logger.error(f"ffmpeg stderr: {result.stderr[:500]}")
            raise RuntimeError(f"ffmpeg failed (code {result.returncode}): {result.stderr[:200]}")
    finally:
        if os.path.exists(list_file):
            os.remove(list_file)

    return output_path
