import json
import os
import queue
import re

from flask import Flask, Response, jsonify, render_template, request, send_file

from .config import DOWNLOAD_DIR, HOST, PORT, DEBUG
from .history import delete_record, get_history, get_history_count
from .logger import TaskLogger
from .task_manager import (
    cancel_task, create_task, get_all_tasks, get_task,
    pause_task, resume_task, start_task, subscribe, unsubscribe,
)

app = Flask(__name__)

# In-memory settings (persisted via settings file)
_settings_path = "settings.json"
_settings = {
    "proxy": "",
    "user_agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "max_concurrent": 3,
}


def _load_settings():
    global _settings
    if os.path.exists(_settings_path):
        try:
            with open(_settings_path, "r", encoding="utf-8") as f:
                _settings.update(json.load(f))
        except Exception:
            pass


def _save_settings():
    with open(_settings_path, "w", encoding="utf-8") as f:
        json.dump(_settings, f, ensure_ascii=False, indent=2)


_load_settings()


@app.route("/")
def index():
    return render_template("index.html", default_dir=DOWNLOAD_DIR)


@app.route("/api/download", methods=["POST"])
def api_download():
    data = request.get_json()
    urls = data.get("urls", [])
    single_url = data.get("url", "").strip()
    if single_url:
        urls = [single_url]
    save_dir = data.get("save_dir", DOWNLOAD_DIR).strip()
    verbose = data.get("verbose", False)

    urls = [u.strip() for u in urls if u.strip()]
    if not urls:
        return jsonify({"error": "请输入 M3U8 地址"}), 400

    task_ids = []
    for url in urls:
        if not re.match(r"https?://", url, re.IGNORECASE):
            continue
        task_id = create_task(
            url, save_dir, verbose=verbose,
            user_agent=_settings.get("user_agent"),
            proxy=_settings.get("proxy") or None,
        )
        start_task(task_id)
        task_ids.append(task_id)

    if not task_ids:
        return jsonify({"error": "未找到有效的 M3U8 地址"}), 400

    if len(task_ids) == 1:
        return jsonify({"task_id": task_ids[0]})
    return jsonify({"task_ids": task_ids, "count": len(task_ids)})


@app.route("/api/progress/<task_id>")
def api_progress(task_id):
    task = get_task(task_id)
    if not task:
        return jsonify({"error": "任务不存在"}), 404

    def generate():
        pq, lq = subscribe(task_id)
        try:
            # Send current state
            data = json.dumps({
                "type": "progress",
                **_safe_task_dict(task),
            }, ensure_ascii=False)
            yield f"data: {data}\n\n"

            while task.status not in ("done", "error", "cancelled"):
                # Check progress queue
                try:
                    msg = pq.get(timeout=0.5)
                    yield f"data: {json.dumps({'type': 'progress', **json.loads(msg)}, ensure_ascii=False)}\n\n"
                except queue.Empty:
                    pass
                # Check log queue
                try:
                    log_msg = lq.get_nowait()
                    yield f"data: {json.dumps({'type': 'log', 'log': json.loads(log_msg)}, ensure_ascii=False)}\n\n"
                except queue.Empty:
                    pass
                yield ": keepalive\n\n"

            # Final state
            data = json.dumps({
                "type": "progress",
                **_safe_task_dict(task),
            }, ensure_ascii=False)
            yield f"data: {data}\n\n"

        finally:
            unsubscribe(task_id, pq, lq)

    return Response(generate(), mimetype="text/event-stream")


@app.route("/api/cancel/<task_id>", methods=["POST"])
def api_cancel(task_id):
    if cancel_task(task_id):
        return jsonify({"ok": True})
    return jsonify({"error": "无法取消（任务已完成或不存在）"}), 400


@app.route("/api/pause/<task_id>", methods=["POST"])
def api_pause(task_id):
    if pause_task(task_id):
        return jsonify({"ok": True})
    return jsonify({"error": "无法暂停（任务状态不支持）"}), 400


@app.route("/api/resume/<task_id>", methods=["POST"])
def api_resume(task_id):
    if resume_task(task_id):
        return jsonify({"ok": True})
    return jsonify({"error": "无法恢复（任务不在暂停状态）"}), 400


@app.route("/api/tasks")
def api_tasks():
    return jsonify(get_all_tasks())


@app.route("/api/history")
def api_history():
    limit = request.args.get("limit", 50, type=int)
    offset = request.args.get("offset", 0, type=int)
    return jsonify({
        "records": get_history(limit, offset),
        "total": get_history_count(),
    })


@app.route("/api/history/<task_id>", methods=["DELETE"])
def api_delete_history(task_id):
    if delete_record(task_id):
        return jsonify({"ok": True})
    return jsonify({"error": "记录不存在"}), 404


@app.route("/api/logs/<task_id>")
def api_logs(task_id):
    logger = TaskLogger(task_id)
    try:
        logs = logger.get_logs()
    finally:
        logger.close()
    return jsonify(logs)


@app.route("/api/preview/<task_id>")
def api_preview(task_id):
    task = get_task(task_id)
    if not task or not task.output_path:
        return jsonify({"error": "文件不存在"}), 404
    if not os.path.exists(task.output_path):
        return jsonify({"error": "文件已被删除"}), 404
    return send_file(task.output_path, mimetype="video/mp4")


@app.route("/api/preview/history/<path:filepath>")
def api_preview_by_path(filepath):
    if not os.path.exists(filepath):
        return jsonify({"error": "文件不存在"}), 404
    return send_file(filepath, mimetype="video/mp4")


@app.route("/api/settings", methods=["GET", "POST"])
def api_settings():
    global _settings
    if request.method == "GET":
        return jsonify(_settings)
    data = request.get_json()
    if "proxy" in data:
        _settings["proxy"] = data["proxy"]
    if "user_agent" in data:
        _settings["user_agent"] = data["user_agent"]
    if "max_concurrent" in data:
        _settings["max_concurrent"] = int(data["max_concurrent"])
    _save_settings()
    return jsonify(_settings)


def _safe_task_dict(t) -> dict:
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


def run():
    app.run(host=HOST, port=PORT, debug=DEBUG, threaded=True)


if __name__ == "__main__":
    run()
