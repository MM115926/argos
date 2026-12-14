"""One log file for everything, since the app runs without a console."""
import logging
import sys
import threading
from pathlib import Path

LIMIT = 1_000_000
CHUNK = 60_000


def log_path(home):
    return Path(home) / "panoptes.log"


def setup(home):
    path = log_path(home)
    if path.exists() and path.stat().st_size > LIMIT:
        path.replace(path.with_suffix(".log.1"))
    stream = open(path, "a", encoding="utf-8", errors="replace", buffering=1)
    sys.stdout = sys.stderr = stream  # pythonw has neither; libraries that print must not crash
    logging.basicConfig(stream=stream, level=logging.INFO, force=True,
                        format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    log = logging.getLogger("panoptes")
    sys.excepthook = lambda *info: log.error("Unhandled error", exc_info=info)
    threading.excepthook = lambda a: log.error("Error in thread", exc_info=(a.exc_type, a.exc_value, a.exc_traceback))
    return path


def tail(path, after=-1):
    """New text since byte `after` (the last chunk when negative or after a rotation)."""
    try:
        with open(path, "rb") as file:
            size = file.seek(0, 2)
            start = after if 0 <= after <= size else max(size - CHUNK, 0)
            file.seek(max(start, size - CHUNK))
            data = file.read()
    except OSError:
        return "", 0
    return data.decode("utf-8", "replace"), size
