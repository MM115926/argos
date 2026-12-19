"""Microphone and speaker through winmm, which ships with Windows: no package and any device format."""
import ctypes
import os
import queue
import threading
import time
from ctypes import wintypes

import numpy as np

RATE = 16000  # what the speech models listen to
BLOCK = 512  # samples handed over at a time: 32 ms, the window of the voice detector
DEFAULT = 0xFFFFFFFF  # WAVE_MAPPER: the device chosen in Windows
OPEN = 6  # seconds the speaker stays open after a sentence
_EVENT = 0x50000
_DONE = 1


class _Format(ctypes.Structure):
    _fields_ = [("tag", wintypes.WORD), ("channels", wintypes.WORD), ("rate", wintypes.DWORD),
                ("bytes", wintypes.DWORD), ("align", wintypes.WORD), ("bits", wintypes.WORD), ("size", wintypes.WORD)]


class _Header(ctypes.Structure):
    _fields_ = [("data", ctypes.c_void_p), ("length", wintypes.DWORD), ("recorded", wintypes.DWORD),
                ("user", ctypes.c_void_p), ("flags", wintypes.DWORD), ("loops", wintypes.DWORD),
                ("next", ctypes.c_void_p), ("reserved", ctypes.c_void_p)]


class _InCaps(ctypes.Structure):
    _fields_ = [("maker", wintypes.WORD), ("product", wintypes.WORD), ("version", wintypes.UINT),
                ("name", wintypes.WCHAR * 32), ("formats", wintypes.DWORD), ("channels", wintypes.WORD),
                ("reserved", wintypes.WORD)]


class _OutCaps(ctypes.Structure):
    _fields_ = _InCaps._fields_ + [("support", wintypes.DWORD)]


def _winmm():
    if os.name != "nt":
        raise OSError("Voice is only supported on Windows")
    return ctypes.WinDLL("winmm")


def _check(code, what):
    if code:
        reason = {2: "that device does not exist", 4: "another program is using it", 6: "no device is connected",
                  32: "it does not accept the sound format"}.get(code, f"error {code}")
        raise OSError(f"{what}: {reason}")


def devices(kind):
    """Names of the microphones ("in") or speakers ("out")."""
    winmm, side = _winmm(), "waveIn" if kind == "in" else "waveOut"
    found = []
    for number in range(getattr(winmm, side + "GetNumDevs")()):
        caps = _InCaps() if kind == "in" else _OutCaps()
        ok = getattr(winmm, side + "GetDevCapsW")(ctypes.c_size_t(number), ctypes.byref(caps), ctypes.sizeof(caps))
        found.append(caps.name if not ok else "")
    return found


def _number(kind, name):
    """Device numbers change when something is plugged in; the name does not."""
    names = devices(kind)
    return names.index(name) if name and name in names else DEFAULT


class _Stream:
    """An open device with its ring of buffers."""

    def __init__(self, kind, name, rate, samples, count):
        self.winmm, self.side, self.handle = _winmm(), "waveIn" if kind == "in" else "waveOut", ctypes.c_void_p()
        self.kernel = ctypes.WinDLL("kernel32")
        self.kernel.CreateEventW.restype = ctypes.c_void_p
        self.event = ctypes.c_void_p(self.kernel.CreateEventW(None, False, False, None))
        shape = _Format(1, 1, rate, rate * 2, 2, 16, 0)
        code = getattr(self.winmm, self.side + "Open")(
            ctypes.byref(self.handle), ctypes.c_uint(_number(kind, name)), ctypes.byref(shape), self.event, None,
            ctypes.c_ulong(_EVENT))
        if code:
            self.kernel.CloseHandle(self.event)
        _check(code, "The microphone cannot be opened" if kind == "in" else "The speaker cannot be opened")
        self.memory = [(ctypes.c_int16 * samples)() for _ in range(count)]
        self.headers = [_Header(ctypes.addressof(m), samples * 2) for m in self.memory]
        for header in self.headers:
            self.do("PrepareHeader", header)

    def do(self, name, header=None):
        function = getattr(self.winmm, self.side + name)
        return function(self.handle, ctypes.byref(header), ctypes.sizeof(header)) if header else function(self.handle)

    def wait(self, milliseconds):
        self.kernel.WaitForSingleObject(self.event, milliseconds)

    def close(self):
        self.do("Reset")
        for header in self.headers:
            self.do("UnprepareHeader", header)
        self.do("Close")
        self.kernel.CloseHandle(self.event)


class Microphone:
    """Calls heard(samples) for every block, from its own thread, until closed."""

    def __init__(self, name, heard, failed):
        self.stopping = threading.Event()
        self.stream = _Stream("in", name, RATE, BLOCK, 16)  # half a second of slack
        self.thread = threading.Thread(target=self._run, args=(heard, failed), daemon=True)
        self.thread.start()

    def _run(self, heard, failed):
        stream = self.stream
        try:
            for header in stream.headers:
                _check(stream.do("AddBuffer", header), "The microphone cannot be used")
            _check(stream.do("Start"), "The microphone cannot be used")
            at, silent = 0, 0
            while not self.stopping.is_set():
                header = stream.headers[at]
                if not header.flags & _DONE:
                    stream.wait(200)
                    silent += 1
                    if silent > 25 and not header.flags & _DONE:
                        raise OSError("The microphone stopped sending sound")
                    continue
                silent = 0
                block = np.frombuffer(stream.memory[at], np.int16, header.recorded // 2).astype(np.float32) / 32768
                _check(stream.do("AddBuffer", header), "The microphone was disconnected")
                at = (at + 1) % len(stream.headers)
                if len(block) == BLOCK:
                    heard(block)
        except OSError as error:
            failed(str(error))
        finally:
            stream.close()

    def close(self):
        self.stopping.set()
        if threading.current_thread() is not self.thread:
            self.thread.join(3)


class Speaker:
    """Plays what is put in, in order. The device is open only while there is something to play."""

    def __init__(self, level, failed, echo=None):
        self.level, self.failed = level, failed  # level(0 to 1) follows what is sounding
        self.echo, self.until = echo, 0.0  # told what sounds and when, to take it out of the microphone
        self.name, self.queue, self.turn = "", queue.Queue(), 0
        threading.Thread(target=self._run, daemon=True).start()

    def play(self, samples, rate, done=None, copy=None):
        """copy: the same sound at RATE, for the echo."""
        self.queue.put((self.turn, np.asarray(samples, np.float32), rate, done, copy))

    def mark(self, done):
        """done() is called when everything before it has sounded."""
        self.queue.put((self.turn, None, 0, done, None))

    def stop(self):
        self.turn += 1
        self.until = 0.0
        if self.echo:
            self.echo.stop()

    def _run(self):
        while True:
            item = self.queue.get()
            if item[1] is None:
                self._finish(item)
                continue
            try:
                self._session(item)
            except OSError as error:
                self.failed(str(error))

    def _finish(self, item):
        if item[3] and item[0] == self.turn:
            item[3]()

    def _session(self, item):
        rate = item[2]
        size = rate // 25  # 40 ms: a stop is heard at once
        stream = _Stream("out", self.name, rate, size, 5)
        waiting, at = [], 0  # what each buffer in the device carries: (header, level, turn, done)

        def collect(wait):
            while waiting and (waiting[0][0].flags & _DONE or wait):
                header, loud, turn, done = waiting[0]
                while not header.flags & _DONE:
                    if turn != self.turn:
                        stream.do("Reset")
                    stream.wait(20)
                waiting.pop(0)
                if turn == self.turn:
                    self.level(loud)
                    if done:
                        done()
                if not wait or len(waiting) < len(stream.headers):
                    break

        try:
            while item:
                turn, samples, item_rate, done, copy = item
                if samples is None:
                    while waiting:
                        collect(True)
                    self._finish(item)
                elif item_rate != rate:
                    while waiting:
                        collect(True)
                    stream.close()
                    stream = None
                    return self._session(item)
                else:
                    for start in range(0, max(len(samples), 1), size):
                        if turn != self.turn:
                            break
                        while len(waiting) == len(stream.headers):
                            collect(True)
                        piece = np.zeros(size, np.float32)
                        part = samples[start:start + size]
                        piece[:len(part)] = part
                        loud = float(np.sqrt(np.mean(piece ** 2)))
                        data = (np.clip(piece, -1, 1) * 32767).astype(np.int16)
                        ctypes.memmove(stream.memory[at], data.ctypes.data, data.nbytes)
                        header = stream.headers[at]
                        header.flags &= ~_DONE
                        _check(stream.do("Write", header), "The speaker cannot be used")
                        # Right after the previous piece, unless the device had run out of sound
                        begins = self.until if waiting and self.until else time.monotonic()
                        self.until = begins + size / rate
                        if self.echo and copy is not None:
                            place = start // size * (RATE // 25)
                            self.echo.play(copy[place:place + RATE // 25], begins)
                        last = start + size >= len(samples)
                        waiting.append((header, loud, turn, done if last else None))
                        at = (at + 1) % len(stream.headers)
                # Keep the device open between sentences: reopening it changes the delay the echo has
                idle = time.monotonic() + OPEN
                while True:
                    try:
                        item = self.queue.get(timeout=0.02)
                        break
                    except queue.Empty:
                        collect(False)
                        if waiting and waiting[0][2] != self.turn:
                            stream.do("Reset")
                        if time.monotonic() > idle and not waiting:
                            item = None
                            break
            self.level(0.0)
        finally:
            if stream:
                stream.close()
