"""UIA dikdörtgen dönüşümü (sol, üst, genişlik, yükseklik → x1, y1, x2, y2)."""

from __future__ import annotations

from aegis.drivers.windows.uia import rect_from_uia


def test_rect_is_left_top_width_height() -> None:
    assert rect_from_uia((100.0, 200.0, 50.0, 20.0)) == (100, 200, 150, 220)


def test_bad_rect_is_empty() -> None:
    assert rect_from_uia(None) == (0, 0, 0, 0)
    assert rect_from_uia((1.0, 2.0)) == (0, 0, 0, 0)


def test_win32_timeout_hresult_is_timeout() -> None:
    from aegis.core.errors import DriverTimeout
    from aegis.drivers.windows.uia import _convert_error

    class ComErr(Exception):
        hresult = -2147023436  # 0x800705B4, donmuş uygulamada görülen

    assert isinstance(_convert_error(ComErr()), DriverTimeout)
