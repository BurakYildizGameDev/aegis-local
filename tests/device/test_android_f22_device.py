"""Faz 22b cihaz ölçütleri — bilerek bozulan oyunla uçtan uca koşu (ADR 0057, 0058).

- çizimi duran oyun `UX-FREEZE-001`, tek renk kalan oyun `UX-BLANK-001` verir,
- aynı oyunun sağlam sürümü ikisini de vermez.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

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


@pytest.mark.parametrize(
    ("flavor", "duration", "expected"),
    [("donan", 200, {"UX-FREEZE-001"}), ("siyah", 100, {"UX-BLANK-001"}), ("saglam", 150, set())],
)
def test_broken_game_is_reported(
    adb: AdbClient, tmp_path: Path, flavor: str, duration: int, expected: set[str]
) -> None:
    config = tmp_path / "oyun.yaml"
    config.write_text("run:\n  phases: [explore]\n", encoding="utf-8")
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
    frames = [
        row["data"]["snapshot"]["metrics"]["surface_new_frames"]
        for row in rows
        if row["kind"] == "telemetry" and "surface_new_frames" in row["data"]["snapshot"]["metrics"]
    ]
    assert len(frames) >= 4, frames  # kural veri aldı: sessizlik ölçüm eksikliğinden değil
    [report] = (tmp_path / "kosu").rglob("report.json")
    found = {f["rule_id"] for f in json.loads(report.read_text(encoding="utf-8"))["findings"]}
    assert found & {"UX-FREEZE-001", "UX-BLANK-001"} == expected, frames
