"""Küçük dokunma alanı kuralının uçtan uca koşu ve kanıt sınamaları (ADR 0097)."""

from __future__ import annotations

import struct
import zlib
from pathlib import Path
from typing import Any

import pytest

from aegis.core.clock import FakeClock
from aegis.core.config import default_config_dir
from aegis.core.findings import Severity
from aegis.core.models import Bounds
from aegis.core.severity import SeverityRules, load_severity_rules
from aegis.drivers.fake.app_model import FakeAppModel
from aegis.drivers.fake.driver import FakeDriver
from aegis.engine.orchestrator import MAX_SMALL_SHOTS
from aegis.oracles.small_taps import SmallTapsOracle
from aegis.oracles.unnamed_taps import UnnamedTapsOracle

from .helpers import config, run_fake

# Düğmeler 120x120 px'tir; 480 dpi'de 40 dp (< 48 dp) olur.
SMALL_DPI = 480


@pytest.fixture(autouse=True)
def _square_buttons(monkeypatch: pytest.MonkeyPatch) -> None:
    """FakeDriver düğmesi ekran genişliğindedir; burada iki yönde de küçük kare olur."""

    def bounds(_driver: FakeDriver, index: int) -> Bounds:
        top = 200 + index * 160
        return Bounds(x1=40, y1=top, x2=160, y2=top + 120)

    monkeypatch.setattr(FakeDriver, "_bounds", bounds)


def _png_chunk(kind: bytes, data: bytes) -> bytes:
    """Tek bir PNG veri bloğu oluşturur."""
    crc = zlib.crc32(kind + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc)


def _solid_png(red: int, green: int, blue: int) -> bytes:
    """Tek piksellik siyah olmayan geçerli bir RGB PNG üretir."""
    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    idat = zlib.compress(bytes((0, red, green, blue)))
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", idat)
        + _png_chunk(b"IEND", b"")
    )


class _UniqueShotFakeDriver(FakeDriver):
    """Her ekran görüntüsünde benzersiz PNG üreten sahte sürücü."""

    def __init__(self, model: FakeAppModel, clock: FakeClock) -> None:
        """Sürücüyü ve ekran görüntüsü sayacını başlatır."""
        super().__init__(model, clock)
        self._shot_seq = 0

    def capture_screenshot(self, dest: Path) -> Path:
        """Her çağrıda benzersiz renkli geçerli bir RGB PNG yazar."""
        self._shot_seq += 1
        red = 100 + (self._shot_seq % 150)
        green = 150 + ((self._shot_seq // 150) % 100)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(_solid_png(red, green, 200))
        return dest


def _many_windows(count: int, *, density_dpi: int | None = SMALL_DPI) -> dict[str, Any]:
    """Her pencerede küçük düğme barındıran döngüsel sahte uygulama modeli üretir."""
    screens: dict[str, Any] = {}
    for index in range(count):
        next_screen = f"screen_{(index + 1) % count}"
        elements: list[dict[str, Any]] = [
            {"id": f"tap_{index}", "type": "button", "text": f"Düğme {index}"},
            {"id": f"next_{index}", "type": "button", "text": "İleri", "goto": next_screen},
        ]
        screens[f"screen_{index}"] = {"window": f".Window{index}", "elements": elements}
    return {
        "app_id": "p",
        "start": "screen_0",
        "density_dpi": density_dpi,
        "screens": screens,
    }


def _mixed_app() -> dict[str, Any]:
    """Bir ekranda yalnız küçük adlı düğmeler, diğerinde hem adsız hem küçük düğme barındıran model."""
    return {
        "app_id": "p",
        "start": "named_only",
        "density_dpi": SMALL_DPI,
        "screens": {
            "named_only": {
                "window": ".NamedSmall",
                "elements": [
                    {"id": "ok", "type": "button", "text": "Tamam"},
                    {"id": "go_next", "type": "button", "text": "İleri", "goto": "has_unnamed"},
                ],
            },
            "has_unnamed": {
                "window": ".UnnamedSmall",
                "elements": [
                    {"id": "mystery", "type": "button"},
                    {"id": "go_home", "type": "button", "text": "Geri", "goto": "named_only"},
                ],
            },
        },
    }


def _severity() -> SeverityRules:
    """Varsayılan şiddet kurallarını yükler."""
    return load_severity_rules(default_config_dir() / "severity_rules.yaml")


def test_small_taps_run_reports_one_low_finding_with_screenshot_evidence(tmp_path: Path) -> None:
    """density_dpi verilince tek LOW UX-A11Y-002 bulgusu ve ekran görüntüsü kanıtı üretilir."""
    evidence_root = tmp_path / "run"
    result, events, _ = run_fake(
        tmp_path,
        _many_windows(2, density_dpi=SMALL_DPI),
        evidence_root=evidence_root,
        oracles=[SmallTapsOracle()],
        severity=_severity(),
    )

    [finding] = [item for item in result.findings if item.rule_id == "UX-A11Y-002"]
    assert finding.severity is Severity.LOW
    assert finding.related_action_ids == ()
    if finding.repro is not None:
        assert finding.repro.action_ids == ()

    summaries = [e for e in events if e.kind == "technical" and e.data.get("name") == "small_taps"]
    assert len(summaries) == 1

    evidence = [
        event.data["ref"]
        for event in events
        if event.kind == "evidence" and event.data.get("finding_id") == finding.finding_id
    ]
    screenshots = [ref for ref in evidence if ref["kind"] == "screenshot"]
    assert screenshots
    assert all((evidence_root / ref["path"]).is_file() for ref in screenshots)


def test_small_taps_run_without_density_dpi_emits_no_finding_or_event(tmp_path: Path) -> None:
    """density_dpi yoksa ne UX-A11Y-002 bulgusu ne de small_taps olayı üretilir."""
    result, events, _ = run_fake(
        tmp_path,
        _many_windows(2, density_dpi=None),
        evidence_root=tmp_path / "run",
        oracles=[SmallTapsOracle()],
        severity=_severity(),
    )

    assert not any(item.rule_id == "UX-A11Y-002" for item in result.findings)
    assert not any(e.kind == "technical" and e.data.get("name") == "small_taps" for e in events)


def test_small_taps_screenshot_evidence_is_capped_at_max_small_shots(tmp_path: Path) -> None:
    """Küçük dokunma alanı ekran görüntüsü kanıtları MAX_SMALL_SHOTS ile sınırlanır."""
    model = FakeAppModel.model_validate(_many_windows(MAX_SMALL_SHOTS + 2, density_dpi=SMALL_DPI))
    driver = _UniqueShotFakeDriver(model, FakeClock())
    result, events, _ = run_fake(
        tmp_path,
        model,
        cfg=config(duration_s=120),
        driver=driver,
        evidence_root=tmp_path / "run",
        oracles=[SmallTapsOracle()],
        severity=_severity(),
    )

    [finding] = [item for item in result.findings if item.rule_id == "UX-A11Y-002"]
    [summary] = [e for e in events if e.kind == "technical" and e.data.get("name") == "small_taps"]
    assert summary.data["total"] > MAX_SMALL_SHOTS
    assert len(summary.data["evidence"]) == MAX_SMALL_SHOTS

    attached = [
        event.data["ref"]
        for event in events
        if event.kind == "evidence" and event.data.get("finding_id") == finding.finding_id
    ]
    assert len(attached) == MAX_SMALL_SHOTS


def test_small_and_unnamed_oracles_report_separately_without_mixing_evidence(tmp_path: Path) -> None:
    """UnnamedTapsOracle ve SmallTapsOracle aynı koşuda ayrı bulgular üretir ve kanıtları karışmaz."""
    evidence_root = tmp_path / "run"
    model = FakeAppModel.model_validate(_mixed_app())
    driver = _UniqueShotFakeDriver(model, FakeClock())
    result, events, _ = run_fake(
        tmp_path,
        model,
        driver=driver,
        evidence_root=evidence_root,
        oracles=[UnnamedTapsOracle(), SmallTapsOracle()],
        severity=_severity(),
    )

    [unnamed_finding] = [item for item in result.findings if item.rule_id == "UX-A11Y-001"]
    [small_finding] = [item for item in result.findings if item.rule_id == "UX-A11Y-002"]
    assert unnamed_finding.finding_id != small_finding.finding_id
    assert unnamed_finding.severity is Severity.LOW
    assert small_finding.severity is Severity.LOW

    [unnamed_ev] = [e for e in events if e.kind == "technical" and e.data.get("name") == "unnamed_taps"]
    [small_ev] = [e for e in events if e.kind == "technical" and e.data.get("name") == "small_taps"]

    unnamed_refs = [
        e.data["ref"]
        for e in events
        if e.kind == "evidence" and e.data.get("finding_id") == unnamed_finding.finding_id
    ]
    small_refs = [
        e.data["ref"]
        for e in events
        if e.kind == "evidence" and e.data.get("finding_id") == small_finding.finding_id
    ]
    assert unnamed_refs
    assert small_refs

    unnamed_ids = {ref["evidence_id"] for ref in unnamed_refs}
    small_ids = {ref["evidence_id"] for ref in small_refs}
    assert unnamed_ids.isdisjoint(small_ids)
    assert {ref["evidence_id"] for ref in unnamed_ev.data["evidence"]} == unnamed_ids
    assert {ref["evidence_id"] for ref in small_ev.data["evidence"]} == small_ids

    assert {ref["caption"] for ref in unnamed_refs} == {".UnnamedSmall"}
    assert {ref["caption"] for ref in small_refs} == {".NamedSmall", ".UnnamedSmall"}
    assert all((evidence_root / ref["path"]).is_file() for ref in unnamed_refs + small_refs)


def test_small_taps_finding_without_collector_has_empty_evidence(tmp_path: Path) -> None:
    """Kanıt toplayıcı kapalıyken bulgu üretilir ancak evidence listesi boş kalır."""
    result, events, _ = run_fake(
        tmp_path,
        _many_windows(2, density_dpi=SMALL_DPI),
        oracles=[SmallTapsOracle()],
        severity=_severity(),
    )

    assert any(item.rule_id == "UX-A11Y-002" for item in result.findings)
    [summary] = [e for e in events if e.kind == "technical" and e.data.get("name") == "small_taps"]
    assert summary.data["evidence"] == []
