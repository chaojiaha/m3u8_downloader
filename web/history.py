import json
import os
import threading
from datetime import datetime

from .config import HISTORY_FILE

_lock = threading.Lock()


def _load() -> list[dict]:
    if not os.path.exists(HISTORY_FILE):
        return []
    try:
        with open(HISTORY_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, IOError):
        return []


def _save(data: list[dict]):
    tmp = HISTORY_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, HISTORY_FILE)


def add_record(record: dict):
    with _lock:
        data = _load()
        record.setdefault("created_at", datetime.now().isoformat())
        record.setdefault("segment_count", 0)
        record.setdefault("file_size", 0)
        record.setdefault("total_duration", 0)
        record.setdefault("encryption", None)
        record.setdefault("download_duration", 0)
        data.insert(0, record)
        if len(data) > 500:
            data = data[:500]
        _save(data)


def update_record(task_id: str, updates: dict):
    with _lock:
        data = _load()
        for record in data:
            if record.get("id") == task_id:
                record.update(updates)
                break
        _save(data)


def get_history(limit: int = 50, offset: int = 0) -> list[dict]:
    with _lock:
        data = _load()
    return data[offset:offset + limit]


def get_history_count() -> int:
    with _lock:
        return len(_load())


def delete_record(task_id: str) -> bool:
    with _lock:
        data = _load()
        new_data = [r for r in data if r.get("id") != task_id]
        if len(new_data) < len(data):
            _save(new_data)
            return True
        return False
