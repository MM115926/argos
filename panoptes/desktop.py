"""Windows integration: start at sign-in, shortcut, log terminal and the app window."""
import os
import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path

from .config import ROOT

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
NAME = "Panoptes"
LAUNCHER = ROOT / "panoptes.pyw"
ICON = Path(__file__).resolve().parent / "web" / "icon.ico"


def pythonw():
    candidate = Path(sys.executable).with_name("pythonw.exe")
    return str(candidate if candidate.exists() else sys.executable)


def autostart_command():
    return f'"{pythonw()}" "{LAUNCHER}" --startup'


def autostart_enabled(key=RUN_KEY):
    if os.name != "nt":
        return False
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as handle:
            return winreg.QueryValueEx(handle, NAME)[0] == autostart_command()
    except OSError:
        return False


def set_autostart(on, key=RUN_KEY):
    import winreg

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key) as handle:
        if on:
            winreg.SetValueEx(handle, NAME, 0, winreg.REG_SZ, autostart_command())
        else:
            try:
                winreg.DeleteValue(handle, NAME)
            except FileNotFoundError:
                pass


def create_shortcut(folder=None):
    """Creates Panoptes.lnk on the desktop (or in folder) and returns its path."""
    script = ("$d = $env:PANOPTES_FOLDER; if (-not $d) { $d = [Environment]::GetFolderPath('Desktop') };"
              "$p = Join-Path $d 'Panoptes.lnk';"
              "$s = (New-Object -ComObject WScript.Shell).CreateShortcut($p);"
              "$s.TargetPath = $env:PANOPTES_PY; $s.Arguments = '\"' + $env:PANOPTES_LAUNCHER + '\"';"
              "$s.WorkingDirectory = $env:PANOPTES_ROOT; $s.IconLocation = $env:PANOPTES_ICON; $s.Save();"
              "[Console]::OutputEncoding = [Text.Encoding]::UTF8; $p")
    env = {**os.environ, "PANOPTES_FOLDER": str(folder or ""), "PANOPTES_PY": pythonw(),
           "PANOPTES_LAUNCHER": str(LAUNCHER), "PANOPTES_ROOT": str(ROOT), "PANOPTES_ICON": str(ICON)}
    done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], env=env,
                          capture_output=True, timeout=60, stdin=subprocess.DEVNULL,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    path = done.stdout.decode("utf-8", "replace").strip()
    if done.returncode or not Path(path).is_file():
        raise OSError("Could not create the shortcut: " + done.stderr.decode("utf-8", "replace")[:300])
    return path


def open_log_terminal(path):
    script = ("$host.UI.RawUI.WindowTitle = 'Panoptes log'; [Console]::OutputEncoding = [Text.Encoding]::UTF8;"
              "Get-Content -LiteralPath $env:PANOPTES_LOG -Tail 200 -Wait -Encoding utf8")
    subprocess.Popen(["powershell", "-NoProfile", "-NoExit", "-Command", script],
                     env={**os.environ, "PANOPTES_LOG": str(path)},
                     creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))


def open_folder(path):
    os.startfile(path)


def browser():
    for candidate in (shutil.which("msedge"),
                      Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft/Edge/Application/msedge.exe",
                      Path(os.environ.get("ProgramFiles", "")) / "Google/Chrome/Application/chrome.exe"):
        if candidate and Path(candidate).is_file():
            return str(candidate)
    return None


def open_window(url):
    program = browser()
    if program:
        subprocess.Popen([program, f"--app={url}"])
    else:
        webbrowser.open(url)
