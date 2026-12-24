"""A12 cihaz ölçütleri — dışa açık bileşen ve deep link fuzz'ı gerçek emülatörde:

- zararlı karakterli extra değerleri ve anahtarları uygulamaya BAYTI BAYTINA ulaşır, cihaz kabuğunda hiçbir
  şey çalışmaz (K7; `AegisTarget` ExportedDebugActivity `user_id`'yi ekrana yazar),
- T10 (`user_id` extra'sı yok) ve T11 (`notes://open/abc`) → CMP-CRASH-001; X02/X03 (doğrulanmamış
  `redirect`/`url` parametresi) → DL-REDIR-001. Tek aksiyonluk repro'lar replay ile tekrarlanır,
- COMPONENTS fazı, sonundaki yeniden başlatma dahil, bütçesini aşmaz.
"""

from __future__ import annotations

import contextlib
import json
import random
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from aegis.cli.commands.run import component_setup
from aegis.core.clock import SystemClock
from aegis.core.config import RunConfig, default_config_dir
from aegis.core.events import EventReader, EventWriter
from aegis.core.findings import Severity
from aegis.core.hints import StaticResult
from aegis.core.intents import IntentExtra
from aegis.core.models import Action, ActionType, Platform, TargetSpec
from aegis.core.seeds import RunContext
from aegis.core.severity import load_severity_rules
from aegis.drivers.android.adb import AdbClient
from aegis.drivers.android.components import (
    COMPONENT_BAD_INTENT,
    COMPONENT_DENIED,
    COMPONENT_NOT_FOUND,
    DEEP_LINK_UNRESOLVED,
    PROVIDER_ERROR,
    PROVIDER_NO_FILES,
    ComponentError,
    ComponentLauncher,
)
from aegis.drivers.android.driver import AndroidDriver
from aegis.drivers.android.install import apk_paths, install, read_apk_meta
from aegis.drivers.android.ui import connect_u2
from aegis.engine.orchestrator import Orchestrator, RunResult
from aegis.engine.replay import ReplayPlan, load_script
from aegis.engine.strategies.random_walk import RandomWalk
from aegis.oracles.crash import CrashOracle
from aegis.oracles.deep_link import DeepLinkRedirectOracle
from aegis.oracles.provider import ProviderLeakOracle
from aegis.static.android_apk import AndroidApkAnalyzer
from aegis.static.base import StaticContext

from .test_android_a6_device import AEGIS_APK, LOGIN_FLOW, PKG

pytestmark = [
    pytest.mark.device,
    pytest.mark.skipif(not AEGIS_APK.is_file(), reason="AegisTarget derlenmemiş"),
]
DEBUG = f"{PKG}.ExportedDebugActivity"
SENTINEL = "/data/local/tmp/aegis_never"
CREATED = "/data/local/tmp/aegis_injected"
HOSTILE: list[str] = json.loads(
    (Path(__file__).resolve().parents[1] / "fixtures/android/hostile_payloads.json").read_text("utf-8")
)
# Tırnaklama bozulursa dosya oluşturacak değerler (zararsız, yalnızca /data/local/tmp).
INJECTIONS = [
    f"'; touch {CREATED}; '",
    f"$(touch {CREATED})",
    f"`touch {CREATED}`",
    f"x\ntouch {CREATED}\n",
    f'"; touch {CREATED}; "',
    f"x && touch {CREATED}",
    f"x > {CREATED}",
    "--user 99",
    "-n com.android.settings/.Settings",
    "a\\,b",
]


@pytest.fixture(scope="module")
def ui(adb: AdbClient):  # type: ignore[no-untyped-def]
    install(adb, apk_paths(AEGIS_APK), package=PKG)
    device = connect_u2(adb.serial or "")
    yield device
    adb.shell("am", "force-stop", PKG)


def _shown_user(ui, timeout_s: float = 8.0) -> str | None:  # type: ignore[no-untyped-def]
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        node = ui(packageName=PKG, className="android.widget.TextView", textStartsWith="debug: user=")
        if node.exists:
            text: str = node.get_text()
            return text.removeprefix("debug: user=").rsplit(" notes=", 1)[0]
        time.sleep(0.2)
    return None


@pytest.mark.parametrize("payload", [p for p in [*HOSTILE, *INJECTIONS] if "\x00" not in p])
def test_hostile_extra_reaches_app_literally(adb: AdbClient, ui, payload: str) -> None:  # type: ignore[no-untyped-def]
    adb.shell("rm", "-f", SENTINEL, CREATED, check=False)
    adb.shell("am", "force-stop", PKG)
    achieved = ComponentLauncher(adb, PKG).start_activity(
        DEBUG,
        extras=[
            IntentExtra(key="user_id", type="string", value=payload),
            IntentExtra(key=payload or "k", type="string", value="anahtar"),
        ]
        if payload != "user_id"
        else [IntentExtra(key="user_id", type="string", value=payload)],
    )
    assert achieved["rc"] == 0
    assert _shown_user(ui) == payload
    for path in (SENTINEL, CREATED):
        assert adb.shell("ls", path, check=False).rc != 0, path


@pytest.mark.parametrize("payload", INJECTIONS)
def test_hostile_uri_runs_nothing(adb: AdbClient, ui, payload: str) -> None:  # type: ignore[no-untyped-def]
    adb.shell("rm", "-f", CREATED, check=False)
    adb.shell("am", "force-stop", PKG)
    achieved = ComponentLauncher(adb, PKG).open_uri(
        f"notes://open/{payload}", ("android.intent.category.BROWSABLE",)
    )
    assert achieved["rc"] == 0
    time.sleep(0.5)
    assert adb.shell("ls", CREATED, check=False).rc != 0
    adb.shell("am", "force-stop", PKG)


@pytest.mark.parametrize("payload", INJECTIONS)
def test_hostile_provider_and_service_input_runs_nothing(adb: AdbClient, ui, payload: str) -> None:  # type: ignore[no-untyped-def]
    adb.shell("rm", "-f", CREATED, check=False)
    launcher = ComponentLauncher(adb, PKG)
    extra = IntentExtra(key="account", type="string", value=payload)
    attempts = (
        lambda: launcher.query_provider(f"content://{PKG}.history/{payload}"),
        lambda: launcher.query_provider(f"content://{PKG}.history/", payload, payload),
        lambda: launcher.read_provider(f"content://{PKG}.notes/{payload}", "localhost"),
        lambda: launcher.start_service(f"{PKG}.SyncService", extras=[extra]),
        lambda: launcher.send_broadcast(f"{PKG}.ImportReceiver", payload, [extra]),
    )
    for attempt in attempts:
        with contextlib.suppress(ComponentError):  # geçersiz SQL/dosya hatası beklenir; komut çalışmamalı
            attempt()
    assert adb.shell("ls", CREATED, check=False).rc != 0
    adb.shell("am", "force-stop", PKG)


def test_provider_shape_and_error_codes(adb: AdbClient, ui) -> None:  # type: ignore[no-untyped-def]
    launcher = ComponentLauncher(adb, PKG)
    notes = launcher.query_provider(f"content://{PKG}.notes/")
    assert (notes["rows"], notes["columns"]) == (2, ["_id", "title", "body"])
    assert launcher.query_provider(f"content://{PKG}.history/")["rows"] == 0
    for action, code in (
        (lambda: launcher.query_provider(f"content://{PKG}.yok/"), COMPONENT_NOT_FOUND),
        (lambda: launcher.read_provider(f"content://{PKG}.history/x", "y"), PROVIDER_NO_FILES),
        (lambda: launcher.query_provider(f"content://{PKG}.history/", where="'"), PROVIDER_ERROR),
        (lambda: launcher.start_service(f"{PKG}.Yok"), COMPONENT_NOT_FOUND),
    ):
        with pytest.raises(ComponentError) as err:
            action()
        assert err.value.code == code


def test_crashed_service_is_not_restarted(adb: AdbClient, ui) -> None:  # type: ignore[no-untyped-def]
    """Sistem çöken servisi 1 sn sonra yeniden başlatır. Durdurma o ana denk gelse de ardından gönderilen
    yayın kaybolmamalı ve üçüncü bir çökme olmamalı."""
    launcher = ComponentLauncher(adb, PKG)
    for delay in (0.8, 1.2, 1.3, 1.4, 1.6):  # servis ~0,3 sn'de çöker: 1,3 sn yeniden başlatma anıdır
        adb.shell("am", "force-stop", PKG)
        # Tampon silinmez, fark sayılır: API 30'da `logcat -b crash -c` önceki denemenin kaydını bırakıyor.
        before = adb.shell("logcat", "-d", "-b", "crash").stdout
        launcher.start_service(f"{PKG}.SyncService")
        time.sleep(delay)
        launcher.stop_app()
        launcher.send_broadcast(f"{PKG}.ImportReceiver")
        time.sleep(2.5)
        log = adb.shell("logcat", "-d", "-b", "crash").stdout
        receiver, service = (
            log.count(text) - before.count(text)
            for text in (
                "Unable to start receiver com.aegis.target.ImportReceiver",
                "Unable to start service",
            )
        )
        assert receiver == 1, (delay, log)
        assert 1 <= service <= 2, (delay, log)
        adb.shell("am", "force-stop", PKG)


def test_unresolved_uri(adb: AdbClient, ui) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(ComponentError) as err:
        ComponentLauncher(adb, PKG).open_uri("notes://elsewhere/1")
    assert err.value.code == DEEP_LINK_UNRESOLVED


def test_long_extra_and_fresh_instance(adb: AdbClient, ui) -> None:  # type: ignore[no-untyped-def]
    launcher = ComponentLauncher(adb, PKG)
    adb.shell("am", "force-stop", PKG)
    for value in ("ilk", "ikinci"):  # bileşen zaten en üstteyken de YENİ örnek açılır
        achieved = launcher.start_activity(
            DEBUG, extras=[IntentExtra(key="user_id", type="string", value=value)]
        )
        assert "delivered_to_existing" not in achieved
        time.sleep(1.0)
        assert _shown_user(ui) == value
    achieved = launcher.start_activity(
        DEBUG, extras=[IntentExtra(key="user_id", type="string", value="A", repeat=10_000)]
    )
    time.sleep(1.5)
    assert len(_shown_user(ui) or "") == 10_000


def test_error_codes(adb: AdbClient, ui) -> None:  # type: ignore[no-untyped-def]
    launcher = ComponentLauncher(adb, PKG)
    for name, code in ((f"{PKG}.SettingsActivity", COMPONENT_DENIED), (f"{PKG}.Nope", COMPONENT_NOT_FOUND)):
        with pytest.raises(ComponentError) as err:
            launcher.start_activity(name)
        assert err.value.code == code
    with pytest.raises(ComponentError) as err:  # model bunu engeller; doğrulamayı atlayarak denenir
        launcher.start_activity(
            DEBUG, extras=[IntentExtra.model_construct(key="n", type="int", value=2**40, repeat=1)]
        )
    assert err.value.code == COMPONENT_BAD_INTENT


def _run(
    adb: AdbClient,
    root: Path,
    seed: int,
    replay: ReplayPlan | None = None,
    only: str | None = None,
    then: Callable[[Orchestrator], None] | None = None,
    idle: bool = False,
) -> RunResult:
    """`only`: yalnızca bu bileşen denenir. `then`: bileşen fazından sonra, durmadan önce çalışır.
    `idle`: faz başlamadan uygulama arka plana alınır ve sistem onu boşta sayar."""

    def analyze() -> StaticResult:
        result = AndroidApkAnalyzer().analyze(AEGIS_APK, StaticContext(config.static))
        if only is None:
            return result
        kept = tuple(c for c in result.hints.exported_components if c.name == only)
        return result.model_copy(
            update={"hints": result.hints.model_copy(update={"exported_components": kept})}
        )

    root.mkdir()
    config = RunConfig.model_validate({"run": {"duration_s": 300}, "setup_flows": LOGIN_FLOW})
    clock = SystemClock()
    driver = AndroidDriver(
        adb,
        config,
        clock,
        random.Random(0),
        root / "guard.json",
        root.name,
        apk_meta=read_apk_meta(AEGIS_APK),
    )
    with EventWriter(root / "events.jsonl", clock) as writer:
        orchestrator = Orchestrator(
            driver=driver,
            oracles=[CrashOracle(), DeepLinkRedirectOracle(), ProviderLeakOracle()],
            strategy=RandomWalk(driver.capabilities()),
            ctx=RunContext(seed, clock),
            writer=writer,
            config=config,
            severity=load_severity_rules(default_config_dir() / "severity_rules.yaml"),
            target=TargetSpec(artifact_path=AEGIS_APK, platform=Platform.ANDROID),
            static=analyze,
            components=component_setup(config),
            replay=replay,
        )
        if replay is None:  # yalnızca COMPONENTS fazı: sonraki fazlara geçilince durur
            original = orchestrator._components_phase

            def only_components() -> None:
                if idle:
                    adb.shell("input", "keyevent", "KEYCODE_HOME")
                    time.sleep(1)
                    adb.shell("am", "make-uid-idle", PKG)
                original()
                if then is not None:
                    then(orchestrator)
                orchestrator.request_stop()

            orchestrator._components_phase = only_components  # type: ignore[method-assign]
        return orchestrator.run()


def _tap_sample_link(orchestrator: Orchestrator) -> None:
    """Ana ekrandaki "Örnek" düğmesi (X04): T11 ile aynı stack, bu kez arayüzden."""
    screen = orchestrator._screen()
    button = next(e for e in screen.elements if e.locator.resource_id == "open_link")
    orchestrator._perform(
        Action(action_id="", type=ActionType.TAP, target=button.locator, origin="explorer"), screen
    )
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline and not any(f.merged for f in orchestrator.findings.findings):
        time.sleep(0.5)
        orchestrator._drain(context=None)


@pytest.mark.timeout(300)
def test_background_start_refusal_is_not_a_finding(adb: AdbClient, tmp_path: Path) -> None:
    """RefreshReceiver arka planda servis başlatır; sistem reddeder ve süreç ölür. Bulgu değildir."""
    adb.shell("cmd", "deviceidle", "tempwhitelist", "-r", PKG, check=False)
    result = _run(adb, tmp_path / "run", seed=3, only=f"{PKG}.RefreshReceiver", idle=True)
    assert result.components is not None
    assert result.components["system_refusals"] >= 1, result.components
    assert [f.title for f in result.findings if "CRASH" in f.rule_id] == []


@pytest.mark.timeout(900)  # STATIC + COMPONENTS (30 sn) + bulgu başına kurulum ve replay
def test_injected_bugs_found_within_budget_and_replay(adb: AdbClient, tmp_path: Path) -> None:
    result = _run(adb, tmp_path / "run", seed=12, then=_tap_sample_link)
    assert result.reason == "interrupted", result.error
    summary = result.components
    assert summary is not None
    assert summary["elapsed_s"] <= summary["budget_s"] == 30.0, summary
    assert summary["cases_run"] >= 5, summary
    assert set(summary["errors"]) <= {"PROVIDER_NO_FILES", "PROVIDER_ERROR"}, summary
    assert summary["delivered_to_existing"] == 0
    expected = {
        "T10": ("CMP-CRASH-001", "ExportedDebugActivity (java.lang.NullPointerException)"),
        "T11": ("CMP-CRASH-001", "DeepLinkActivity (java.lang.NumberFormatException)"),
        "X02": ("DL-REDIR-001", "dış uygulamada"),
        "X03": ("DL-REDIR-001", "uygulama içinde"),
        "X05": ("CMP-CRASH-001", "SyncService (java.lang.NullPointerException)"),
        "X06": ("CMP-CRASH-001", "ImportReceiver (java.lang.NullPointerException)"),
        "X07": ("CMP-PROV-001", "SQL enjeksiyonu: HistoryProvider"),
        "X08": ("CMP-PROV-001", "klasör dışındaki dosyayı açıyor: NotesProvider"),
        "X09": ("CMP-PROV-001", "veri döndürüyor: NotesProvider"),
    }
    titles = [(f.rule_id, f.title) for f in result.findings]
    targets = {}
    for bug, (rule, text) in expected.items():
        hits = [f for f in result.findings if f.rule_id == rule and text in f.title]
        assert len(hits) == 1, (bug, titles)
        targets[bug] = hits[0]
    assert not [f for f in result.findings if f.rule_id.startswith("STAB-CRASH")], titles
    assert len([f for f in result.findings if not f.rule_id.startswith("STATIC")]) == 9, titles
    # Sistemin çöken servisi yeniden başlatması sayılmaz: çökme sayısı deneme sayısını aşamaz.
    assert targets["X05"].occurrences <= summary["cases_by_component"][f"{PKG}.SyncService"], summary
    # X04: arayüzden gelen aynı çökme ayrı bulgu değildir; yüksek olan şiddet geçerlidir.
    shared = targets["T11"]
    assert set(shared.origins) == {"deep_link", "ui"}, shared
    assert [m.rule_id for m in shared.merged] == ["STAB-CRASH-001"]
    assert shared.severity is Severity.HIGH
    # Statik belirti ile dinamik kanıt birbirine bağlıdır.
    static = {f.finding_id: f for f in result.findings if f.rule_id == "STATIC-AND-007"}
    assert [i for i in targets["X09"].linked if i in static], targets["X09"]
    phases = [
        e.data["to"] for e in EventReader(tmp_path / "run" / "events.jsonl") if e.kind == "phase_changed"
    ]
    assert "components" in phases
    assert "recover" not in phases

    for bug, target in targets.items():
        assert target.repro is not None
        assert len(target.repro.action_ids) == 1, bug
        script = load_script(tmp_path / "run", target.finding_id)
        replayed = _run(adb, tmp_path / f"replay_{bug}", seed=12, replay=ReplayPlan(script=script))
        assert replayed.reason == "replay_reproduced", (bug, replayed.error)
        assert target.fingerprint in {f.fingerprint for f in replayed.findings}, bug
