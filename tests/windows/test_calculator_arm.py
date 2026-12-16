from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from aegis.core.clock import SystemClock
from aegis.core.config import RunConfig
from aegis.core.models import Action, ActionType, Platform, TargetSpec
from aegis.drivers.windows.driver import WindowsDriver

pytestmark = [pytest.mark.windows, pytest.mark.skipif(sys.platform != "win32", reason="yalnızca Windows")]


def test_calculator_when_install_location_is_available(tmp_path: Path) -> None:
    directory = os.environ.get("AEGIS_CALC_DIR")
    if not directory:
        pytest.skip("AEGIS_CALC_DIR ayarlanmamış")
    config = RunConfig.model_validate({"platform": {"windows": {"launch": "aumid"}}})
    driver = WindowsDriver(config, SystemClock(), tmp_path, allow_unisolated=True)
    target = TargetSpec(
        artifact_path=Path(directory),
        platform=Platform.WINDOWS,
        app_id="Microsoft.WindowsCalculator_8wekyb3d8bbwe!App",
    )
    driver.setup(target, None)
    try:
        driver.launch()
        screen = driver.get_screen()
        for resource_id in ("num7Button", "plusButton", "num1Button", "equalButton"):
            element = next((e for e in screen.elements if e.locator.resource_id == resource_id), None)
            assert element is not None, (
                f"{resource_id} bulunamadı; window={screen.window_name!r} target={screen.is_target_app} "
                f"fg={screen.foreground_app!r} "
                f"elements={[(e.locator.resource_id, e.text) for e in screen.elements[:30]]}"
            )
            driver.perform(
                Action(
                    action_id=resource_id,
                    type=ActionType.TAP,
                    target=element.locator,
                    origin="explorer",
                )
            )
            screen = driver.get_screen()
        assert any(e.locator.resource_id == "CalculatorResults" and "8" in e.text for e in screen.elements)
    finally:
        driver.teardown()
