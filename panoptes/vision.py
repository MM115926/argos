"""Panoptes' eyes: camera, local detectors, OCR and a small model that describes the image."""
import atexit
import base64
import logging
import socket
import subprocess
import sys
import threading
import time
from collections import Counter

import requests

from . import providers
from .config import ROOT, find_llama_server

MODEL = "Qwen3.5-2B-Q4_K_M.gguf"
PROJECTOR = "mmproj-Qwen3.5-2B-BF16.gguf"
log = logging.getLogger("panoptes")
DETECT_EVERY = 0.2  # the camera shares the GPU with the main model


def _detector_module():
    # Importing it loads torch: only when vision is used
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    import detector

    return detector


def position(box, width, height):
    x, y = (box[0] + box[2]) / 2 / width, (box[1] + box[3]) / 2 / height
    across = "on the left" if x < 0.34 else "on the right" if x > 0.66 else "in the middle"
    down = "top" if y < 0.34 else "bottom" if y > 0.66 else ""
    return f"{across} {down}".strip()


class Describer:
    """Image model behind an OpenAI-compatible API; starts it when no URL is given."""

    def __init__(self, config):
        self.config = config
        self.process, self.url, self.gpu = None, None, None
        self.lock = threading.Lock()
        atexit.register(self.stop)

    def _start(self):
        settings = self.config.data["vision"]
        if settings["describer_url"]:
            return settings["describer_url"].rstrip("/")
        if self.process and self.process.poll() is None and self.gpu == settings["describer_gpu"]:
            return self.url
        self.stop()
        folder = self.config.home / "models"
        server = settings["llama_server"] or find_llama_server()
        if not server:
            raise RuntimeError("llama-server not found; set its path in the vision settings")
        for name in (MODEL, PROJECTOR):
            if not (folder / name).is_file():
                raise RuntimeError(f"Missing {folder / name}")
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        layers = "99" if settings["describer_gpu"] else "0"
        command = [server, "-m", str(folder / MODEL), "--mmproj", str(folder / PROJECTOR), "-ngl", layers,
                   "-c", "4096", "-np", "1", "--host", "127.0.0.1", "--port", str(port), "--no-webui"]
        if not settings["describer_gpu"]:
            command.append("--no-mmproj-offload")
        log = self.config.home / "describer.log"
        with open(log, "wb") as out:
            self.process = subprocess.Popen(command, stdout=out, stderr=out,
                                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.gpu = settings["describer_gpu"]
        self.url = f"http://localhost:{port}/v1"
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise RuntimeError(f"The image model did not start; see {log}")
            try:
                if requests.get(providers.near(f"http://localhost:{port}/health"), timeout=2).ok:
                    return self.url
            except requests.RequestException:
                pass
            time.sleep(0.5)
        self.stop()
        raise RuntimeError("The image model takes too long to load")

    def __call__(self, jpeg, question):
        with self.lock:
            url = self._start()
            prompt = "Describe what you see in a few sentences. Do not invent anything."
            if question:
                prompt += " Pay attention to this question: " + question
            body = {
                "messages": [{"role": "user", "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + jpeg}}]}],
                "max_tokens": 250,
                "temperature": 0.2,
                "chat_template_kwargs": {"enable_thinking": False},
            }
            model = self.config.data["vision"]["describer_model"]
            if model:
                body["model"] = model
            response = requests.post(providers.near(providers._v1(url)) + "/chat/completions", json=body, timeout=180)
            response.raise_for_status()
            return (response.json()["choices"][0]["message"].get("content") or "").strip()

    def stop(self):
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(5)
            except subprocess.TimeoutExpired:
                self.process.kill()
        self.process = None


class Vision:
    def __init__(self, config):
        self.config = config
        self.describer = Describer(config)
        self.models = {}
        self.reader = None
        self.infer = threading.Lock()  # the models cannot run two inferences at once
        self.state = threading.Lock()
        self.thread, self.stopping = None, threading.Event()
        self.phone = None
        self.frame, self.detections, self.jpeg = None, [], None
        self.source, self.error, self.phone_url = None, "", ""

    # -- models ---------------------------------------------------------
    def _model(self, name):
        module = _detector_module()
        if name not in module.MODELS:
            raise ValueError(f"Unknown detector: {name}")
        if name not in self.models:
            self.models[name] = module.Detector(name, ["person", "glasses", "phone", "keyboard", "headphones"])
        return self.models[name]

    def detect(self, frame):
        settings = self.config.data["vision"]
        with self.infer:
            return self._model(settings["detector"])(frame, float(settings["confidence"]))

    def read(self, frame):
        with self.infer:
            if self.reader is None:
                self.reader = _detector_module().TextReader()
            return [text for _, text, _ in self.reader(frame)]

    # -- camera ----------------------------------------------------------
    @property
    def running(self):
        return bool(self.thread and self.thread.is_alive())

    def start(self, source):
        with self.state:
            self._stop()
            self.source, self.error, self.phone_url = str(source), "", ""
            self.stopping = threading.Event()
            self.thread = threading.Thread(target=self._loop, args=(self.source, self.stopping), daemon=True)
            self.thread.start()

    def stop(self):
        with self.state:
            self._stop()

    def _stop(self):
        self.stopping.set()
        if self.thread:
            self.thread.join(15)
        self.thread, self.frame, self.jpeg, self.detections = None, None, None, []

    def _open(self, source):
        if source != "iphone":
            module = _detector_module()
            if source.isdigit():
                capture = module.cv2.VideoCapture(int(source), module.cv2.CAP_DSHOW)
                if not capture.isOpened():
                    raise RuntimeError(f"Cannot open camera {source}")

                def read():
                    ok, frame = capture.read()
                    return frame if ok else None

                return read, capture.release
            return module.open_source(source), lambda: None
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        if self.phone is None:
            from phone_camera import PhoneCamera

            self.phone = PhoneCamera()
        self.phone_url = self.phone.url
        self.phone.frame = None
        return self.phone.read, lambda: None

    def _loop(self, source, stopping):
        release = lambda: None
        try:
            module = _detector_module()
            read, release = self._open(source)
            last = 0.0
            while not stopping.is_set():
                frame = read()
                if frame is None:
                    if source == "iphone":
                        continue  # waiting for the phone to connect
                    raise RuntimeError("The source stopped sending images")
                self.frame = frame
                if time.monotonic() - last >= DETECT_EVERY:
                    self.detections = self.detect(frame)
                    last = time.monotonic()
                    if source == "iphone":
                        self.phone.publish(frame.shape, [
                            (x1, y1, x2, y2, f"{label} {score:.2f}", module.color_for(label))
                            for x1, y1, x2, y2, score, label in self.detections], [])
                self.jpeg = self._draw(frame, self.detections)
                stopping.wait(1 / 20)
        except (Exception, SystemExit) as error:
            self.error = f"{type(error).__name__}: {error}"
            log.exception("Camera stopped")
        finally:
            release()
            self.frame = self.jpeg = None

    def _draw(self, frame, detections):
        module = _detector_module()
        cv2 = module.cv2
        k = min(960 / frame.shape[1], 1.0)
        out = cv2.resize(frame, None, fx=k, fy=k) if k < 1 else frame.copy()
        for x1, y1, x2, y2, score, label in detections:
            color = module.color_for(label)
            cv2.rectangle(out, (int(x1 * k), int(y1 * k)), (int(x2 * k), int(y2 * k)), color, 2)
            module.put_text(out, f"{label} {score:.2f}", (int(x1 * k), max(int(y1 * k) - 6, 14)), color)
        return cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, 75])[1].tobytes()

    def status(self):
        return {"running": self.running, "source": self.source, "error": self.error,
                "phone_url": self.phone_url if self.running else "",
                "labels": dict(Counter(d[5] for d in self.detections)) if self.running else {}}

    def qr(self):
        if not self.phone_url:
            return None
        module = _detector_module()
        return module.cv2.imencode(".png", module.qr_image(self.phone_url))[1].tobytes()

    # -- analysis --------------------------------------------------------
    def analyze(self, frame, question=""):
        """Text report of an image, for models with or without vision."""
        settings = self.config.data["vision"]
        height, width = frame.shape[:2]
        lines = []
        try:
            found = self.detect(frame)
            lines.append("Detected objects: " + ("; ".join(
                f"{label} {position((x1, y1, x2, y2), width, height)} ({score:.2f})"
                for x1, y1, x2, y2, score, label in found[:30]) or "none"))
        except Exception as error:
            lines.append(f"The detector failed: {error}")
        if settings["ocr"]:
            try:
                texts = self.read(frame)
                lines.append("Text read: " + (" | ".join(texts[:60]) or "none"))
            except Exception as error:
                lines.append(f"OCR failed: {error}")
        if settings["describe"]:
            try:
                lines.append("Description (small model, may be wrong): "
                             + self.describer(encode(frame), question))
            except Exception as error:
                lines.append(f"Could not describe: {error}")
        return "\n".join(lines)

    def look(self, question=""):
        frame = self.frame
        if frame is None:
            reason = self.error or "The camera is off"
            return f"{reason}. Ask the user to turn it on in the Vision panel.", []
        frame = frame.copy()
        return self.analyze(frame, question), [encode(frame)]


def encode(frame):
    cv2 = _detector_module().cv2
    k = min(1024 / max(frame.shape[:2]), 1.0)
    small = cv2.resize(frame, None, fx=k, fy=k) if k < 1 else frame
    return base64.b64encode(cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes()).decode()


def decode(data):
    """Uploaded image (any format, base64) -> BGR frame."""
    module = _detector_module()
    buffer = module.np.frombuffer(base64.b64decode(data), module.np.uint8)
    frame = module.cv2.imdecode(buffer, module.cv2.IMREAD_COLOR) if buffer.size else None
    if frame is None:
        raise ValueError("That is not an image I can read")
    return frame
