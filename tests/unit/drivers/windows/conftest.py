"""Windows sürücü birim testleri için ortak ayarlar."""

from __future__ import annotations

import pytest

from aegis.drivers.windows import input as input_mod


@pytest.fixture(autouse=True)
def _masaustu_sorgulari(monkeypatch: pytest.MonkeyPatch) -> None:
    """(W9) Fare eylemlerinden önceki `WindowFromPoint` sahiplik denetimi gerçek masaüstüne bakar; birim
    testlerinde nokta hedefte sayılır. Denetimin kendisi `test_input_guard.py`'de sınanır."""
    monkeypatch.setattr(input_mod, "point_on_target", lambda x, y, pids: True)
    monkeypatch.setattr(input_mod.win32, "edit_text_limit", lambda x, y, hwnd=0: None)
    monkeypatch.setattr(input_mod.win32, "class_at", lambda x, y: "")
    monkeypatch.setattr(input_mod.win32, "on_monitor", lambda x, y: True)
    monkeypatch.setattr(input_mod.win32, "fit_to_work_area", lambda hwnd: False)
