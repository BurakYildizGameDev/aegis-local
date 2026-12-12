"""A12.1 ve A12.2 cihaz ölçütleri — dışa açık Activity ve deep link fuzz'ı gerçek emülatörde:

- zararlı karakterli extra değerleri ve anahtarları uygulamaya BAYTI BAYTINA ulaşır, cihaz kabuğunda hiçbir
  şey çalışmaz (K7; `AegisTarget` ExportedDebugActivity `user_id`'yi ekrana yazar),
- T10 (`user_id` extra'sı yok) ve T11 (`notes://open/abc`) → CMP-CRASH-001; X02/X03 (doğrulanmamış
  `redirect`/`url` parametresi) → DL-REDIR-001. Tek aksiyonluk repro'lar replay ile tekrarlanır,
- COMPONENTS fazı, sonundaki yeniden başlatma dahil, bütçesini aşmaz.
"""

from __future__ import annotations

import json
import random
import time
from pathlib import Path

import pytest

from aegis.cli.commands.run import component_setup
from aegis.core.clock import SystemClock
from aegis.core.config import RunConfig, default_config_dir
from aegis.core.events import EventReader, EventWriter
from aegis.core.intents import IntentExtra
from aegis.core.models import Platform, TargetSpec
from aegis.core.seeds import RunContext
from aegis.core.severity import load_severity_rules
from aegis.drivers.android.adb import AdbClient
from aegis.drivers.android.components import (
    COMPONENT_BAD_INTENT,
    COMPONENT_DENIED,
    COMPONENT_NOT_FOUND,
    DEEP_LINK_UNRESOLVED,
    ComponentError,
    ComponentLauncher,
)
from aegis.drivers.android.driver import AndroidDriver
from aegis.drivers.android.install import apk_paths, install, read_apk_meta
from aegis.drivers.android.ui import connect_u2
from aegis.engine.link_targets import BROWSABLE
from aegis.engine.orchestrator import Orchestrator, RunResult
from aegis.engine.replay import ReplayPlan, load_script
from aegis.engine.strategies.random_walk import RandomWalk
from aegis.oracles.crash import CrashOracle
from aegis.oracles.deep_link import DeepLinkRedirectOracle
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
    achieved = ComponentLauncher(adb, PKG).open_uri(f"notes://open/{payload}", (BROWSABLE,))
    assert achieved["rc"] == 0
    time.sleep(0.5)
    assert adb.shell("ls", CREATED, check=False).rc != 0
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


def _run(adb: AdbClient, root: Path, seed: int, replay: ReplayPlan | None = None) -> RunResult:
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
            oracles=[CrashOracle(), DeepLinkRedirectOracle()],
            strategy=RandomWalk(driver.capabilities()),
            ctx=RunContext(seed, clock),
            writer=writer,
            config=config,
            severity=load_severity_rules(default_config_dir() / "severity_rules.yaml"),
            target=TargetSpec(artifact_path=AEGIS_APK, platform=Platform.ANDROID),
            static=lambda: AndroidApkAnalyzer().analyze(AEGIS_APK, StaticContext(config.static)),
            components=component_setup(config),
            replay=replay,
        )
        if replay is None:  # yalnızca COMPONENTS fazı: sonraki fazlara geçilince durur
            original = orchestrator._components_phase

            def only_components() -> None:
                original()
                orchestrator.request_stop()

            orchestrator._components_phase = only_components  # type: ignore[method-assign]
        return orchestrator.run()


@pytest.mark.timeout(600)  # STATIC + COMPONENTS (30 sn) + dört kurulum ve replay
def test_injected_bugs_found_within_budget_and_replay(adb: AdbClient, tmp_path: Path) -> None:
    result = _run(adb, tmp_path / "run", seed=12)
    assert result.reason == "interrupted", result.error
    summary = result.components
    assert summary is not None
    assert summary["elapsed_s"] <= summary["budget_s"] == 30.0, summary
    assert summary["cases_run"] >= 5, summary
    assert summary["errors"] == {}, summary
    assert summary["delivered_to_existing"] == 0
    expected = {
        "T10": ("CMP-CRASH-001", "ExportedDebugActivity (java.lang.NullPointerException)"),
        "T11": ("CMP-CRASH-001", "DeepLinkActivity (java.lang.NumberFormatException)"),
        "X02": ("DL-REDIR-001", "dış uygulamada"),
        "X03": ("DL-REDIR-001", "uygulama içinde"),
    }
    titles = [(f.rule_id, f.title) for f in result.findings]
    targets = {}
    for bug, (rule, text) in expected.items():
        hits = [f for f in result.findings if f.rule_id == rule and text in f.title]
        assert len(hits) == 1, (bug, titles)
        targets[bug] = hits[0]
    assert not [f for f in result.findings if f.rule_id.startswith("STAB-CRASH")], titles
    assert len([f for f in result.findings if not f.rule_id.startswith("STATIC")]) == 4, titles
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
