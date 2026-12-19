"""How the PC is doing: processor, memory, graphics card and temperatures, read only while somebody looks.

Everything comes from Windows itself and from the NVIDIA driver, without being administrator. What a PC does
not tell is None, never a guess."""
import ctypes
import logging
import os
import platform
import shutil
import threading
import time
import uuid
from ctypes import wintypes

if os.name == "nt":
    import _winapi

log = logging.getLogger("argos")
KEEP = 0.5  # seconds a reading is good for: several windows may ask at once
_MORE_DATA, _DOUBLE = 0x800007D2, 0x200
COUNTERS = {"cpu": r"\Processor Information(_Total)\% Processor Utility",
            "speed": r"\Processor Information(_Total)\% Processor Performance",
            "base": r"\Processor Information(_Total)\Processor Frequency",
            "zones": r"\Thermal Zone Information(*)\High Precision Temperature"}

# Windows tells the temperature of an Intel processor only to administrators. Argos runs what a model writes, so it
# never becomes one: this does instead. It answers each line with the degrees and ends when Argos does. Its code
# travels in the order itself: a file could be changed by any program before it runs as administrator.
HELPER = """$ErrorActionPreference = 'Stop'
$pipe = New-Object IO.Pipes.NamedPipeClientStream('.', 'PIPE', 'InOut')
$pipe.Connect(5000)
$in = New-Object IO.StreamReader($pipe)
$out = New-Object IO.StreamWriter($pipe)
$ours = { $_.InstanceName -like 'PCI*VEN_8086*' }
function Read-Heat { try { Get-CimInstance -Namespace root/wmi -ClassName EsifDeviceInformation | Where-Object $ours } catch {} }
while ($null -ne $in.ReadLine()) { $out.WriteLine([int](Read-Heat | Measure-Object Temperature -Maximum).Maximum); $out.Flush() }"""


class _Memory(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("load", wintypes.DWORD), ("total", ctypes.c_ulonglong),
                ("free", ctypes.c_ulonglong), ("page_total", ctypes.c_ulonglong), ("page_free", ctypes.c_ulonglong),
                ("virtual_total", ctypes.c_ulonglong), ("virtual_free", ctypes.c_ulonglong),
                ("extended", ctypes.c_ulonglong)]


class _Value(ctypes.Structure):
    _fields_ = [("status", wintypes.DWORD), ("number", ctypes.c_double)]


class _Item(ctypes.Structure):
    _fields_ = [("name", wintypes.LPWSTR), ("value", _Value)]


class _Use(ctypes.Structure):
    _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]


class _Vram(ctypes.Structure):
    _fields_ = [("total", ctypes.c_ulonglong), ("free", ctypes.c_ulonglong), ("used", ctypes.c_ulonglong)]


class _Counters:
    """The performance counters of Windows, by their English names: they work in any language."""

    def __init__(self):
        self.pdh, self.query, self.found = ctypes.WinDLL("pdh"), ctypes.c_void_p(), {}
        self.pdh.PdhOpenQueryW(None, 0, ctypes.byref(self.query))
        for name, path in COUNTERS.items():
            counter = ctypes.c_void_p()
            if not self.pdh.PdhAddEnglishCounterW(self.query, path, 0, ctypes.byref(counter)):
                self.found[name] = counter
        self.pdh.PdhCollectQueryData(self.query)
        time.sleep(0.15)  # usage is what happened between two looks

    def read(self):
        self.pdh.PdhCollectQueryData(self.query)
        return {name: self._values(counter) for name, counter in self.found.items()}

    def _values(self, counter):
        size, count = wintypes.DWORD(0), wintypes.DWORD(0)
        ask = self.pdh.PdhGetFormattedCounterArrayW
        if ask(counter, _DOUBLE, ctypes.byref(size), ctypes.byref(count), None) & 0xFFFFFFFF != _MORE_DATA:
            return []
        buffer = ctypes.create_string_buffer(size.value)
        if ask(counter, _DOUBLE, ctypes.byref(size), ctypes.byref(count), buffer):
            return []
        items = ctypes.cast(buffer, ctypes.POINTER(_Item))
        return [items[n].value.number for n in range(count.value) if items[n].value.status in (0, 1)]


class _Nvidia:
    """The cards of NVIDIA, as their driver reports them."""

    def __init__(self):
        self.lib, self.cards = ctypes.CDLL("nvml.dll"), []
        if self.lib.nvmlInit_v2():
            raise OSError("The NVIDIA driver does not answer")
        count = ctypes.c_uint()
        self.lib.nvmlDeviceGetCount_v2(ctypes.byref(count))
        for n in range(count.value):
            card = ctypes.c_void_p()
            if not self.lib.nvmlDeviceGetHandleByIndex_v2(n, ctypes.byref(card)):
                self.cards.append(card)

    def _ask(self, function, card, kind, *more):
        out = kind()
        return None if getattr(self.lib, function)(card, *more, ctypes.byref(out)) else out

    def read(self):
        found = []
        for card in self.cards:
            name = ctypes.create_string_buffer(96)
            self.lib.nvmlDeviceGetName(card, name, 96)
            use, vram = self._ask("nvmlDeviceGetUtilizationRates", card, _Use), self._ask("nvmlDeviceGetMemoryInfo", card, _Vram)
            heat = self._ask("nvmlDeviceGetTemperature", card, ctypes.c_uint, 0)
            power = self._ask("nvmlDeviceGetPowerUsage", card, ctypes.c_uint)
            found.append({"name": name.value.decode("utf-8", "replace").replace("NVIDIA ", ""),
                          "use": use and use.gpu, "temperature": heat and heat.value,
                          "power": power and round(power.value / 1000), "memory_used": vram and vram.used,
                          "memory_total": vram and vram.total})
        return found


class Heat:
    """The temperature of the processor through the helper, after a yes to Windows. `state`: ask, waiting, on or none."""

    def __init__(self):
        self.state, self.value, self.wanted = "ask" if os.name == "nt" else "none", None, threading.Event()

    def start(self):
        if self.state == "ask":
            self.state = "waiting"
            threading.Thread(target=self._run, name="heat", daemon=True).start()

    def read(self):
        self.wanted.set()
        return self.value

    def _run(self):
        pipe = None
        try:
            name = f"argos-{uuid.uuid4().hex}"
            duplex, first, overlapped = 3, _winapi.FILE_FLAG_FIRST_PIPE_INSTANCE, _winapi.FILE_FLAG_OVERLAPPED
            pipe = _winapi.CreateNamedPipe(rf"\\.\pipe\{name}", duplex | first | overlapped, 0, 1, 256, 256, 0, 0)
            self._ask(name)
            self._done(_winapi.ConnectNamedPipe(pipe, overlapped=True), 20)
            while True:
                self._done(_winapi.WriteFile(pipe, b"?\n", overlapped=True)[0], 5)
                answer = b""
                while not answer.endswith(b"\n"):
                    answer += self._done(_winapi.ReadFile(pipe, 64, overlapped=True)[0], 15)
                degrees = int(answer)
                if not 10 < degrees < 130:
                    self.state = "none"  # a processor without this sensor
                    return
                self.state, self.value = "on", degrees
                self.wanted.clear()
                self.wanted.wait()
        except (OSError, ValueError) as error:
            log.info("Processor temperature: %s", error)
            self.state = "ask"
        finally:
            self.value = None
            if pipe:
                _winapi.CloseHandle(pipe)

    def _ask(self, name):
        code = "; ".join(HELPER.replace("PIPE", name).splitlines())
        shell = ctypes.windll.shell32.ShellExecuteW
        shell.restype = ctypes.c_void_p
        answer = shell(None, "runas", "powershell.exe", f'-NoProfile -NonInteractive -Command "{code}"', None, 0)
        if (answer or 0) <= 32:
            raise OSError("Windows did not give permission")

    def _done(self, work, seconds):
        if _winapi.WaitForMultipleObjects([work.event], False, seconds * 1000) != 0:
            work.cancel()
            raise OSError("The helper does not answer")
        work.GetOverlappedResult(True)
        return work.getbuffer() or b""


def _processor():
    """The name people know, not the family and model numbers."""
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
            name = winreg.QueryValueEx(key, "ProcessorNameString")[0]
    except (ImportError, OSError):
        name = platform.processor()
    for noise in ("(R)", "(TM)", "CPU ", "Processor"):
        name = name.replace(noise, "")
    return " ".join(name.split("@")[0].split())


class System:
    def __init__(self):
        self.lock, self.counters, self.nvidia = threading.Lock(), None, None
        self.name, self.before, self.when, self.heat = "", None, 0.0, Heat()

    def read(self):
        with self.lock:
            if not self.before or time.monotonic() - self.when > KEEP:
                self.before, self.when = self._read(), time.monotonic()
            return self.before

    def _open(self, kind):
        """Once. False for what this PC does not have, so that it is not tried again every second."""
        try:
            return kind()
        except (OSError, AttributeError):
            return False

    def _read(self):
        if self.counters is None:
            self.name = _processor()
            self.counters, self.nvidia = self._open(_Counters), self._open(_Nvidia)
        seen = self.counters.read() if self.counters else {}
        first = lambda name: next(iter(seen.get(name) or []), None)
        use, speed, base = first("cpu"), first("speed"), first("base")
        # Tenths of a degree above absolute zero. Much firmware does not measure and always says the same, around
        # 27 degrees: a processor at work is never that cold
        zones = [z / 10 - 273.15 for z in seen.get("zones") or []]
        zones = [z for z in zones if 32 < z < 120]
        hot = round(max(zones)) if zones else self.heat.read()
        memory = _Memory(ctypes.sizeof(_Memory))
        if os.name == "nt":
            ctypes.WinDLL("kernel32").GlobalMemoryStatusEx(ctypes.byref(memory))
        disk = shutil.disk_usage(os.path.expanduser("~"))
        return {"cpu": {"name": self.name, "use": use and min(round(use), 100), "threads": os.cpu_count(),
                        "speed": speed and base and round(speed * base / 1e5, 1),
                        "temperature": hot, "heat": self.heat.state},
                "memory": {"used": memory.total - memory.free, "total": memory.total},
                "disk": {"used": disk.used, "total": disk.total},
                "gpus": self.nvidia.read() if self.nvidia else []}
