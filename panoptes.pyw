"""Launcher without a console window."""
import ctypes
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

try:
    from panoptes.__main__ import main

    main()
except Exception:
    # Without a console this would fail silently
    ctypes.windll.user32.MessageBoxW(None, traceback.format_exc()[-1500:], "Panoptes could not start", 0x10)
