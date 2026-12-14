"""Real-time object detection viewer with local models."""
import argparse
import contextlib
import os
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import tls_bootstrap

tls_bootstrap.install()  # some antivirus software intercepts HTTPS; must run before any networking library
# Without this the compute threads busy-wait and saturate the CPU; must run before importing torch
os.environ["OMP_WAIT_POLICY"] = "PASSIVE"

import cv2
import numpy as np
import torch

# Inference runs on the GPU: more threads only burn CPU
torch.set_num_threads(2)
cv2.setNumThreads(2)

ROOT = Path(__file__).resolve().parent
WEIGHTS = ROOT / "weights"
CAPTURES = ROOT / "captures"
WINDOW = "Detector"
OCR_INTERVAL = 0.5  # seconds between reads; reading every frame would tank the FPS
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}

# Order defines keys 1..9
MODELS = {
    "yolo26n": ("yolo", "yolo26n.pt"),
    "yolo26m": ("yolo", "yolo26m.pt"),
    "yolo26x": ("yolo", "yolo26x.pt"),
    "yolo11m": ("yolo", "yolo11m.pt"),
    "rtdetr-l": ("rtdetr", "rtdetr-l.pt"),
    "rfdetr-nano": ("rfdetr", "RFDETRNano"),
    "rfdetr-medium": ("rfdetr", "RFDETRMedium"),
    "yoloe": ("yoloe", "yoloe-26s-seg.pt"),
    "face": ("face", "face_detection_yunet_2023mar.onnx"),
}


class Detector:
    """Always returns a list of (x1, y1, x2, y2, confidence, label)."""

    def __init__(self, name, classes):
        self.name = name
        self.kind, source = MODELS[name]
        self.device = 0 if torch.cuda.is_available() else "cpu"
        WEIGHTS.mkdir(exist_ok=True)

        if self.kind == "face":
            self.model = cv2.FaceDetectorYN.create(str(WEIGHTS / source), "", (640, 640))
        elif self.kind == "rfdetr":
            import rfdetr

            cls = getattr(rfdetr, source)
            self.model = cls(pretrain_weights=str(WEIGHTS / f"{name}.pth"))
        else:
            from ultralytics import RTDETR, YOLO, YOLOE

            cls = {"yolo": YOLO, "rtdetr": RTDETR, "yoloe": YOLOE}[self.kind]
            self.model = cls(str(WEIGHTS / source))
            if self.kind == "yoloe":
                with contextlib.chdir(WEIGHTS):  # the text encoder is looked up in the cwd
                    self.model.set_classes(classes, self.model.get_text_pe(classes))

    def __call__(self, frame, conf):
        if self.kind == "face":
            # 640 px is enough for faces and barely uses CPU. The canvas is always the same size
            # because OpenCV 5 fails when the input size changes (when the phone is rotated)
            k = 640 / max(frame.shape[:2])
            small = np.zeros((640, 640, 3), np.uint8)
            resized = cv2.resize(frame, None, fx=k, fy=k)[:640, :640]
            small[: resized.shape[0], : resized.shape[1]] = resized
            self.model.setScoreThreshold(conf)
            faces = self.model.detect(small)[1]
            return [
                (x / k, y / k, (x + w) / k, (y + h) / k, score, "face")
                for x, y, w, h, score in ([] if faces is None else faces[:, [0, 1, 2, 3, 14]].tolist())
            ]

        if self.kind == "rfdetr":
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            found = self.model.predict(rgb, threshold=conf)
            names = found.data["class_name"]
            return [
                (*box, score, str(label))
                for box, score, label in zip(found.xyxy, found.confidence, names)
            ]

        result = self.model.predict(frame, conf=conf, device=self.device, verbose=False)[0]
        return [
            (*box, score, result.names[int(c)])
            for box, score, c in zip(
                result.boxes.xyxy.tolist(),
                result.boxes.conf.tolist(),
                result.boxes.cls.tolist(),
            )
        ]


class TextReader:
    """OCR (PP-OCRv6 on PyTorch). Returns a list of (corners, text, confidence)."""

    def __init__(self):
        from rapidocr import EngineType, RapidOCR

        folder = WEIGHTS / "ocr"
        self.engine = RapidOCR(params={
            "Global.use_cls": False,  # the camera delivers upright text
            "Global.log_level": "warning",
            "EngineConfig.torch.use_cuda": torch.cuda.is_available(),
            "Det.engine_type": EngineType.TORCH,
            "Det.model_path": str(folder / "PP-OCRv6_det_small.pth"),
            "Rec.engine_type": EngineType.TORCH,
            "Rec.model_path": str(folder / "PP-OCRv6_rec_small.pth"),
            "Rec.rec_keys_path": str(folder / "dict.txt"),
        })

    def __call__(self, frame):
        found = self.engine(frame)
        if found.boxes is None or found.txts is None:
            return []
        return list(zip(found.boxes, found.txts, found.scores))


def color_for(label):
    hue = sum(label.encode()) * 37 % 180
    pixel = np.uint8([[[hue, 200, 255]]])
    return tuple(int(v) for v in cv2.cvtColor(pixel, cv2.COLOR_HSV2BGR)[0, 0])


def put_text(img, text, org, color=(255, 255, 255), scale=0.55):
    # Solid background: in OpenCV 5 thickness changes text width, so an outline does not line up
    font = cv2.FONT_HERSHEY_SIMPLEX
    (w, h), base = cv2.getTextSize(text, font, scale, 1)
    x, y = org
    cv2.rectangle(img, (x - 2, y - h - 3), (x + w + 2, y + base), (0, 0, 0), -1)
    cv2.putText(img, text, org, font, scale, color, 1, cv2.LINE_AA)


def fit(frame, size):
    """Fit the frame into size=(width, height) with black bars; returns image, scale and margin."""
    width, height = size
    h, w = frame.shape[:2]
    k = min(width / w, height / h)
    new_w, new_h = max(int(w * k), 1), max(int(h * k), 1)
    x, y = (width - new_w) // 2, (height - new_h) // 2
    out = np.zeros((height, width, 3), np.uint8)
    out[y : y + new_h, x : x + new_w] = cv2.resize(frame, (new_w, new_h))
    return out, k, (x, y)


def render(frame, detector, conf, size=None, texts=None, faces=None):
    start = time.perf_counter()
    detections = detector(frame, conf)
    ms = (time.perf_counter() - start) * 1000
    detections = detections + (faces or [])

    # Labels are drawn at final size: if the window stretches them they blur
    out, k, (dx, dy) = fit(frame, size or (frame.shape[1], frame.shape[0]))
    ui = max(out.shape[0] / 720, 0.6)
    for x1, y1, x2, y2, score, label in detections:
        color = color_for(label)
        p1 = (int(x1 * k) + dx, int(y1 * k) + dy)
        p2 = (int(x2 * k) + dx, int(y2 * k) + dy)
        cv2.rectangle(out, p1, p2, color, max(round(2 * ui), 1))
        put_text(out, f"{label} {score:.2f}", (p1[0], max(p1[1] - int(6 * ui), int(14 * ui))),
                 color, 0.55 * ui)

    for corners, text, _ in texts or []:
        points = (np.asarray(corners) * k + (dx, dy)).astype(np.int32)
        cv2.polylines(out, [points], True, (0, 255, 255), max(round(ui), 1))
        x, y = points[:, 0].min(), points[:, 1].max()
        put_text(out, text, (int(x), int(y + 18 * ui)), (0, 255, 255), 0.6 * ui)

    ocr = "" if texts is None else f"  OCR: {len(texts)}"
    put_text(out, f"{detector.name}  {ms:.1f} ms  conf>={conf:.2f}{ocr}",
             (int(10 * ui), int(24 * ui)), scale=0.7 * ui)
    for i, (label, n) in enumerate(Counter(d[5] for d in detections).most_common(10)):
        put_text(out, f"{n} x {label}", (int(10 * ui), int((50 + i * 22) * ui)),
                 color_for(label), 0.55 * ui)
    return out, ms, detections


def window_size():
    _, _, width, height = cv2.getWindowImageRect(WINDOW)
    return (width, height) if width > 1 and height > 1 else (1280, 720)


def grid(frame, detectors, conf, texts=None, faces=None):
    width, height = window_size()
    if len(detectors) == 1:
        out, _, found = render(frame, detectors[0], conf, (width, height), texts, faces)
        return out, found
    cell = (width // 2, height // 2)
    results = [render(frame, d, conf, cell, texts, faces) for d in detectors]
    cells = [out for out, _, _ in results]
    cells += [np.zeros_like(cells[0])] * (len(cells) % 2)
    # The phone only gets the detections of the first model in the grid
    return np.vstack([np.hstack(cells[i : i + 2]) for i in range(0, len(cells), 2)]), results[0][2]


def latest_frames(cap, timeout=10):
    """Read a network stream in a thread and always hand out the latest frame."""
    newest = [None]
    arrived = threading.Event()

    def pump():
        ok = True
        while ok:
            ok, frame = cap.read()
            newest[0] = frame if ok else None
            arrived.set()

    threading.Thread(target=pump, daemon=True).start()

    def read():
        if not arrived.wait(timeout):
            return None
        arrived.clear()
        return newest[0]

    return read


def open_source(source):
    """Return a function that yields the next frame (or None at the end)."""
    if Path(source).suffix.lower() in IMAGE_EXT:
        image = cv2.imdecode(np.fromfile(source, np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raise SystemExit(f"Cannot read the image: {source}")
        return lambda: image

    if source.isdigit():
        cap = cv2.VideoCapture(int(source), cv2.CAP_DSHOW)
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))  # without this 1080p is slow
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1920)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 1080)
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    else:
        cap = cv2.VideoCapture(source)
    if not cap.isOpened():
        raise SystemExit(f"Cannot open the source: {source}")
    if "://" in source:
        # Without this frames queue up and the picture lags more and more
        return latest_frames(cap)

    def read():
        ok, frame = cap.read()
        return frame if ok else None

    return read


def bench(names, source, conf, classes):
    """Load every model, measure latency on one frame and save what it sees."""
    frame = open_source(source)()
    if frame is None:
        raise SystemExit("The source delivers no image")
    CAPTURES.mkdir(exist_ok=True)
    for name in names:
        try:
            detector = Detector(name, classes)
            for _ in range(5):  # warm-up: the first inference is not representative
                detector(frame, conf)
            times = [render(frame, detector, conf)[1] for _ in range(20)]
            out, _, detections = render(frame, detector, conf)
            cv2.imwrite(str(CAPTURES / f"bench_{name}.jpg"), out)
            seen = dict(Counter(d[5] for d in detections))
            print(f"{name:15s} {np.median(times):7.1f} ms  {seen}")
        except Exception as error:
            print(f"{name:15s} FAILED: {type(error).__name__}: {error}")


def with_progress(text, work, picture=None):
    """Run work() in a thread while the window stays alive and shows progress."""
    result, errors = [], []

    def run():
        try:
            result.append(work())
        except BaseException as error:
            errors.append(error)

    thread = threading.Thread(target=run, daemon=True)
    print(text)
    start = time.perf_counter()
    thread.start()
    while thread.is_alive():
        elapsed = time.perf_counter() - start
        canvas = np.zeros((720, 1280, 3), np.uint8)
        if picture is not None:
            canvas[20 : 20 + picture.shape[0], 640 - picture.shape[1] // 2 :][:, : picture.shape[1]] = picture
        label = f"{text}  {elapsed:.0f} s"
        width = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.9, 1)[0][0]
        put_text(canvas, label, ((1280 - width) // 2, 330 if picture is None else 440), scale=0.9)
        x, y = 340 + int(elapsed * 400) % 480, 370 if picture is None else 470
        cv2.rectangle(canvas, (340, y), (940, y + 20), (80, 80, 80), 1)
        cv2.rectangle(canvas, (x, y), (x + 120, y + 20), (0, 200, 0), -1)
        cv2.imshow(WINDOW, canvas)
        if cv2.waitKey(30) & 0xFF in (ord("q"), 27) or closed():
            raise SystemExit
    if errors:
        raise errors[0]
    return result[0]


def qr_image(text, size=360):
    code = cv2.QRCodeEncoder_create().encode(text)
    code = cv2.copyMakeBorder(code, 4, 4, 4, 4, cv2.BORDER_CONSTANT, value=255)
    code = cv2.resize(code, (size, size), interpolation=cv2.INTER_NEAREST)
    return cv2.cvtColor(code, cv2.COLOR_GRAY2BGR)


def open_phone():
    from phone_camera import PhoneCamera

    phone = PhoneCamera()
    print(f"On the iPhone (same Wi-Fi) open: {phone.url}")
    with_progress(f"Scan with the iPhone or open {phone.url}", phone.wait, qr_image(phone.url))
    return phone


def closed():
    return cv2.getWindowProperty(WINDOW, cv2.WND_PROP_VISIBLE) < 1


def view(names, source, conf, classes, max_fps):
    loaded = {}

    def load(name):
        detector = Detector(name, classes)
        detector(np.zeros((720, 1280, 3), np.uint8), 0.5)  # the first inference is very slow
        return detector

    def get(name):
        if name not in loaded:
            loaded[name] = with_progress(f"Loading {name}...", lambda: load(name))
        return loaded[name]

    keys = list(MODELS)
    cv2.namedWindow(WINDOW, cv2.WINDOW_NORMAL | cv2.WINDOW_FREERATIO)
    cv2.resizeWindow(WINDOW, 1280, 720)
    active = [get(n) for n in names]
    phone = None
    if source == "iphone":
        phone = open_phone()
        read = phone.read
    else:
        read = with_progress("Opening the camera...", lambda: open_source(source))
    frame, paused = None, False
    reader, ocr_on, texts, job, last_read = None, False, [], None, 0.0
    worker = ThreadPoolExecutor(max_workers=1)
    face_model, faces_on, faces, face_job = None, False, [], None
    face_worker = ThreadPoolExecutor(max_workers=1)  # separate: OCR must not slow down faces
    print("1-9 model | c compare 4 | o OCR | f faces | +/- confidence | space pause | s screenshot | q quit")

    while True:
        tick = time.perf_counter()
        if not paused or frame is None:
            new = read()
            if new is None:
                print("The source stopped sending images")
                break
            frame = new
        if job and job.done():
            texts, job = job.result(), None
        if ocr_on and job is None and tick - last_read >= OCR_INTERVAL:
            job, last_read = worker.submit(reader, frame.copy()), tick
        if face_job and face_job.done():
            faces, face_job = face_job.result(), None
        # With the "face" model active they already show; running it again would duplicate them
        overlay = faces_on and all(d.kind != "face" for d in active)
        if overlay and face_job is None:
            face_job = face_worker.submit(face_model, frame.copy(), conf)
        shown, found = grid(frame, active, conf, texts if ocr_on else None, faces if overlay else None)
        if phone:
            boxes = [(x1, y1, x2, y2, f"{label} {score:.2f}", color_for(label))
                     for x1, y1, x2, y2, score, label in found]
            phone.publish(frame.shape, boxes, [(c, t) for c, t, _ in texts] if ocr_on else [])
        cv2.imshow(WINDOW, shown)

        spare = 1 / max_fps - (time.perf_counter() - tick)  # without a limit the GPU runs at 100 %
        key = cv2.waitKey(max(1, int(spare * 1000))) & 0xFF
        if key in (ord("q"), 27) or closed():
            break
        if ord("1") <= key < ord("1") + len(keys):
            active = [get(keys[key - ord("1")])]
        elif key == ord("c"):
            compare = ["yolo26n", "yolo26x", "rfdetr-medium", "rtdetr-l"]
            active = [get(n) for n in compare] if len(active) == 1 else active[:1]
        elif key in (ord("o"), ord("O")):
            if reader is None:
                reader = with_progress("Loading OCR...", TextReader)
            ocr_on, texts = not ocr_on, []
            print(f"OCR {'on' if ocr_on else 'off'}")
        elif key in (ord("f"), ord("F")):
            face_model = get("face")
            faces_on, faces = not faces_on, []
            print(f"Faces {'on' if faces_on else 'off'}")
        elif key in (ord("+"), ord("=")):
            conf = min(conf + 0.05, 0.95)
        elif key == ord("-"):
            conf = max(conf - 0.05, 0.05)
        elif key == ord(" "):
            paused = not paused
        elif key == ord("s"):
            CAPTURES.mkdir(exist_ok=True)
            path = CAPTURES / f"{time.strftime('%Y%m%d_%H%M%S')}.jpg"
            cv2.imwrite(str(path), shown)
            print(f"Saved {path}")
    worker.shutdown(cancel_futures=True)
    face_worker.shutdown(cancel_futures=True)
    cv2.destroyAllWindows()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", nargs="+", choices=MODELS, default=["rfdetr-medium"],
                        help="one or several (several = grid)")
    parser.add_argument("--source", default="0", help="camera index, video, image, URL or 'iphone'")
    parser.add_argument("--conf", type=float, default=0.4)
    parser.add_argument("--fps", type=float, default=30, help="FPS cap so the machine is not saturated")
    parser.add_argument("--classes", default="person,glasses,phone,keyboard,headphones",
                        help="yoloe only: what to look for, comma separated")
    parser.add_argument("--bench", action="store_true",
                        help="try every model on one frame and exit")
    args = parser.parse_args()
    classes = [c.strip() for c in args.classes.split(",") if c.strip()]

    if args.bench:
        bench(list(MODELS), args.source, args.conf, classes)
    else:
        view(args.model, args.source, args.conf, classes, args.fps)


if __name__ == "__main__":
    main()
