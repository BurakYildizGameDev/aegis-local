from __future__ import annotations

from typing import Any

from aegis.core.clock import FakeClock
from aegis.core.config import RunConfig
from aegis.core.events import RunEvent
from aegis.core.models import Action, Capability
from aegis.oracles.base import CanaryLookup
from aegis.oracles.crash import CrashOracle

JAVA = (
    "FATAL EXCEPTION: main\nProcess: com.t, PID: 1\njava.lang.IllegalStateException: x\n"
    "\tat androidx.fragment.app.Fragment.requireContext(Fragment.java:1)\n"
    "\tat com.t.EditorFragment.save(EditorFragment.kt:42)\n"
)
NATIVE = "signal 6 (SIGABRT)\nbacktrace:\n  #00 pc 01 /data/app/com.t/lib/libx.so (boom+4)\n"


class Ctx:
    def __init__(self, app_id: str | None = "com.t") -> None:
        self.config = RunConfig()
        self.clock = FakeClock()
        self.app_id = app_id

    def recent_events(self, kinds: set[str], window_s: float) -> list[RunEvent]:
        return []

    def recent_actions(self, n: int) -> list[Action]:
        return []

    def canary_registry(self) -> CanaryLookup:
        raise NotImplementedError


def device_event(kind: str, raw: str, **extra: Any) -> RunEvent:
    return RunEvent(
        seq=9,
        ts=1.0,
        kind="device_event",
        data={"event": {"type": kind, "raw": raw, "summary": "s", "pid": 1}, **extra},
    )


def test_managed_crash() -> None:
    [c] = CrashOracle().on_event(Ctx(), device_event("crash_managed", JAVA))
    assert c.rule_id == "STAB-CRASH-001"
    assert (
        c.fingerprint_key == "java.lang.IllegalStateException|com.t.EditorFragment.save"
    )  # uygulama frame'i
    assert c.related_seqs == (9,)
    assert c.title == "Uygulama çöktü: java.lang.IllegalStateException"
    assert c.cwe == "CWE-248"
    assert "screenshot_now" in c.evidence_requests


def test_without_app_id_uses_first_frames() -> None:
    [c] = CrashOracle().on_event(Ctx(app_id=None), device_event("crash_managed", JAVA))
    assert c.fingerprint_key.startswith("java.lang.IllegalStateException|androidx.fragment")


def test_native_and_launch() -> None:
    [native] = CrashOracle().on_event(Ctx(), device_event("crash_native", NATIVE))
    assert native.rule_id == "STAB-CRASH-002"
    assert native.fingerprint_key == "SIGABRT|libx.so!boom"
    assert native.cwe is None
    [launch] = CrashOracle().on_event(Ctx(), device_event("crash_native", NATIVE, context="launch"))
    assert launch.rule_id == "STAB-CRASH-003"
    assert launch.title.endswith("(başlatma sırasında)")
    [launch_managed] = CrashOracle().on_event(Ctx(), device_event("crash_managed", JAVA, context="launch"))
    assert launch_managed.rule_id == "STAB-CRASH-003"


def test_ignores_other_events() -> None:
    oracle = CrashOracle()
    assert oracle.on_event(Ctx(), device_event("anr", "x")) == []
    assert oracle.on_event(Ctx(), RunEvent(seq=1, ts=0, kind="telemetry", data={})) == []
    assert oracle.on_event(Ctx(), RunEvent(seq=1, ts=0, kind="device_event", data={})) == []
    assert Capability.CRASH_EVENTS in oracle.required_capabilities
    assert oracle.finalize(Ctx()) == []
