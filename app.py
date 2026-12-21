"""
app.py
Start file for VERCEL only (Vercel looks for a file with this name). On the laptop
use VivaVoice.exe or uvicorn as before. See DEPLOY.txt.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "backend"))

import main  # noqa: E402  (backend/main.py)

app = main.app
