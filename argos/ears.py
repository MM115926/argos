"""The process that listens and speaks: voice detector, recognizer and speech, all on the processor.

Apart from the app for the same reason as eyes.py: ending it gives the memory back, and the models never
make the interface wait. Nothing it hears leaves this computer and no sound is written to disk."""
import collections
import logging
import multiprocessing
import os
import queue
import re
import sys
import threading
import time
from pathlib import Path

import numpy as np

from . import aloud, own_voice
from .echo import Echo, resample
from .phrases import Phrases
from .sound import BLOCK, RATE, Microphone, Speaker

log = logging.getLogger("argos")
# Threads to recognize and to speak. They wait for each other with the processor at full: six of them recognized 2 s of
# sound 0.1 s sooner than one, for thirty times the work
HEARS, SAYS = 1, 2
BEFORE = 14  # blocks kept from before the detector noticed the voice (0.45 s): it misses the first sound
PARTIAL = 0.4  # seconds of speech between two looks at an unfinished sentence
SPACED = 0.1  # in a long one, this part of its length: every look reads all of it again
NAMED = 5, 4  # words or seconds after which a sentence without the name is not for Argos
SHORT, NORMAL, LONG = 0.3, 0.7, 1.2  # silence that ends a command, a finished sentence and one left hanging
LONGEST = 30  # seconds of one sentence
QUIET = 0.05  # a voice weaker than this is amplified for the recognizer
REMAINS = 0.35  # weaker than this part of the echo, it is echo
HURRY = 1.35  # how much faster it goes when what it tells has already happened
FASTEST = 2.0  # with the speed the user chose
VOICE_SAMPLES = 4  # sentences that make a voice print


def finished(phrases, text):
    """Seconds of silence after which this sentence is over."""
    rest = phrases.called(text)
    text = text if rest is None else rest
    found = phrases.match(text)
    if found:
        return NORMAL if found[1] else SHORT  # a name may have more words coming
    return NORMAL if text.rstrip().endswith((".", "?", "!")) else LONG


class Listener:
    """Turns blocks of sound into sentences. emit(kind, ...) tells what is happening; decode(samples) gives
    the text. With wait=True everything is decoded on the spot, for tests."""

    def __init__(self, voiced, decode, phrases, emit, wait=False):
        self.voiced, self.decode, self.phrases, self.emit = voiced, decode, phrases, emit
        self.before = collections.deque(maxlen=BEFORE)
        self.blocks, self.number = [], 0
        self.speaking = self.held = False
        self.attentive = True  # whatever is said matters; if not, only what begins with the name
        self.last_voice = 0  # blocks up to the last one with voice
        self.asked = 0  # blocks when the last partial was asked for
        self.known = (0, "")  # blocks covered by the latest text, and the text
        self.lock = threading.Lock()
        self.wait, self.jobs = wait, queue.Queue()
        if not wait:
            threading.Thread(target=self._work, daemon=True).start()

    def forget(self):
        """Whatever was being said does not count any more."""
        with self.lock:
            self.speaking = self.held = False
            self.blocks = []
            self.before.clear()

    def hold(self, on):
        """The talk button: everything until it is released is one sentence, pauses included."""
        with self.lock:
            if on and not self.held:
                if not self.speaking:
                    self._begin()
                self.held = True
            elif not on and self.held:
                self.held = False
                if self.last_voice:
                    self._end(True)
                else:
                    self._reset()
                    self.emit("heard", "", 0.0, None)

    def _begin(self):
        self.number += 1
        self.blocks, self.before = list(self.before), collections.deque(maxlen=BEFORE)
        self.speaking, self.last_voice, self.asked, self.known = True, 0, len(self.blocks), (0, "")
        self.emit("speech", True)

    def _reset(self):
        self.speaking, self.blocks = False, []
        self.emit("speech", False)

    def feed(self, block, remains=False):
        """remains: what is left of Argos' own voice after cancelling it, not somebody talking."""
        voice = self.voiced(block) and not remains
        with self.lock:
            if not self.speaking:
                self.before.append(block)
                if not voice:
                    return
                self._begin()
                self.last_voice = len(self.blocks)
                return
            self.blocks.append(block)
            count = len(self.blocks)
            if voice:
                self.last_voice = count
            seconds = BLOCK / RATE
            silence = (count - self.last_voice) * seconds
            fresh = self.last_voice > self.asked
            due = (count - self.asked) * seconds >= max(PARTIAL, count * seconds * SPACED)
            if fresh and (due or not voice) and self._matters(count * seconds):
                self.asked = count
                self._job("partial", count)
            if self.held:
                if count * seconds > LONGEST * 4:
                    self.held = False
                    self._end(True)
                return
            covered, text = self.known
            patience = finished(self.phrases, text) if covered >= self.last_voice else LONG
            if silence >= patience or count * seconds > LONGEST:
                self._end(False)

    def _matters(self, seconds):
        """Whether to go on reading an unfinished sentence. Music, a film or people talking would otherwise keep the
        recognizer working all the time."""
        text = self.known[1]
        return (self.attentive or self.held or len(text.split()) < NAMED[0] and seconds < NAMED[1]
                or self.phrases.called(text) is not None)

    def _end(self, held):
        covered, text = self.known
        self._job("final", len(self.blocks), text if covered >= self.last_voice else None, held)
        self._reset()

    def _job(self, kind, count, text=None, held=False):
        job = (kind, self.number, count, self.blocks[:count], text, held, time.monotonic())
        if self.wait:
            self._do(job, locked=True)
        else:
            self.jobs.put(job)

    def _work(self):
        while True:
            job = self.jobs.get()
            # A newer look at the same sentence makes an older one useless
            while job[0] == "partial" and not self.jobs.empty():
                job = self.jobs.get()
            try:
                self._do(job)
            except Exception as error:
                log.exception("Recognizer failed")
                self.emit("error", f"The recognizer failed: {error}")

    def _do(self, job, locked=False):
        kind, number, count, blocks, text, held, asked = job
        samples = np.concatenate(blocks)
        if text is None:
            text = self.decode(samples).strip()
        if kind == "final":
            self.emit("heard", text, round(time.monotonic() - asked, 3), samples, held)
            return
        if not locked:
            self.lock.acquire()
        try:
            if number == self.number and self.speaking and count > self.known[0]:
                self.known = (count, text)
        finally:
            if not locked:
                self.lock.release()
        self.emit("partial", text)


class Ears:
    """Runs inside the voice process. send(event, ...) reaches the app."""

    def __init__(self, folder, home, send):
        self.folder, self.home, self.send = Path(folder), Path(home), send
        self.phrases = Phrases(home)
        self.settings, self.microphone, self.listener = {}, None, None
        self.line = None  # the call it is taking part in
        self.decoding, self.making = threading.Lock(), threading.Lock()  # a call and the user share the models
        self.recognizer = self.voice = self.prints = self.aloud = None
        self.timbre, self.preparing = None, threading.Lock()  # what gives it the user's own voice
        self.profile, self.samples = None, None  # the user's voice print, and the one being made
        self.meter, self.metered = 0.0, 0.0
        self.said, self.turn = queue.Queue(), 0
        self.sounds, self.late, self.dropped = {}, set(), set()  # by the number of the sentence
        self.echo = Echo()
        self.speaker = Speaker(lambda level: self.send("level", "argos", level), lambda e: self.send("error", e),
                               self.echo)
        threading.Thread(target=self._speak, daemon=True).start()

    # -- models ---------------------------------------------------------
    def load(self):
        import sherpa_onnx as sherpa

        began = time.monotonic()
        self.detector = self.new_detector()
        folder = self.folder / "parakeet-ultra"
        self.recognizer = sherpa.OfflineRecognizer.from_transducer(
            encoder=str(folder / "encoder.int8.onnx"), decoder=str(folder / "decoder.int8.onnx"),
            joiner=str(folder / "joiner.int8.onnx"), tokens=str(folder / "tokens.txt"),
            model_type="nemo_transducer", num_threads=HEARS)
        self.decode(np.zeros(RATE, np.float32))  # the first use is slower
        self.listener = Listener(lambda block: self.detector.is_speech(block), self.decode, self.phrases, self._heard)
        self.send("ready", round(time.monotonic() - began, 1))

    def new_detector(self):
        """It remembers what it has just heard: each sound needs its own."""
        import sherpa_onnx as sherpa

        config = sherpa.VadModelConfig()
        config.sample_rate = RATE
        config.silero_vad.model = str(self.folder / "silero_vad.onnx")
        config.silero_vad.min_silence_duration = config.silero_vad.min_speech_duration = 0.1
        return sherpa.VadModel.create(config)

    def decode(self, samples):
        return self.decode_all([samples])[0]

    def decode_all(self, cuts):
        streams = []
        for samples in cuts:
            peak = float(np.abs(samples).max()) if len(samples) else 0.0
            if 0.001 < peak < QUIET * 4:
                samples = samples * (QUIET * 10 / peak)
            stream = self.recognizer.create_stream()
            stream.accept_waveform(RATE, samples)
            streams.append(stream)
        with self.decoding:
            self.recognizer.decode_streams(streams)
        return [stream.result.text for stream in streams]

    def certain(self, samples, text):
        """The recognizer sometimes loses the last zero of a number (20 becomes 2) depending on where the sound
        is cut. With figures in the sentence, five readings vote."""
        if not any(c.isdigit() for c in text):
            return text
        cuts = [np.concatenate([np.zeros(RATE // 10, np.float32), samples]),
                np.concatenate([np.zeros(RATE * 3 // 10, np.float32), samples]), samples[RATE // 20:], samples[RATE // 5:]]
        readings = [text, *self.decode_all(cuts)]
        figures = [tuple(re.findall(r"\d+", reading)) for reading in readings]
        return readings[figures.index(collections.Counter(figures).most_common(1)[0][0])]

    def _tts(self):
        if self.voice is None:
            import sherpa_onnx as sherpa

            folder = self.folder / "supertonic3"
            files = {"duration_predictor": "duration_predictor.int8.onnx", "text_encoder": "text_encoder.int8.onnx",
                     "vector_estimator": "vector_estimator.int8.onnx", "vocoder": "vocoder.int8.onnx",
                     "tts_json": "tts.json", "unicode_indexer": "unicode_indexer.bin", "voice_style": "voice.bin"}
            model = sherpa.OfflineTtsModelConfig(
                supertonic=sherpa.OfflineTtsSupertonicModelConfig(**{k: str(folder / v) for k, v in files.items()}),
                num_threads=SAYS)
            self.voice = sherpa.OfflineTts(sherpa.OfflineTtsConfig(model=model))
        return self.voice

    def _own(self):
        """What changes the timbre, or None: calls go on with the usual voice."""
        with self.preparing:
            if self.timbre is None and own_voice.exists(self.home, self.folder):
                try:
                    timbre = own_voice.Timbre(self.home, self.folder)
                    timbre.change(np.random.default_rng(0).normal(size=RATE).astype(np.float32) * 0.05, RATE, 1.0)  # the first use is slower
                    self.timbre = timbre
                except Exception as error:
                    self.timbre = False
                    log.exception("The user's own voice cannot be used")
                    self.send("error", f"Your own voice cannot be used: {error}")
            return self.timbre or None

    # -- listening -------------------------------------------------------
    def configure(self, settings, profile):
        changed = settings.get("microphone") != self.settings.get("microphone")
        self.settings, self.profile = settings, profile
        words = aloud.table(self.phrases, settings.get("language") or "en")
        self.aloud = None if words is None else aloud.Aloud(words)
        self.speaker.name = settings.get("speaker", "")
        if settings.get("call_voice") == "mine":
            threading.Thread(target=self._own, daemon=True).start()  # the first sentence of a call will not wait for it
        if changed and self.microphone:
            self.listen(False)
            self.listen(True)

    def listen(self, on):
        if on and not self.microphone:
            self.microphone = Microphone(self.settings.get("microphone", ""), self._block, self._lost)
        elif not on and self.microphone:
            microphone, self.microphone = self.microphone, None
            microphone.close()
        self.send("microphone", bool(self.microphone))

    def _lost(self, reason):
        self.microphone = None
        self.send("error", reason)
        self.send("microphone", False)

    def _block(self, block):
        block, echo = self.echo.clean(block)
        loud = float(np.sqrt(np.mean(block ** 2)))
        self.meter = max(self.meter, loud)
        now = time.monotonic()
        if now - self.metered >= 0.06:
            self.send("level", "user", self.meter)
            self.meter, self.metered = 0.0, now
        self.listener.feed(block, loud < REMAINS * echo)

    def hold(self, on):
        if self.listener:
            self.listener.hold(on)

    def attend(self, on):
        if self.listener:
            self.listener.attentive = on

    def _heard(self, kind, *values):
        if kind == "partial":
            values = (self.phrases.correct(values[0]),)
        if kind != "heard":
            return self.send(kind, *values)
        text, seconds, samples, held = values if len(values) == 4 else (values[0], 0.0, None, True)
        if samples is not None:
            text = self.certain(samples, text)
        same = None
        if samples is not None and text and (self.profile or self.samples is not None):
            mark = self._print(samples)
            if self.samples is not None:
                return self._enroll(mark)
            same = float(np.dot(mark, np.asarray(self.profile)))
        self.send("heard", self.phrases.correct(text), seconds, same, held)

    # -- whose voice it is --------------------------------------------------
    def _print(self, samples):
        if self.prints is None:
            import sherpa_onnx as sherpa

            self.prints = sherpa.SpeakerEmbeddingExtractor(sherpa.SpeakerEmbeddingExtractorConfig(
                model=str(self.folder / "campplus_zh_en.onnx"), num_threads=2))
        stream = self.prints.create_stream()
        stream.accept_waveform(RATE, samples)
        stream.input_finished()
        mark = np.asarray(self.prints.compute(stream), np.float32)
        return mark / max(float(np.linalg.norm(mark)), 1e-6)

    def enroll(self, on=True):
        self.samples = [] if on else None

    def _enroll(self, mark):
        self.samples.append(mark)
        if len(self.samples) < VOICE_SAMPLES:
            return self.send("enrolling", len(self.samples), VOICE_SAMPLES)
        mean = np.mean(self.samples, axis=0)
        self.samples = None
        self.send("enrolled", (mean / np.linalg.norm(mean)).tolist())

    # -- a call -----------------------------------------------------------
    def dial(self, pid, device, there=None, aloud=None):
        from .line import Line

        if not self.line:
            self.line = Line(self)
        self.line.open(pid, device, there, aloud)

    def tune(self, pid, device, there=None, aloud=None):
        if self.line and self.line.hearing:
            self.line.tune(pid, device, there, aloud)

    def bridge(self):
        if self.line and self.line.hearing:
            self.line.bridge(self.settings.get("microphone", ""))

    def hang(self):
        if self.line:
            self.line.close()

    def call_say(self, number, text):
        if self.line:
            self.line.say(number, text)

    def call_hush(self):
        if self.line:
            self.line.hush()

    # -- speaking --------------------------------------------------------
    def say(self, number, text):
        self.said.put((self.turn, number, text))

    def _words(self, text):
        try:
            return self.aloud.say(text) if self.aloud else text
        except (LookupError, TypeError, ValueError, AttributeError, re.error) as error:  # the table is the user's
            log.warning("The figures are said as they are written: %r", error)
            return text

    def skip(self, numbers):
        """Sentences that have not started and no longer matter."""
        self.dropped.update(numbers)
        for number in numbers:
            if number in self.sounds:
                self.sounds[number].skip = True

    def hurry(self, number):
        """What it is telling has already happened: the rest of the sentence goes faster."""
        self.late.add(number)
        if number in self.sounds:
            self.sounds[number].pace = self._hurried()

    def _hurried(self):
        return max(min(HURRY, FASTEST / float(self.settings.get("speed", 1.0))), 1.0)

    def _ended(self, number):
        self.sounds.pop(number, None)
        self.late.discard(number)
        if number in self.dropped:
            self.dropped.discard(number)
        else:
            self.send("said", number)

    def hush(self):
        self.turn += 1
        self.sounds, self.late, self.dropped = {}, set(), set()
        self.speaker.stop()

    def make(self, text, speed, wanted, own=False):
        """(samples, rate, the words said) of a sentence, or None if wanted() stops being true meanwhile.
        own: with the user's voice, if there is one."""
        import sherpa_onnx as sherpa

        how = sherpa.GenerationConfig()
        how.sid, how.num_steps, how.speed = int(self.settings.get("voice", 0)), 5, speed
        how.extra = {"lang": self.settings.get("language") or "en"}
        words = self._words(text)
        with self.making:
            timbre = self._own() if own else None
            if timbre:
                how.sid, how.num_steps, how.speed = own_voice.SPEAKER, own_voice.STEPS, 1.0
            sound = self._tts().generate(words, how, lambda samples, progress: int(wanted()))
        if wanted():
            samples, rate, volume = np.asarray(sound.samples, np.float32), sound.sample_rate, float(self.settings.get("volume", 1.0))
            if timbre and len(samples):
                samples, rate, volume = timbre.change(samples, rate, own_voice.PACE * speed), RATE, min(volume, 1.0)
            return samples * volume, rate, words

    def _speak(self):
        while True:
            turn, number, text = self.said.get()
            if turn != self.turn:
                continue
            if number in self.dropped:
                self.dropped.discard(number)
                continue
            try:
                hurried = self._hurried() if number in self.late else 1.0
                made = self.make(text, float(self.settings.get("speed", 1.0)) * hurried,
                                 lambda: turn == self.turn and number not in self.dropped)
                if not made:
                    self.dropped.discard(number)
                    continue
                samples, rate, words = made
                self.send("saying", number, text if words == text else f"{text} {words}")  # its echo may come back either way
                playing = self.speaker.play(samples, rate, resample(samples, rate),
                                            lambda n=number: self.send("sounding", n))
                self.sounds[number] = playing
                if number in self.late and hurried == 1.0:  # it became late while it was being made
                    playing.pace = self._hurried()
                playing.skip = number in self.dropped
                self.speaker.mark(lambda n=number: self._ended(n))
            except Exception as error:
                log.exception("Speech failed")
                self.send("error", f"Speech failed: {error}")
                self.send("said", number)

    def close(self):
        self.hang()
        if self.microphone:
            self.microphone.close()


def serve(pipe, folder, home):
    """Main function of the voice process."""
    sys.stdout = sys.stderr = open(os.path.join(home, "voice.log"), "w", encoding="utf-8", buffering=1)
    logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    sending = threading.Lock()

    def send(*event):
        with sending:
            try:
                pipe.send(event)
            except OSError:
                pass  # the app is gone

    ears = Ears(folder, home, send)
    while True:
        try:
            method, *args = pipe.recv()
        except (EOFError, OSError):
            break
        try:
            getattr(ears, method)(*args)
        except Exception as error:
            log.exception("%s failed", method)
            send("error", str(error) or type(error).__name__)
    ears.close()


class Worker:
    """The app's side of the voice process: call() sends an order, on_event receives what happens."""

    def __init__(self, folder, home, on_event):
        self.folder, self.home, self.on_event = str(folder), str(home), on_event
        self.lock = threading.Lock()
        self.process = self.pipe = None

    @property
    def alive(self):
        return bool(self.process and self.process.is_alive())

    def start(self):
        with self.lock:
            if self.pipe and self.alive:
                return
            context = multiprocessing.get_context("spawn")
            self.pipe, child = context.Pipe()
            self.process = context.Process(target=serve, args=(child, self.folder, self.home), daemon=True)
            self.process.start()
            child.close()
            threading.Thread(target=self._receive, args=(self.pipe,), daemon=True).start()

    def _receive(self, pipe):
        while True:
            try:
                event = pipe.recv()
            except (EOFError, OSError):
                break
            try:
                self.on_event(*event)
            except Exception:
                log.exception("Voice event %s failed", event[0])
        with self.lock:
            lost = self.pipe is pipe
            if lost:
                self.pipe = None
        if lost:
            self.on_event("gone")

    def call(self, method, *args):
        with self.lock:
            if self.pipe:
                try:
                    self.pipe.send((method, *args))
                except OSError:
                    pass  # _receive reports it

    def close(self):
        with self.lock:
            process, pipe, self.process, self.pipe = self.process, self.pipe, None, None
        if pipe:
            pipe.close()
        if process:
            process.join(5)
            if process.is_alive():
                process.kill()
                process.join(3)
