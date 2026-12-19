"""Models that run on this PC: downloading their files and serving them with llama-server."""
import atexit
import collections
import ctypes
import hashlib
import logging
import os
import socket
import subprocess
import threading
import time
from ctypes import wintypes
from urllib.parse import quote

import requests

from . import providers
from .config import find_llama_server

log = logging.getLogger("argos")

SPEED_WINDOW = 5.0  # seconds the current speed is averaged over
_job = None  # ends what is in it when Argos ends


def die_with_us(process):
    """Windows ends it when Argos ends, also when Argos is killed: a model must not stay in memory alone."""
    global _job
    if os.name != "nt":
        return
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    if _job is None:
        limits = ctypes.create_string_buffer(144)  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        ctypes.c_uint32.from_buffer(limits, 16).value = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        _job = kernel.CreateJobObjectW(None, None)
        kernel.SetInformationJobObject(wintypes.HANDLE(_job), 9, limits, len(limits))
    if not kernel.AssignProcessToJobObject(wintypes.HANDLE(_job), wintypes.HANDLE(int(process._handle))):
        log.warning("The model server is not tied to Argos (error %d)", ctypes.get_last_error())


class ModelDownload:
    """Fetches model files in the background; an interrupted download resumes."""

    def __init__(self, folder, files, source, headers=None):
        # files: name -> (size, SHA-256 or None); source: a base address or name -> address
        self.folder, self.files, self.source = folder, files, source
        self.headers = headers or {}  # requests drops Authorization when redirected to another host
        self.thread, self.error = None, ""
        self.cancel = threading.Event()
        self.lock = threading.Lock()
        self.meter = threading.Lock()  # the download thread writes these, the status poll reads them
        self._reset()

    def _reset(self):
        self.recent = collections.deque()  # (time, bytes) inside the speed window
        self.history = []  # bytes fetched in each second of this run, oldest first
        self.fetched, self.peak = 0, 0.0
        self.began = self.ended = 0.0
        self.current, self.stage = "", ""

    @property
    def running(self):
        return bool(self.thread and self.thread.is_alive())

    def _count(self, size):
        now = time.monotonic()
        with self.meter:
            self.fetched += size
            self.recent.append((now, size))
            while self.recent and now - self.recent[0][0] > SPEED_WINDOW:
                self.recent.popleft()
            second = int(now - self.began)
            self.history += [0] * (second + 1 - len(self.history))
            self.history[second] += size
            self.peak = max(self.peak, self.history[second])

    def _speed(self):
        now = time.monotonic()
        with self.meter:
            if not self.running or not self.began:
                return 0.0
            moved = sum(size for when, size in self.recent if now - when <= SPEED_WINDOW)
            return moved / max(min(SPEED_WINDOW, now - self.began), 1.0)

    def missing(self):
        return [name for name in self.files if not (self.folder / name).is_file()]

    def start(self):
        with self.lock:
            if not self.running:
                self.error = ""
                self.cancel.clear()
                self._reset()
                self.began = time.monotonic()
                self.thread = threading.Thread(target=self._run, daemon=True)
                self.thread.start()

    def _run(self):
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            for name in self.missing():
                if self.cancel.is_set():
                    break
                self._fetch(name)
        except (OSError, RuntimeError, ValueError, requests.RequestException) as error:
            self.error = f"Download failed: {error}"
            log.warning(self.error)
        finally:
            self.ended, self.current, self.stage = time.monotonic(), "", ""

    def _fetch(self, name):
        size, digest = self.files[name]
        self.current, self.stage = name, "downloading"
        part = self.folder / (name + ".part")
        part.parent.mkdir(parents=True, exist_ok=True)
        have = part.stat().st_size if part.is_file() else 0
        if have < size or not part.is_file():
            headers = {**self.headers, **({"Range": f"bytes={have}-"} if have else {})}
            url = self.source[name] if isinstance(self.source, dict) else self.source + quote(name)
            with requests.get(url, headers=headers, stream=True, timeout=(10, 60)) as response:
                response.raise_for_status()
                with open(part, "ab" if response.status_code == 206 else "wb") as out:
                    for chunk in response.iter_content(1 << 18):
                        if self.cancel.is_set():
                            return  # the part stays and the next attempt resumes it
                        out.write(chunk)
                        self._count(len(chunk))
        if part.stat().st_size < size:
            raise RuntimeError("the connection was cut; press Download again to resume")
        self.stage = "checking"
        check = hashlib.sha256()
        with open(part, "rb") as file:
            while chunk := file.read(1 << 20):
                check.update(chunk)
        if digest and check.hexdigest() != digest:
            part.unlink()
            raise RuntimeError(f"{name} arrived damaged; press Download again")
        part.replace(self.folder / name)
        log.info("Downloaded %s", name)

    def status(self):
        done, files = 0, []
        for name, (size, _) in self.files.items():
            have, state = 0, "waiting"
            for path, kind in ((self.folder / name, "done"), (self.folder / (name + ".part"), "partial")):
                try:
                    have, state = min(path.stat().st_size, size), kind
                    break
                except OSError:
                    continue
            if self.running and name == self.current:
                state = self.stage or state
            done += have
            files.append({"name": name, "size": size, "done": have, "state": state})
        total = sum(size for size, _ in self.files.values())
        speed = self._speed()
        with self.meter:
            end = time.monotonic() if self.running else self.ended
            elapsed = max(end - self.began, 0.0) if self.began else 0.0
            average = self.fetched / elapsed if elapsed >= 1 else 0.0
            history, peak = self.history[-90:], self.peak
        return {"missing": bool(self.missing()), "running": self.running, "error": self.error,
                "done": done, "total": total, "speed": speed, "average": average, "peak": peak,
                "eta": round((total - done) / speed) if speed > 0 else None, "elapsed": round(elapsed),
                "history": history, "files": files}


class LlamaServer:
    """One llama-server process on a free port, started when first needed."""

    def __init__(self, config, log_name):
        self.config, self.log_name = config, log_name
        self.process, self.command, self.address = None, None, ""
        self.lock = threading.Lock()
        atexit.register(self.stop)

    @property
    def loaded(self):
        return bool(self.process and self.process.poll() is None)

    def url(self, model, projector, arguments, cancel=None):
        """Base URL of a server with this model; restarts it when the arguments change."""
        folder = self.config.home / "models"
        files = [model, projector] if projector else [model]
        extra = ["--mmproj", str(folder / projector)] if projector else []
        command = [str(folder / model), *extra, *arguments]
        with self.lock:
            if self.process and self.process.poll() is None and self.command == command:
                return self.address
            self.stop()
            server = self.config.data["vision"]["llama_server"] or find_llama_server()
            if not server:
                raise RuntimeError("llama-server not found; set its path in the vision settings")
            for name in files:
                if not (folder / name).is_file():
                    raise RuntimeError(f"Missing {folder / name}; download it first")
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]
            log_path = self.config.home / self.log_name
            with open(log_path, "wb") as out:
                self.process = subprocess.Popen(
                    [server, "-m", *command, "-np", "1", "--host", "127.0.0.1", "--port", str(port), "--no-webui"],
                    stdout=out, stderr=out, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                die_with_us(self.process)
            self.command, self.address = command, f"http://localhost:{port}/v1"
            deadline = time.monotonic() + 300
            while time.monotonic() < deadline and not (cancel and cancel.is_set()):
                if self.process.poll() is not None:
                    raise RuntimeError(f"The model did not start; see {log_path}")
                try:
                    if requests.get(providers.near(f"http://localhost:{port}/health"), timeout=2).ok:
                        return self.address
                except requests.RequestException:
                    pass
                time.sleep(0.5)
            self.stop()
            raise RuntimeError("Loading the model was stopped" if cancel and cancel.is_set()
                               else "The model takes too long to load")

    def stop(self):
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(5)
            except subprocess.TimeoutExpired:
                self.process.kill()
        self.process = None
