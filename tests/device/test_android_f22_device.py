"""Faz 22b cihaz ölçütleri — oyun koşuları (ADR 0057, 0058, 0060, 0096).

- çizimi duran oyun `UX-FREEZE-001`, tek renk kalan oyun `UX-BLANK-001` verir,
- arka planda öldürülünce kaydını yitiren oyun `STAB-SAVE-001` verir (ADR 0060),
- aynı oyunun sağlam sürümü hiçbirini vermez.
- yavaş açılan oyun soğuk başlangıçta `PERF-START-001` verir (ADR 0096).
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from aegis.drivers.android.adb import AdbClient

from .test_android_device import AEGIS_APK, ROOT

PKG = "com.aegis.oyun"
# Derleme, oyunun APK'larını AegisTarget'ınkilerin yanına kopyalar (device.yml, `build`).
APKS = AEGIS_APK.parents[1] / "oyun"

pytestmark = [
    pytest.mark.device,
    pytest.mark.timeout(420),
    pytest.mark.skipif(not (APKS / "oyun-donan-debug.apk").is_file(), reason="oyun derlenmemiş"),
]


def play(
    adb: AdbClient, tmp_path: Path, flavor: str, duration: int, settings: str
) -> tuple[list[dict[str, Any]], set[str]]:
    """Koşunun olayları ve bulunan kurallar."""
    config = tmp_path / "oyun.yaml"
    config.write_text(settings, encoding="utf-8")
    adb.run("uninstall", PKG, check=False)
    try:
        done = subprocess.run(
            [
                *(sys.executable, "-m", "aegis", "run", "-p", "android"),
                *("-a", str(APKS / f"oyun-{flavor}-debug.apk"), "-c", str(config), "-d", str(duration)),
                *("--seed", "1", "--fail-on", "none", "--out", str(tmp_path / "kosu")),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=400,
            check=False,
        )
    finally:
        adb.run("uninstall", PKG, check=False)
    assert done.returncode == 0, done.stdout[-3000:] + done.stderr[-3000:]
    [events] = (tmp_path / "kosu").rglob("events.jsonl")
    rows = [json.loads(line) for line in events.read_text(encoding="utf-8").splitlines()]
    [report] = (tmp_path / "kosu").rglob("report.json")
    return rows, {f["rule_id"] for f in json.loads(report.read_text(encoding="utf-8"))["findings"]}


@pytest.mark.parametrize(
    ("flavor", "duration", "expected"),
    [("donan", 200, {"UX-FREEZE-001"}), ("siyah", 100, {"UX-BLANK-001"}), ("saglam", 150, set())],
)
def test_broken_game_is_reported(
    adb: AdbClient, tmp_path: Path, flavor: str, duration: int, expected: set[str]
) -> None:
    rows, found = play(adb, tmp_path, flavor, duration, "run:\n  phases: [explore]\n")
    frames = [
        row["data"]["snapshot"]["metrics"]["surface_new_frames"]
        for row in rows
        if row["kind"] == "telemetry" and "surface_new_frames" in row["data"]["snapshot"]["metrics"]
    ]
    assert len(frames) >= 4, frames  # kural veri aldı: sessizlik ölçüm eksikliğinden değil
    assert found & {"UX-FREEZE-001", "UX-BLANK-001"} == expected, frames


ONLY_PROCESS_DEATH = """run:
  phases: [explore, stress]
stress:
  rotate_probability: 0
  background_probability: 0
  rapid_back_probability: 0
  memory_pressure_probability: 0
  process_death_probability: 1
"""


@pytest.mark.parametrize(("flavor", "expected"), [("kayit", {"STAB-SAVE-001"}), ("saglam", set())])
def test_game_that_loses_its_save_is_reported(
    adb: AdbClient, tmp_path: Path, flavor: str, expected: set[str]
) -> None:
    rows, found = play(adb, tmp_path, flavor, 100, ONLY_PROCESS_DEATH)
    results = [
        row["data"]["result"].get("achieved") or {} for row in rows if row["kind"] == "action_performed"
    ]
    checked = [r["saves_checked"] for r in results if "saves_checked" in r]
    assert any(r.get("killed") for r in results), results
    assert any(checked), checked  # dosya okundu: sessizlik ölçüm eksikliğinden değil
    assert found & {"STAB-SAVE-001"} == expected, results


@pytest.mark.parametrize(("flavor", "expected"), [("yavas", {"PERF-START-001"}), ("saglam", set())])
def test_slow_cold_start_is_reported(adb: AdbClient, tmp_path: Path, flavor: str, expected: set[str]) -> None:
    """Bileşen fazının yeniden başlatmalarında soğuk açılış ölçülür."""
    rows, found = play(adb, tmp_path, flavor, 120, "run:\n  phases: [components, explore]\n")
    durations = [
        row["data"]["total_ms"]
        for row in rows
        if row["kind"] == "technical"
        and row["data"].get("name") == "app_start"
        and row["data"].get("state") == "COLD"
    ]
    assert len(durations) >= 2, f"Soğuk başlangıç ölçüm sayısı yetersiz: {durations}"
    assert found & {"PERF-START-001"} == expected, f"Soğuk başlangıç süreleri: {durations}"
    assert found & {"STAB-ANR-001"} == set(), f"Soğuk başlangıç süreleri: {durations}"
