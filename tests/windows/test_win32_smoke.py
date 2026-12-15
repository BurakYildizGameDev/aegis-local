"""Windows CI'da salt okunur masaüstü adaptörü duman sınaması."""

import sys

import pytest

from aegis.drivers.windows.uia import UiaClient
from aegis.drivers.windows.win32 import capture_rect, enum_top_windows, self_elevated, virtual_screen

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
    _, _, pixels = capture_rect(x, y, x + 10, y + 10)
    assert len(pixels) == 10 * 10 * 4
    target = next((window for window in windows if window.hwnd != 0), None)
    assert target is not None
    client = UiaClient(3000)
    try:
        tree = client.read_window(target.hwnd, max_depth=2, max_elements=100)
        assert tree.root is not None
    finally:
        client.close()
