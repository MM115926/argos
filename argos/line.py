"""The sound of a call, inside the voice process: hears what one program plays and speaks into the device that
program takes as its microphone. The user's own microphone and speaker have nothing to do with it."""
import logging
import queue
import threading
from concurrent.futures import ThreadPoolExecutor

from . import own_voice, sound
from .appsound import AppSound

log = logging.getLogger("argos")


class Line:
    def __init__(self, ears):
        from .ears import Listener  # it needs this module

        self.ears, self.hearing, self.turn = ears, None, 0
        detector = ears.new_detector()
        self.listener = Listener(detector.is_speech, ears.decode, ears.phrases, self._heard)
        self.speaker = sound.Speaker(lambda level: None, lambda reason: self._tell("error", reason))
        self.said = queue.Queue()
        threading.Thread(target=self._speak, daemon=True).start()

    def _tell(self, kind, *values):
        self.ears.send("call_" + kind, *values)

    def open(self, pid, device, cable=None):
        """cable: the microphone where the caller is heard, for a program that cannot be heard by itself."""
        self.close()
        if device not in sound.devices("out"):  # any other would let the user hear it and the caller nothing
            raise ValueError(f"The device for calls is missing: {device}")
        self.listener.forget()
        self.speaker.name = device
        self.hearing = sound.Microphone(cable, self.listener.feed, self._lost) if cable else \
            AppSound(pid, self.listener.feed, self._lost)
        self._tell("open")

    def close(self):
        self.hush()
        hearing, self.hearing = self.hearing, None
        if hearing:
            hearing.close()

    def _lost(self, reason):
        self.hearing = None
        self._tell("lost", reason)

    def _heard(self, kind, *values):
        if not self.hearing:
            return
        if kind == "partial":
            self._tell("partial", self.ears.phrases.correct(values[0]))
        elif kind == "heard":
            self._tell("heard", self.ears.phrases.correct(values[0]))
        elif kind == "error":
            self._tell("error", values[0])

    # -- speaking -------------------------------------------------------------
    def say(self, number, text):
        self.said.put((self.turn, number, text))

    def hush(self):
        self.turn += 1
        self.speaker.stop()

    def _speak(self):
        while True:
            turn, number, text = self.said.get()
            if turn != self.turn:
                continue
            try:
                own, begins = self.ears.settings.get("call_voice") == "mine", lambda n=number: self._tell("sounding", n)
                speed = float(self.ears.settings.get("speed", 1.0))
                with ThreadPoolExecutor(2) as makers:  # the engine says a part while the timbre of the one before is changed
                    for made in makers.map(lambda piece: self.ears.make(piece, speed, lambda: turn == self.turn, own),
                                           own_voice.pieces(text) if own else [text]):  # it takes longer to make
                        if not made:
                            break
                        self.speaker.play(made[0], made[1], None, begins)
                        begins = None
                    else:
                        self.speaker.mark(lambda n=number: self._tell("said", n))
            except Exception as error:  # without this thread the caller would hear nothing more
                log.exception("Speech failed in a call")
                self._tell("error", f"Speech failed: {error}")
                self._tell("said", number)
