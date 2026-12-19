"""Takes Argos' own voice out of what the microphone hears, so it can be interrupted through speakers.

An adaptive filter learns how the room and the devices change what was played and subtracts it. Two copies:
one keeps learning, the other does the work and only takes the new one when it cancels better, so the
user talking over it does not spoil what was learned. The delay of a sound device is not constant, so it
is measured all the time and the filter always sees the sound at the same distance."""
import threading
import time

import numpy as np

from .sound import BLOCK, RATE

PARTS = 14  # blocks of memory: sound that arrives up to 0.45 s after being played
KEEP = RATE * 4  # samples of what was played lately
STEP = 1.0  # how fast it learns
WINDOW = RATE * 6 // 10  # samples compared to find the delay
EVERY = 4  # blocks between two measures of it
MARGIN = RATE // 100  # the echo is kept this far after the sound: the filter cannot look ahead
SURE = 9  # how much the best delay has to stand out
SLOW, BETTER = 0.9, 0.7  # how long and how much the new copy has to be better
MUTED = 16  # blocks silenced at most while the first delay is being found


class Echo:
    def __init__(self, clock=time.monotonic):
        self.clock, self.lock = clock, threading.Lock()
        self.played, self.until, self.at = np.zeros(KEEP, np.float32), 0, None
        shape = (PARTS, BLOCK + 1)
        self.learning, self.working = np.zeros(shape, np.complex64), np.zeros(shape, np.complex64)
        self.spectra = np.zeros(shape, np.complex64)
        self.power, self.last = np.zeros(BLOCK + 1, np.float32), np.zeros(BLOCK, np.float32)
        self.errors = [1e-6, 1e-6]  # lately, of each copy
        self.heard = np.zeros(WINDOW, np.float32)
        self.shift, self.seen, self.blocks, self.lost = None, None, 0, 0
        self.fresh = True  # it has just started to speak: the delay may be another one

    def play(self, samples, when):
        """samples at 16 kHz that start to sound at `when`."""
        start = int(when * RATE)
        with self.lock:
            if self.until < start < self.until + KEEP:
                self._store(self.until, np.zeros(start - self.until, np.float32))
            elif start > self.until:
                self.played[:] = 0
            elif self.until - start < RATE // 20:
                start = self.until  # the same stretch of sound: no gap and no overlap
            self._store(start, samples)
            self.until = start + len(samples)

    def _store(self, start, samples):
        self.played[np.arange(start, start + len(samples)) % KEEP] = samples

    def stop(self):
        """What had not sounded yet never will."""
        now = int(self.clock() * RATE)
        with self.lock:
            if self.until > now:
                self._store(now, np.zeros(self.until - now, np.float32))
                self.until = now

    def _reference(self):
        now = int(self.clock() * RATE) - BLOCK
        # The blocks come at uneven times but the sound in them is continuous
        self.at = now if self.at is None or abs(now - self.at - BLOCK) > RATE // 8 else self.at + BLOCK
        with self.lock:
            if self.at > self.until + PARTS * BLOCK:
                return None
            return self._take(self.at - (self.shift or 0), BLOCK)

    def _take(self, start, count):
        block = self.played[np.arange(start, start + count) % KEEP].copy()
        block[max(min(self.until - start, count), 0):] = 0
        return block

    def _align(self):
        """Find how late the sound arrives and move the reference there."""
        self.blocks += 1
        if self.blocks % EVERY:
            return
        with self.lock:
            played = self._take(self.at + BLOCK - WINDOW, WINDOW)
        if np.mean(played[-WINDOW // 2:] ** 2) < 1e-5 or np.mean(self.heard ** 2) < 1e-7:
            return
        size = 1 << (2 * WINDOW - 1).bit_length()
        cross = np.fft.rfft(self.heard, size) * np.conj(np.fft.rfft(played, size))
        likeness = np.abs(np.fft.irfft(cross / (np.abs(cross) + 1e-9), size)[:RATE * 4 // 10])
        best = int(likeness.argmax())
        if likeness[best] < SURE * likeness.mean():
            return
        shift = best - MARGIN
        if self.shift is not None:
            now = self.shift + MARGIN
            known = likeness[max(now - 2, 0):now + 3].max() if 0 <= now < len(likeness) else 0.0
            if abs(shift - self.shift) < 3 or likeness[best] < 2 * known:
                self.seen, self.fresh = None, False
                return
            if not self.fresh and (self.seen is None or abs(shift - self.seen) > 2):
                self.seen = shift  # it has to be found twice: a word of the user can look like a delay
                return
        self.shift, self.seen, self.fresh = shift, None, False
        with self.lock:
            past = self._take(self.at - shift - PARTS * BLOCK, (PARTS + 1) * BLOCK)
        for part in range(PARTS):
            end = len(past) - part * BLOCK
            self.spectra[part] = np.fft.rfft(past[end - 2 * BLOCK:end])
        self.last = past[-BLOCK:]

    def clean(self, heard):
        """The block without the echo, and how loud the echo in it was."""
        self.heard = np.concatenate([self.heard[BLOCK:], heard])
        played = self._reference()
        if played is None:
            self.last, self.lost, self.fresh = np.zeros(BLOCK, np.float32), 0, True
            return heard, 0.0
        self.spectra = np.roll(self.spectra, 1, 0)
        self.spectra[0] = np.fft.rfft(np.concatenate([self.last, played]))
        self.last = played
        power = (np.abs(self.spectra) ** 2).sum(0)
        self.power = np.maximum(power, 0.7 * self.power)
        out, estimate = [], None
        for number, copy in enumerate((self.learning, self.working)):
            guess = np.fft.irfft((copy * self.spectra).sum(0))[BLOCK:].astype(np.float32)
            left = heard - guess
            self.errors[number] = SLOW * self.errors[number] + (1 - SLOW) * float(np.mean(left ** 2))
            out.append(left)
            estimate = guess
        energy = float(np.mean(heard ** 2))
        if float(power.sum()) > 1e-3:
            error = np.fft.rfft(np.concatenate([np.zeros(BLOCK, np.float32), out[0]]))
            change = np.fft.irfft(np.conj(self.spectra) * error / (self.power + 0.3), axis=1)
            change[:, BLOCK:] = 0
            self.learning = (self.learning + STEP * np.fft.rfft(change, axis=1)).astype(np.complex64)
            if self.errors[0] < BETTER * self.errors[1]:
                self.working, self.errors[1] = self.learning.copy(), self.errors[0]
            elif self.errors[0] > 2 * self.errors[1]:
                self.learning, self.errors[0] = self.working.copy(), self.errors[1]
        self._align()
        if self.fresh and self.lost < MUTED:  # it would take its own first words for the user's
            self.lost += 1
            return np.zeros(BLOCK, np.float32), float(np.sqrt(energy))
        clean = out[1] if float(np.mean(out[1] ** 2)) < energy else heard
        return clean, float(np.sqrt(np.mean(estimate ** 2)))


def resample(samples, rate):
    """The same sound at the rate the microphone uses."""
    count = round(len(samples) * RATE / rate)
    spectrum = np.fft.rfft(samples)[:count // 2 + 1]
    return (np.fft.irfft(spectrum, count) * (count / max(len(samples), 1))).astype(np.float32) if count else samples[:0]
