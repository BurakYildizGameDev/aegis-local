from __future__ import annotations

from aegis.drivers.android.driver import AndroidDriver
from aegis.drivers.android.input import InputPerformer


def test_launch_state_parsed_from_am_output() -> None:
    match = InputPerformer.__dict__.get("launch")
    assert match is not None
    from aegis.drivers.android import input as android_input

    assert android_input._LAUNCH_STATE.search("Status: ok\nLaunchState: COLD\n").group(1) == "COLD"
    assert android_input._LAUNCH_STATE.search("TotalTime: 12\n") is None


def test_app_start_notice_requires_total_time() -> None:
    driver = AndroidDriver.__new__(AndroidDriver)
    driver._notices = []
    driver._record_app_start({"achieved": {"total_time_ms": 6500, "launch_state": "COLD"}})
    assert driver._notices == [{"name": "app_start", "total_ms": 6500, "state": "COLD"}]
    driver._record_app_start({"achieved": {"launch_state": None}})
    assert len(driver._notices) == 1
