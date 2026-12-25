"""A5 kabul ölçütleri — AegisTarget T01–T05 gerçek emülatörde doğru rule_id ile yakalanır.

Her test hatayı sürücü eylemleriyle tetikler, `drain_events()` olaylarını oracle'lardan geçirir ve
şunları doğrular: doğru kural, **bir hata → bir olay**, araç kaynaklı force-stop'ın ölüm sayılmaması.
"""

from __future__ import annotations

import random
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from aegis.core.clock import SystemClock
from aegis.core.config import RunConfig
from aegis.core.events import RunEvent
from aegis.core.findings import Confidence, FindingCandidate
from aegis.core.models import (
    Action,
    ActionType,
    DeviceEvent,
    DeviceEventType,
    Platform,
    ResetLevel,
    ScreenState,
    TargetSpec,
)
from aegis.drivers.android.adb import AdbClient
from aegis.drivers.android.driver import AndroidDriver
from aegis.oracles.anr import AnrOracle
from aegis.oracles.base import Oracle
from aegis.oracles.crash import CrashOracle
from aegis.oracles.memory_trend import MemoryTrendOracle
from aegis.oracles.process_death import ProcessDeathOracle

pytestmark = pytest.mark.device

ROOT = Path(__file__).resolve().parents[2]
AEGIS_APK = ROOT / "test-targets/android/AegisTarget/app/build/outputs/apk/debug/app-debug.apk"
PKG = "com.aegis.target"
CRASHES = {DeviceEventType.CRASH_MANAGED, DeviceEventType.CRASH_NATIVE, DeviceEventType.ANR}


class Ctx:
    def __init__(self) -> None:
        self.config = RunConfig()
        self.clock = SystemClock()
        self.app_id = PKG

    def recent_events(self, kinds: set[str], window_s: float) -> list[RunEvent]:
        return []

    def recent_actions(self, n: int) -> list[Action]:
        return []

    def canary_registry(self) -> Any:
        raise NotImplementedError


def judge(oracle: Oracle, events: list[DeviceEvent]) -> list[FindingCandidate]:
    ctx = Ctx()
    out: list[FindingCandidate] = []
    for seq, event in enumerate(events, 1):
        wrapped = RunEvent(
            seq=seq, ts=event.timestamp, kind="device_event", data={"event": event.model_dump(mode="json")}
        )
        out += oracle.on_event(ctx, wrapped)
    return out + oracle.finalize(ctx)


@pytest.fixture
def driver(adb: AdbClient, tmp_path: Path) -> Iterator[AndroidDriver]:
    if not AEGIS_APK.is_file():
        pytest.skip("AegisTarget derlenmemiş")
    config = RunConfig.model_validate({"platform": {"android": {"use_snapshot": False}}})
    instance = AndroidDriver(adb, config, SystemClock(), random.Random(0), tmp_path / "guard.json", "dev")
    instance.setup(TargetSpec(artifact_path=AEGIS_APK, platform=Platform.ANDROID), None)
    instance.reset_app_state(ResetLevel.CLEAR_DATA)  # A6: oturum hatırlanır; her test girişten başlar
    yield instance
    instance.teardown()
    assert instance.guard is not None
    assert instance.guard.is_clean()


def wait_for(driver: AndroidDriver, rid: str, attempts: int = 20) -> ScreenState:
    screen = driver.get_screen()
    for _ in range(attempts):
        if any(e.locator.resource_id == rid for e in screen.elements):
            return screen
        time.sleep(0.5)
        screen = driver.get_screen()
    seen = sorted({e.locator.resource_id or e.text for e in screen.elements})
    raise AssertionError(f"{rid} görünmedi: {screen.window_name} {seen[:15]}")


def tap(driver: AndroidDriver, rid: str) -> None:
    screen = wait_for(driver, rid)
    target = next(e for e in screen.elements if e.locator.resource_id == rid).locator
    result = driver.perform(Action(action_id="T", type=ActionType.TAP, target=target, origin="explorer"))
    assert result.ok, result.error_detail


def type_into(driver: AndroidDriver, rid: str, text: str) -> None:
    screen = wait_for(driver, rid)
    target = next(e for e in screen.elements if e.locator.resource_id == rid).locator
    result = driver.perform(
        Action(action_id="I", type=ActionType.INPUT_TEXT, target=target, payload=text, origin="fuzzer")
    )
    assert result.ok, result.error_detail
    assert driver.performer is not None
    driver.performer.hide_keyboard()


DEMO_EMAIL = "demo@aegis.test"
DEMO_PASSWORD = "Aegis-2026"


def login(driver: AndroidDriver) -> None:
    """A6: giriş zorunlu (demo hesabı); oturum açıksa uygulama doğrudan not listesini açar."""
    screen = driver.get_screen()
    if any(e.locator.resource_id == "new_note" for e in screen.elements):
        return
    type_into(driver, f"{PKG}:id/email", DEMO_EMAIL)
    type_into(driver, f"{PKG}:id/password", DEMO_PASSWORD)
    tap(driver, f"{PKG}:id/login_button")
    wait_for(driver, "new_note")


def collect(
    driver: AndroidDriver, until: set[DeviceEventType], timeout_s: float = 25.0, settle_s: float = 4.0
) -> list[DeviceEvent]:
    """Beklenen tür görülene kadar boşaltır; sonra `settle_s` daha (yinelenen olay olmadığını görmek için)."""
    events: list[DeviceEvent] = []
    deadline = time.monotonic() + timeout_s
    seen_at: float | None = None
    while time.monotonic() < deadline:
        events += driver.drain_events()
        if seen_at is None and any(e.type in until for e in events):
            seen_at = time.monotonic()
        if seen_at is not None and time.monotonic() - seen_at >= settle_s:
            break
        time.sleep(0.5)
    return [e for e in events if e.type is not DeviceEventType.SYSTEM_DIALOG]


def only(events: list[DeviceEvent], kind: DeviceEventType) -> DeviceEvent:
    crashes = [
        e for e in events if e.type in CRASHES | {DeviceEventType.PROCESS_DIED, DeviceEventType.OOM_KILL}
    ]
    assert [e.type for e in crashes] == [kind], crashes
    return crashes[0]


def test_detect_T01_long_title_crash(driver: AndroidDriver) -> None:
    login(driver)
    tap(driver, "new_note")
    type_into(driver, f"{PKG}:id/note_title", "x" * 5001)
    tap(driver, f"{PKG}:id/save_button")
    crash = only(collect(driver, {DeviceEventType.CRASH_MANAGED}), DeviceEventType.CRASH_MANAGED)
    assert crash.metadata["exception"] == "java.lang.IllegalArgumentException"
    assert crash.metadata["confirmed_by"] == ["am_crash"]
    [finding] = judge(CrashOracle(), [crash])
    assert finding.rule_id == "STAB-CRASH-001"
    assert finding.fingerprint_key.startswith(
        "java.lang.IllegalArgumentException|com.aegis.target.EditorFragment"
    )


def test_detect_T02_anr(driver: AndroidDriver) -> None:
    login(driver)
    tap(driver, "open_heavy")
    screen = wait_for(driver, "heavy_button")
    button = next(e for e in screen.elements if e.locator.resource_id == "heavy_button")
    driver.perform(Action(action_id="H", type=ActionType.TAP, target=button.locator, origin="explorer"))
    time.sleep(0.5)
    device = driver._connect()
    for _ in range(3):  # ana thread uyurken gelen dokunuşlar 5 sn içinde işlenemez
        device.click(540, 1600)
        time.sleep(1.0)
    events = collect(driver, {DeviceEventType.ANR}, timeout_s=40)
    anr = only(events, DeviceEventType.ANR)
    assert anr.metadata["category"] == "input"
    assert "HeavyActivity" in anr.metadata["activity"]
    [finding] = judge(AnrOracle(), [anr])
    assert finding.rule_id == "STAB-ANR-001"
    driver.get_screen()  # olası "yanıt vermiyor" diyaloğu politika ile kapatılır


def test_detect_T03_rotate_during_save(driver: AndroidDriver) -> None:
    login(driver)
    tap(driver, "new_note")
    type_into(driver, f"{PKG}:id/note_title", "rot")
    tap(driver, f"{PKG}:id/save_button")
    rotated = driver.perform(
        Action(action_id="R", type=ActionType.ROTATE, params={"orientation": "l"}, origin="stress")
    )
    assert rotated.ok
    events = collect(driver, {DeviceEventType.CRASH_MANAGED})
    driver.perform(
        Action(action_id="R2", type=ActionType.ROTATE, params={"orientation": "n"}, origin="stress")
    )
    crash = only(events, DeviceEventType.CRASH_MANAGED)
    assert crash.metadata["exception"] == "java.lang.IllegalStateException"
    [finding] = judge(CrashOracle(), [crash])
    assert finding.rule_id == "STAB-CRASH-001"
    assert finding.fingerprint_key == (
        "java.lang.IllegalStateException|com.aegis.target.EditorFragment.onViewCreated$lambda$N"
        "|com.aegis.target.EditorFragment$$ExternalSyntheticLambda.run"
    )  # D8 köprüsü ($r8$lambda$<karma>) atıldı: derlemeden bağımsız


def test_detect_T04_native_abort(driver: AndroidDriver) -> None:
    login(driver)
    tap(driver, "open_native")
    type_into(driver, "native_input", "boom")
    tap(driver, "native_run")
    crash = only(collect(driver, {DeviceEventType.CRASH_NATIVE}), DeviceEventType.CRASH_NATIVE)
    assert crash.metadata["signal"] == "SIGABRT"
    [finding] = judge(CrashOracle(), [crash])
    assert finding.rule_id == "STAB-CRASH-002"
    # API 34: SIGABRT|libc.so!abort|libaegisnative…; API 30'da önce libc.so!syscall frame'i gelir.
    assert finding.fingerprint_key.startswith("SIGABRT|")
    assert (
        "|libc.so!abort|libaegisnative.so!Java_com_aegis_target_NativeLib_check|" in finding.fingerprint_key
    )


def test_detect_T05_activity_leak(driver: AndroidDriver) -> None:
    login(driver)
    oracle = MemoryTrendOracle()
    ctx = Ctx()
    findings: list[FindingCandidate] = []
    seq = 0
    answers: list[dict[str, Any]] = []  # bellek dökümünün yanıtları; motor da kurala böyle verir (ADR 0061)

    def forward_answers() -> None:
        nonlocal seq
        for notice in driver.drain_notices():
            if notice.get("name") == "activity_holders":
                seq += 1
                answers.append(notice)
                oracle.on_event(ctx, RunEvent(seq=seq, ts=0, kind="technical", data=notice))

    for _ in range(4):
        tap(driver, "open_leaky")
        wait_for(driver, f"{PKG}:id/leaky_text")
        driver.perform(Action(action_id="B", type=ActionType.BACK, origin="explorer"))
        screen = wait_for(driver, "open_leaky")
        seq += 1
        oracle.on_event(
            ctx,
            RunEvent(
                seq=seq,
                ts=0,
                kind="screen_observed",
                data={
                    "window_name": screen.window_name,
                    "is_target_app": True,
                    "screen_hash": screen.screen_hash,
                },
            ),
        )
        snapshot = driver.collect_telemetry()
        assert snapshot.memory_kb is not None
        assert snapshot.memory_kb > 10_000
        assert snapshot.metrics["threads"] > 5
        seq += 1
        findings += oracle.on_event(
            ctx,
            RunEvent(seq=seq, ts=0, kind="telemetry", data={"snapshot": snapshot.model_dump(mode="json")}),
        )
        forward_answers()
    deadline = time.monotonic() + 90
    while not any(a.get("confirmed") for a in answers) and time.monotonic() < deadline:
        time.sleep(3)  # ikinci bakış en az 12 sn sonra
        driver.collect_telemetry()
        forward_answers()
    assert findings == []  # karar süreç bitince ya da koşu sonunda (ADR 0039)
    [finding] = oracle.finalize(ctx)
    assert finding.rule_id == "PERF-MEM-002"
    assert finding.fingerprint_key == "activity_leak|.LeakyActivity"
    assert finding.extra["held"] - finding.extra["base"] >= 2
    assert finding.confidence is Confidence.CONFIRMED, answers
    assert "LeakyActivity" in finding.description


def test_tool_force_stop_is_not_death_but_kill9_is(driver: AndroidDriver, adb: AdbClient) -> None:
    login(driver)
    driver.drain_events()
    driver.reset_app_state(ResetLevel.RESTART)
    wait_for(driver, "new_note")  # oturum hatırlanır
    assert collect(driver, set(), timeout_s=6) == []  # araç durdurdu: olay yok
    pid = adb.shell("pidof", PKG).stdout.strip()
    # Araç dışı ölüm: API 34'te run-as yeterli; API 30'da izin yok → emülatörün su'su.
    killed = adb.shell("run-as", PKG, "kill", "-9", pid, check=False).rc == 0
    if not killed and adb.shell("su", "0", "kill", "-9", pid, check=False).rc != 0:
        pytest.skip("süreci araç dışından öldürecek yol yok (run-as/su)")
    death = only(collect(driver, {DeviceEventType.PROCESS_DIED}), DeviceEventType.PROCESS_DIED)
    assert death.pid == int(pid)
    assert death.metadata["exit_reason"] == "SIGNALED"
    [finding] = judge(ProcessDeathOracle(), [death])
    assert finding.rule_id == "STAB-DEATH-001"


def test_survives_adb_server_restart(driver: AndroidDriver, adb: AdbClient) -> None:
    """`adb kill-server` koşu ortasında: akışlar yeniden başlar, sonraki çökme yine yakalanır."""
    login(driver)
    adb.run("kill-server", check=False)
    time.sleep(1.0)
    adb.wait_for_device(30)
    driver._u2 = None  # uiautomator2 bağlantısını tazele
    deadline = time.monotonic() + 30
    notices: list[dict[str, Any]] = []
    while time.monotonic() < deadline and not notices:
        notices += [n for n in driver.drain_notices() if n["name"] == "log_stream_restarted"]
        time.sleep(0.5)
    assert notices, "akış kopması bildirilmedi"
    time.sleep(2.0)  # akışların -T ile yeniden bağlanması
    tap(driver, "new_note")
    type_into(driver, f"{PKG}:id/note_title", "x" * 5001)
    tap(driver, f"{PKG}:id/save_button")
    crash = only(collect(driver, {DeviceEventType.CRASH_MANAGED}), DeviceEventType.CRASH_MANAGED)
    assert crash.metadata["exception"] == "java.lang.IllegalArgumentException"
