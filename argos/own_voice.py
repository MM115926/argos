"""The user's own voice, for calls: the engine says the sentence with one of its voices, so that it sounds natural,
and then its timbre is changed for that of my-voice.wav, a recording in the data folder.

The method is kNN-VC: every instant of the sentence is replaced by the most similar ones of the recording."""
import importlib.util
import os
import re
import wave

import numpy as np

from .echo import resample
from .sound import RATE

NAME, MODELS = "my-voice.wav", "timbre"
SPEAKER, STEPS = 8, 5  # the voice of the engine that is changed, and the care it is made with
THREADS = min(8, os.cpu_count() or 4)  # unlike the engine, these models gain from more
PACE = 1.1  # faster than the usual voice. Asking the engine for it would make it skip words
NEAREST, SHARP = 8, 40  # instants of the recording for each one of the sentence, and how much the best one counts
PART = 20 * RATE  # of the recording, looked at at once: the whole of a long one would not fit in memory


def exists(home, folder):
    return (home / NAME).is_file() and all((folder / MODELS / name).is_file() for name in ("features.onnx", "vocoder.onnx")) \
        and importlib.util.find_spec("onnxruntime") is not None


def read(path):
    """A WAV of 16 bits as one channel at RATE."""
    try:
        with wave.open(str(path), "rb") as file:
            if file.getsampwidth() != 2:
                raise ValueError(f"{path.name} has to be a WAV of 16 bits")
            samples = np.frombuffer(file.readframes(file.getnframes()), "<i2").reshape(-1, file.getnchannels())
            rate = file.getframerate()
    except (wave.Error, EOFError) as error:
        raise ValueError(f"{path.name} is not a WAV: {error}") from None
    samples = resample(samples.mean(1).astype(np.float32) / 32768, rate)
    if len(samples) < 5 * RATE:
        raise ValueError(f"{path.name} is too short: half a minute is enough")
    return samples


def pieces(text, first=15, least=25):
    """Long sentences are cut at their pauses: the first part, which may be shorter, sounds while the next one is made."""
    out = [""]
    for part in re.split(r"(?<=[,;:.!?…])\s+", text):
        if len(out[-1]) >= (first if len(out) == 1 else least) and len(part) >= least // 2:
            out.append(part)
        else:
            out[-1] = f"{out[-1]} {part}".strip()
    return out


def _unit(x):
    return x / np.maximum(np.linalg.norm(x, axis=1, keepdims=True), 1e-9)


class Timbre:
    def __init__(self, home, folder):
        import onnxruntime

        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = THREADS
        self.look, self.speak = (onnxruntime.InferenceSession(str(folder / MODELS / name), options, providers=["CPUExecutionProvider"])
                                 for name in ("features.onnx", "vocoder.onnx"))
        self.recording = self._recording(home / NAME)
        self.compared = _unit(self.recording)

    def _features(self, samples):
        samples = samples * (0.05 / max(float(np.sqrt(np.mean(samples ** 2))), 1e-6))
        return self.look.run(None, {"sound": samples[None].astype(np.float32)})[0][0]

    def _recording(self, path):
        """Looked at once: it takes seconds."""
        kept = path.with_suffix(".npy")
        if not kept.is_file() or kept.stat().st_mtime < path.stat().st_mtime:
            partial = kept.with_suffix(".partial.npy")
            samples = read(path)
            np.save(partial, np.concatenate([self._features(samples[a:a + PART]) for a in range(0, len(samples) - RATE, PART)]))
            os.replace(partial, kept)
        return np.load(kept, allow_pickle=False)

    def change(self, samples, rate, faster):
        """The same sentence with the timbre of the recording, at RATE."""
        features = self._features(resample(samples, rate))
        alike = _unit(features) @ self.compared.T
        near = np.argpartition(-alike, NEAREST, axis=1)[:, :NEAREST]
        weight = np.exp(SHARP * (np.take_along_axis(alike, near, 1) - alike.max(1, keepdims=True)))
        features = (self.recording[near] * (weight / weight.sum(1, keepdims=True))[..., None]).sum(1)
        count = max(round(len(features) / faster), 1)  # here every sound is already there: it only gets shorter
        at = np.clip((np.arange(count) + 0.5) * len(features) / count - 0.5, 0, len(features) - 1)
        first, rest = at.astype(int), (at % 1)[:, None]
        features = features[first] * (1 - rest) + features[np.minimum(first + 1, len(features) - 1)] * rest
        sound = self.speak.run(None, {"features": features[None].astype(np.float32)})[0].ravel()
        loud = sound[np.abs(sound) > 0.01]
        if len(loud):
            sound *= min(0.12 / float(np.sqrt(np.mean(loud ** 2))), 0.9 / float(np.abs(sound).max()))
        return sound
