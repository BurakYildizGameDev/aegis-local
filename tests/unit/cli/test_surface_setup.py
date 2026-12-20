"""(W8) `aegis run` Windows saldırı yüzeyi kurulumu ve rapor notları (ADR 0046)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from aegis.cli.commands.run import surface_setup
from aegis.core.config import RunConfig
from aegis.core.errors import ConfigError
from aegis.core.events import RunEvent
from aegis.reporting.builder import _component_limitations


def test_surface_setup_uses_windows_config_and_link_dictionary(tmp_path: Path) -> None:
    config = RunConfig.model_validate({"platform": {"windows": {"surface": {"settle_ms": 1234}}}})
    setup = surface_setup(config, SimpleNamespace(scratch_dir=tmp_path))  # type: ignore[arg-type]
    assert setup.config.settle_ms == 1234
    assert setup.files_dir == (tmp_path / "surface_files").resolve()


def test_surface_files_dir_is_absolute_even_for_relative_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Uygulama kendi klasöründe çalışır: göreli `--out` yolu orada çözülür, dosya bulunamazdı."""
    monkeypatch.chdir(tmp_path)
    setup = surface_setup(RunConfig(), SimpleNamespace(scratch_dir=Path("reports/w8/tmp")))  # type: ignore[arg-type]
    assert setup.files_dir.is_absolute()
    assert setup.files_dir == tmp_path / "reports" / "w8" / "tmp" / "surface_files"
    assert setup.links.segments


def test_surface_setup_rejects_missing_dictionary(tmp_path: Path) -> None:
    config = RunConfig.model_validate(
        {"platform": {"android": {"components": {"extras_file": str(tmp_path / "yok.yaml")}}}}
    )
    with pytest.raises(ConfigError):
        surface_setup(config, SimpleNamespace(scratch_dir=tmp_path))  # type: ignore[arg-type]


def _finished(components: dict[str, Any]) -> RunEvent:
    return RunEvent(seq=1, ts=0.0, kind="run_finished", data={"components": components})


def test_windows_component_notes() -> None:
    summary = {
        "budget_s": 30.0,
        "elapsed_s": 30.0,
        "cases_planned": 40,
        "cases_run": 10,
        "skipped_repeat": 5,
        "denied_flags": ["--register", "--logout"],
    }
    notes = _component_limitations(None, _finished(summary))
    assert notes[0].startswith("Windows saldırı yüzeyi")
    assert any("2 bayrak denenmedi: --register, --logout" in n for n in notes)
    assert any("40 vakadan 25 tanesi denenmedi" in n for n in notes)
    assert not any("İzinle korunan" in n for n in notes)


def test_windows_component_notes_without_denied_or_missing() -> None:
    summary = {
        "budget_s": 30.0,
        "elapsed_s": 5.0,
        "cases_planned": 3,
        "cases_run": 3,
        "skipped_repeat": 0,
        "denied_flags": [],
    }
    assert len(_component_limitations(None, _finished(summary))) == 1
