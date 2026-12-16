"""RPC ajanı için Windows sürücü fabrikası."""

from __future__ import annotations

from pathlib import Path

from aegis.core.clock import Clock
from aegis.core.config import RunConfig
from aegis.core.models import Platform
from aegis.drivers.windows.driver import WindowsDriver


class WindowsDriverFactory:
    platform = Platform.WINDOWS

    def __init__(self, work_dir: Path, clock: Clock, allow_unisolated: bool) -> None:
        self.work_dir, self.clock, self.allow_unisolated = work_dir, clock, allow_unisolated

    def __call__(
        self, config: RunConfig, master_seed: int, run_id: str, artifact: Path | None = None
    ) -> WindowsDriver:
        del master_seed, artifact
        run_dir = self.work_dir / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        return WindowsDriver(config, self.clock, run_dir, allow_unisolated=self.allow_unisolated)

    def close(self) -> None:
        return None
