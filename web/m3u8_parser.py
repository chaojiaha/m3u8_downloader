import re
import time
from dataclasses import dataclass, field
from urllib.parse import urljoin

import requests

from .config import SEGMENT_TIMEOUT, SEGMENT_RETRY_COUNT


@dataclass
class SegmentInfo:
    url: str
    duration: float = 0.0
    index: int = 0
    is_init: bool = False  # #EXT-X-MAP init segment


@dataclass
class EncryptionInfo:
    method: str  # AES-128, SAMPLE-AES
    key_uri: str
    iv: bytes | None = None


@dataclass
class PlaylistInfo:
    title: str
    segments: list[SegmentInfo] = field(default_factory=list)
    encryption: EncryptionInfo | None = None
    base_url: str = ""
    total_duration: float = 0.0
    init_segment: SegmentInfo | None = None  # #EXT-X-MAP
    variants: list[dict] = field(default_factory=list)
    is_live: bool = False


def _fetch_content(
    url: str,
    timeout: int = SEGMENT_TIMEOUT,
    retries: int = SEGMENT_RETRY_COUNT,
    user_agent: str | None = None,
    proxy: str | None = None,
) -> str:
    headers = {"User-Agent": user_agent or "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    proxies = {"http": proxy, "https": proxy} if proxy else None
    last_err = None
    for attempt in range(retries):
        try:
            resp = requests.get(url, headers=headers, proxies=proxies, timeout=timeout)
            resp.raise_for_status()
            return resp.text
        except Exception as e:
            last_err = e
            if attempt < retries - 1:
                time.sleep(1 * (2 ** attempt))
    raise last_err


def _parse_iv(iv_str: str) -> bytes:
    hex_str = iv_str.lower().replace("0x", "")
    return bytes.fromhex(hex_str)


def _resolve_url(base_url: str, path: str) -> str:
    if path.startswith("http://") or path.startswith("https://"):
        return path
    return urljoin(base_url, path)


def _extract_title(url: str) -> str:
    path = url.split("?")[0].rstrip("/")
    name = path.split("/")[-1]
    name = re.sub(r"\.m3u8$", "", name, flags=re.IGNORECASE)
    name = re.sub(r"[^\w\-\u4e00-\u9fff]", "_", name)
    return name or "video"


def parse_playlist(
    url: str,
    timeout: int = SEGMENT_TIMEOUT,
    user_agent: str | None = None,
    proxy: str | None = None,
) -> PlaylistInfo:
    content = _fetch_content(url, timeout, user_agent=user_agent, proxy=proxy)
    base_url = url.rsplit("/", 1)[0] + "/"
    title = _extract_title(url)

    lines = content.strip().split("\n")
    is_master = any(l.startswith("#EXT-X-STREAM-INF:") for l in lines)

    if is_master:
        return _parse_master(lines, base_url, title, url, timeout, user_agent, proxy)

    return _parse_media(lines, base_url, title)


def _parse_master(
    lines, base_url, title, master_url, timeout, user_agent, proxy,
) -> PlaylistInfo:
    variants = []
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if line.startswith("#EXT-X-STREAM-INF:"):
            attrs = _parse_stream_inf(line)
            i += 1
            while i < len(lines) and lines[i].strip() == "":
                i += 1
            if i < len(lines):
                variant_url = _resolve_url(base_url, lines[i].strip())
                attrs["url"] = variant_url
                variants.append(attrs)
        i += 1

    if not variants:
        return _parse_media(lines, base_url, title)

    best = max(variants, key=lambda v: v.get("BANDWIDTH", 0))
    return parse_playlist(best["url"], timeout, user_agent, proxy)


def _parse_stream_inf(line: str) -> dict:
    attrs = {}
    match = re.search(r"#EXT-X-STREAM-INF:(.*)", line)
    if not match:
        return attrs
    text = match.group(1)
    for part in re.split(r",(?=(?:[^\"]*\"[^\"]*\")*[^\"]*$)", text):
        part = part.strip()
        if "=" in part:
            key, val = part.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"')
            attrs[key] = int(val) if key == "BANDWIDTH" else val
    return attrs


def _parse_media(lines, base_url, title) -> PlaylistInfo:
    segments = []
    encryption = None
    init_segment = None
    current_duration = 0.0
    index = 0

    i = 0
    while i < len(lines):
        line = lines[i].strip()

        if line.startswith("#EXT-X-KEY:"):
            encryption = _parse_key_tag(line, base_url)
        elif line.startswith("#EXT-X-MAP:"):
            uri_match = re.search(r'URI="([^"]+)"', line)
            if uri_match:
                init_url = _resolve_url(base_url, uri_match.group(1))
                init_segment = SegmentInfo(url=init_url, index=-1, is_init=True)
        elif line.startswith("#EXTINF:"):
            match = re.match(r"#EXTINF:([\d.]+)", line)
            if match:
                current_duration = float(match.group(1))
        elif line and not line.startswith("#"):
            seg_url = _resolve_url(base_url, line)
            segments.append(SegmentInfo(url=seg_url, duration=current_duration, index=index))
            index += 1
            current_duration = 0.0
        i += 1

    total_duration = sum(s.duration for s in segments)

    return PlaylistInfo(
        title=title,
        segments=segments,
        encryption=encryption,
        base_url=base_url,
        total_duration=total_duration,
        init_segment=init_segment,
    )


def _parse_key_tag(line, base_url) -> EncryptionInfo | None:
    match = re.search(r"METHOD=([^,]+)", line)
    if not match:
        return None
    method = match.group(1).strip()
    if method == "NONE":
        return None

    uri_match = re.search(r'URI="([^"]+)"', line)
    if not uri_match:
        return None
    key_uri = _resolve_url(base_url, uri_match.group(1))

    iv = None
    iv_match = re.search(r"IV=([^,\s]+)", line)
    if iv_match:
        iv = _parse_iv(iv_match.group(1))

    return EncryptionInfo(method=method, key_uri=key_uri, iv=iv)
