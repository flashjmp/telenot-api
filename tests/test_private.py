"""Runs the regression suite with real recordings, which are not published."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
FOLDER = os.environ.get("TELENOT_PRIVATE_FIXTURES")
pytestmark = pytest.mark.skipif(not FOLDER, reason="TELENOT_PRIVATE_FIXTURES is not set")


def test_real_recordings():
    environment = os.environ | {"PYTHONPATH": os.pathsep.join(
        [str(ROOT / "src"), *filter(None, [os.environ.get("PYTHONPATH")])]
    )}
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
         "-o", "asyncio_mode=auto", "--rootdir", FOLDER, str(Path(FOLDER) / "tests")],
        env=environment, cwd=FOLDER, capture_output=True, text=True, timeout=300,
    )
    assert result.returncode == 0, result.stdout[-4000:] + result.stderr[-2000:]


def test_no_private_data():
    terms = (Path(FOLDER) / "private-terms.txt").read_text(encoding="utf-8").split("\n")
    names = {".git", ".venv", "__pycache__", "dist", ".pytest_cache", ".ruff_cache"}
    found = []
    for path in ROOT.rglob("*"):
        if path.is_file() and not names & set(path.relative_to(ROOT).parts):
            text = path.read_text(encoding="utf-8", errors="replace").casefold()
            found += [(str(path.relative_to(ROOT)), t) for t in terms if t and t.casefold() in text]
    assert not found
