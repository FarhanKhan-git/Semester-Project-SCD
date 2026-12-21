"""
run_vivavoice.py
The program inside VivaVoice.exe: starts the project and opens it in the browser.

WHAT HAPPENS WHEN YOU DOUBLE-CLICK VivaVoice.exe
    1. If VivaVoice is already running, just open the browser.
    2. Check that MongoDB is running (show clear steps if it is not).
    3. Start the FastAPI server (it also starts the "Ask Vivi" socket server).
    4. When the server answers, open http://localhost:8000 in the browser.
Close the black window (or press Ctrl + C) to stop VivaVoice.

The .exe contains Python and the packages, but it reads the "backend" and
"frontend" folders and the .env file from the folder it is in. So keep it in
the VivaVoice folder. Code changes work without building the .exe again.
"""

import importlib
import os
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

PORT = 8000
URL = f"http://localhost:{PORT}"
START_TIMEOUT_SECONDS = 60

# Inside the .exe use the folder of the .exe, otherwise the project folder
if getattr(sys, "frozen", False):
    PROJECT = Path(sys.executable).resolve().parent
else:
    PROJECT = Path(__file__).resolve().parent.parent


def read_page() -> str:
    """The home page text, or "" if no web server answers on the port."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/", timeout=2) as response:
            return response.read().decode("utf-8", errors="ignore")
    except OSError:
        return ""


def open_browser_when_ready():
    """Runs in a thread: wait until the server answers, then open the browser."""
    deadline = time.time() + START_TIMEOUT_SECONDS
    while time.time() < deadline:
        if "VivaVoice" in read_page():
            print(f"\n  VivaVoice is running at {URL}")
            print("  Keep this window open. Close it to stop VivaVoice.\n")
            webbrowser.open(URL)
            return
        time.sleep(0.5)


def main():
    # Show every message immediately, and never crash on a letter the window cannot show
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(line_buffering=True, errors="replace")
    print("Starting VivaVoice, please wait...")
    if "VivaVoice" in read_page():
        print("VivaVoice is already running. Opening the browser.")
        webbrowser.open(URL)
        return

    if not (PROJECT / "backend" / "main.py").is_file():
        raise SystemExit("The 'backend' folder was not found. Keep VivaVoice.exe inside the VivaVoice folder.")
    os.chdir(PROJECT / "backend")
    sys.path.insert(0, str(PROJECT / "backend"))

    # Is MongoDB running? (config first, because it loads the .env file)
    importlib.import_module("config")
    try:
        importlib.import_module("database").Database().client.admin.command("ping")
    except Exception:
        raise SystemExit("MongoDB is not running.\n"
                         "  1. Press the Windows key, type 'Services' and open it.\n"
                         "  2. Find 'MongoDB Server', right-click it and choose Start.\n"
                         "  3. Open VivaVoice.exe again.")

    import uvicorn
    app = importlib.import_module("main").app
    threading.Thread(target=open_browser_when_ready, daemon=True).start()
    uvicorn.run(app, host="127.0.0.1", port=PORT)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except BaseException as error:   # keep the window open so the message can be read
        if not isinstance(error, SystemExit):
            import traceback
            traceback.print_exc()
        print(f"\nVivaVoice could not start.\n{error}")
        try:
            input("\nPress Enter to close this window...")
        except EOFError:
            pass
        sys.exit(1)
