"""Which speaker and microphone a program uses, changed the way the volume mixer of Windows does it, and what it had
before given back. A program takes them when it opens its sound, if it is set to use the default ones; one with a
device of its own choice keeps it."""
import ctypes
import json
import logging
import os
import re
from ctypes import wintypes

from . import appsound
from .uia import _Com, com

log = logging.getLogger("argos")
SPEAKERS, MICROPHONES = 0, 1
# Speaker where Argos talks: the microphone at the other end of the same cable
CABLES = {"CABLE Input": "CABLE Output", "CABLE-A Input": "CABLE-A Output", "CABLE-B Input": "CABLE-B Output",
          "Hi-Fi Cable Input": "Hi-Fi Cable Output", "Voicemeeter Input": "Voicemeeter Out B1"}
# Speakers that sound nowhere: what a program plays in one of them is all that is heard there
SILENT = ("Steam Streaming Speakers", "CABLE-A Input", "CABLE-B Input", "Hi-Fi Cable Input", "CABLE Input",
          "Voicemeeter VAIO3 Input", "Voicemeeter AUX Input", "Voicemeeter Input")
_PATHS = ("e6327cad-dcec-4949-ae8a-991e976a79d2", "2eef81be-33fa-4800-9670-1cd474972c3f")
_POLICY = appsound._guid("AB3D4648-E242-459F-B02F-541C70306324")
_SET, _GET = 25, 26  # places in its table
ROLES = (0, 1, 2)  # what Windows calls console, multimedia and communications


def pair(speaker):
    """The microphone where what sounds in that cable is heard, by the start of its name."""
    return next((end for start, end in CABLES.items() if speaker.startswith(start)), None)


def _family(name):
    return re.split(r"[ (]", name)[0]


def silent(names, talks):
    """The best speaker to hear a program apart from the rest, or None. talks: the one Argos speaks into."""
    return next((name for wanted in SILENT for name in names if wanted in name and _family(name) != _family(talks)), None)


# -- telling Windows --------------------------------------------------------------
def _combase():
    base = ctypes.WinDLL("combase")
    base.WindowsCreateString.argtypes = [ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_void_p]
    base.WindowsDeleteString.argtypes = [ctypes.c_void_p]
    base.WindowsGetStringRawBuffer.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    base.WindowsGetStringRawBuffer.restype = ctypes.c_wchar_p
    return base


def _text(base, value):
    made = ctypes.c_void_p()
    base.WindowsCreateString(value, len(value), ctypes.byref(made))
    return made


def _policy(base):
    """The part of Windows behind the volume mixer. It has no documentation, so it may be missing one day."""
    name, out = _text(base, "Windows.Media.Internal.AudioPolicyConfig"), ctypes.c_void_p()
    code = base.RoGetActivationFactory(name, ctypes.byref(_POLICY), ctypes.byref(out))
    base.WindowsDeleteString(name)
    if code < 0 or not out.value:
        raise OSError("this version of Windows does not let it (it needs Windows 11 or 10 21H2)")
    return _Com(out.value)


def _place(pid, flow, role):
    return (wintypes.DWORD, pid), (ctypes.c_int, flow), (ctypes.c_int, role)


def change(pids, flow, device):
    """device: the identifier of one, a path that change() returned, or "" for the default one. Returns what it had
    before; None if Windows took it for none of the processes."""
    path = device if not device or device.startswith("\\\\") else f"\\\\?\\SWD#MMDEVAPI#{device}#{{{_PATHS[flow]}}}"
    before = None
    with com():
        base = _combase()
        policy, value = _policy(base), _text(base, path) if path else ctypes.c_void_p()
        try:
            for pid in pids:
                try:
                    had = policy.get(_GET, ctypes.c_void_p, *_place(pid, flow, 1))
                    old = base.WindowsGetStringRawBuffer(had, None) or "" if had else ""
                    base.WindowsDeleteString(had)
                except OSError:
                    old = ""  # it never had one
                try:
                    for role in ROLES:
                        policy.call(_SET, *_place(pid, flow, role), (ctypes.c_void_p, value))
                    before = before or old
                except OSError:
                    continue  # one of its processes that has nothing to do with sound
        finally:
            base.WindowsDeleteString(value)
    return before


class Routes:
    """The programs whose devices Argos has changed. Written down: if Argos is closed in the middle of a call, the
    program gets its own back the next time."""

    def __init__(self, path):
        self.path = path
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            self.kept = {name: [str(part) for part in had] for name, had in data.items() if len(had) == 2}
        except (OSError, ValueError, AttributeError, TypeError):
            self.kept = {}

    def _save(self):
        if not self.kept:
            return self.path.unlink(missing_ok=True)
        self.path.parent.mkdir(exist_ok=True)
        part = self.path.with_suffix(".part")
        part.write_text(json.dumps(self.kept), encoding="utf-8")
        os.replace(part, self.path)

    def connect(self, program, pids, speaker, microphone):
        """Identifiers of the devices it has to use; speaker may be None, to leave the one it has."""
        old = self.kept.get(program)
        had = [change(pids, SPEAKERS, speaker) if speaker else "", change(pids, MICROPHONES, microphone)]
        if had[1] is None or had[0] is None:
            log.warning("Windows did not change the sound devices of %s", program)
        self.kept[program] = old or [part or "" for part in had]
        self._save()

    def restore(self, program, pids):
        had = self.kept.get(program)
        if not had or not pids:
            return
        for flow, device in enumerate(had):
            change(pids, flow, device)
        del self.kept[program]
        self._save()
