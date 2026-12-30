from __future__ import annotations

from typing import Any

from aegis.core.clock import FakeClock
from aegis.core.config import RunConfig
from aegis.core.events import RunEvent
from aegis.core.findings import Confidence
from aegis.core.models import Action, Capability
from aegis.oracles.anr import AnrOracle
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


def device_event(kind: str, raw: str, *, metadata: dict[str, Any] | None = None, **extra: Any) -> RunEvent:
    event_data: dict[str, Any] = {"type": kind, "raw": raw, "summary": "s", "pid": 1}
    if metadata is not None:
        event_data["metadata"] = metadata
    return RunEvent(
        seq=9,
        ts=1.0,
        kind="device_event",
        data={"event": event_data, **extra},
    )


def test_managed_crash() -> None:
    [c] = CrashOracle().on_event(Ctx(), device_event("crash_managed", JAVA))
    assert c.rule_id == "STAB-CRASH-001"
    assert (
        c.fingerprint_key == "java.lang.IllegalStateException|com.t.EditorFragment.save"
    )  # uygulama frame'i
    assert c.related_seqs == (9,)
    assert c.title == "Uygulama çöktü: java.lang.IllegalStateException (EditorFragment.save)"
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


DOTNET = (
    "Application: AegisTargetWin.exe\n"
    "Description: The process was terminated due to an unhandled exception.\n"
    "Exception Info: System.ArgumentException: title too long\n"
    "   at System.Windows.Forms.Control.OnClick(EventArgs e)\n"
    "   at AegisTargetWin.EditorForm.Save() in C:\\src\\MainForm.cs:line 156\n"
    "   at AegisTargetWin.Program.Main(String[] args) in C:\\src\\Program.cs:line 37\n"
)


def test_managed_crash_dotnet_dispatch_and_fallback() -> None:
    ev = device_event("crash_managed", DOTNET, metadata={"stack_format": "dotnet"})
    [c] = CrashOracle().on_event(Ctx(app_id="AegisTargetWin"), ev)
    assert c.rule_id == "STAB-CRASH-001"
    assert (
        c.fingerprint_key
        == "System.ArgumentException|AegisTargetWin.EditorForm.Save|AegisTargetWin.Program.Main"
    )
    assert c.title == "Uygulama çöktü: System.ArgumentException (EditorForm.Save)"
    assert c.cwe == "CWE-248"
    assert c.merge_key == f"crash|{c.fingerprint_key}"

    # Ayrıştırılamayan dotnet izi mevcut root_exception geri düşüşünü korur.
    fallback_ev = device_event(
        "crash_managed",
        "unparseable",
        metadata={"stack_format": "dotnet", "root_exception": "CLR_EXCEPTION"},
    )
    [fb] = CrashOracle().on_event(Ctx(app_id="AegisTargetWin"), fallback_ev)
    assert fb.fingerprint_key == "CLR_EXCEPTION"
    assert fb.merge_key is None


def test_managed_crash_without_dotnet_format_keeps_android_java_path() -> None:
    # stack_format yoksa Android/Java yolu değişmez; .NET 1026 izi Java yoluna düşer.
    [java_c] = CrashOracle().on_event(Ctx(), device_event("crash_managed", JAVA, metadata={}))
    assert java_c.fingerprint_key == "java.lang.IllegalStateException|com.t.EditorFragment.save"

    no_fmt = device_event("crash_managed", DOTNET, metadata={"root_exception": "System.ArgumentException"})
    [dot_c] = CrashOracle().on_event(Ctx(app_id="AegisTargetWin"), no_fmt)
    assert dot_c.fingerprint_key == "System.ArgumentException"


def test_native_crash_windows_signal_metadata() -> None:
    ev = device_event(
        "crash_native",
        "AegisTargetNative.exe+00001825 (0xC0000409)",
        metadata={"signal": "STATUS_STACK_BUFFER_OVERRUN|aegistargetnative.exe"},
    )
    [c] = CrashOracle().on_event(Ctx(app_id="AegisTargetNative"), ev)
    assert c.rule_id == "STAB-CRASH-002"
    assert c.fingerprint_key == "STATUS_STACK_BUFFER_OVERRUN|aegistargetnative.exe"
    assert c.title == "Native çökme: STATUS_STACK_BUFFER_OVERRUN"
    assert c.merge_key == "crash|STATUS_STACK_BUFFER_OVERRUN|aegistargetnative.exe"


def test_native_crash_under_arm_translation_is_only_possible() -> None:
    """Unity turu 51664491012: ARM oyunlar x86 emülatörde SIGILL ile çöktü; hata oyunun olmayabilir."""
    [plain] = CrashOracle().on_event(Ctx(), device_event("crash_native", NATIVE, metadata={}))
    [translated] = CrashOracle().on_event(
        Ctx(), device_event("crash_native", NATIVE, metadata={"translated": True})
    )
    assert plain.confidence is Confidence.CONFIRMED
    assert "ARM" not in plain.description
    assert translated.confidence is Confidence.POSSIBLE
    assert "Gerçek bir telefonda doğrulayın" in translated.description


def test_known_flutter_accessibility_crash_is_only_possible() -> None:
    """AppFlowy: aynı dokunuşlarla UIA okuması açıkken 4 çökme, kapalıyken 0 (ADR 0069)."""
    [crash] = CrashOracle().on_event(
        Ctx(), device_event("crash_native", NATIVE, metadata={"flutter_accessibility": True})
    )
    assert crash.confidence is Confidence.POSSIBLE
    assert "ekran okuyucu kapalıyken" in crash.description


def test_launch_crash_without_required_hardware_is_only_possible() -> None:
    """Kör tur: NFC'yi şart koşan uygulama NFC'siz emülatörde açılışta çöktü; hata uygulamanın değil."""
    meta = {"missing_features": ["android.hardware.nfc"]}
    oracle = CrashOracle()
    loop = RunEvent(
        seq=12,
        ts=9.0,
        kind="recovery",
        data={"step": "crash_loop_detected", "fingerprint_key": "X|a", "launches": 3},
    )
    [plain] = oracle.on_event(Ctx(), loop)
    [later] = oracle.on_event(Ctx(), device_event("crash_managed", JAVA, metadata=meta))
    [launch] = oracle.on_event(Ctx(), device_event("crash_managed", JAVA, metadata=meta, context="launch"))
    [marked] = oracle.on_event(Ctx(), loop)
    assert (plain.confidence, later.confidence) == (Confidence.CONFIRMED, Confidence.CONFIRMED)
    assert (launch.confidence, marked.confidence) == (Confidence.POSSIBLE, Confidence.POSSIBLE)
    assert "android.hardware.nfc" in launch.description
    assert "android.hardware.nfc" in marked.description
    assert "bozuk veriyi" not in marked.description


def test_anr_under_arm_translation_is_only_possible() -> None:
    meta = {"reason": "Input dispatching timed out"}
    [plain] = AnrOracle().on_event(Ctx(), device_event("anr", "", metadata=meta))
    [translated] = AnrOracle().on_event(Ctx(), device_event("anr", "", metadata={**meta, "translated": True}))
    assert plain.confidence is Confidence.CONFIRMED
    assert translated.confidence is Confidence.POSSIBLE
    assert translated.fingerprint_key == plain.fingerprint_key


def test_service_crash_is_named_after_the_exception_not_the_attached_trace() -> None:
    """Ölçüldü (LibreFit): başlık `android.app.StackTrace` yazıyordu; o istisna değil, eklenen izdir."""
    late = "android.app.RemoteServiceException$ForegroundServiceDidNotStartInTimeException"
    trace = "android.app.StackTrace"
    raw = (
        f"FATAL EXCEPTION: main\n{late}: x\n\tat android.app.ActivityThread.main(ActivityThread.java:1)\n"
        f"Caused by: {trace}: Last startServiceCommon() call for this service was made here\n"
        "\tat android.app.ContextImpl.startServiceCommon(ContextImpl.java:1952)\n"
        "\tat com.t.lib.Manager.updateFocus(Manager.kt:48)\n"
    )
    meta = {"exception": late, "root_exception": trace}
    [found] = CrashOracle().on_event(Ctx("com.t.app"), device_event("crash_managed", raw, metadata=meta))
    assert found.title == f"Uygulama çöktü: {late}"
    assert found.extra["root_cause"] == late
    assert "Servisi başlatan kod: `com.t.lib.Manager.updateFocus(Manager.kt:48)`" in found.description
    assert found.fingerprint_key.startswith(trace)  # eski raporlarla karşılaştırma bozulmaz
