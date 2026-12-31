from __future__ import annotations

from typing import Any

from aegis.core.events import RunEvent
from aegis.oracles.slow_start import SlowStartOracle


def event(seq: int, name: str, state: str | None = "COLD", total: int = 5100) -> RunEvent:
    return RunEvent(
        seq=seq, ts=float(seq), kind="technical", data={"name": name, "state": state, "total_ms": total}
    )


def result(*items: tuple[str, str | None, int]) -> list[Any]:
    oracle = SlowStartOracle()
    for seq, (name, state, total) in enumerate(items, 1):
        oracle.on_event(None, event(seq, name, state, total))  # type: ignore[arg-type]
    return oracle.finalize(None)  # type: ignore[arg-type]


def test_requires_three_and_reports_at_threshold() -> None:
    assert result(("app_start", "COLD", 6000), ("app_start", "COLD", 7000)) == []
    found = result(("app_start", "COLD", 4999), ("app_start", "COLD", 5000), ("app_start", "COLD", 5001))
    assert len(found) == 1


def test_even_median_and_single_outlier() -> None:
    found = result(
        ("app_start", "COLD", 1000),
        ("app_start", "COLD", 2000),
        ("app_start", "COLD", 3000),
        ("app_start", "COLD", 9000),
    )
    assert found == []
    assert result(
        ("app_start", "COLD", 1000),
        ("app_start", "COLD", 2000),
        ("app_start", "COLD", 8000),
        ("app_start", "COLD", 9000),
    )


def test_ignores_non_cold_and_other_events() -> None:
    assert (
        result(
            ("app_start", "WARM", 9000),
            ("app_start", "HOT", 9000),
            ("app_start", None, 9000),
            ("other", "COLD", 9000),
        )
        == []
    )
