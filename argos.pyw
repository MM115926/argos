"""Launcher without a console window."""
import ctypes
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

if __name__ == "__main__":  # the vision process imports this file again and must not start a second app
    try:
        from argos.__main__ import main

        main()
    except Exception:
        # Without a console this would fail silently
        ctypes.windll.user32.MessageBoxW(None, traceback.format_exc()[-1500:], "Argos could not start", 0x10)
