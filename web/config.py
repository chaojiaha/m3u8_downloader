import os

DOWNLOAD_DIR = os.path.join(os.path.expanduser("~"), "Downloads")
MAX_WORKERS = 8
MAX_CONCURRENT_TASKS = 3
SEGMENT_TIMEOUT = 30
SEGMENT_RETRY_COUNT = 3
FFMPEG_TIMEOUT = 600
HISTORY_FILE = "download_history.json"
FFMPEG_PATH = None
HOST = "0.0.0.0"
PORT = 5000
DEBUG = False
LOG_DIR = "logs"
KEY_CACHE_MAX = 128
