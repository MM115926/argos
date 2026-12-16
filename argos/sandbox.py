"""Run commands inside a Windows AppContainer.

A contained process has no network and cannot open the user's files: only the folders granted
here (the working folder to read and write, Python to read) plus what Windows gives every app."""
import ctypes
import os
import subprocess
import sys
from ctypes import wintypes
from pathlib import Path

from .config import ROOT

NAME = "Argos.Sandbox"
NO_WINDOW = 0x08000000


class _SecurityCapabilities(ctypes.Structure):
    _fields_ = [("sid", ctypes.c_void_p), ("capabilities", ctypes.c_void_p),
                ("count", wintypes.DWORD), ("reserved", wintypes.DWORD)]


class _StartupInfo(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("reserved", wintypes.LPWSTR), ("desktop", wintypes.LPWSTR),
                ("title", wintypes.LPWSTR), ("x", wintypes.DWORD), ("y", wintypes.DWORD),
                ("x_size", wintypes.DWORD), ("y_size", wintypes.DWORD), ("x_chars", wintypes.DWORD),
                ("y_chars", wintypes.DWORD), ("fill", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("show", wintypes.WORD), ("reserved_size", wintypes.WORD), ("reserved_data", ctypes.c_void_p),
                ("stdin", wintypes.HANDLE), ("stdout", wintypes.HANDLE), ("stderr", wintypes.HANDLE),
                ("attributes", ctypes.c_void_p)]  # STARTUPINFOEX


class _ProcessInfo(ctypes.Structure):
    _fields_ = [("process", wintypes.HANDLE), ("thread", wintypes.HANDLE), ("pid", wintypes.DWORD),
                ("tid", wintypes.DWORD)]


def _sid():
    """The identity of the container, as (pointer, text)."""
    userenv = ctypes.WinDLL("userenv")
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    userenv.CreateAppContainerProfile.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                                  ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)]
    userenv.DeriveAppContainerSidFromAppContainerName.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
    advapi.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    sid = ctypes.c_void_p()
    if userenv.CreateAppContainerProfile(NAME, NAME, "Argos commands", None, 0, ctypes.byref(sid)):
        # it already exists
        if userenv.DeriveAppContainerSidFromAppContainerName(NAME, ctypes.byref(sid)):
            raise OSError("Windows could not create the sandbox")
    text = wintypes.LPWSTR()
    if not advapi.ConvertSidToStringSidW(sid, ctypes.byref(text)):
        raise ctypes.WinError(ctypes.get_last_error())
    return sid, text.value


def _icacls(folder, *arguments):
    done = subprocess.run(["icacls", str(folder), *arguments, "/C", "/Q"], capture_output=True,
                          creationflags=NO_WINDOW, stdin=subprocess.DEVNULL, timeout=600)
    if done.returncode:
        raise OSError(f"Could not change the permissions of {folder}: "
                      + done.stderr.decode("cp850", "replace")[:300])


def refuse_broad(folder, protected=()):
    """Granting a whole drive or user profile would leave nothing outside the sandbox, and
    commands that can rewrite Argos or its settings would get out on the next start."""
    folder = Path(folder).resolve()
    if folder == Path(folder.anchor) or Path.home().resolve().is_relative_to(folder):
        raise ValueError("The sandbox needs a project folder, not a drive or your user folder")
    for own in (ROOT, *protected):
        own = Path(own).resolve()
        if folder.is_relative_to(own) or own.is_relative_to(folder):
            raise ValueError("The sandbox cannot use a folder that holds Argos or its settings")


def open_folder(folder, protected=()):
    refuse_broad(folder, protected)
    _icacls(folder, "/grant", f"*{_sid()[1]}:(OI)(CI)M")


def close_folder(folder):
    if Path(folder).is_dir():
        _icacls(folder, "/remove", f"*{_sid()[1]}", "/T")


def _allow_python():
    """Read and run only, so that tests and scripts work inside."""
    folder = Path(sys.base_prefix)
    if folder.is_relative_to(Path.home()):
        _icacls(folder, "/grant", f"*{_sid()[1]}:(OI)(CI)RX")


class Process:
    """The part of subprocess.Popen that the command tool uses."""

    def __init__(self, command, cwd, output):
        import msvcrt

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.InitializeProcThreadAttributeList.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
                                                             ctypes.POINTER(ctypes.c_size_t)]
        kernel.UpdateProcThreadAttribute.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.c_size_t,
                                                     ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p,
                                                     ctypes.c_void_p]
        kernel.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
        kernel.CreateProcessW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p,
                                          wintypes.BOOL, wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR,
                                          ctypes.c_void_p, ctypes.POINTER(_ProcessInfo)]
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        self._kernel, self.returncode, self.stdin = kernel, None, None
        _allow_python()
        capabilities = _SecurityCapabilities(_sid()[0], None, 0, 0)  # none: not even the network
        size = ctypes.c_size_t()
        kernel.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
        attributes = ctypes.create_string_buffer(size.value)
        if not kernel.InitializeProcThreadAttributeList(attributes, 1, 0, ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if not kernel.UpdateProcThreadAttribute(attributes, 0, 0x00020009, ctypes.byref(capabilities),
                                                    ctypes.sizeof(capabilities), None, None):
                raise ctypes.WinError(ctypes.get_last_error())
            # Variables of the user may hold keys: only what programs need to start
            keep = ("SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATH", "PATHEXT", "PROGRAMFILES",
                    "PROGRAMFILES(X86)", "PROGRAMDATA", "LOCALAPPDATA", "USERPROFILE", "PSMODULEPATH",
                    "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "OS", "TEMP", "TMP")
            environment = {k: v for k, v in os.environ.items() if k.upper() in keep}
            block = ctypes.create_unicode_buffer(
                "".join(f"{k}={v}\0" for k, v in sorted(environment.items(), key=lambda i: i[0].upper())) + "\0")
            with open(os.devnull, "rb") as nothing:
                handles = [msvcrt.get_osfhandle(nothing.fileno()), msvcrt.get_osfhandle(output.fileno())]
                for item in handles:
                    os.set_handle_inheritable(item, True)
                startup = _StartupInfo(cb=ctypes.sizeof(_StartupInfo), flags=0x100, stdin=handles[0],
                                       stdout=handles[1], stderr=handles[1],
                                       attributes=ctypes.addressof(attributes))
                info = _ProcessInfo()
                line = ctypes.create_unicode_buffer(subprocess.list2cmdline(command))
                if not kernel.CreateProcessW(None, line, None, None, True, NO_WINDOW | 0x400 | 0x80000, block,
                                             str(cwd), ctypes.byref(startup), ctypes.byref(info)):
                    raise ctypes.WinError(ctypes.get_last_error())
        finally:
            kernel.DeleteProcThreadAttributeList(attributes)
        kernel.CloseHandle(info.thread)
        self._handle, self.pid = info.process, info.pid

    def poll(self):
        if self.returncode is None and self._kernel.WaitForSingleObject(self._handle, 0) == 0:
            code = wintypes.DWORD()
            self._kernel.GetExitCodeProcess(self._handle, ctypes.byref(code))
            self.returncode = code.value
            self._kernel.CloseHandle(self._handle)
        return self.returncode

    def wait(self, timeout):
        if self.returncode is None:
            self._kernel.WaitForSingleObject(self._handle, int(timeout * 1000))
        return self.poll()
