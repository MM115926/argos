"""Argos' eyes: camera, local detectors, OCR and a small model that describes the image."""
import base64
import logging
import os
import tempfile
import threading
import time

import requests

from . import local, providers, weights
from .eyes import Worker

MODEL = "Qwen3.5-2B-Q4_K_M.gguf"
PROJECTOR = "mmproj-Qwen3.5-2B-BF16.gguf"
SOURCE = "https://huggingface.co/lmstudio-community/Qwen3.5-2B-GGUF/resolve/main/"
FILES = {  # size and SHA-256 of what SOURCE publishes
    MODEL: (1270808032, "0bfe35afc9f05b7fac3fa04925e051ac7939a42a8a17ea11afc99701bea826cc"),
    PROJECTOR: (671372416, "31a8b681d34e70eaef158f7bacf1bc726a7a29babd185119ab3ebf402890dfbc"),
}
log = logging.getLogger("argos")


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
    """What the rest of the app talks to. Anything that needs torch happens in another process."""

    def __init__(self, config, worker=None):
        self.config = config
        self.describer = Describer(config)
        self.download = local.ModelDownload(config.home / "models", FILES, SOURCE)
        self.weights = weights.download()
        self.worker = worker or Worker(config.home)
        self.source = None

    def _eyes(self, method, *args, start=True):
        return self.worker.call(method, self.config.data["vision"], *args, start=start)

    def _peek(self, method):
        try:
            return self._eyes(method, start=False)
        except RuntimeError:
            return None  # it was closed while being asked

    def detect(self, frame):
        return self._eyes("detect", frame)

    def read(self, frame):
        return self._eyes("read", frame)

    def loaded(self):
        names = self._peek("loaded") or []
        return names + (["image model"] if self.describer.server.loaded else [])

    def unload(self):
        """Frees the memory. The camera stops too, or its detector would load again at once."""
        self.describer.stop()
        self.worker.close()

    # -- camera ----------------------------------------------------------
    @property
    def running(self):
        return bool((self._peek("status") or {}).get("running"))

    @property
    def frame(self):
        return self._peek("frame")

    @property
    def jpeg(self):
        return self._peek("jpeg")

    @property
    def error(self):
        return (self._peek("status") or {}).get("error") or self.worker.error

    @property
    def phone_url(self):
        return (self._peek("status") or {}).get("phone_url", "")

    def start(self, source, detect=True):
        self.source = str(source)
        self._eyes("start", self.source, detect)

    def stop(self):
        """Turns the camera off and, unless something else is using it, ends the process."""
        self._peek("stop")
        self.worker.close(idle_only=True)

    def status(self):
        state = self._peek("status") or {"running": False, "source": self.source, "error": self.worker.error,
                                         "phone_url": "", "labels": {}}
        return {**state, "model": self.download.status(), "weights": self.weights.status()}

    def qr(self):
        return self._peek("qr")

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
                lines.append("Text read, as text (x, y) in pixels of this image: " + (" | ".join(
                    f"{text} ({x}, {y})" for text, x, y in texts[:60 if objects else 400]) or "none"))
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
                self.start(self.source or "0", detect=not sees)
                self._wait_frame(cancel or threading.Event())
            frame = self.frame
            sequence = [frame]
            while frame is not None and len(sequence) < frames:
                (cancel or threading.Event()).wait(0.5)
                frame = self.frame
                if frame is None:
                    break
                sequence.append(frame)
            phone, error = self.phone_url, self.error
            if started:
                self._peek("stop")  # the camera only: the models may be needed just below
            if sequence[0] is None:
                reason = error or "The camera sent no image"
                hint = f" The iPhone has to open {phone} with the camera on." if phone else ""
                return f"{reason}.{hint} Ask the user to check the Vision panel.", []
            images = [encode(f) for f in sequence]
            if sees:
                return f"{len(images)} camera image(s) attached, oldest first.", images
            picked = sequence[::max(len(sequence) // 3, 1)]
            return "\n\n".join(self.analyze(f, question) for f in picked), images
        finally:
            if started:
                self.stop()


def encode(frame):
    import cv2  # not the detector module: images alone must not load torch (1.5 GB)

    k = min(1024 / max(frame.shape[:2]), 1.0)
    small = cv2.resize(frame, None, fx=k, fy=k) if k < 1 else frame
    return base64.b64encode(cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes()).decode()


def video_frames(data, suffix, count=8):
    """Frames spread over an uploaded video."""
    import cv2

    handle, path = tempfile.mkstemp(suffix=suffix)
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(data)
        capture = cv2.VideoCapture(path)
        total = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
        frames = []
        for number in range(count):
            capture.set(cv2.CAP_PROP_POS_FRAMES, max(total - 1, 0) * number // max(count - 1, 1))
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
    import cv2
    import numpy

    buffer = numpy.frombuffer(base64.b64decode(data), numpy.uint8)
    frame = cv2.imdecode(buffer, cv2.IMREAD_COLOR) if buffer.size else None
    if frame is None:
        raise ValueError("That is not an image I can read")
    return frame
