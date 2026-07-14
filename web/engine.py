import os
import shutil
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from threading import Event

from .m3u8_parser import parse_playlist
from .decryptor import decrypt_file
from .downloader import download_all_segments
from .merger import merge_ts_to_mp4


def run_download(
    url: str,
    save_dir: str,
    progress_callback=None,
    cancel_event: Event | None = None,
    user_agent: str | None = None,
    proxy: str | None = None,
    logger=None,
) -> dict:
    def _check_cancel():
        if cancel_event and cancel_event.is_set():
            raise InterruptedError("Download cancelled")

    def _cb(stage, detail, pct=0):
        if progress_callback:
            progress_callback(stage, detail, pct)
        if logger:
            logger.stage(detail)

    _cb("parsing", "正在解析 M3U8 播放列表...", 0)
    _check_cancel()
    playlist = parse_playlist(url, user_agent=user_agent, proxy=proxy)
    _cb("parsing", f"解析完成: {len(playlist.segments)} 个片段, 总时长 {playlist.total_duration:.1f}s", 5)

    if not playlist.segments:
        raise ValueError("M3U8 播放列表中未找到任何片段")

    temp_dir = tempfile.mkdtemp(prefix="m3u8_")

    try:
        # Download init segment if present
        if playlist.init_segment:
            _cb("downloading", "正在下载初始化片段...", 5)
            if logger:
                logger.info(f"初始化片段: {playlist.init_segment.url}")
            session = None
            from .downloader import _get_session
            session = _get_session(user_agent, proxy)
            from .downloader import _download_segment
            _download_segment(playlist.init_segment, temp_dir, session, 30, cancel_event)

        # Download all TS segments
        _cb("downloading", "正在下载视频片段...", 6)
        _check_cancel()

        def on_segment_done(completed, total, total_bytes):
            pct = 6 + (completed / total) * 58
            speed_str = ""
            if total_bytes > 0:
                speed_str = f" | {total_bytes / 1024 / 1024:.1f}MB"
            _cb("downloading", f"已下载 {completed}/{total} 个片段{speed_str}", pct)
            if logger:
                logger.segment(f"片段 {completed}/{total} 完成, 累计 {total_bytes / 1024:.0f}KB")

        segment_paths = download_all_segments(
            playlist.segments, temp_dir,
            progress_callback=on_segment_done,
            cancel_event=cancel_event,
            user_agent=user_agent,
            proxy=proxy,
        )
        _cb("downloading", f"下载完成: {len(segment_paths)} 个片段", 64)
        _check_cancel()

        # Decrypt if encrypted
        if playlist.encryption:
            _cb("decrypting", "正在解密视频片段...", 65)
            if logger:
                logger.info(f"加密方式: {playlist.encryption.method}")

            def _decrypt_one(args):
                path, idx = args
                out_path = path.replace(".ts", "_dec.ts")
                decrypt_file(path, out_path, playlist.encryption, idx, user_agent, proxy)
                return out_path

            with ThreadPoolExecutor(max_workers=8) as pool:
                futures = [pool.submit(_decrypt_one, (p, i)) for i, p in enumerate(segment_paths)]
                decrypted = []
                for i, f in enumerate(as_completed(futures)):
                    decrypted.append(f.result())
                    pct = 65 + (i + 1) / len(futures) * 10
                    _cb("decrypting", f"已解密 {i + 1}/{len(futures)}", pct)

            segment_paths = decrypted
            _cb("decrypting", "解密完成", 75)
        else:
            _cb("decrypting", "无加密，跳过解密", 75)

        _check_cancel()

        # Merge to MP4
        _cb("merging", "正在合并视频...", 76)
        if logger:
            logger.info(f"开始 ffmpeg 合并, 片段数: {len(segment_paths)}")
        output_path = merge_ts_to_mp4(segment_paths, save_dir, playlist.title, logger=logger)
        _cb("merging", "合并完成", 95)

        # Get output file size
        file_size = os.path.getsize(output_path) if os.path.exists(output_path) else 0

        return {
            "title": playlist.title,
            "output_path": output_path,
            "total_duration": playlist.total_duration,
            "segment_count": len(segment_paths),
            "file_size": file_size,
            "encryption": playlist.encryption.method if playlist.encryption else None,
        }

    finally:
        _cb("cleanup", "正在清理临时文件...", 95)
        shutil.rmtree(temp_dir, ignore_errors=True)
        _cb("cleanup", "完成", 100)
