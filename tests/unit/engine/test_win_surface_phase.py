"""Windows saldırı yüzeyi fazı orkestratörde (ADR 0046): giriş noktaları, sıra, temizlik ve çökme bağlamı."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from aegis.core.clock import FakeClock
from aegis.core.config import WindowsSurfaceConfig
from aegis.core.errors import DriverError
from aegis.core.events import RunEvent
from aegis.core.findings import Severity
from aegis.core.hints import DynamicHints
from aegis.core.models import (
    Action,
    ActionResult,
    ActionType,
    Capability,
    DeviceEvent,
    DeviceEventType,
    EntryPoints,
)
from aegis.core.severity import SeverityRules
from aegis.drivers.fake.app_model import FakeAppModel
from aegis.drivers.fake.driver import FakeDriver
from aegis.engine.component_fuzzer import load_extra_dictionary
from aegis.engine.orchestrator import Orchestrator
from aegis.engine.win_surface import WinSurfaceSetup

from .helpers import config, run_fake

REPO = Path(__file__).resolve().parents[3]
LINKS = load_extra_dictionary(REPO / "payloads" / "intent_extras.yaml").links
MODEL: dict[str, Any] = {
    "app_id": "AegisTargetWin",
    "start": "main",
    "screens": {
        "main": {"window": "mainForm", "elements": [{"id": "a", "goto": "b"}]},
        "b": {"elements": []},
    },
}
SURFACE_KINDS = {"argv", "uri", "file"}
RULES = SeverityRules({"STAB-CRASH-*": Severity.HIGH, "CMP-CRASH-001": Severity.MEDIUM})


class WinFake(FakeDriver):
    """Windows yüzey vakalarını kaydeden sahte sürücü; istenen vakada yönetilen çökme üretir."""

    def __init__(
        self,
        entry: EntryPoints | None = None,
        crash_when: Callable[[Action], bool] | None = None,
        fail_entry: bool = False,
        android: bool = False,
    ) -> None:
        super().__init__(FakeAppModel.model_validate(MODEL), FakeClock())
        self.entry = entry or EntryPoints()
        self.crash_when = crash_when
        self.fail_entry = fail_entry
        self.android = android
        self.performed: list[Action] = []

    def capabilities(self) -> frozenset[Capability]:
        caps = super().capabilities()
        return caps - {Capability.COMPONENT_LAUNCH, Capability.DEEP_LINK} if self.android else caps

    def entry_points(self) -> EntryPoints:
        if self.fail_entry:
            raise DriverError("kayıt defteri okunamadı")
        return self.entry

    def perform(self, action: Action) -> ActionResult:
        self.performed.append(action)
        if action.params.get("kind") not in SURFACE_KINDS:
            return super().perform(action)
        started = self.clock.now()
        if not self._running:
            self.launch()
        if self.crash_when is not None and self.crash_when(action):
            self._events.append(
                DeviceEvent(
                    type=DeviceEventType.CRASH_MANAGED,
                    timestamp=self.clock.now(),
                    pid=self._pid,
                    summary="System.FormatException: The input string 'abc' was not in a correct format.",
                    raw="System.FormatException: The input string 'abc' was not in a correct format.\n"
                    "   at AegisTargetWin.Program.Main(String[] args)",
                    metadata={},
                )
            )
            self._kill()
        self.clock.sleep(0.2)
        return ActionResult(
            action_id=action.action_id, ok=True, started_at=started, ended_at=self.clock.now()
        )


def _setup(tmp_path: Path, **cfg: Any) -> WinSurfaceSetup:
    values: dict[str, Any] = {"budget_ratio": 0.5, "settle_ms": 100, **cfg}
    return WinSurfaceSetup(WindowsSurfaceConfig(**values), LINKS, tmp_path / "surface_files")


def _run(
    tmp_path: Path, driver: WinFake, surface: WinSurfaceSetup | None, **kw: Any
) -> tuple[Any, list[RunEvent], Orchestrator]:
    return run_fake(
        tmp_path, MODEL, driver=driver, cfg=config(duration_s=120), surface=surface, severity=RULES, **kw
    )


def _tech(events: list[RunEvent], name: str) -> list[dict[str, Any]]:
    return [e.data for e in events if e.kind == "technical" and e.data.get("name") == name]


def _surface_actions(driver: WinFake) -> list[Action]:
    return [a for a in driver.performed if a.params.get("kind") in SURFACE_KINDS]


def test_phase_runs_with_entry_points_without_static(tmp_path: Path) -> None:
    driver = WinFake(EntryPoints(schemes=("aegisnotes",), file_types=(".aegisnote",)))
    _, events, orch = _run(tmp_path, driver, _setup(tmp_path))
    plan = _tech(events, "component_plan")
    assert len(plan) == 1
    assert plan[0]["targets"][:2] == ["aegisnotes", ".aegisnote"]
    actions = _surface_actions(driver)
    assert actions[0].type is ActionType.OPEN_DEEP_LINK
    assert actions[0].payload == "aegisnotes://"
    kinds = {a.params["kind"] for a in actions}
    assert kinds == SURFACE_KINDS
    summary = orch._component_summary()
    assert summary is not None
    assert summary["cases_run"] == len(actions)
    assert "denied_flags" in summary


def test_no_back_cleanup_after_surface_cases(tmp_path: Path) -> None:
    driver = WinFake(EntryPoints(schemes=("app",)))
    _run(tmp_path, driver, _setup(tmp_path))
    cleanups = [a for a in driver.performed if a.params.get("component_cleanup")]
    assert cleanups == []


def test_hints_and_entry_points_are_merged(tmp_path: Path) -> None:
    hints = DynamicHints(deep_link_patterns=("fromstatic://*",))
    driver = WinFake(EntryPoints(schemes=("fromregistry",)))
    surface = _setup(tmp_path)
    _, events, _ = run_fake(
        tmp_path,
        MODEL,
        driver=driver,
        cfg=config(duration_s=120),
        surface=surface,
        on_orchestrator=lambda o: setattr(o, "hints", hints),
    )
    targets = _tech(events, "component_plan")[0]["targets"]
    assert {"fromstatic", "fromregistry"} <= set(targets)


def test_entry_points_failure_is_reported_and_phase_continues(tmp_path: Path) -> None:
    driver = WinFake(fail_entry=True)
    surface = _setup(tmp_path, file_types=[".aegisnote"])
    _, events, _ = _run(tmp_path, driver, surface)
    assert _tech(events, "entry_points_failed")
    assert any(a.params.get("kind") == "file" for a in _surface_actions(driver))


def test_disabled_or_android_drivers_skip_phase(tmp_path: Path) -> None:
    entry = EntryPoints(schemes=("app",))
    driver = WinFake(entry)
    _, events, _ = _run(tmp_path, driver, _setup(tmp_path, enabled=False), name="kapali.jsonl")
    assert not _tech(events, "component_plan")
    driver = WinFake(entry, android=True)
    _, events, _ = _run(tmp_path, driver, _setup(tmp_path), name="android.jsonl")
    assert not _tech(events, "component_plan")
    assert _surface_actions(driver) == []


def test_crash_is_attached_to_surface_case(tmp_path: Path) -> None:
    driver = WinFake(
        EntryPoints(schemes=("aegisnotes",)),
        crash_when=lambda a: a.type is ActionType.OPEN_DEEP_LINK and a.payload == "aegisnotes://abc",
    )
    _, events, orch = _run(tmp_path, driver, _setup(tmp_path))
    crashes = [
        e.data["finding"]
        for e in events
        if e.kind == "finding" and e.data.get("finding", {}).get("rule_id") == "CMP-CRASH-001"
    ]
    assert crashes, "yüzey vakasının çökmesi bulgu olmalı"
    text = f"{crashes[0]['title']} {crashes[0]['description']}"
    assert "FormatException" in text  # CI tespit matrisi WT10'u bu metinle eşler
    component = next(
        e.data["component"]
        for e in events
        if e.kind == "device_event" and e.data["event"]["type"] == DeviceEventType.CRASH_MANAGED.value
    )
    assert component["name"] == "aegisnotes"
    assert component["kind"] == "deep_link"
    assert "aegisnotes://abc" in component["input"]
    summary = orch._component_summary()
    assert summary is not None
    assert summary["crashes"] == {"aegisnotes": 1}


def test_budget_limits_cases(tmp_path: Path) -> None:
    driver = WinFake(EntryPoints(schemes=("app",), file_types=(".n",)))
    _, _, orch = _run(tmp_path, driver, _setup(tmp_path, budget_ratio=0.05, flags=["--verbose"]))
    summary = orch._component_summary()
    assert summary is not None
    assert 0 < summary["cases_run"] < summary["cases_planned"]


def _crash_titles(tmp_path: Path, kind: str, name: str) -> dict[str, str]:
    driver = WinFake(
        EntryPoints(file_types=(".aegisnote",)), crash_when=lambda a: a.params.get("kind") == kind
    )
    _, events, _ = _run(tmp_path, driver, _setup(tmp_path, flags=["--open"]), name=name)
    return {
        e.data["finding"]["title"]: e.data["finding"]["description"]
        for e in events
        if e.kind == "finding" and e.data.get("finding", {}).get("rule_id") == "CMP-CRASH-001"
    }


def test_file_and_argv_crash_wording(tmp_path: Path) -> None:
    files = _crash_titles(tmp_path, "file", "dosya.jsonl")
    (file_title,) = files
    assert file_title.startswith("Bozuk dosya uygulamayı çökertti: .aegisnote")
    assert "dosyaları bu uygulamayla açılıyor" in files[file_title]
    assert "cihazdaki her uygulama" not in files[file_title]
    argv = _crash_titles(tmp_path, "argv", "argv.jsonl")
    (argv_title,) = argv
    assert argv_title.startswith("Komut satırı argümanı uygulamayı çökertti")
    assert "komut satırıyla başlatılınca çöktü" in argv[argv_title]
