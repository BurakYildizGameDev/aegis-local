from __future__ import annotations

import pytest
from pydantic import BaseModel

from aegis.core.models import Bounds, PreflightCheck, PreflightReport

from .factories import SAMPLES


@pytest.mark.parametrize("sample", SAMPLES, ids=lambda s: type(s).__name__)
def test_json_roundtrip(sample: BaseModel) -> None:
    restored = type(sample).model_validate_json(sample.model_dump_json())
    assert restored == sample


@pytest.mark.parametrize("sample", SAMPLES, ids=lambda s: type(s).__name__)
def test_python_roundtrip(sample: BaseModel) -> None:
    assert type(sample).model_validate(sample.model_dump(mode="json")) == sample


def test_bounds_helpers() -> None:
    b = Bounds(x1=10, y1=20, x2=30, y2=60)
    assert b.center == (20, 40)
    assert b.area == 800
    assert b.is_valid
    inverted = Bounds(x1=30, y1=60, x2=10, y2=20)
    assert inverted.area == 0
    assert not inverted.is_valid
    assert not Bounds(x1=0, y1=0, x2=0, y2=5).is_valid


def test_preflight_blocked() -> None:
    ok = PreflightCheck(name="adb", ok=True, severity="blocker", detail="")
    warn = PreflightCheck(name="disk", ok=False, severity="warning", detail="az yer")
    bad = PreflightCheck(name="device", ok=False, severity="blocker", detail="cihaz yok")
    assert not PreflightReport(checks=(ok, warn)).blocked
    assert PreflightReport(checks=(ok, warn, bad)).blocked
    assert not PreflightReport(checks=()).blocked
