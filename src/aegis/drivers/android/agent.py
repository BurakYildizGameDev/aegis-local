"""Ajan sürecinde Android sürücüsünü koşu yapılandırmasıyla oluşturan fabrika."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from aegis.core.config import RunConfig
from aegis.core.seeds import RunContext
from aegis.drivers.android.adb import AdbClient
from aegis.drivers.android.device_select import select_device
from aegis.drivers.android.device_state import unrestored_guard
from aegis.drivers.android.driver import AndroidDriver
from aegis.drivers.android.emulator import EmulatorHandle, kill
from aegis.drivers.android.install import read_apk_meta
from aegis.drivers.rpc.server import AgentClock


class AndroidDriverFactory:
    def __init__(self, work_dir: Path, clock: AgentClock) -> None:
        self.work_dir = work_dir
        self.clock = clock
        self._owned: list[tuple[AdbClient, EmulatorHandle]] = []

    def __call__(
        self, config: RunConfig, master_seed: int, run_id: str, artifact: Path | None = None
    ) -> AndroidDriver:
        run_dir = self.work_dir / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        adb, emulator = select_device(config, run_dir)
        if emulator is not None and emulator.owned:
            self._owned.append((adb, emulator))
        unrestored = [
            path
            for path in self.work_dir.iterdir()
            if path.is_dir() and path != run_dir and unrestored_guard(path / "device_state_guard.json")
        ]
        return AndroidDriver(
            adb,
            config,
            self.clock,
            RunContext(master_seed, self.clock).rng("system_dialogs"),
            run_dir / "device_state_guard.json",
            run_id,
            # APK bilgisi yetenekleri belirler (debuggable → depolama taraması); motor setup'tan önce okur.
            apk_meta=read_apk_meta(artifact) if artifact is not None else None,
            unrestored_runs=unrestored,
        )

    def close(self) -> None:
        for adb, handle in reversed(self._owned):
            kill(adb, handle)
        self._owned.clear()


def android_driver_factory(
    work_dir: Path, clock: AgentClock
) -> Callable[[RunConfig, int, str, Path | None], AndroidDriver]:
    """Android sürücü fabrikası; sınıf nesnesi `close()` ile owned emülatörleri kapatır."""
    return AndroidDriverFactory(work_dir, clock)
