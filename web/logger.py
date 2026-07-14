import json
import os
import queue
import threading
from datetime import datetime

from .config import LOG_DIR


class TaskLogger:
    """Per-task logger that writes to file and pushes to SSE queues."""

    def __init__(self, task_id: str, verbose: bool = False):
        self.task_id = task_id
        self.verbose = verbose
        self._queues: list[queue.Queue] = []
        self._lock = threading.Lock()
        os.makedirs(LOG_DIR, exist_ok=True)
        self._log_path = os.path.join(LOG_DIR, f"{task_id}.log")
        self._file = open(self._log_path, "a", encoding="utf-8")

    def subscribe(self) -> queue.Queue:
        q = queue.Queue()
        with self._lock:
            self._queues.append(q)
        return q

    def unsubscribe(self, q: queue.Queue):
        with self._lock:
            if q in self._queues:
                self._queues.remove(q)

    def _emit(self, level: str, msg: str):
        ts = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        line = f"[{ts}] [{level}] {msg}"

        with self._lock:
            self._file.write(line + "\n")
            self._file.flush()
            data = json.dumps({
                "task_id": self.task_id,
                "level": level,
                "message": msg,
                "timestamp": ts,
            }, ensure_ascii=False)
            for q in self._queues:
                q.put(data)

    def stage(self, msg: str):
        self._emit("STAGE", msg)

    def segment(self, msg: str):
        if self.verbose:
            self._emit("SEG", msg)

    def info(self, msg: str):
        self._emit("INFO", msg)

    def warn(self, msg: str):
        self._emit("WARN", msg)

    def error(self, msg: str):
        self._emit("ERROR", msg)

    def close(self):
        with self._lock:
            self._file.close()

    def get_logs(self) -> list[dict]:
        logs = []
        if not os.path.exists(self._log_path):
            return logs
        with open(self._log_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                # Parse: [HH:MM:SS.mmm] [LEVEL] message
                try:
                    ts_end = line.index("]")
                    ts = line[1:ts_end]
                    rest = line[ts_end + 2:]
                    level_end = rest.index("]")
                    level = rest[1:level_end]
                    message = rest[level_end + 2:]
                    logs.append({"timestamp": ts, "level": level, "message": message})
                except (ValueError, IndexError):
                    logs.append({"timestamp": "", "level": "RAW", "message": line})
        return logs
