"""The sound of other programs, from the audio interfaces that ship with Windows (WASAPI): which ones are
sounding, which ones use the microphone, and what a single one plays.

Taking the sound of one program needs no virtual device, changes nothing in it and leaves out everything
else that sounds, the voice of Argos included."""
import ctypes
import threading
import time
import uuid
from ctypes import wintypes

import numpy as np

from .sound import BLOCK, RATE, _Format
from .uia import _Com, _Guid, com

_ALL = 23  # CLSCTX_ALL
_LOOPBACK, _BY_EVENT, _CONVERT = 0x20000, 0x40000, 0x80000000 | 0x08000000
_SILENT = 2
_QUIET = 0.1  # seconds without a packet: the program has nothing open and the silence is made here


def _guid(text):
    return _Guid.from_buffer_copy(uuid.UUID(text).bytes_le)


_ENUMERATOR, _DEVICES = _guid("BCDE0395-E52F-467C-8E3D-C4579291692E"), _guid("A95664D2-9614-4F35-A746-DE8DB63617E6")
_SESSIONS, _SESSION = _guid("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F"), _guid("BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D")
_METER, _CLIENT = _guid("C02216F6-8C67-4B5B-9D00-D008E73E0064"), _guid("1CB9AD4C-DBFA-4C32-B178-C2F568A703B2")
_NAME = (ctypes.c_byte * 20).from_buffer_copy(uuid.UUID("A45C254E-DF1C-4EFD-8020-67D146A850E0").bytes_le + bytes([14, 0, 0, 0]))
_CAPTURE = _guid("C8ADBD64-E71E-48A0-A4DE-185C395CD317")
_ANSWERS = [uuid.UUID(t).bytes_le for t in ("00000000-0000-0000-C000-000000000046",  # IUnknown
                                             "41D949AB-9862-444A-80F6-C261334DA5EB",  # the completion handler
                                             "94EA2B94-E9CC-49E0-C0FF-EE64CA8F5B90")]  # IAgileObject: any thread


def _reference(guid):
    return ctypes.c_void_p, ctypes.addressof(guid)


# -- programs ------------------------------------------------------------------
class _Process(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("pid", wintypes.DWORD),
                ("heap", ctypes.c_void_p), ("module", wintypes.DWORD), ("threads", wintypes.DWORD),
                ("parent", wintypes.DWORD), ("priority", wintypes.LONG), ("flags", wintypes.DWORD),
                ("name", wintypes.WCHAR * 260)]


def processes():
    """{pid: (parent, name in lower case)} of everything running."""
    kernel, found = ctypes.WinDLL("kernel32"), {}
    kernel.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    picture, entry = ctypes.c_void_p(kernel.CreateToolhelp32Snapshot(2, 0)), _Process()
    entry.size = ctypes.sizeof(entry)
    more = kernel.Process32FirstW(picture, ctypes.byref(entry))
    while more:
        found[entry.pid] = (entry.parent, entry.name.lower())
        more = kernel.Process32NextW(picture, ctypes.byref(entry))
    kernel.CloseHandle(picture)
    return found


def root(name, running):
    """The process of a program that started its others: its sound may come from any of them."""
    mine = [pid for pid, (_, called) in running.items() if called == name]
    return next((pid for pid in mine if running[pid][0] not in mine), None)


def belongs(pid, top, running):
    for _ in range(12):
        if pid == top:
            return True
        if pid not in running:
            return False
        pid = running[pid][0]
    return False


def _enumerator(ole):
    out = ctypes.c_void_p()
    if ole.CoCreateInstance(ctypes.byref(_ENUMERATOR), None, _ALL, ctypes.byref(_DEVICES), ctypes.byref(out)) < 0:
        raise OSError("The sound devices cannot be listed")
    return _Com(out.value)


def _name(device):
    value = (ctypes.c_ulonglong * 3)()  # a PROPVARIANT: its type and then the text
    device.object(4, (wintypes.DWORD, 0)).call(5, (ctypes.c_void_p, ctypes.addressof(_NAME)),
                                               (ctypes.c_void_p, ctypes.addressof(value)))
    name = ctypes.wstring_at(value[1])
    ctypes.WinDLL("ole32").PropVariantClear(ctypes.byref(value))
    return name


def _identifier(device):
    pointer = device.get(5, ctypes.c_void_p)
    try:
        return ctypes.wstring_at(pointer)
    finally:
        ctypes.WinDLL("ole32").CoTaskMemFree(ctypes.c_void_p(pointer))


def devices(flow):
    """{name: identifier} of the speakers (0) or microphones (1) that are connected."""
    with com() as ole:
        found = _enumerator(ole).object(3, (ctypes.c_int, flow), (wintypes.DWORD, 1))
        each = [found.object(4, (ctypes.c_uint, number)) for number in range(found.get(3, ctypes.c_uint))]
        return {_name(device): _identifier(device) for device in each}


def default_speaker():
    """The name of the one chosen in Windows, or "" if there is none."""
    with com() as ole:
        try:
            return _name(_enumerator(ole).object(4, (ctypes.c_int, 0), (ctypes.c_int, 0)))
        except OSError:
            return ""


def _active(flow, top, running, each):
    """each(session, device) of a program and its children, in every speaker (flow 0) or microphone (1) it is using now."""
    with com() as ole:
        devices = _enumerator(ole).object(3, (ctypes.c_int, flow), (wintypes.DWORD, 1))  # those connected
        for number in range(devices.get(3, ctypes.c_uint)):
            try:
                device = devices.object(4, (ctypes.c_uint, number))
                manager = device.object(
                    3, _reference(_SESSIONS), (wintypes.DWORD, _ALL), (ctypes.c_void_p, None))
                sessions = manager.object(5)
                for place in range(sessions.get(3, ctypes.c_int)):
                    session = sessions.object(4, (ctypes.c_int, place)).object(0, _reference(_SESSION))
                    if session.get(3, ctypes.c_int) == 1 and belongs(session.get(14, wintypes.DWORD), top, running):
                        each(session, device)
            except OSError:
                continue  # a device that has just been unplugged, or a session that has just ended


def sounding(top, running):
    """How loud a program and its children are now, 0 to 1."""
    levels = [0.0]
    _active(0, top, running, lambda session, device: levels.append(session.object(0, _reference(_METER)).get(3, ctypes.c_float)))
    return max(levels)


def speakers(top, running):
    """The names of those a program is using now."""
    names = []
    _active(0, top, running, lambda session, device: names.append(_name(device)))
    return names


def microphones(top, running):
    names = []
    _active(1, top, running, lambda session, device: names.append(_name(device)))
    return names


def on_microphone(top, running):
    """Whether a program or its children are recording now. The list of Windows privacy settings also tells it, but
    on some computers it stops being updated."""
    found = []
    _active(1, top, running, lambda session, device: found.append(True))
    return bool(found)


# -- the sound of one program -----------------------------------------------------
class _Wanted(ctypes.Structure):
    _fields_ = [("kind", ctypes.c_int), ("pid", wintypes.DWORD), ("mode", ctypes.c_int)]


class _Blob(ctypes.Structure):
    _fields_ = [("kind", ctypes.c_ushort), ("pad", ctypes.c_ushort * 3), ("size", ctypes.c_ulong), ("data", ctypes.c_void_p)]


class _Finished:
    """The object Windows calls when the capture is ready."""

    def __init__(self):
        self.ready = threading.Event()
        ask = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))
        count = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)
        done = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p)
        self.functions = (ask(self._ask), count(lambda me: 2), count(lambda me: 1), done(self._done))
        self.table = (ctypes.c_void_p * 4)(*[ctypes.cast(f, ctypes.c_void_p).value for f in self.functions])
        self.object = ctypes.c_void_p(ctypes.addressof(self.table))  # an object is a pointer to its table

    def _ask(self, me, wanted, out):
        if ctypes.string_at(wanted, 16) in _ANSWERS:
            out[0] = me
            return 0
        out[0] = None
        return -2147467262  # E_NOINTERFACE

    def _done(self, me, operation):
        self.ready.set()
        return 0


class AppSound:
    """Calls heard(samples) for every block a program and its children play, like sound.Microphone, until closed."""

    def __init__(self, pid, heard, failed):
        self.pid, self.stopping = pid, threading.Event()
        self.thread = threading.Thread(target=self._run, args=(heard, failed), daemon=True)
        self.thread.start()

    def close(self):
        self.stopping.set()
        if threading.current_thread() is not self.thread:
            self.thread.join(3)

    def _run(self, heard, failed):
        try:
            with com():
                self._listen(heard)
        except OSError as error:
            failed(f"The sound of that program cannot be heard: {error}")

    def _open(self):
        wanted = _Wanted(1, self.pid, 0)  # its sound and that of the processes it started
        blob = _Blob(65, size=ctypes.sizeof(wanted), data=ctypes.addressof(wanted))
        finished, operation = _Finished(), ctypes.c_void_p()
        activate = ctypes.WinDLL("mmdevapi").ActivateAudioInterfaceAsync
        activate.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        code = activate("VAD\\Process_Loopback", ctypes.addressof(_CLIENT), ctypes.addressof(blob), ctypes.addressof(finished.object),
                        ctypes.addressof(operation))
        if code < 0:
            raise OSError(f"error 0x{code & 0xFFFFFFFF:08X} (it needs Windows 10 2004 or later)")
        self.finished = finished  # Windows may still hold it after this
        if not finished.ready.wait(5):
            raise OSError("Windows did not answer")
        result, client = ctypes.c_long(), ctypes.c_void_p()
        _Com(operation.value).call(3, (ctypes.c_void_p, ctypes.addressof(result)), (ctypes.c_void_p, ctypes.addressof(client)))
        if result.value < 0 or not client.value:
            raise OSError(f"error 0x{result.value & 0xFFFFFFFF:08X}")
        return _Com(client.value)

    def _listen(self, heard):
        kernel = ctypes.WinDLL("kernel32")
        kernel.CreateEventW.restype = ctypes.c_void_p
        client, shape = self._open(), _Format(1, 1, RATE, RATE * 2, 2, 16, 0)
        client.call(3, (ctypes.c_int, 0), (wintypes.DWORD, _LOOPBACK | _BY_EVENT | _CONVERT), (ctypes.c_longlong, 2_000_000),
                    (ctypes.c_longlong, 0), (ctypes.c_void_p, ctypes.addressof(shape)), (ctypes.c_void_p, None))
        event = ctypes.c_void_p(kernel.CreateEventW(None, False, False, None))
        try:
            client.call(13, (ctypes.c_void_p, event))
            capture = client.object(14, _reference(_CAPTURE))
            client.call(10)
            rest, last = np.zeros(0, np.float32), time.monotonic()
            while not self.stopping.is_set():
                kernel.WaitForSingleObject(event, 50)
                pieces = [rest, *self._packets(capture)]
                now = time.monotonic()
                if len(pieces) > 1:
                    last = now
                elif now - last > _QUIET:  # whoever listens tells the end of a sentence by its silence
                    pieces.append(np.zeros(int((now - last) * RATE), np.float32))
                    last = now
                rest = np.concatenate(pieces)
                while len(rest) >= BLOCK:
                    heard(rest[:BLOCK].copy())
                    rest = rest[BLOCK:]
            client.call(11)
        finally:
            kernel.CloseHandle(event)

    @staticmethod
    def _packets(capture):
        out = []
        while capture.get(5, ctypes.c_uint):
            data, frames, flags = ctypes.c_void_p(), ctypes.c_uint(), wintypes.DWORD()
            capture.call(3, *[(ctypes.c_void_p, ctypes.addressof(v)) for v in (data, frames, flags)],
                         (ctypes.c_void_p, None), (ctypes.c_void_p, None))
            sound = np.zeros(frames.value, np.float32) if flags.value & _SILENT else \
                np.frombuffer(ctypes.string_at(data, frames.value * 2), np.int16).astype(np.float32) / 32768
            capture.call(4, (ctypes.c_uint, frames.value))
            out.append(sound)
        return out

class DeviceSound(AppSound):
    """The same with everything that sounds in one speaker, by its identifier. For the programs whose own sound Windows
    does not hand over, in a speaker that nobody else uses."""

    def _open(self):
        with_device = _enumerator(ctypes.WinDLL("ole32")).object(5, (ctypes.c_wchar_p, self.pid))
        return with_device.object(3, _reference(_CLIENT), (wintypes.DWORD, _ALL), (ctypes.c_void_p, None))
