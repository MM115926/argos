"""The sound of a call, inside the voice process: hears what one program plays and speaks into the device that
program takes as its microphone. The user's own microphone and speaker have nothing to do with it."""
import logging
import queue
import threading
from concurrent.futures import ThreadPoolExecutor

from . import own_voice, sound
from .appsound import AppSound, DeviceSound

BEHIND = 12  # blocks waiting to be passed on: more would be heard too late

log = logging.getLogger("argos")


class Line:
    def __init__(self, ears):
        from .ears import Listener  # it needs this module

        self.ears, self.hearing, self.turn = ears, None, 0
        detector = ears.new_detector()
        self.listener = Listener(detector.is_speech, ears.decode, ears.phrases, self._heard)
        self.speaker = sound.Speaker(lambda level: None, lambda reason: self._tell("error", reason))
        # What the caller says and what Argos answers, also for the user when the program sounds in a silent speaker
        self.passed, self.copied = (sound.Speaker(lambda level: None, lambda reason: self._deaf(reason)) for _ in range(2))
        self.passing, self.own = False, None  # own: the microphone of the user, once Argos leaves the call to them
        self.said = queue.Queue()
        threading.Thread(target=self._speak, daemon=True).start()

    def _tell(self, kind, *values):
        self.ears.send("call_" + kind, *values)

    def open(self, pid, device, there=None, aloud=None):
        """there: the identifier of the speaker where the program sounds, if it cannot be heard by itself. aloud: the
        speaker of the user, to hear the call there; None if they already do."""
        self.close()
        self.listener.forget()
        self._listen(pid, device, there, aloud)
        self._tell("open")

    def tune(self, pid, device, there=None, aloud=None):
        """The program turned out to use other devices."""
        hearing, self.hearing = self.hearing, None
        if hearing:
            hearing.close()
        self._listen(pid, device, there, aloud)

    def _listen(self, pid, device, there, aloud):
        if device not in sound.devices("out"):  # any other would let the user hear it and the caller nothing
            raise ValueError(f"The device for calls is missing: {device}")
        self.speaker.name = device
        self.passing = aloud is not None
        self.passed.name = self.copied.name = aloud or ""
        self.hearing = DeviceSound(there, self._block, self._lost) if there else AppSound(pid, self._block, self._lost)

    def _block(self, block):
        self._pass(self.passed, self.passing, block)
        if not self.own:
            self.listener.feed(block)

    @staticmethod
    def _pass(speaker, on, block):
        if on and speaker.queue.qsize() < BEHIND:
            speaker.play(block, sound.RATE)

    def _deaf(self, reason):
        if self.passing:  # the call goes on without the user hearing it
            self.passing = False
            log.warning("The call cannot be heard in the speaker of the user: %s", reason)

    def bridge(self, microphone):
        """Argos leaves the call and the program stays connected to the cable: the user speaks through it."""
        self.hush()
        self.own = sound.Microphone(microphone, lambda block: self._pass(self.speaker, True, block),
                                    lambda reason: log.warning("Your microphone does not reach the call: %s", reason))

    def close(self):
        self.hush()
        own, self.own = self.own, None
        if own:
            own.close()
        self.passing = False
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
        self.copied.stop()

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
                        if self.passing:
                            self.copied.play(made[0], made[1])
                        begins = None
                    else:
                        self.speaker.mark(lambda n=number: self._tell("said", n))
            except Exception as error:  # without this thread the caller would hear nothing more
                log.exception("Speech failed in a call")
                self._tell("error", f"Speech failed: {error}")
                self._tell("said", number)
