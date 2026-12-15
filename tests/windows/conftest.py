from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

import pytest

pytestmark = [pytest.mark.windows, pytest.mark.skipif(sys.platform != "win32", reason="yalnızca Windows")]


@pytest.fixture(autouse=True)
def clean_target_state():
    for base in (os.environ.get("LOCALAPPDATA"), os.environ.get("APPDATA")):
        if base:
            shutil.rmtree(Path(base) / "AegisTargetWin", ignore_errors=True)


@pytest.fixture
def target_dir() -> Path:
    value = os.environ.get("AEGIS_WIN_TARGET")
    if not value or not Path(value).is_dir():
        pytest.skip("AEGIS_WIN_TARGET taşınabilir uygulama klasörü gerekli")
    return Path(value)
