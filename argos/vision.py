"""Argos' eyes: camera, local detectors, OCR and a small model that describes the image."""
import base64
import gc
import logging
import os
import sys
import tempfile
import threading
import time
from collections import Counter

import requests

from . import local, providers, weights
from .config import ROOT

MODEL = "Qwen3.5-2B-Q4_K_M.gguf"
PROJECTOR = "mmproj-Qwen3.5-2B-BF16.gguf"
SOURCE = "https://huggingface.co/lmstudio-community/Qwen3.5-2B-GGUF/resolve/main/"
FILES = {  # size and SHA-256 of what SOURCE publishes
    MODEL: (1270808032, "0bfe35afc9f05b7fac3fa04925e051ac7939a42a8a17ea11afc99701bea826cc"),
    PROJECTOR: (671372416, "31a8b681d34e70eaef158f7bacf1bc726a7a29babd185119ab3ebf402890dfbc"),
}
log = logging.getLogger("argos")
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
        self.server = local.LlamaServer(config, "describer.log")
        self.lock = threading.Lock()

    def _start(self):
        settings = self.config.data["vision"]
        if settings["describer_url"]:
            return settings["describer_url"].rstrip("/")
        arguments = ["-ngl", "99" if settings["describer_gpu"] else "0", "-c", "4096"]
        if not settings["describer_gpu"]:
            arguments.append("--no-mmproj-offload")
        return self.server.url(MODEL, PROJECTOR, arguments)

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
        self.server.stop()


class Vision:
    def __init__(self, config):
        self.config = config
        self.describer = Describer(config)
        self.download = local.ModelDownload(config.home / "models", FILES, SOURCE)
        self.models = {}
        self.reader = None
        self.weights = weights.download()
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

    def loaded(self):
        names = ["detectors"] if self.models else []
        names += ["OCR"] if self.reader else []
        return names + (["image model"] if self.describer.server.loaded else [])

    def unload(self):
        """Frees the GPU. The camera stops too, or its detector would load again at once."""
        self.stop()
        self.describer.stop()
        with self.infer:
            self.models.clear()
            self.reader = None
        gc.collect()
        torch = sys.modules.get("torch")
        if torch and torch.cuda.is_available():
            torch.cuda.empty_cache()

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
        k = min(1920 / frame.shape[1], 1.0)  # sharp enough for full screen
        out = cv2.resize(frame, None, fx=k, fy=k) if k < 1 else frame.copy()
        for x1, y1, x2, y2, score, label in detections:
            color = module.color_for(label)
            cv2.rectangle(out, (int(x1 * k), int(y1 * k)), (int(x2 * k), int(y2 * k)), color, 2)
            module.put_text(out, f"{label} {score:.2f}", (int(x1 * k), max(int(y1 * k) - 6, 14)), color)
        return cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, 75])[1].tobytes()

    def status(self):
        return {"running": self.running, "source": self.source, "error": self.error,
                "phone_url": self.phone_url if self.running else "",
                "labels": dict(Counter(d[5] for d in self.detections)) if self.running else {},
                "model": self.download.status(), "weights": self.weights.status()}

    def qr(self):
        if not self.phone_url:
            return None
        module = _detector_module()
        return module.cv2.imencode(".png", module.qr_image(self.phone_url))[1].tobytes()

    # -- analysis --------------------------------------------------------
    def analyze(self, frame, question="", objects=True):
        """Text report of an image, for models with or without vision."""
        settings = self.config.data["vision"]
        height, width = frame.shape[:2]
        lines = []
        if objects:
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
                lines.append("Text read: " + (" | ".join(texts[:60 if objects else 400]) or "none"))
            except Exception as error:
                lines.append(f"OCR failed: {error}")
        if settings["describe"]:
            try:
                lines.append("Description (small model, may be wrong): "
                             + self.describer(encode(frame), question))
            except Exception as error:
                lines.append(f"Could not describe: {error}")
        return "\n".join(lines)

    def _wait_frame(self, cancel):
        deadline = time.monotonic() + 60  # the first start loads the libraries
        while self.frame is None and self.running and not cancel.is_set() and time.monotonic() < deadline:
            cancel.wait(0.1)
        if self.frame is not None:
            cancel.wait(1)  # the first frames of a webcam are dark until exposure settles

    def look(self, question="", sees=False, cancel=None, frames=1):
        """One picture. A camera that was off is turned on for it and off again afterwards.

        sees: the main model reads the image itself, so the local models are not needed."""
        started = not self.running
        try:
            if started:
                self.start(self.source or "0")
                self._wait_frame(cancel or threading.Event())
            frame = None if self.frame is None else self.frame.copy()
            sequence = [frame]
            while frame is not None and len(sequence) < frames and self.frame is not None:
                (cancel or threading.Event()).wait(0.5)
                sequence.append(self.frame.copy())
            phone = self.phone_url
        finally:
            if started:
                self.stop()
        if frame is None:
            reason = self.error or "The camera sent no image"
            hint = f" The iPhone has to open {phone} with the camera on." if phone else ""
            return f"{reason}.{hint} Ask the user to check the Vision panel.", []
        images = [encode(f) for f in sequence]
        if sees:
            return f"{len(images)} camera image(s) attached, oldest first.", images
        picked = sequence[::max(len(sequence) // 3, 1)]
        report = "\n\n".join(self.analyze(f, question) for f in picked)
        return report, images


def encode(frame):
    cv2 = _detector_module().cv2
    k = min(1024 / max(frame.shape[:2]), 1.0)
    small = cv2.resize(frame, None, fx=k, fy=k) if k < 1 else frame
    return base64.b64encode(cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes()).decode()


def video_frames(data, suffix, count=8):
    """Frames spread over an uploaded video."""
    module = _detector_module()
    handle, path = tempfile.mkstemp(suffix=suffix)
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(data)
        capture = module.cv2.VideoCapture(path)
        total = int(capture.get(module.cv2.CAP_PROP_FRAME_COUNT))
        frames = []
        for number in range(count):
            capture.set(module.cv2.CAP_PROP_POS_FRAMES, max(total - 1, 0) * number // max(count - 1, 1))
            ok, frame = capture.read()
            if ok:
                frames.append(frame)
        capture.release()
    finally:
        os.unlink(path)
    if not frames:
        raise ValueError("I cannot read that video")
    return frames


def decode(data):
    """Uploaded image (any format, base64) -> BGR frame."""
    module = _detector_module()
    buffer = module.np.frombuffer(base64.b64decode(data), module.np.uint8)
    frame = module.cv2.imdecode(buffer, module.cv2.IMREAD_COLOR) if buffer.size else None
    if frame is None:
        raise ValueError("That is not an image I can read")
    return frame
