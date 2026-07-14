import os
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from threading import Event

import requests

from .config import MAX_WORKERS, SEGMENT_TIMEOUT, SEGMENT_RETRY_COUNT
from .m3u8_parser import SegmentInfo

try:
    from curl_cffi.requests import Session as CurlSession
    _HAS_CURL = True
except ImportError:
    _HAS_CURL = False


def _get_session(user_agent: str | None = None, proxy: str | None = None) -> requests.Session | CurlSession:
    ua = user_agent or "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
    if _HAS_CURL:
        session = CurlSession(impersonate="chrome")
    else:
        session = requests.Session()
        session.headers["User-Agent"] = ua
    if proxy:
        session.proxies = {"http": proxy, "https": proxy}
    return session


def _download_segment(
    segment: SegmentInfo,
    temp_dir: str,
    session,
    timeout: int,
    cancel_event: Event | None = None,
) -> tuple[str, int]:
    """Download a single TS segment. Returns (filepath, bytes_downloaded)."""
    if cancel_event and cancel_event.is_set():
        raise InterruptedError("Download cancelled")

    filename = f"seg_{segment.index:06d}.ts"
    if segment.is_init:
        filename = "init.mp4"
    filepath = os.path.join(temp_dir, filename)

    if os.path.exists(filepath) and os.path.getsize(filepath) > 100:
        return filepath, 0

    last_err = None
    for attempt in range(SEGMENT_RETRY_COUNT):
        if cancel_event and cancel_event.is_set():
            raise InterruptedError("Download cancelled")
        try:
            resp = session.get(segment.url, timeout=timeout, stream=True)
            resp.raise_for_status()
            total_bytes = 0
            with open(filepath, "wb") as f:
                for chunk in resp.iter_content(chunk_size=8192):
                    if cancel_event and cancel_event.is_set():
                        resp.close()
                        raise InterruptedError("Download cancelled")
                    if chunk:
                        f.write(chunk)
                        total_bytes += len(chunk)
            return filepath, total_bytes
        except InterruptedError:
            raise
        except Exception as e:
            last_err = e
            if attempt < SEGMENT_RETRY_COUNT - 1:
                time.sleep(1 * (2 ** attempt))
    raise RuntimeError(f"Failed to download segment {segment.index} after {SEGMENT_RETRY_COUNT} retries: {last_err}")


def download_all_segments(
    segments: list[SegmentInfo],
    temp_dir: str,
    max_workers: int = MAX_WORKERS,
    timeout: int = SEGMENT_TIMEOUT,
    progress_callback=None,
    cancel_event: Event | None = None,
    user_agent: str | None = None,
    proxy: str | None = None,
) -> list[str]:
    """Download all segments in parallel. Returns sorted file paths."""
    os.makedirs(temp_dir, exist_ok=True)
    session = _get_session(user_agent, proxy)
    total = len(segments)
    completed = 0
    total_bytes = 0
    results = [None] * total

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        future_to_index = {}
        for seg in segments:
            future = executor.submit(
                _download_segment, seg, temp_dir, session, timeout, cancel_event
            )
            future_to_index[future] = seg.index

        for future in as_completed(future_to_index):
            idx = future_to_index[future]
            try:
                filepath, seg_bytes = future.result()
                results[idx] = filepath
                total_bytes += seg_bytes
            except InterruptedError:
                executor.shutdown(wait=False, cancel_futures=True)
                raise
            except Exception as e:
                raise
            finally:
                completed += 1
                if progress_callback:
                    progress_callback(completed, total, total_bytes)

    return [p for p in results if p is not None]
