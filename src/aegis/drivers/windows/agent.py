"""RPC ajanı için Windows sürücü fabrikası."""

from __future__ import annotations

from contextlib import suppress
from pathlib import Path

from aegis.core.clock import Clock
from aegis.core.config import RunConfig
from aegis.core.errors import ConfigError
from aegis.core.models import Platform
from aegis.drivers.windows.driver import WindowsDriver
from aegis.drivers.windows.process import LaunchPlan, resolve_launch
from aegis.drivers.windows.wer import unrestored_windows_guard


class WindowsDriverFactory:
    platform = Platform.WINDOWS

    def __init__(
        self, work_dir: Path, clock: Clock, allow_unisolated: bool, allow_install: bool = False
    ) -> None:
        self.work_dir, self.clock, self.allow_unisolated = work_dir, clock, allow_unisolated
        self.allow_install = allow_install

    def __call__(
        self, config: RunConfig, master_seed: int, run_id: str, artifact: Path | None = None
    ) -> WindowsDriver:
        del master_seed
        run_dir = self.work_dir / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        launch_plan: LaunchPlan | None = None
        if artifact is not None:
            with suppress(ConfigError):
                launch_plan = resolve_launch(
                    artifact, None, config.platform.windows.launch, allow_install=self.allow_install
                )
        unrestored = [
            path
            for path in self.work_dir.iterdir()
            if path.is_dir()
            and path != run_dir
            and unrestored_windows_guard(path / "windows_state_guard.json")
        ]
        return WindowsDriver(
            config,
            self.clock,
            run_dir,
            allow_unisolated=self.allow_unisolated,
            allow_install=self.allow_install,
            target_exe=launch_plan.exe if launch_plan is not None else None,
            launch_plan=launch_plan,
            unrestored_runs=unrestored,
        )

    def close(self) -> None:
        return None
