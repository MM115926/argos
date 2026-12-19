"""The speech models: where each one is published, with its size and SHA-256."""
import importlib.util
import shutil
import tarfile
from pathlib import Path

from . import local

SOURCE = "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
FILES = {
    # Parakeet TDT 0.6B Ultra: 25 languages, about 0.15 s per sentence on the processor
    "parakeet-ultra.tar.bz2": (487134290, "d216b71d7f628b3f2f2a20ee7ead39ff0b075984959eb4bf6ddf8dc8da737c09",
                               "asr-models/sherpa-onnx-nemo-parakeet-tdt-0.6b-ultra-int8.tar.bz2"),
    # Supertonic 3: 31 languages, ten voices
    "supertonic3.tar.bz2": (128774318, "82fa96f91c4ef8abaae3a14a3f4153facf88bed821d1f7331cec2700f432c427",
                            "tts-models/sherpa-onnx-supertonic-3-tts-int8-2026-05-11.tar.bz2"),
    "silero_vad.onnx": (643854, "9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6",
                        "asr-models/silero_vad.onnx"),
    "campplus_zh_en.onnx": (28281165, "53cab20ba8f2eb2f6e2d89ecc18e88ef3222169b61b4419cbc13666744a4574b",
                            "speaker-recongition-models/3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx"),
}
PACKED = ".tar.bz2"


def folder(home):
    """A folder shared by several programs when the user has one, else Argos' own."""
    shared = Path.home() / "models" / "speech"
    return shared if shared.is_dir() else Path(home) / "speech"


def installed():
    return importlib.util.find_spec("sherpa_onnx") is not None


class Download(local.ModelDownload):
    """Fetches the files like any other model, then unpacks them."""

    def __init__(self, home):
        super().__init__(folder(home), {name: (size, digest) for name, (size, digest, _) in FILES.items()},
                         {name: SOURCE + path for name, (_, _, path) in FILES.items()})

    def ready(self, name):
        return (self.folder / name.removesuffix(PACKED)).exists()

    def missing(self):
        return [name for name in self.files if not self.ready(name)]

    def _fetch(self, name):
        if not (self.folder / name).is_file():
            super()._fetch(name)
        if name.endswith(PACKED) and (self.folder / name).is_file():
            self.stage = "unpacking"
            self._unpack(self.folder / name)

    def _unpack(self, archive):
        """Whole or not at all: the final name appears when everything is out."""
        partial = self.folder / (archive.name.removesuffix(PACKED) + ".unpacking")
        shutil.rmtree(partial, ignore_errors=True)
        partial.mkdir()
        with tarfile.open(archive, "r:bz2") as packed:
            packed.extractall(partial, filter="data")  # refuses paths that leave the folder
        inside = list(partial.iterdir())
        source = inside[0] if len(inside) == 1 and inside[0].is_dir() else partial
        source.rename(self.folder / archive.name.removesuffix(PACKED))
        shutil.rmtree(partial, ignore_errors=True)
        archive.unlink()

    def status(self):
        status = super().status()
        for file in status.get("files", []):
            if self.ready(file["name"]):
                status["done"] += file["size"] - file["done"]
                file["done"], file["state"] = file["size"], "done"
        return status
