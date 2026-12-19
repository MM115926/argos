"""The process that holds torch, the camera and the detectors: ending it gives the memory back."""
import importlib
import itertools
import logging
import multiprocessing
import os
import sys
import threading
import time
from collections import Counter

from .config import ROOT

DETECT_EVERY = 0.2  # the camera shares the GPU with the main model
log = logging.getLogger("argos")


class Eyes:
    """Runs inside the vision process."""

    def __init__(self, module):
        self.module_name = module
        self.settings = {}
        self.models = {}
        self.reader = None
        self.infer = threading.Lock()  # the models cannot run two inferences at once
        self.state = threading.Lock()
        self.thread, self.stopping = None, threading.Event()
        self.phone = None
        self.image, self.detections, self.picture = None, [], None
        self.source, self.error, self.phone_url = None, "", ""

    def _module(self):
        # Importing it loads torch
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        return importlib.import_module(self.module_name)

    # -- models ---------------------------------------------------------
    def _model(self, name):
        module = self._module()
        if name not in module.MODELS:
            raise ValueError(f"Unknown detector: {name}")
        if name not in self.models:
            self.models[name] = module.Detector(name, ["person", "glasses", "phone", "keyboard", "headphones"])
        return self.models[name]

    def detect(self, frame):
        with self.infer:
            return self._model(self.settings["detector"])(frame, float(self.settings["confidence"]))

    def read(self, frame):
        """Text in the frame with the centre of each piece, in pixels: [(text, x, y)]."""
        with self.infer:
            if self.reader is None:
                self.reader = self._module().TextReader()
            found = []
            for box, text, _ in self.reader(frame):
                x, y = (sum(float(point[i]) for point in box) / len(box) for i in (0, 1))
                found.append((text, round(x), round(y)))
            return found

    def loaded(self):
        return (["detectors"] if self.models else []) + (["OCR"] if self.reader else [])

    # -- camera ----------------------------------------------------------
    @property
    def running(self):
        return bool(self.thread and self.thread.is_alive())

    def start(self, source, detect=True):
        """detect=False: pictures only, for a model that sees them itself; nothing loads torch."""
        with self.state:
            self._stop()
            self.source, self.error, self.phone_url = source, "", ""
            self.stopping = threading.Event()
            self.thread = threading.Thread(target=self._loop, args=(source, self.stopping, detect), daemon=True)
            self.thread.start()

    def stop(self):
        with self.state:
            self._stop()

    def _stop(self):
        self.stopping.set()
        if self.thread:
            self.thread.join(15)
        self.thread, self.image, self.picture, self.detections = None, None, None, []

    def _open(self, source):
        if source != "iphone":
            if source.isdigit():
                import cv2

                capture = cv2.VideoCapture(int(source), cv2.CAP_DSHOW)
                if not capture.isOpened():
                    raise RuntimeError(f"Cannot open camera {source}")

                def read():
                    ok, frame = capture.read()
                    return frame if ok else None

                return read, capture.release
            return self._module().open_source(source), lambda: None
        if self.phone is None:
            if str(ROOT) not in sys.path:
                sys.path.insert(0, str(ROOT))
            from phone_camera import PhoneCamera

            self.phone = PhoneCamera()
        self.phone_url = self.phone.url
        self.phone.frame = None
        return self.phone.read, lambda: None

    def _loop(self, source, stopping, detect):
        release = lambda: None
        try:
            module = self._module() if detect else None
            read, release = self._open(source)
            last = 0.0
            while not stopping.is_set():
                frame = read()
                if frame is None:
                    if source == "iphone":
                        continue  # waiting for the phone to connect
                    raise RuntimeError("The source stopped sending images")
                self.image = frame
                if not detect:
                    stopping.wait(1 / 20)
                    continue
                if time.monotonic() - last >= DETECT_EVERY:
                    self.detections = self.detect(frame)
                    last = time.monotonic()
                    if source == "iphone":
                        self.phone.publish(frame.shape, [
                            (x1, y1, x2, y2, f"{label} {score:.2f}", module.color_for(label))
                            for x1, y1, x2, y2, score, label in self.detections], [])
                self.picture = self._draw(frame, self.detections)
                stopping.wait(1 / 20)
        except (Exception, SystemExit) as error:
            self.error = f"{type(error).__name__}: {error}"
            log.exception("Camera stopped")
        finally:
            release()
            self.image = self.picture = None

    def _draw(self, frame, detections):
        module = self._module()
        cv2 = module.cv2
        k = min(1920 / frame.shape[1], 1.0)  # sharp enough for full screen
        out = cv2.resize(frame, None, fx=k, fy=k) if k < 1 else frame.copy()
        for x1, y1, x2, y2, score, label in detections:
            color = module.color_for(label)
            cv2.rectangle(out, (int(x1 * k), int(y1 * k)), (int(x2 * k), int(y2 * k)), color, 2)
            module.put_text(out, f"{label} {score:.2f}", (int(x1 * k), max(int(y1 * k) - 6, 14)), color)
        return cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, 75])[1].tobytes()

    def frame(self):
        return self.image

    def jpeg(self):
        return self.picture

    def status(self):
        return {"running": self.running, "source": self.source, "error": self.error,
                "phone_url": self.phone_url if self.running else "",
                "labels": dict(Counter(d[5] for d in self.detections)) if self.running else {}}

    def qr(self):
        if not self.phone_url:
            return None
        module = self._module()
        return module.cv2.imencode(".png", module.qr_image(self.phone_url))[1].tobytes()


def serve(pipe, home, module):
    """Main function of the vision process."""
    sys.stdout = sys.stderr = open(os.path.join(home, "vision.log"), "w", encoding="utf-8", buffering=1)
    logging.basicConfig(stream=sys.stderr, level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    eyes, sending = Eyes(module), threading.Lock()

    def answer(number, method, settings, args):
        try:
            eyes.settings = settings
            reply = (number, True, getattr(eyes, method)(*args))
        except (Exception, SystemExit) as error:
            log.exception("%s failed", method)
            # Plain types only: unpickling a torch error would load torch in the main process
            kind = ValueError if isinstance(error, ValueError) else RuntimeError
            reply = (number, False, kind(str(error)))
        with sending:
            try:
                pipe.send(reply)
            except OSError:
                pass  # the app is gone

    while True:
        try:
            request = pipe.recv()
        except (EOFError, OSError):
            break
        threading.Thread(target=answer, args=request, daemon=True).start()
    eyes.stop()


class Worker:
    """The app's side of the vision process."""

    def __init__(self, home, module="detector"):
        self.home, self.module = str(home), module
        self.lock = threading.Lock()
        self.process = self.pipe = None
        self.waiting, self.numbers, self.error = {}, itertools.count(), ""

    @property
    def alive(self):
        return bool(self.process and self.process.is_alive())

    def _start(self):
        context = multiprocessing.get_context("spawn")
        self.pipe, child = context.Pipe()
        self.process = context.Process(target=serve, args=(child, self.home, self.module), daemon=True)
        self.process.start()
        child.close()
        self.waiting, self.error = {}, ""
        threading.Thread(target=self._receive, args=(self.pipe, self.waiting), daemon=True).start()

    def _receive(self, pipe, waiting):
        while True:
            try:
                number, ok, value = pipe.recv()
            except (EOFError, OSError):
                break
            slot = waiting.pop(number, None)
            if slot:
                slot[1:] = [ok, value]
                slot[0].set()
        with self.lock:
            if self.pipe is pipe:  # nobody closed it: it died by itself
                self.error = "The vision process stopped unexpectedly (see vision.log)"
                self.pipe = None
            for slot in list(waiting.values()):
                slot[1:] = [False, RuntimeError(self.error or "Vision was turned off")]
                slot[0].set()
            waiting.clear()

    def call(self, method, settings, *args, start=True):
        """start=False: only ask a process that is already running, else None."""
        with self.lock:
            if not (self.pipe and self.alive):
                if not start:
                    return None
                self._start()
            number, slot = next(self.numbers), [threading.Event(), False, None]
            self.waiting[number] = slot
            try:
                self.pipe.send((number, method, dict(settings), args))
            except OSError:
                self.waiting.pop(number, None)
                raise RuntimeError("The vision process stopped unexpectedly (see vision.log)")
        slot[0].wait()
        if not slot[1]:
            raise slot[2]
        return slot[2]

    def close(self, idle_only=False):
        """idle_only: leave it alone if another request is still being answered."""
        with self.lock:
            if idle_only and self.waiting:
                return
            process, pipe, self.process, self.pipe = self.process, self.pipe, None, None
        if pipe:
            pipe.close()  # the process stops the camera and leaves
        if process:
            process.join(10)
            if process.is_alive():
                process.kill()
                process.join(5)
