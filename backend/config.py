"""
config.py
Reads the secret settings from a ".env" file and makes them available to the
rest of the project as environment variables (os.environ).

WHY A .env FILE?
Keys and passwords must never be written inside the code, because the code is
pushed to GitHub. The .env file stays on your laptop only (it is listed in
.gitignore, so Git ignores it).

WHERE TO PUT IT
Create a plain text file named exactly   .env   (no .txt at the end) in the
PROJECT folder, next to the "backend" and "frontend" folders. A copy inside
the "backend" folder works too. Example content:

    GROQ_API_KEY=gsk_your_real_key_here
    GROQ_MODEL=openai/gpt-oss-20b
    # AI_ENGINE=keyword          <- remove the # to force the offline engine

This file is read when the server starts, so restart uvicorn after editing it.
A value that is already set in the terminal wins over the .env file.
No extra package is needed (this is a tiny reader written for the project).
"""

import os
from pathlib import Path

BACKEND_FOLDER = Path(__file__).resolve().parent
ENV_FILES = [BACKEND_FOLDER.parent / ".env", BACKEND_FOLDER / ".env"]


def load_env():
    """Read every KEY=VALUE line of the .env file(s) into os.environ."""
    for path in ENV_FILES:
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue                                   # skip empty lines and comments
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")    # allow KEY="value"
            os.environ.setdefault(key, value)              # never override a real setting


def get_setting(name: str, default: str = "") -> str:
    """Read one setting, for example get_setting("GROQ_API_KEY")."""
    return os.environ.get(name, default).strip()


def is_real_key(value: str) -> bool:
    """False for empty values and for example/placeholder text such as
    'my_api_key_here' or 'your_key_here'."""
    value = (value or "").strip().lower()
    placeholders = ("my_api_key", "your_", "api_key_here", "paste", "xxxx", "changeme")
    return bool(value) and not any(p in value for p in placeholders)


# Runs once, the first time any file does "import config"
load_env()

# True on Vercel (it sets VERCEL=1). There the app runs in short-lived copies, and a
# background thread may be frozen as soon as the page has its reply. So on Vercel the
# slow jobs (document, grading, email) are finished BEFORE the reply is sent.
ON_VERCEL = bool(get_setting("VERCEL"))
