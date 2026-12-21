"""
build_exe.py
Builds VivaVoice.exe into the project folder. Run it again only when you add
a new Python package or change run_vivavoice.py:

    pip install -r backend/requirements.txt pyinstaller
    python launcher/build_exe.py
"""

import ast
import tempfile
from pathlib import Path

import PyInstaller.__main__

LAUNCHER = Path(__file__).resolve().parent
PROJECT = LAUNCHER.parent
BACKEND = PROJECT / "backend"


def backend_imports():
    """Every package the backend files import. The backend itself stays outside
    the .exe, so PyInstaller has to be told what it needs."""
    own_files = {path.stem for path in BACKEND.glob("*.py")}
    found = set()
    for path in BACKEND.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
            if isinstance(node, ast.Import):
                found.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                found.add(node.module)
    return sorted(name for name in found if name.split(".")[0] not in own_files)


options = [str(LAUNCHER / "run_vivavoice.py"), "--onefile", "--console", "--noconfirm",
           "--name", "VivaVoice", "--icon", str(LAUNCHER / "vivavoice.ico"),
           "--distpath", str(PROJECT),
           "--collect-submodules", "uvicorn", "--collect-submodules", "websockets",
           "--hidden-import", "python_multipart", "--collect-data", "docx"]
for name in backend_imports():
    options += ["--hidden-import", name]

with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as work:   # keeps build files out of the project
    PyInstaller.__main__.run(options + ["--workpath", work, "--specpath", work])
print("Created", PROJECT / "VivaVoice.exe")
