"""Windows integration: start at sign-in, shortcut, log terminal and the app window."""
import os
import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path

from .config import ROOT

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
NAME = "Argos"
LAUNCHER = ROOT / "argos.pyw"
ICON = Path(__file__).resolve().parent / "web" / "icon.ico"
NATIVE = ROOT / "gui" / "target" / "release" / "argos-gui.exe"  # built with cargo from gui/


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
    """Creates Argos.lnk on the desktop (or in folder) and returns its path."""
    script = ("$d = $env:ARGOS_FOLDER; if (-not $d) { $d = [Environment]::GetFolderPath('Desktop') };"
              "$p = Join-Path $d 'Argos.lnk';"
              "$s = (New-Object -ComObject WScript.Shell).CreateShortcut($p);"
              "$s.TargetPath = $env:ARGOS_PY; $s.Arguments = '\"' + $env:ARGOS_LAUNCHER + '\"';"
              "$s.WorkingDirectory = $env:ARGOS_ROOT; $s.IconLocation = $env:ARGOS_ICON; $s.Save();"
              "[Console]::OutputEncoding = [Text.Encoding]::UTF8; $p")
    env = {**os.environ, "ARGOS_FOLDER": str(folder or ""), "ARGOS_PY": pythonw(),
           "ARGOS_LAUNCHER": str(LAUNCHER), "ARGOS_ROOT": str(ROOT), "ARGOS_ICON": str(ICON)}
    done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], env=env,
                          capture_output=True, timeout=60, stdin=subprocess.DEVNULL,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    path = done.stdout.decode("utf-8", "replace").strip()
    if done.returncode or not Path(path).is_file():
        raise OSError("Could not create the shortcut: " + done.stderr.decode("utf-8", "replace")[:300])
    return path


def open_log_terminal(path):
    script = ("$host.UI.RawUI.WindowTitle = 'Argos log'; [Console]::OutputEncoding = [Text.Encoding]::UTF8;"
              "Get-Content -LiteralPath $env:ARGOS_LOG -Tail 200 -Wait -Encoding utf8")
    subprocess.Popen(["powershell", "-NoProfile", "-NoExit", "-Command", script],
                     env={**os.environ, "ARGOS_LOG": str(path)},
                     creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))


def edit_file(path):
    subprocess.Popen(["notepad", str(path)])


def beep():
    if os.name == "nt":
        import winsound

        winsound.MessageBeep(winsound.MB_ICONASTERISK)


def open_folder(path):
    os.startfile(path)


def browser():
    # Chrome goes last: it is what agents start for their tests, and closing "all of Chrome" is common
    for candidate in (shutil.which("msedge"),
                      Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft/Edge/Application/msedge.exe",
                      Path(os.environ.get("ProgramFiles", "")) / "BraveSoftware/Brave-Browser/Application/brave.exe",
                      Path(os.environ.get("ProgramFiles", "")) / "Google/Chrome/Application/chrome.exe"):
        if candidate and Path(candidate).is_file():
            return str(candidate)
    return None


def open_window(url, profile):
    """The native window if it has been built (ARGOS_WEB=1 skips it), else a browser of its own:
    the user's extensions would load into it too otherwise."""
    if NATIVE.is_file() and os.environ.get("ARGOS_WEB") != "1":
        subprocess.Popen([str(NATIVE), url])
        return
    program = browser()
    if program:
        if Path(program).stem == "brave":
            profile = profile.with_name("browser-brave")  # profiles do not travel between browsers
        subprocess.Popen([program, f"--app={url}", f"--user-data-dir={profile}", "--disable-extensions",
                          "--no-first-run", "--no-default-browser-check", "--disable-sync",
                          "--disable-background-networking", "--disable-component-update"])
    else:
        webbrowser.open(url)
