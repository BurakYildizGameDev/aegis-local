"""SlowStartOracle (PERF-START-001) eşik ve bulgu içeriği testleri."""

from __future__ import annotations

import pytest

from aegis.core.events import RunEvent
from aegis.core.findings import Confidence, FindingCandidate, FindingCategory
from aegis.oracles.slow_start import SlowStartOracle

from .test_crash import Ctx


def event(seq: int, name: str, state: str | None = "COLD", total: int = 5100) -> RunEvent:
    """Test için app_start teknik olayı üretir."""
    return RunEvent(
        seq=seq, ts=float(seq), kind="technical", data={"name": name, "state": state, "total_ms": total}
    )


def result(*items: tuple[str, str | None, int]) -> list[FindingCandidate]:
    """Olayları SlowStartOracle'a verip finalize sonucunu döndürür."""
    oracle = SlowStartOracle()
    ctx = Ctx()
    for seq, (name, state, total) in enumerate(items, 1):
        assert oracle.on_event(ctx, event(seq, name, state, total)) == []
    return oracle.finalize(ctx)


def test_two_measurements_require_both_at_threshold() -> None:
    """Tek ölçüm yetmez; iki ölçümün ikisi de 5000 ms olmalı."""
    assert result(("app_start", "COLD", 9000)) == []
    [finding] = result(("app_start", "COLD", 5000), ("app_start", "COLD", 5000))
    assert "2 soğuk açılış" in finding.description
    for values in ((4999, 9000), (9000, 4999), (4999, 5001)):
        assert result(*(("app_start", "COLD", ms) for ms in values)) == []


def test_three_measurements_use_median_threshold() -> None:
    """Üç ölçümde ortanca 5000 ms ise bulgu üretilir."""
    found = result(
        ("app_start", "COLD", 4999),
        ("app_start", "COLD", 5000),
        ("app_start", "COLD", 9000),
    )
    assert len(found) == 1


@pytest.mark.parametrize(
    ("values", "expected_count"),
    [
        ((4000, 4999, 9000), 0),
        ((4000, 5000, 9000), 1),
        ((1000, 4999, 5000, 9000), 0),
        ((1000, 4999, 5001, 9000), 1),
    ],
)
def test_exact_median_thresholds_odd_and_even(values: tuple[int, ...], expected_count: int) -> None:
    """Tek ve çift sayıda ölçümde 4999/4999.5 altında bulgu yok, tam 5000'de bulgu var."""
    found = result(*(("app_start", "COLD", ms) for ms in values))
    assert len(found) == expected_count


def test_even_median_and_single_outlier() -> None:
    """Tek aykırı yüksek değer bulgu üretmez; çift sayıda ortanca eşiği aşarsa üretir."""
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


def test_finding_fields_and_description_details() -> None:
    """Bulgu ölçümleri, parmak izini, olası güveni ve min/max özetini taşır."""
    [finding] = result(
        ("app_start", "COLD", 6200),
        ("app_start", "COLD", 4800),
        ("app_start", "COLD", 5400),
    )
    assert finding.rule_id == "PERF-START-001"
    assert finding.category is FindingCategory.PERFORMANCE
    assert finding.confidence is Confidence.POSSIBLE
    assert finding.fingerprint_key == "slow-start"
    assert finding.extra["measurements_ms"] == [6200, 4800, 5400]
    assert finding.related_seqs == (1, 2, 3)
    assert "3 soğuk açılış" in finding.description
    assert "en hızlı 4800 ms" in finding.description
    assert "en yavaş 6200 ms" in finding.description


def test_ignores_non_cold_and_other_events() -> None:
    """WARM, HOT, durumu belirsiz ve başka teknik olaylar yok sayılır."""
    assert (
        result(
            ("app_start", "WARM", 9000),
            ("app_start", "HOT", 9000),
            ("app_start", None, 9000),
            ("other", "COLD", 9000),
        )
        == []
    )


def test_three_other_events_do_not_count() -> None:
    """Başka adlı üç teknik olay açılış ölçümü sayılmaz."""
    assert result(*[("other", "COLD", 9000)] * 3) == []
