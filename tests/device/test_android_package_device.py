"""Parçalı paketler (cihaz, ADR 0053): AegisTarget'ın App Bundle'ı ve ondan üretilen `.apks` kurulup açılır.

`AEGIS_BUNDLETOOL` (bundletool .jar) ve derlenmiş `app-debug.aab` gerekir; ikisini de `device.yml` hazırlar.
"""

from __future__ import annotations

import os
import random
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from aegis.core.apk_package import _debug_keystore
from aegis.core.clock import SystemClock
from aegis.core.config import RunConfig
from aegis.core.models import Platform, TargetSpec
from aegis.drivers.android.adb import AdbClient
from aegis.drivers.android.driver import AndroidDriver
from aegis.drivers.android.install import read_apk_meta, uninstall

from .test_android_a6_device import AEGIS_APK, PKG

BUNDLETOOL = os.environ.get("AEGIS_BUNDLETOOL", "")
AAB = AEGIS_APK.with_suffix(".aab")

pytestmark = [
    pytest.mark.device,
    pytest.mark.skipif(
        not (BUNDLETOOL and AAB.is_file()), reason="AEGIS_BUNDLETOOL ve app-debug.aab gerekir"
    ),
]


@pytest.fixture(autouse=True)
def clean_device(adb: AdbClient) -> Iterator[None]:
    uninstall(adb, PKG)
    yield
    uninstall(adb, PKG)


def _launch(adb: AdbClient, artifact: Path, tmp_path: Path) -> list[str]:
    """Sürücüyle kurar ve açar; cihazdaki APK dosyalarının adlarını döndürür."""
    meta = read_apk_meta(artifact)
    assert (meta.package, meta.debuggable) == (PKG, True)
    assert "x86_64" in meta.abis  # native kütüphane temel APK'da değil, işlemci parçasında
    config = RunConfig.model_validate({"platform": {"android": {"use_snapshot": False}}})
    driver = AndroidDriver(
        adb, config, SystemClock(), random.Random(0), tmp_path / "guard.json", "paket", apk_meta=meta
    )
    try:
        driver.setup(TargetSpec(artifact_path=artifact, platform=Platform.ANDROID), None)
        driver.launch()
        deadline = time.monotonic() + 20
        while not (screen := driver.get_screen()).elements and time.monotonic() < deadline:
            time.sleep(0.5)
        assert screen.is_target_app
        assert screen.elements
        listing = adb.shell("pm", "path", PKG).stdout.split()
        return sorted(line.rsplit("/", 1)[-1] for line in listing)
    finally:
        driver.teardown()


def test_apks_installs_only_the_devices_splits(adb: AdbClient, tmp_path: Path) -> None:
    apks = tmp_path / "hedef.apks"
    command = ["java", "-jar", BUNDLETOOL, "build-apks", f"--bundle={AAB}", f"--output={apks}"]
    signing = [f"--ks={_debug_keystore()}", "--ks-pass=pass:android", "--ks-key-alias=androiddebugkey"]
    subprocess.run([*command, *signing, "--key-pass=pass:android"], check=True, timeout=600)
    installed = _launch(adb, apks, tmp_path)
    assert installed[0] == "base.apk"
    assert "split_config.x86_64.apk" in installed
    assert "split_config.arm64_v8a.apk" not in installed


def test_bundle_installs_as_one_apk(adb: AdbClient, tmp_path: Path) -> None:
    assert _launch(adb, AAB, tmp_path) == ["base.apk"]
