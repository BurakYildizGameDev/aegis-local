"""A3 kabul ölçütleri — gerçek emülatörde (aegis34)."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from aegis.core.config import AndroidSection
from aegis.drivers.android import sample_files
from aegis.drivers.android.adb import AdbClient
from aegis.drivers.android.device_info import read_device_info
from aegis.drivers.android.device_state import DeviceStateGuard, prepare_device
from aegis.drivers.android.emulator import boot_status
from aegis.drivers.android.install import (
    apk_paths,
    check_compat,
    install,
    read_apk_meta,
    uninstall,
    verify_installed,
)

pytestmark = pytest.mark.device

ROOT = Path(__file__).resolve().parents[2]
AEGIS_APK = ROOT / "test-targets/android/AegisTarget/app/build/outputs/apk/debug/app-debug.apk"
SENTINEL = "/data/local/tmp/aegis_never"
HOSTILE_PAYLOADS: list[str] = json.loads(
    (ROOT / "tests/fixtures/android/hostile_payloads.json").read_text(encoding="utf-8")
)


def test_device_is_booted(adb: AdbClient) -> None:
    assert boot_status(adb).ready
    info = read_device_info(adb)
    assert info.api_level is not None
    assert info.api_level >= 30


@pytest.mark.parametrize("payload", [p for p in HOSTILE_PAYLOADS if p])
def test_hostile_payload_stays_literal(adb: AdbClient, payload: str) -> None:
    """TDD-2 §6.1: `adb shell echo <quoted>` çıktısı payload'a eşit; kabuk hiçbir şey çalıştırmaz."""
    adb.shell("rm", "-f", SENTINEL, check=False)
    out = adb.shell("printf", "%s", payload).stdout
    assert out == payload.replace("\r\n", "\n")
    assert adb.shell("ls", SENTINEL, check=False).rc != 0  # yönlendirme/komut çalışmadı


def test_guard_roundtrip_on_device(adb: AdbClient, tmp_path: Path) -> None:
    keys = [("global", "window_animation_scale"), ("system", "screen_off_timeout"), ("global", "http_proxy")]
    before = {k: adb.shell("settings", "get", *k).stdout.strip() for k in keys}
    guard = DeviceStateGuard.create(adb, tmp_path / "device_state_guard.json", "t", adb.serial or "", "t")
    prepare_device(guard, AndroidSection())
    guard.set_setting("global", "http_proxy", "127.0.0.1:8080")
    guard.add_reverse("tcp:18080 tcp:18080")
    assert adb.shell("settings", "get", "global", "window_animation_scale").stdout.strip() == "0"
    assert "tcp:18080" in guard.reverse_list()
    assert not guard.is_clean()
    assert guard.restore_all() == []
    assert guard.is_clean()
    after = {k: adb.shell("settings", "get", *k).stdout.strip() for k in keys}
    assert after == before
    assert "tcp:18080" not in guard.reverse_list()


def test_doctor_restore_after_simulated_crash(adb: AdbClient, tmp_path: Path) -> None:
    """Ayarı değiştiren süreç öldürülür; `aegis doctor --restore` cihazı eski hâline getirir."""
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    before = adb.shell("settings", "get", "global", "transition_animation_scale").stdout.strip()
    script = (
        "import os, sys\n"
        "from pathlib import Path\n"
        "from aegis.core.config import AndroidSection\n"
        "from aegis.drivers.android.adb import AdbClient\n"
        "from aegis.drivers.android.device_state import DeviceStateGuard, prepare_device\n"
        "adb = AdbClient(Path(sys.argv[1]), sys.argv[2])\n"
        "path = Path(sys.argv[3]) / 'device_state_guard.json'\n"
        "g = DeviceStateGuard.create(adb, path, 'crash', sys.argv[2], 't')\n"
        "prepare_device(g, AndroidSection())\n"
        "os._exit(9)  # teardown yok: çökme benzetimi\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script, str(adb.adb_path), adb.serial or "", str(run_dir)],
        check=False,
        timeout=120,
    )
    assert proc.returncode == 9
    assert adb.shell("settings", "get", "global", "transition_animation_scale").stdout.strip() == "0"
    aegis = [sys.executable, "-m", "aegis"]
    dirty = subprocess.run([*aegis, "doctor", "--check-clean", str(run_dir)], check=False, timeout=120)
    assert dirty.returncode == 1
    restored = subprocess.run([*aegis, "doctor", "--restore", str(run_dir)], check=False, timeout=120)
    assert restored.returncode == 0
    assert adb.shell("settings", "get", "global", "transition_animation_scale").stdout.strip() == before
    clean = subprocess.run([*aegis, "doctor", "--check-clean", str(run_dir)], check=False, timeout=120)
    assert clean.returncode == 0


@pytest.mark.skipif(not AEGIS_APK.is_file(), reason="AegisTarget derlenmemiş")
def test_install_and_verify_aegis_target(adb: AdbClient) -> None:
    meta = read_apk_meta(AEGIS_APK)
    device = read_device_info(adb)
    assert all(c.ok for c in check_compat(meta, device) if c.severity == "blocker")
    uninstall(adb, meta.package)
    install(adb, apk_paths(AEGIS_APK), package=meta.package)
    assert verify_installed(adb, meta.package, meta.version_code)
    install(adb, apk_paths(AEGIS_APK), package=meta.package)  # -r: yeniden kurulum sorunsuz
    assert verify_installed(adb, meta.package, meta.version_code)
    assert uninstall(adb, meta.package)
    assert not verify_installed(adb, meta.package, None)


def test_sample_files_are_listed_and_removed(adb: AdbClient, tmp_path: Path) -> None:
    """(ADR 0071) Örnek dosyalar medya dizininde görünür (seçici oradan listeler), koşu bitince silinir."""
    if not read_device_info(adb).is_emulator:
        pytest.skip("örnek dosyalar yalnız emülatöre konur")
    guard = DeviceStateGuard.create(adb, tmp_path / "guard.json", "ornek", adb.serial or "", "2026-12-28")
    assert sample_files.push(adb, guard) is None
    query = [
        "content",
        "query",
        "--uri",
        "content://media/external/file",
        "--projection",
        "_display_name:mime_type",
    ]
    try:
        for _ in range(20):
            listed = adb.shell(*query, "--where", "_display_name like 'aegis-ornek%'").stdout
            if listed.count("aegis-ornek") == 4:
                break
            time.sleep(1)
        for mime in ("audio/", "image/png", "application/pdf", "text/plain"):
            assert mime in listed, listed
        assert not guard.is_clean()
    finally:
        assert guard.restore_all() == []
    assert guard.is_clean()
    assert "aegis-ornek" not in adb.shell("ls", sample_files.FOLDER).stdout
