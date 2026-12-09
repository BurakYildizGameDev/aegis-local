"""Orkestratör — TDD-1 §6, TDD-2 §10, ADR 0003/0004.

Tek thread'de çalışan ana döngü (ADR 0004). Her gözlem, aksiyon ve cihaz olayı `events.jsonl`'a
yazılır; oracle'lar yazılan olayları okur ve aday üretir (ADR 0003). Platform adı bilinmez;
farklılıklar sürücünün yetenek bayraklarıyla yönetilir (ADR 0005, K1).

A2 kapsamı: tüm test fazları keşif stratejisiyle yürür (fuzz motoru A7, stres A8, bileşen A12);
kurtarma yalnızca "uygulama öldüyse yeniden başlat / dışarıdaysak ön plana getir" (tam merdiven A6).
Duvar saati ve koşu kimliği olaylara yazılmaz (run.json'dadır): aynı tohum + aynı sürücü →
bayt bayt aynı `events.jsonl`.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from aegis import __version__
from aegis.core.canary import CanaryHit, CanaryInfo
from aegis.core.clock import Clock
from aegis.core.config import RunConfig, config_sha256
from aegis.core.events import EventWriter, RunEvent
from aegis.core.findings import Finding
from aegis.core.fingerprint import FINGERPRINT_VERSION
from aegis.core.models import (
    SCHEMA_VERSION,
    Action,
    ActionType,
    AppInfo,
    DeviceInfo,
    NetworkSpec,
    ScreenState,
    TargetSpec,
)
from aegis.core.seeds import RunContext
from aegis.core.severity import SeverityRules
from aegis.drivers.base import BaseDriver
from aegis.engine.budget import Budget
from aegis.engine.findings_manager import FindingsManager
from aegis.engine.state_machine import TEST_PHASES, RunState, StateMachine
from aegis.engine.strategies.base import ExplorationStrategy
from aegis.oracles.base import CanaryLookup, Oracle

RECENT_EVENTS = 500
ANR_LOOKBACK_S = 10.0
# Oracle'lara verilen olay türleri; `finding` gibi motorun kendi ürettikleri geri beslenmez.
_ORACLE_KINDS = frozenset(
    {"device_event", "telemetry", "action_performed", "screen_observed", "network_flow"}
)


@dataclass(frozen=True)
class RunResult:
    reason: str  # budget_exhausted | interrupted | max_recoveries | preflight_blocked | setup_failed | error
    findings: tuple[Finding, ...]
    actions: int
    master_seed: int
    app: AppInfo | None = None
    device: DeviceInfo | None = None
    report_written: bool = False
    error: str | None = None

    @property
    def preflight_blocked(self) -> bool:
        return self.reason == "preflight_blocked"


class _NoCanaries:
    """A7'ye kadar canary kayıt defteri yok."""

    def find(self, text: str) -> list[CanaryHit]:
        return []

    def info(self, canary: str) -> CanaryInfo | None:
        return None


@dataclass
class _VisitGraph:
    """ScreenGraphView'ın A2 karşılığı (tam ScreenGraph A6'da)."""

    visits: dict[str, int] = field(default_factory=dict)
    tried: dict[tuple[str, str], int] = field(default_factory=dict)

    def visit_count(self, screen_hash: str) -> int:
        return self.visits.get(screen_hash, 0)

    def tried_count(self, screen_hash: str, element_id: str) -> int:
        return self.tried.get((screen_hash, element_id), 0)


class _OracleContext:
    def __init__(self, orchestrator: Orchestrator) -> None:
        self._o = orchestrator

    @property
    def config(self) -> RunConfig:
        return self._o.config

    @property
    def clock(self) -> Clock:
        return self._o.ctx.clock

    @property
    def app_id(self) -> str | None:
        return self._o.app.app_id if self._o.app else None

    def recent_events(self, kinds: set[str], window_s: float) -> list[RunEvent]:
        if not self._o.recent:
            return []
        horizon = self._o.recent[-1].ts - window_s
        return [e for e in self._o.recent if e.kind in kinds and e.ts >= horizon]

    def recent_actions(self, n: int) -> list[Action]:
        return [a for _, a in list(self._o.action_log)[-n:]] if n > 0 else []

    def canary_registry(self) -> CanaryLookup:
        return _NoCanaries()


class Orchestrator:
    def __init__(
        self,
        driver: BaseDriver,
        oracles: Sequence[Oracle],
        strategy: ExplorationStrategy,
        ctx: RunContext,
        writer: EventWriter,
        config: RunConfig,
        severity: SeverityRules,
        target: TargetSpec,
        network: NetworkSpec | None = None,
        report_hook: Callable[[], None] | None = None,
        run_info: dict[str, Any] | None = None,
    ) -> None:
        self.driver = driver
        self.strategy = strategy
        self.ctx = ctx
        self.writer = writer
        self.config = config
        self.target = target
        self.network = network
        self.report_hook = report_hook
        self.run_info = dict(run_info or {})
        caps = driver.capabilities()
        self.oracles = [o for o in oracles if o.required_capabilities <= caps]
        self._disabled_oracles = [type(o).__name__ for o in oracles if not o.required_capabilities <= caps]
        self.sm = StateMachine()
        self.budget = Budget(config, ctx.clock)
        self.findings = FindingsManager(writer, severity, ctx.master_seed, config.run.max_findings)
        self.graph = _VisitGraph()
        self.recent: deque[RunEvent] = deque(maxlen=RECENT_EVENTS)
        self.action_log: deque[tuple[float, Action]] = deque(maxlen=RECENT_EVENTS)
        self.app: AppInfo | None = None
        self.device: DeviceInfo | None = None
        self._oracle_ctx = _OracleContext(self)
        self._rng = ctx.rng("explorer")
        self._since_reset: list[str] = []  # repro zinciri: son başlatmadan beri aksiyonlar
        self._next_action = 1
        self._stop_requests = 0
        self._last_screen: str | None = None
        self._stop_reason: str | None = None

    # ------------------------------------------------------------ dış kontrol
    def request_stop(self) -> int:
        """Sinyal işleyiciden çağrılır (TDD-1 §6.3): 1 → aksiyon bitince dur, 2 → raporu atla.
        Üçüncü istekte çağıran `KeyboardInterrupt` fırlatmalıdır."""
        self._stop_requests += 1
        return self._stop_requests

    # ------------------------------------------------------------ ana akış
    def run(self) -> RunResult:
        reason = "budget_exhausted"
        error: str | None = None
        report_written = False
        try:
            self._start()
            reason = self._preflight_setup_launch() or self._test_phases()
        except KeyboardInterrupt:
            reason = "interrupted"
        except Exception as exc:
            reason = "error"
            error = f"{type(exc).__name__}: {exc}"
            self._emit("technical", {"name": "engine_error", "error": error})
        finally:
            self._teardown(reason)
            # Sıra: TEARDOWN → REPORT geçişi → run_finished (SON olay; find_unfinished_runs buna bakar)
            # → rapor (olaylardan okunur) → DONE (olay yazılmaz: rapor zaten üretildi).
            will_report = self._stop_requests < 2 and self.report_hook is not None
            if will_report:
                self._go(RunState.REPORT)
            self._finish(reason)
            if will_report and self.report_hook is not None:
                self.report_hook()
                report_written = True
            if self.sm.can(RunState.DONE):
                self.sm.go(RunState.DONE)
        return RunResult(
            reason=reason,
            findings=self.findings.findings,
            actions=self.budget.actions_done,
            master_seed=self.ctx.master_seed,
            app=self.app,
            device=self.device,
            report_written=report_written,
            error=error,
        )

    def _start(self) -> None:
        self._emit(
            "run_started",
            {
                "master_seed": self.ctx.master_seed,
                "schema_version": SCHEMA_VERSION,
                "fingerprint_version": FINGERPRINT_VERSION,
                "tool_version": __version__,
                "config_sha256": config_sha256(self.config),
                "platform": self.driver.platform.value,
                "mode": self.config.run.mode.value,
                "duration_s": self.config.run.duration_s,
                "strategy": self.strategy.name,
                "oracles": [type(o).__name__ for o in self.oracles],
                "phase_plan": [
                    {"phase": s.phase.value, "duration_s": s.duration_s} for s in self.budget.plan
                ],
                **self.run_info,
            },
        )
        if "strategy_requested" in self.run_info:
            self._emit(
                "technical",
                {
                    "name": "strategy_fallback",
                    "requested": self.run_info["strategy_requested"],
                    "used": self.strategy.name,
                },
            )
        if self._disabled_oracles:
            self._emit("technical", {"name": "oracles_disabled", "oracles": self._disabled_oracles})

    def _preflight_setup_launch(self) -> str | None:
        self._go(RunState.PREFLIGHT)
        report = self.driver.preflight()
        self._emit("technical", {"name": "preflight", "report": report.model_dump(mode="json")})
        if report.blocked:
            self._go(RunState.ABORTED)
            return "preflight_blocked"
        self._go(RunState.SETUP)
        self.device = self.driver.device_info()
        self.app = self.driver.setup(self.target, self.network)
        self._go(
            RunState.LAUNCH,
            app=self.app.model_dump(mode="json"),
            device=self.device.model_dump(mode="json"),
        )
        self._launch()
        return None

    def _test_phases(self) -> str:
        while True:
            if self._stop_requests:
                return "interrupted"
            if self._stop_reason:
                return self._stop_reason
            phase = self.budget.advance_phase()
            if phase is None:
                return "budget_exhausted"
            if self.sm.state is not phase:
                self._go(phase)
            self._tick()

    # ------------------------------------------------------------ tek adım
    def _tick(self) -> None:
        screen = self.driver.get_screen()
        self._observe(screen)
        if not screen.is_target_app:
            self._recover("left_target_app" if self.driver.collect_telemetry().process_alive else "app_died")
            return
        if self.budget.allow_action(screen.screen_hash):
            action = self.strategy.next_action(screen, self.graph, self._rng, self.budget)
        else:
            action = None
        if action is None:
            action = Action(action_id="", type=ActionType.BACK, origin="explorer")
        self._perform(action, screen)

    def _observe(self, screen: ScreenState) -> None:
        if screen.screen_hash == self._last_screen:
            return
        self._last_screen = screen.screen_hash
        if screen.is_target_app:
            self.graph.visits[screen.screen_hash] = self.graph.visits.get(screen.screen_hash, 0) + 1
        self._emit(
            "screen_observed",
            {
                "screen_hash": screen.screen_hash,
                "window_name": screen.window_name,
                "foreground_app": screen.foreground_app,
                "is_target_app": screen.is_target_app,
                "element_count": len(screen.elements),
                "tree_available": screen.tree_available,
            },
        )

    def _perform(self, planned: Action, screen: ScreenState) -> None:
        action = planned.model_copy(
            update={"action_id": f"A{self._next_action:06d}", "screen_hash_before": screen.screen_hash}
        )
        self._next_action += 1
        self._emit("action_planned", {"action": action.model_dump(mode="json", exclude_none=True)})
        started = self.ctx.clock.now()  # korelasyon başlangıca göre: donmuş uygulamada eylem uzun sürer
        result = self.driver.perform(action)
        self._emit("action_performed", {"result": result.model_dump(mode="json", exclude_none=True)})
        self.budget.record_action(screen.screen_hash)
        self.action_log.append((started, action))
        self._since_reset.append(action.action_id)
        if action.target is not None:
            key = (screen.screen_hash, action.target.resource_id or action.target.structural_path)
            self.graph.tried[key] = self.graph.tried.get(key, 0) + 1
        self.ctx.clock.sleep(self.config.run.settle_ms / 1000)
        crashed = self._drain(context=None)
        if result.ok and not crashed:
            self.budget.reset_recoveries()
        if self.budget.actions_done % self.config.telemetry.sample_every_n_actions == 0:
            snapshot = self.driver.collect_telemetry()
            self._emit("telemetry", {"snapshot": snapshot.model_dump(mode="json")})

    def _launch(self) -> None:
        # Önceki süreçten kalan olaylar (ör. gecikmeli gelen çökme bloğu) "launch" sayılmasın.
        self._drain(context=None)
        self.driver.launch()
        self._since_reset = []
        self._drain(context="launch")

    def _recover(self, reason: str) -> None:
        resume = self.sm.state if self.sm.state in TEST_PHASES else None
        self._go(RunState.RECOVER)
        if not self.budget.record_recovery():
            self._emit(
                "recovery",
                {"reason": reason, "step": "give_up", "consecutive": self.budget.consecutive_recoveries},
            )
            self._stop_reason = "max_recoveries"
            return
        if reason == "app_died":
            step = "launch"
            self._launch()
        else:
            step = "foreground"
            self._perform(
                Action(action_id="", type=ActionType.FOREGROUND, origin="recovery"),
                self.driver.get_screen(),
            )
        self._emit(
            "recovery", {"reason": reason, "step": step, "consecutive": self.budget.consecutive_recoveries}
        )
        if resume is not None:
            self._go(resume)

    def _drain(self, context: str | None) -> bool:
        """Cihaz olaylarını yazar ve oracle'lara verir; çökme olduysa True."""
        crashed = False
        for notice in self.driver.drain_notices():
            self._emit("technical", {**notice, "source": "driver"})
        for device_event in self.driver.drain_events():
            data: dict[str, Any] = {"event": device_event.model_dump(mode="json")}
            if context:
                data["context"] = context
            crashed = crashed or device_event.type.value.startswith("crash")
            self._emit("device_event", data)
        return crashed

    # ------------------------------------------------------------ olay + oracle
    def _emit(self, kind: str, data: dict[str, Any]) -> int:
        event = self.writer.emit(kind, data)
        self.recent.append(event)
        if kind in _ORACLE_KINDS:
            self._dispatch(event)
        return event.seq

    def _dispatch(self, event: RunEvent) -> None:
        for oracle in self.oracles:
            for candidate in oracle.on_event(self._oracle_ctx, event):
                window = self.config.run.correlation_window_s + self._lookback(event)
                anchor = self._anchor(event)
                related = [a.action_id for t, a in self.action_log if anchor - window <= t <= anchor]
                finding = self.findings.submit(candidate, event.seq, related, list(self._since_reset))
                if finding is not None:
                    self.budget.record_finding()

    @staticmethod
    def _lookback(event: RunEvent) -> float:
        """ANR, tetikleyen girdiden en az 5 sn (yayın/servis 10+ sn) sonra ilan edilir: pencere genişler."""
        if event.kind == "device_event" and (event.data.get("event") or {}).get("type") == "anr":
            return ANR_LOOKBACK_S
        return 0.0

    def _anchor(self, event: RunEvent) -> float:
        """Korelasyon penceresinin sonu: cihaz olayının kendi zamanı (çökme asenkron olabilir; drain
        sonra gelir), yoksa şimdi. Gelecekteki bir zaman kabul edilmez."""
        now = self.ctx.clock.now()
        if event.kind == "device_event":
            stamp = (event.data.get("event") or {}).get("timestamp")
            if isinstance(stamp, int | float):
                return min(float(stamp), now)
        return now

    # ------------------------------------------------------------ durum
    def _go(self, target: RunState, **extra: Any) -> None:
        previous = self.sm.go(target)
        self._emit("phase_changed", {"from": previous.value, "to": target.value, **extra})

    def _teardown(self, reason: str) -> None:
        if self.sm.can(RunState.TEARDOWN):
            self._go(RunState.TEARDOWN, reason=reason)
        try:
            self.driver.teardown()
        except Exception as exc:  # teardown hatası raporu engellemesin
            self._emit("technical", {"name": "teardown_failed", "error": f"{type(exc).__name__}: {exc}"})

    def _finish(self, reason: str) -> None:
        self._emit(
            "run_finished",
            {
                "reason": reason,
                "actions": self.budget.actions_done,
                "findings": len(self.findings.findings),
                "findings_dropped": self.findings.dropped,
                "screens": len(self.graph.visits),
            },
        )
