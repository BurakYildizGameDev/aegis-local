from __future__ import annotations

import os
import platform
import subprocess
import time
from pathlib import Path

import pytest

from aegis.core.errors import DriverTimeout
from aegis.core.models import ElementType
from aegis.drivers.windows import jab, win32


@pytest.mark.windows
def test_jab_reads_swing_controls(tmp_path: Path) -> None:
    if not win32.IS_WINDOWS:
        pytest.skip("Windows only")
    home = next(
        (
            Path(os.environ[key])
            for key in ("JAVA_HOME_21_X64", "JAVA_HOME_17_X64", "JAVA_HOME")
            if os.environ.get(key)
        ),
        None,
    )
    if home is None or platform.machine().upper() != "AMD64":
        pytest.skip("x64 JDK yok")
    # Koşucudaki tam JDK köprüyü taşır; taşımıyorsa atlamak hatayı gizler (DLL adı değişikliği gibi).
    assert jab.bridge_support(home) is None
    javac, java = home / "bin" / "javac.exe", home / "bin" / "java.exe"
    if not javac.is_file() or not java.is_file():
        pytest.skip("JDK araçları yok")
    source = Path(__file__).parents[1] / "fixtures" / "windows" / "swing" / "AegisSwing.java"
    subprocess.run(
        [str(javac), "-encoding", "UTF-8", "-d", str(tmp_path), str(source)], check=True, timeout=30
    )
    env = os.environ.copy()
    env[jab.JAVA_TOOL_OPTIONS] = jab.JAB_TOOL_OPTION
    proc = subprocess.Popen([str(java), "-cp", str(tmp_path), "AegisSwing"], env=env)
    client: jab.JabClient | None = None
    try:
        client = jab.JabClient.start(home / "bin" / jab.JAB_CLIENT_DLL)
        deadline = time.monotonic() + 30
        nodes: list[jab.JabNode] = []
        while time.monotonic() < deadline and proc.poll() is None:
            windows = win32.enum_top_windows()
            match = next((window for window in windows if window.title == "AegisSwing"), None)
            if match:
                try:
                    nodes = client.read_window(match.hwnd, max_depth=20, max_elements=200, timeout_s=2)
                except DriverTimeout:
                    continue  # pencere göründü ama Java henüz açılıyor; süre dolana kadar yeniden okunur
                if any(node.role == "push button" for node in nodes):
                    break
            time.sleep(0.2)
        elements = jab.to_elements(nodes)
        assert any(e.element_type is ElementType.BUTTON and e.text == "Ayarlar..." for e in elements)
        assert any(e.element_type is ElementType.INPUT for e in elements)
        assert any(e.element_type is ElementType.CHECKBOX and e.text == "Seçenek" for e in elements)
        assert any(e.element_type is ElementType.BUTTON and e.text == "Dosya" for e in elements)
    finally:
        if client:
            client.close()
        proc.terminate()
        proc.wait(timeout=10)
