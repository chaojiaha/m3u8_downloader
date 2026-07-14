import os
import time
from collections import OrderedDict

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.padding import PKCS7
import requests

from .config import KEY_CACHE_MAX, SEGMENT_RETRY_COUNT
from .m3u8_parser import EncryptionInfo


class _KeyCache:
    def __init__(self, max_size: int = KEY_CACHE_MAX):
        self._cache: OrderedDict[str, bytes] = OrderedDict()
        self._max_size = max_size

    def get(self, key_uri: str) -> bytes | None:
        if key_uri in self._cache:
            self._cache.move_to_end(key_uri)
            return self._cache[key_uri]
        return None

    def put(self, key_uri: str, key: bytes):
        if key_uri in self._cache:
            self._cache.move_to_end(key_uri)
        else:
            if len(self._cache) >= self._max_size:
                self._cache.popitem(last=False)
            self._cache[key_uri] = key


_key_cache = _KeyCache()


def fetch_key(
    key_uri: str,
    timeout: int = 30,
    user_agent: str | None = None,
    proxy: str | None = None,
) -> bytes:
    cached = _key_cache.get(key_uri)
    if cached is not None:
        return cached

    headers = {"User-Agent": user_agent or "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    proxies = {"http": proxy, "https": proxy} if proxy else None
    last_err = None
    for attempt in range(SEGMENT_RETRY_COUNT):
        try:
            resp = requests.get(key_uri, headers=headers, proxies=proxies, timeout=timeout)
            resp.raise_for_status()
            key = resp.content
            _key_cache.put(key_uri, key)
            return key
        except Exception as e:
            last_err = e
            if attempt < SEGMENT_RETRY_COUNT - 1:
                time.sleep(1 * (2 ** attempt))
    raise last_err


def _get_iv(encryption: EncryptionInfo, segment_index: int) -> bytes:
    if encryption.iv is not None:
        return encryption.iv
    return segment_index.to_bytes(16, byteorder="big")


def decrypt_segment(
    data: bytes,
    encryption: EncryptionInfo,
    segment_index: int,
    user_agent: str | None = None,
    proxy: str | None = None,
) -> bytes:
    if encryption.method == "SAMPLE-AES":
        raise NotImplementedError(
            "SAMPLE-AES decryption is not supported. "
            "This content uses DRM (Widevine/FairPlay) which requires specialized handling."
        )

    if encryption.method != "AES-128":
        raise ValueError(f"Unsupported encryption method: {encryption.method}")

    key = fetch_key(encryption.key_uri, user_agent=user_agent, proxy=proxy)
    iv = _get_iv(encryption, segment_index)

    cipher = Cipher(algorithms.AES(key), modes.CBC(iv))
    decryptor = cipher.decryptor()
    decrypted = decryptor.update(data) + decryptor.finalize()

    unpadder = PKCS7(algorithms.AES.block_size).unpadder()
    try:
        return unpadder.update(decrypted) + unpadder.finalize()
    except ValueError:
        return decrypted


def decrypt_file(
    input_path: str,
    output_path: str,
    encryption: EncryptionInfo,
    segment_index: int,
    user_agent: str | None = None,
    proxy: str | None = None,
) -> str:
    with open(input_path, "rb") as f:
        data = f.read()
    decrypted = decrypt_segment(data, encryption, segment_index, user_agent, proxy)
    with open(output_path, "wb") as f:
        f.write(decrypted)
    return output_path
