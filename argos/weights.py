"""Detector and OCR weights: where each one is published, with its size and SHA-256."""
from . import local
from .config import ROOT

FOLDER = ROOT / "weights"
FILES = {
    "rfdetr-medium.pth": (404992918, "749ff6071828aaffac63e204c4f4135ed3d6cdae4d702e086c360edc3b5768c8",
        "https://storage.googleapis.com/rfdetr/medium_coco/checkpoint_best_regular.pth"),
    "rfdetr-nano.pth": (366287238, "d8d6b9ee57d4d0ed2b1f305163624712a0532cb7bce0c747317984fc5457440d",
        "https://storage.googleapis.com/rfdetr/nano_coco/checkpoint_best_regular.pth"),
    "face_detection_yunet_2023mar.onnx": (232589, "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
        "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx"),
    "yolo26n.pt": (5544453, "9b09cc8bf347f0fc8a5f7657480587f25db09b34bf33b0652110fb03a8ad4fef",
        "https://github.com/ultralytics/assets/releases/download/v8.4.0/yolo26n.pt"),
    "yolo26m.pt": (44255705, "401cea9ab23ad19246ff7744859816bc599f350e93c9dd30367b6f0a0745d0b7",
        "https://github.com/ultralytics/assets/releases/download/v8.4.0/yolo26m.pt"),
    "yolo26x.pt": (118667365, "9fdd44a31c504547ffb81d2c6d9e6dac3493c8eaa8b0398d3f43bae6c7003e92",
        "https://github.com/ultralytics/assets/releases/download/v8.4.0/yolo26x.pt"),
    "yolo11m.pt": (40684120, "d5ffc1a674953a08e11a8d21e022781b1b23a19b730afc309290bd9fb5305b95",
        "https://github.com/ultralytics/assets/releases/download/v8.4.0/yolo11m.pt"),
    "rtdetr-l.pt": (66511432, "6de60b10d4bc566f00cda0f5b4d64afe4b66d48dc9695d2171effb7859d8e73f",
        "https://github.com/ultralytics/assets/releases/download/v8.4.0/rtdetr-l.pt"),
    "yoloe-26s-seg.pt": (31072171, "48f24206bc8680d60cbbfa296b0140da849669b9515058b72f5a945142df0654",
        "https://github.com/ultralytics/assets/releases/download/v8.4.0/yoloe-26s-seg.pt"),
    "mobileclip2_b.ts": (253794476, "35d7f213e4d75f38514e4656ad3cb91158bd33e3805d8ac349f23b186f66982f",
        "https://github.com/ultralytics/assets/releases/download/v8.4.0/mobileclip2_b.ts"),
    "ocr/PP-OCRv6_det_small.pth": (10248727, "fbdc74c97ea7b770ab22cbdc1bba01a52bdf1975efcf3442057356d622b05d54",
        "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/torch/PP-OCRv6/det/PP-OCRv6_det_small.pth"),
    "ocr/PP-OCRv6_rec_small.pth": (21326017, "0107b2ad694ccc9b1db7cf9ed3ffbc93d1795d9e08d9cf823127243a87bce516",
        "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/torch/PP-OCRv6/rec/PP-OCRv6_rec_small.pth"),
    "ocr/dict.txt": (74947, "b5f2bfe2bdd9448429e3e82b51c789775d9b42f2403d082b00662eb77e401c5d",
        "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/paddle/PP-OCRv6/rec/PP-OCRv6_rec_small/ppocrv6_dict.txt"),
}


def download():
    """One downloader for every file; those already present are skipped."""
    files = {name: (size, sha) for name, (size, sha, _) in FILES.items()}
    return local.ModelDownload(FOLDER, files, {name: url for name, (_, _, url) in FILES.items()})
