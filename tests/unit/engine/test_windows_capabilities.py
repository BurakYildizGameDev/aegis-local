from __future__ import annotations

from pathlib import Path

from aegis.core.config import AndroidComponentsConfig, RunConfig
from aegis.core.models import Capability
from aegis.drivers.fake.driver import FakeDriver
from aegis.engine.component_fuzzer import ComponentSetup, load_extra_dictionary

from .helpers import run_fake
from .test_orchestrator import CALM


class WindowsLikeFakeDriver(FakeDriver):
    def capabilities(self) -> frozenset[Capability]:
        return (super().capabilities() - {Capability.ROTATE, Capability.COMPONENT_LAUNCH}) | {
            Capability.HANDLE_METRICS
        }


def test_windows_like_capabilities_keep_unsupported_phases_inactive(tmp_path: Path) -> None:
    from aegis.core.clock import FakeClock
    from aegis.drivers.fake.app_model import FakeAppModel

    model = FakeAppModel.model_validate(CALM)
    driver = WindowsLikeFakeDriver(model, FakeClock())
    result, events, orchestrator = run_fake(
        tmp_path,
        model,
        driver=driver,
        cfg=RunConfig.model_validate({"run": {"duration_s": 60, "settle_ms": 100}}),
        on_orchestrator=lambda instance: setattr(
            instance,
            "component_setup",
            ComponentSetup(
                config=AndroidComponentsConfig(),
                extras=load_extra_dictionary(Path("payloads/intent_extras.yaml")),
            ),
        ),
    )
    assert result.reason == "budget_exhausted"
    assert Capability.HANDLE_METRICS in driver.capabilities()
    assert Capability.ROTATE not in driver.capabilities()
    assert Capability.COMPONENT_LAUNCH not in driver.capabilities()
    assert orchestrator.component_setup is not None
    assert not any(
        event.data.get("action", {}).get("type") == "rotate"
        for event in events
        if event.kind == "action_planned"
    )
    assert not any(event.kind == "technical" and event.data.get("name") == "engine_error" for event in events)
    assert not any(event.kind == "phase_changed" and event.data.get("to") == "components" for event in events)
