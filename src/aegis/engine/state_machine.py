"""Koşu durum makinesi — TDD-1 §6.1, TDD-2 §10 faz sırası.

    INIT → PREFLIGHT → STATIC? → SETUP → LAUNCH → SETUP_FLOWS? → COMPONENTS?
         → EXPLORE ⇄ FUZZ → STRESS → NET_CHAOS → TEARDOWN → REPORT → DONE
    Her test fazından RECOVER'a girilir ve geri dönülür; blocker → ABORTED.

Soru işaretli durumlar atlanabilir (statik analiz kapalı, setup flow yok, bileşen yeteneği yok).
İzinsiz geçiş `IllegalTransition` fırlatır: motor hatası koşuyu sessizce yanlış yola sokmasın.
"""

from __future__ import annotations

from enum import StrEnum


class RunState(StrEnum):
    INIT = "init"
    PREFLIGHT = "preflight"
    STATIC = "static"
    SETUP = "setup"
    LAUNCH = "launch"
    SETUP_FLOWS = "setup_flows"
    COMPONENTS = "components"
    EXPLORE = "explore"
    FUZZ = "fuzz"
    STRESS = "stress"
    NET_CHAOS = "net_chaos"
    REPLAY = "replay"  # (A10) kayıtlı aksiyonların yeniden oynatılması (ADR 0024)
    RECOVER = "recover"
    TEARDOWN = "teardown"
    REPORT = "report"
    DONE = "done"
    ABORTED = "aborted"


TEST_PHASES: frozenset[RunState] = frozenset(
    {
        RunState.COMPONENTS,
        RunState.EXPLORE,
        RunState.FUZZ,
        RunState.STRESS,
        RunState.NET_CHAOS,
        RunState.REPLAY,
    }
)
_AFTER_LAUNCH = {RunState.SETUP_FLOWS, *TEST_PHASES, RunState.TEARDOWN}

_TRANSITIONS: dict[RunState, frozenset[RunState]] = {
    RunState.INIT: frozenset({RunState.PREFLIGHT, RunState.TEARDOWN}),
    RunState.PREFLIGHT: frozenset({RunState.STATIC, RunState.SETUP, RunState.ABORTED, RunState.TEARDOWN}),
    RunState.STATIC: frozenset({RunState.SETUP, RunState.TEARDOWN}),
    RunState.SETUP: frozenset({RunState.LAUNCH, RunState.TEARDOWN}),
    RunState.LAUNCH: frozenset(_AFTER_LAUNCH),
    RunState.SETUP_FLOWS: frozenset({*TEST_PHASES, RunState.TEARDOWN}),
    RunState.RECOVER: frozenset({*TEST_PHASES, RunState.SETUP_FLOWS, RunState.TEARDOWN}),
    RunState.TEARDOWN: frozenset({RunState.REPORT, RunState.DONE}),
    RunState.REPORT: frozenset({RunState.DONE}),
    RunState.ABORTED: frozenset({RunState.TEARDOWN, RunState.DONE}),
    RunState.DONE: frozenset(),
}
for _phase in TEST_PHASES:
    _TRANSITIONS[_phase] = frozenset({*TEST_PHASES, RunState.RECOVER, RunState.TEARDOWN} - {_phase})


class IllegalTransition(RuntimeError):
    pass


class StateMachine:
    def __init__(self) -> None:
        self.state = RunState.INIT
        self.history: list[RunState] = [RunState.INIT]
        self._resume: RunState | None = None

    def can(self, target: RunState) -> bool:
        return target in _TRANSITIONS[self.state]

    def go(self, target: RunState) -> RunState:
        """Geçişi yapar ve ÖNCEKİ durumu döndürür."""
        if not self.can(target):
            raise IllegalTransition(f"{self.state.value} → {target.value} geçişi izinli değil")
        previous = self.state
        if target is RunState.RECOVER:
            self._resume = previous
        self.state = target
        self.history.append(target)
        return previous

    @property
    def resume_phase(self) -> RunState | None:
        """RECOVER'dan sonra dönülecek test fazı."""
        return self._resume

    @property
    def finished(self) -> bool:
        return self.state is RunState.DONE

    @staticmethod
    def allowed(source: RunState) -> frozenset[RunState]:
        return _TRANSITIONS[source]
