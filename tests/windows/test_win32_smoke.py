"""Windows CI'da salt okunur masaüstü adaptörü duman sınaması."""

import os
import sys

import pytest

from aegis.drivers.windows.uia import UiaClient
from aegis.drivers.windows.win32 import (
    capture_rect,
    enum_top_windows,
    is_hung,
    package_family_name,
    process_image_name,
    self_elevated,
    virtual_screen,
    window_rect,
)

pytestmark = [
    pytest.mark.windows,
    pytest.mark.skipif(sys.platform != "win32", reason="Windows CI gerektirir"),
]


def test_read_only_desktop_smoke() -> None:
    x, y, width, height = virtual_screen()
    assert width > 0
    assert height > 0
    windows = enum_top_windows()
    assert windows
    assert isinstance(self_elevated(), bool)
    assert process_image_name(os.getpid()).lower().endswith(".exe")
    assert package_family_name(os.getpid()) is None
    _, _, pixels = capture_rect(x, y, x + 10, y + 10)
    assert len(pixels) == 10 * 10 * 4
    target = next((window for window in windows if window.hwnd != 0), None)
    assert target is not None
    x1, y1, x2, y2 = window_rect(target.hwnd)
    assert x2 >= x1
    assert y2 >= y1
    non_desktop = next(
        (w for w in windows if w.hwnd != 0 and w.class_name not in {"Progman", "WorkerW"}),
        None,
    )
    if non_desktop is not None:
        assert is_hung(non_desktop.hwnd) is False
    client = UiaClient(3000)
    try:
        tree = client.read_window(target.hwnd, max_depth=2, max_elements=100)
        assert tree.root is not None
    finally:
        client.close()
