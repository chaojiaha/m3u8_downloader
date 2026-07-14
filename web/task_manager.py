import json
import os
import queue
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime

from .config import MAX_CONCURRENT_TASKS
from .engine import run_download
from .history import add_record, update_record
from .logger import TaskLogger


@dataclass
class DownloadTask:
    id: str
    url: str
    save_dir: str
    status: str = "pending"  # pending / queue / downloading / decrypting / merging / done / error / cancelled
    progress: float = 0.0
    stage: str = ""
    detail: str = ""
    title: str = ""
    output_path: str = ""
    total_duration: float = 0.0
    segment_count: int = 0
    file_size: int = 0
    encryption: str = ""
    error: str = ""
    created_at: str = ""
    verbose: bool = False
    # Runtime fields (not serialized)
    cancel_event: object = field(default_factory=threading.Event, repr=False)
    queues: list = field(default_factory=list, repr=False)
    logger: object = field(default=None, repr=False)
    user_agent: str | None = None
    proxy: str | None = None


_tasks: dict[str, DownloadTask] = {}
_lock = threading.Lock()
_task_executor = ThreadPoolExecutor(max_workers=MAX_CONCURRENT_TASKS, thread_name_prefix="m3u8-dl")


def create_task(
    url: str,
    save_dir: str,
    verbose: bool = False,
    user_agent: str | None = None,
    proxy: str | None = None,
) -> str:
    task_id = uuid.uuid4().hex[:12]
    task = DownloadTask(
        id=task_id,
        url=url,
        save_dir=save_dir,
        created_at=datetime.now().isoformat(),
        verbose=verbose,
        user_agent=user_agent,
        proxy=proxy,
    )
    with _lock:
        _tasks[task_id] = task
    return task_id


def get_task(task_id: str) -> DownloadTask | None:
    return _tasks.get(task_id)


def get_all_tasks() -> list[dict]:
    with _lock:
        return [_task_to_dict(t) for t in _tasks.values()]


def _task_to_dict(t: DownloadTask) -> dict:
    return {
        "id": t.id,
        "url": t.url,
        "save_dir": t.save_dir,
        "status": t.status,
        "progress": t.progress,
        "stage": t.stage,
        "detail": t.detail,
        "title": t.title,
        "output_path": t.output_path,
        "total_duration": t.total_duration,
        "segment_count": t.segment_count,
        "file_size": t.file_size,
        "encryption": t.encryption,
        "error": t.error,
        "created_at": t.created_at,
    }


def subscribe(task_id: str) -> tuple[queue.Queue, queue.Queue]:
    """Returns (progress_queue, log_queue)."""
    task = _tasks.get(task_id)
    if not task:
        return queue.Queue(), queue.Queue()
    pq = queue.Queue()
    lq = queue.Queue()
    with _lock:
        task.queues.append(pq)
    if task.logger:
        lq = task.logger.subscribe()
    return pq, lq


def unsubscribe(task_id: str, pq: queue.Queue, lq: queue.Queue):
    task = _tasks.get(task_id)
    if task:
        with _lock:
            if pq in task.queues:
                task.queues.remove(pq)
        if task.logger:
            task.logger.unsubscribe(lq)


def _notify(task: DownloadTask):
    data = json.dumps(_task_to_dict(task), ensure_ascii=False)
    with _lock:
        queues = list(task.queues)
    for q in queues:
        q.put(data)


def start_task(task_id: str):
    task = _tasks.get(task_id)
    if not task:
        return

    task.logger = TaskLogger(task_id, verbose=task.verbose)

    def _progress_callback(stage, detail, pct):
        task.status = stage if stage != "parsing" else "downloading"
        task.progress = pct
        task.stage = stage
        task.detail = detail
        _notify(task)

    def _run():
        try:
            task.status = "downloading"
            _notify(task)
            add_record({
                "id": task.id,
                "url": task.url,
                "save_dir": task.save_dir,
                "status": "downloading",
                "title": "",
                "output_path": "",
            })

            result = run_download(
                url=task.url,
                save_dir=task.save_dir,
                progress_callback=_progress_callback,
                cancel_event=task.cancel_event,
                user_agent=task.user_agent,
                proxy=task.proxy,
                logger=task.logger,
            )

            task.status = "done"
            task.progress = 100
            task.title = result["title"]
            task.output_path = result["output_path"]
            task.total_duration = result["total_duration"]
            task.segment_count = result.get("segment_count", 0)
            task.file_size = result.get("file_size", 0)
            task.encryption = result.get("encryption", "")
            _notify(task)

            update_record(task.id, {
                "status": "done",
                "title": result["title"],
                "output_path": result["output_path"],
                "segment_count": task.segment_count,
                "file_size": task.file_size,
                "total_duration": task.total_duration,
                "encryption": task.encryption,
            })

        except InterruptedError:
            task.status = "cancelled"
            task.detail = "已取消"
            _notify(task)
            update_record(task.id, {"status": "cancelled"})

        except Exception as e:
            task.status = "error"
            task.error = str(e)
            _notify(task)
            update_record(task.id, {"status": "error", "error": str(e)})
            if task.logger:
                task.logger.error(str(e))

        finally:
            if task.logger:
                task.logger.close()

    _task_executor.submit(_run)


def cancel_task(task_id: str) -> bool:
    task = _tasks.get(task_id)
    if not task:
        return False
    if task.status in ("done", "error", "cancelled"):
        return False
    task.cancel_event.set()
    task.status = "cancelled"
    task.detail = "正在取消..."
    _notify(task)
    return True


def pause_task(task_id: str) -> bool:
    """Pause = cancel + keep temp dir for resume."""
    task = _tasks.get(task_id)
    if not task:
        return False
    if task.status not in ("downloading", "decrypting", "merging"):
        return False
    task.cancel_event.set()
    task.status = "paused"
    task.detail = "已暂停"
    _notify(task)
    update_record(task.id, {"status": "paused"})
    return True


def resume_task(task_id: str) -> bool:
    """Resume a paused task by creating a new download with same URL."""
    task = _tasks.get(task_id)
    if not task or task.status != "paused":
        return False
    # Reset task state
    task.cancel_event = threading.Event()
    task.status = "pending"
    task.progress = 0
    task.error = ""
    _notify(task)
    start_task(task_id)
    return True
