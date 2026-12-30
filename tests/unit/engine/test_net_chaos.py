"""A14: NET_CHAOS fazı uçtan uca (ADR 0033). Proxy ve cihaz taklittir; kaos kararlarını gerçek
`ChaosEngine` verir. Sahte uygulama açılışta `/notes`'u, "Yenile"de `/feed`'i ister ve `items` alanı
eksik gelince çöker (AegisTarget'taki T12'nin benzeri).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest

from aegis.core.clock import Clock, FakeClock
from aegis.core.config import ChaosConfig, RunConfig
from aegis.core.events import EventReader, RunEvent
from aegis.core.findings import Finding, Severity
from aegis.core.models import (
    Action,
    ActionResult,
    ActionType,
    Bounds,
    DeviceEvent,
    DeviceEventType,
    ElementType,
    Locator,
    NetworkMode,
    NetworkSpec,
    ScreenState,
    UIElement,
)
from aegis.core.network import ChaosPin, FlowChaos, FlowSummary
from aegis.core.severity import SeverityRules
from aegis.drivers.fake.app_model import FakeAppModel
from aegis.drivers.fake.driver import FakeDriver
from aegis.engine.net_chaos import MAX_FAILURES, PENDING_S, ChaosDriver
from aegis.engine.replay import ReplayPlan, load_script
from aegis.engine.screen_graph import ScreenGraph
from aegis.network.chaos import ChaosEngine, ChaosRules, Target, load_chaos_rules
from aegis.oracles.base import Oracle
from aegis.oracles.crash import CrashOracle
from aegis.oracles.network.chaos_resilience import ChaosResilienceOracle

from .helpers import run_fake

SHIPPED = load_chaos_rules(Path(__file__).resolve().parents[3] / "payloads/chaos_rules.yaml")
SEVERITY = SeverityRules(
    {"STAB-CRASH-001": Severity.HIGH, "STAB-CRASH-003": Severity.CRITICAL, "NET-CHAOS-*": Severity.HIGH}
)
MODEL: dict[str, Any] = {
    "app_id": "com.t",
    "start": "home",
    "screens": {
        "home": {"window": ".Main", "elements": [{"id": "open", "type": "button", "goto": "feed"}]},
        "feed": {"window": ".Feed", "elements": [{"id": "refresh", "type": "button"}]},
    },
}
STACK = """java.lang.RuntimeException: Unable to show notes
\tat com.t.Notes.show(Notes.kt:12)
Caused by: org.json.JSONException: No value for {field}
\tat org.json.JSONObject.get(JSONObject.java:400)
\tat com.t.Notes.{parser}(Notes.kt:40)
"""


class World:
    """Proxy ile uygulamayı birbirine bağlar."""

    def __init__(self, rules: ChaosRules, seed: int = 1, pin: ChaosPin | None = None) -> None:
        self.engine = ChaosEngine(rules, seed, pin)
        self.clock: Clock = FakeClock()
        self.started_at = 0.0
        self.active = False
        self.switched: list[bool] = []
        self.flows: list[FlowSummary] = []
        self.count = 0

    # ---- NetworkCapture
    def start(self) -> NetworkSpec:
        return NetworkSpec(mode=NetworkMode.SYSTEM_PROXY, proxy_host="127.0.0.1", proxy_port=8080)

    def watch_strings(self, values: tuple[str, ...]) -> None:
        return None

    def set_chaos(self, active: bool) -> None:
        if active != self.active:
            self.switched.append(active)
        self.active = active

    def drain(self) -> tuple[list[FlowSummary], list[dict[str, Any]]]:
        flows, self.flows = self.flows, []
        return flows, []

    def stop(self) -> str:
        return "graceful"

    def summarize(self, skip_host: Callable[[str], bool]) -> dict[str, Any]:
        return {"flows": self.count, "endpoints": 2, "hosts": {}}

    # ---- sunucu
    def request(self, path: str) -> dict[str, Any] | None:
        """Uygulamanın gördüğü gövde; kaos onu bozmuş olabilir. Ayrıştırılamıyorsa None."""
        body = json.dumps({"items": [{"id": 1, "title": "a"}], "total": 1})
        chaos, status, seen = None, 200, body
        target = Target("GET", "api.test", path, path, "application/json", body.encode())
        found = self.engine.decide(target) if self.active else None
        if found is not None:
            seen = found.body.decode() if found.body is not None else body
            status = getattr(found.effect, "code", 200)
            chaos = FlowChaos(
                rule_id=found.rule_id,
                effect=found.effect.type,
                field=found.field,
                detail=found.detail,
                original_status=200,
                original_body_excerpt=body,
            )
        self.count += 1
        now = self.clock.now() - self.started_at
        self.flows.append(
            FlowSummary(
                flow_id=f"N{self.count:06d}",
                ts_request=now,
                ts_response=now + 0.05,
                scheme="https",
                host="api.test",
                port=443,
                method="GET",
                path=path,
                path_template=path,
                status=status,
                resp_body_excerpt=seen,
                chaos=chaos,
            )
        )
        if status != 200:
            return None
        try:
            data = json.loads(seen)
        except ValueError:
            return None
        return data if isinstance(data, dict) else None


class App(FakeDriver):
    def __init__(self, world: World, bug: str | None = None) -> None:
        super().__init__(FakeAppModel.model_validate(MODEL), FakeClock())
        self.world = world
        self.bug = bug  # "refresh": yanıttan bağımsız, her yenilemede çöker

    def _show(self, path: str, parser: str, always: bool = False) -> None:
        data = self.world.request(path)
        if not always and (data is None or "items" in data):
            return
        self.clock.sleep(0.3)
        raw = STACK.replace("{field}", "items").replace("{parser}", parser)
        self._events.append(
            DeviceEvent(
                type=DeviceEventType.CRASH_MANAGED,
                timestamp=self.clock.now(),
                summary="RuntimeException: Unable to show notes",
                raw=raw,
            )
        )
        self._kill()

    def launch(self) -> None:
        fresh = not self._running
        super().launch()
        if fresh:
            self._show("/notes", "parseNotes")

    def perform(self, action: Action) -> ActionResult:
        result = super().perform(action)
        if action.type is ActionType.TAP and action.target and action.target.resource_id == "refresh":
            self._show("/feed", "parseFeed", always=self.bug == "refresh")
        return result


def settings(duration_s: int = 240, ratio: float = 0.5, **chaos: Any) -> RunConfig:
    return RunConfig.model_validate(
        {
            "run": {
                "duration_s": duration_s,
                "settle_ms": 500,
                "phase_ratios": {"explore": 1 - ratio, "fuzz": 0, "stress": 0, "net_chaos": ratio},
            },
            "network": {"enabled": True, "chaos": {"enabled": True, **chaos}},
        }
    )


def play(
    tmp_path: Path,
    world: World,
    *,
    bug: str | None = None,
    replay: ReplayPlan | None = None,
    cfg: RunConfig | None = None,
    name: str = "events.jsonl",
) -> tuple[Any, list[RunEvent]]:
    driver = App(world, bug)

    def share_clock(orch: Any) -> None:
        driver.clock = world.clock = orch.ctx.clock
        world.started_at = orch.writer.started_at

    oracles: list[Oracle] = [ChaosResilienceOracle(), CrashOracle()]
    result, events, _ = run_fake(
        tmp_path,
        MODEL,
        cfg=cfg or settings(),
        driver=driver,
        oracles=oracles,
        severity=SEVERITY,
        capture=world,
        evidence_root=tmp_path,
        on_orchestrator=share_clock,
        replay=replay,
        name=name,
    )
    return result, events


def by_rule(findings: tuple[Finding, ...], rule: str) -> list[Finding]:
    return [f for f in findings if f.rule_id == rule]


def phase_at(events: list[RunEvent], event: RunEvent) -> str:
    changes = [e for e in events if e.kind == "phase_changed" and e.seq < event.seq]
    return str(changes[-1].data["to"])


# ---------------------------------------------------------------- uçtan uca
@pytest.mark.parametrize("seed", [1, 2, 3])
def test_missing_field_crash_is_explained(tmp_path: Path, seed: int) -> None:
    world = World(SHIPPED, seed)
    result, events = play(tmp_path, world)
    crashes = by_rule(result.findings, "NET-CHAOS-001")
    assert len(crashes) == 2  # açılıştaki ve yenilemedeki ayrı iki ayrıştırma hatası
    found = crashes[0]
    assert found.severity is Severity.HIGH
    assert found.confidence == "confirmed"
    assert "`chaos.drop_field` → `items` alanı silindi → `JSONException: No value for items`" in (
        found.description
    )
    # Açılıştaki çökme kaostan: "uygulama açılmıyor" (kritik) bulgusu çıkmaz, çökme kuralı birleşir.
    assert {f.rule_id for f in result.findings} == {"NET-CHAOS-001"}
    assert [m.rule_id for m in found.merged] == ["STAB-CRASH-001"]
    assert found.origins == ("network",)

    # Kanıt: özgün ve bozulmuş yanıt aynı dosyada.
    refs = [
        e.data["ref"] for e in events if e.kind == "evidence" and e.data["finding_id"] == found.finding_id
    ]
    flow_ref = next(r for r in refs if r["kind"] == "network_flow")
    assert flow_ref["caption"].endswith("`items` alanı silindi")
    stored = json.loads((tmp_path / flow_ref["path"]).read_text(encoding="utf-8"))
    assert "items" in stored["chaos"]["original_body_excerpt"]
    assert "items" not in stored["resp_body_excerpt"]

    assert result.network is not None
    assert result.network["chaos"]["reopened"] > 1
    assert result.network["chaos"]["requests_repeated"] > 1


def test_chaos_is_limited_to_its_phase(tmp_path: Path) -> None:
    world = World(SHIPPED)
    _, events = play(tmp_path, world)
    spans: list[tuple[float, float]] = []
    changes = [e for e in events if e.kind == "phase_changed"]
    for change, following in pairwise(changes):
        if change.data["to"] == "net_chaos":
            spans.append((change.ts, following.ts))
    flows = [FlowSummary.model_validate(e.data["flow"]) for e in events if e.kind == "network_flow"]
    inside = [any(a <= f.ts_request <= b for a, b in spans) for f in flows]
    assert sum(f.chaos is not None for f in flows) > 5
    assert all(ok for f, ok in zip(flows, inside, strict=True) if f.chaos is not None)
    assert sum(not ok for ok in inside) > 5  # öteki fazlarda da trafik vardı
    assert world.active is False


def test_crash_that_also_happens_without_chaos_is_not_blamed_on_it(tmp_path: Path) -> None:
    result, events = play(tmp_path, World(SHIPPED), bug="refresh")
    ui = next(f for f in result.findings if f.rule_id == "STAB-CRASH-001")
    assert ui.merged == ()
    first = next(e for e in events if e.seq == ui.first_seen_seq)
    assert phase_at(events, first) == "explore"


def test_replay_disrupts_the_same_response_again(tmp_path: Path) -> None:
    result, _ = play(tmp_path, World(SHIPPED))
    for finding in by_rule(result.findings, "NET-CHAOS-001"):
        script = load_script(tmp_path, finding.finding_id)
        assert script.chaos is not None
        assert (script.chaos.rule_id, script.chaos.field) == ("chaos.drop_field", "items")
        assert script.subset(script.action_ids).chaos == script.chaos
        out = tmp_path / finding.finding_id
        out.mkdir()
        again, events = play(out, World(SHIPPED, 99, script.chaos), replay=ReplayPlan(script))
        assert again.reason == "replay_reproduced"
        assert again.findings[0].fingerprint == finding.fingerprint
        assert len([e for e in events if e.kind == "action_performed"]) <= 12


def test_same_seed_gives_same_events(tmp_path: Path) -> None:
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
        play(tmp_path / name, World(SHIPPED, 4))
    logs = [(tmp_path / n / "events.jsonl").read_bytes() for n in ("a", "b")]
    assert logs[0] == logs[1]
    assert len(list(EventReader(tmp_path / "a/events.jsonl"))) > 50


def test_chaos_phase_without_requests_explores(tmp_path: Path) -> None:
    """Açılış isteği yoksa uygulama yeniden açılmaz; istek kaynağı yoksa keşif sürer."""
    driver = ChaosDriver(ChaosConfig())
    assert driver.next_action(screen("a"), ScreenGraph()) is None
    driver.on_flow(flow(), 1.0, 1, None, launched=True)
    reopen = driver.next_action(screen("a"), ScreenGraph())
    assert reopen is not None
    assert (reopen.type, reopen.params["level"], reopen.origin) == (ActionType.RESET, "restart", "chaos")
    off = ChaosDriver(ChaosConfig(reopen_app=False))
    off.on_flow(flow(), 1.0, 1, None, launched=True)
    assert off.next_action(screen("a"), ScreenGraph()) is None


# ---------------------------------------------------------------- parçalar
def flow(chaos: bool = False, field: str | None = None, path: str = "/x", n: int = 1) -> FlowSummary:
    note = FlowChaos(rule_id="c.r", effect="status", field=field, detail="bozuldu", original_status=200)
    return FlowSummary(
        flow_id=f"N{n}",
        ts_request=1,
        scheme="https",
        host="api.test",
        port=443,
        method="GET",
        path=path,
        path_template=path,
        chaos=note if chaos else None,
    )


def screen(name: str, progress: bool = False) -> ScreenState:
    bounds = Bounds(x1=0, y1=0, x2=9, y2=9)
    spinner = UIElement(
        element_id="p",
        element_type=ElementType.UNKNOWN,
        bounds=bounds,
        locator=Locator(class_name="android.widget.ProgressBar", structural_path="0", bounds=bounds),
        attributes={"progress": True},
    )
    return ScreenState(
        screen_hash=name,
        abstraction_level=1,
        foreground_app="com.t",
        window_name=f".{name}",
        is_target_app=True,
        elements=(spinner,) if progress else (),
        captured_at=0,
    )


def tap(where: str, **params: Any) -> Action:
    bounds = Bounds(x1=0, y1=0, x2=9, y2=9)
    target = Locator(resource_id="b", class_name="x", structural_path="0", bounds=bounds)
    return Action(
        action_id="A1",
        type=ActionType.TAP,
        target=target,
        origin="explorer",
        screen_hash_before=where,
        params=params,
    )


def test_culprit_is_the_disruption_named_in_the_exception() -> None:
    driver = ChaosDriver(ChaosConfig())
    for seq, (at, name) in enumerate([(10.0, "items"), (11.0, "total"), (2.0, "items")], 1):
        driver.on_flow(flow(chaos=True, field=name, n=seq), at, seq, None, launched=False)
    blamed = driver.before(12.0, "JSONException: No value for items")
    assert [(c["seq"], c["after_s"]) for c in blamed] == [(1, 2.0), (2, 1.0)]  # 3.: pencere dışında
    assert [c["seq"] for c in driver.before(12.0, "NullPointerException")] == [2, 1]
    assert driver.before(10.5, "")[0]["seq"] == 1  # çökmeden sonra bozulan yanıt neden olamaz
    assert len(driver.before(10.5, "")) == 1
    assert [c["seq"] for c in driver.before(12.0, "items", started=10.5)] == [2]  # 1.: önceki süreçte
    assert [c["seq"] for c in driver.before(12.0, "items", started=13.0)] == [1, 2]  # eski sürecin çökmesi


def test_crash_right_after_a_restart_belongs_to_the_old_process() -> None:
    """Ölçüldü (koşu 52619798439, tohum 2): yanıt başlatmadan 0,04 sn önce, çökme 0,01 sn sonra."""
    driver = ChaosDriver(ChaosConfig())
    driver.on_flow(flow(chaos=True, field="items"), 9.96, 1, None, launched=False)
    assert [c["seq"] for c in driver.before(10.01, "items", started=10.0)] == [1]
    assert driver.before(11.1, "items", started=10.0) == []  # yeni süreç o yanıtı görmedi


def test_unclear_crash_does_not_hide_the_next_disrupted_one(tmp_path: Path) -> None:
    _, _, orch = run_fake(tmp_path, MODEL)
    now = orch.ctx.clock.now()
    crash = DeviceEvent(
        type=DeviceEventType.CRASH_MANAGED, timestamp=now, summary="x", raw=STACK, metadata={}
    ).model_dump(mode="json")

    def blame(started: float) -> bool:
        data: dict[str, Any] = {"event": crash}
        orch._started_at = started
        orch._blame_chaos(data, now)
        return "chaos" in data

    orch.chaos.on_flow(flow(chaos=True, field="items"), now - 3.0, 1, None, launched=False)
    assert not blame(now - 2.0)  # bozuk yanıtı önceki süreç aldı: neden belirsiz
    orch.chaos.on_flow(flow(chaos=True, field="items", n=2), now - 1.0, 2, None, launched=False)
    assert blame(now - 2.0)


def test_crash_without_any_disruption_is_never_blamed_on_the_network(tmp_path: Path) -> None:
    _, _, orch = run_fake(tmp_path, MODEL)
    now = orch.ctx.clock.now()
    event = DeviceEvent(type=DeviceEventType.CRASH_MANAGED, timestamp=now, summary="x", raw=STACK)
    first: dict[str, Any] = {"event": event.model_dump(mode="json")}
    orch._blame_chaos(first, now)
    orch.chaos.on_flow(flow(chaos=True, field="items"), now - 1.0, 1, None, launched=False)
    second: dict[str, Any] = {"event": event.model_dump(mode="json")}
    orch._blame_chaos(second, now)
    assert "chaos" not in first
    assert "chaos" not in second


def test_unreachable_source_is_given_up() -> None:
    driver = ChaosDriver(ChaosConfig())
    driver.on_flow(flow(), 1.0, 1, tap("far"), launched=False)
    driver.on_flow(flow(), 1.0, 1, tap("danger", dangerous=True), launched=False)
    graph = ScreenGraph()
    for _ in range(MAX_FAILURES):
        assert driver.next_action(screen("here"), graph) is None


def test_given_up_source_is_used_when_its_screen_comes_up() -> None:
    """Ölçüldü (WT14, koşu 52209812011): açılış hakkı bitince elenen kaynaklar fazın sonuna dek unutuldu;
    araç ana ekrana defalarca döndü, "Yenile"ye hiç basmadı."""
    driver, graph = ChaosDriver(ChaosConfig()), ScreenGraph()
    driver.on_flow(flow(path="/login"), 1.0, 1, None, launched=True)
    driver.on_flow(flow(path="/notes"), 1.0, 1, tap("home"), launched=False)
    away = [driver.next_action(screen("form"), graph) for _ in range(20)]
    assert [a.type for a in away if a is not None] == [ActionType.RESET] * 3
    action = driver.next_action(screen("home"), graph)
    assert action is not None
    assert action.type is ActionType.TAP


def test_unreachable_source_does_not_take_every_turn() -> None:
    """Cihazda görüldü (X13, tohum 91): her yeniden açılış başarısızlık sayacını sıfırlıyor, yolu olmayan
    kaynak hiç kullanılmadığı için yine en öne geçiyordu; arama düğmesine hiç sıra gelmedi."""
    driver = ChaosDriver(ChaosConfig())
    driver.on_flow(flow(path="/far"), 1.0, 1, tap("far"), launched=False)
    driver.on_flow(flow(path="/search"), 1.0, 1, tap("home"), launched=False)
    graph, taps = ScreenGraph(), 0
    for turn in range(20):
        driver.on_flow(flow(path="/notes"), 2.0 + turn, 2, None, launched=True)
        action = driver.next_action(screen("home"), graph)
        taps += action is not None and action.type is ActionType.TAP
    assert taps >= 3


def test_source_is_reached_from_another_state_of_its_window() -> None:
    """Ana ekranın kimliği liste dolunca değişir; "Yenile" ikisinde de görünüyorsa ikisinde de kullanılır."""
    template = tap("home")
    assert template.target is not None
    button = UIElement(
        element_id="b",
        element_type=ElementType.BUTTON,
        locator=template.target,
        bounds=Bounds(x1=0, y1=0, x2=9, y2=9),
        clickable=True,
        enabled=True,
    )
    graph = ScreenGraph()
    for name in ("home", "loading", "bare"):
        graph.observe(name, window_name=".Main", foreground_app="com.t")
    driver = ChaosDriver(ChaosConfig())
    driver.on_flow(flow(), 1.0, 1, template, launched=False)
    assert driver.next_action(screen("bare"), graph) is None  # düğme yok, yol da yok
    action = driver.next_action(screen("loading").model_copy(update={"elements": (button,)}), graph)
    assert action is not None
    assert (action.type, action.target) == (ActionType.TAP, template.target)


def test_requests_of_the_login_flow_count_as_launch() -> None:
    """Cihazda görüldü: `/notes` yalnızca girişten sonra istendi; kaos uygulamayı hiç yeniden açmadı (T12)."""
    driver = ChaosDriver(ChaosConfig())
    login = tap("login").model_copy(update={"origin": "setup_flow"})
    driver.on_flow(flow(path="/notes"), 1.0, 1, login, launched=False)
    reopen = driver.next_action(screen("home"), ScreenGraph())
    assert reopen is not None
    assert (reopen.type, reopen.params["level"]) == (ActionType.RESET, "restart")


def test_reopening_stops_when_the_app_sends_nothing_at_launch() -> None:
    """Oturum hatırlanınca giriş isteği açılışta yinelenmez; faz boş açılışlarla geçiyordu (WT14)."""
    driver = ChaosDriver(ChaosConfig())
    driver.on_flow(flow(path="/login"), 1.0, 1, None, launched=True)
    driver.on_flow(flow(path="/notes"), 1.0, 1, tap("home"), launched=False)
    turns = [driver.next_action(screen("home"), ScreenGraph()) for _ in range(20)]
    kinds = [action.type for action in turns if action is not None]
    assert kinds == [ActionType.RESET, ActionType.TAP] * 3 + [ActionType.TAP] * 5
    driver.on_flow(flow(path="/login"), 9.0, 1, None, launched=True)  # açılışta yine istek gitti
    later = [driver.next_action(screen("home"), ScreenGraph()) for _ in range(2)]
    assert ActionType.RESET in [action.type for action in later if action is not None]


def test_source_used_before_is_reached_again_by_restarting() -> None:
    driver = ChaosDriver(ChaosConfig())
    driver.on_flow(flow(), 1.0, 1, tap("home"), launched=False)
    graph = ScreenGraph()
    assert driver.next_action(screen("home"), graph) is not None
    assert driver.next_action(screen("home"), graph) is None  # keşif sırası
    back = driver.next_action(screen("dialog"), graph)  # dialog'dan home'a bilinen yol yok
    assert back is not None
    assert (back.type, back.params["chaos"]) == (ActionType.RESET, "return")
    again = driver.next_action(screen("home"), graph)
    assert again is not None
    assert again.type is ActionType.TAP


def test_app_is_reopened_every_other_turn() -> None:
    """Cihazda görüldü: çok uç noktalı arama düğmesi sırayı tutunca uygulama fazda bir kez açıldı (T12)."""
    driver = ChaosDriver(ChaosConfig())
    driver.on_flow(flow(), 1.0, 1, None, launched=True)
    for path in ("/search", "/search/page", "/notes"):
        driver.on_flow(flow(path=path), 1.0, 1, tap("search"), launched=False)
    turns = [driver.next_action(screen("search"), ScreenGraph()) for _ in range(12)]
    kinds = [action.type for action in turns if action is not None]
    # Açılışta istek gitmediği için üç açılıştan sonra yalnız dokunuş kalır.
    assert kinds == [ActionType.RESET, ActionType.TAP] * 3 + [ActionType.TAP]


def test_untried_endpoints_come_before_exploring_and_repeated_launch_crashes() -> None:
    """Ölçüldü (X13, tohum 85 ve 92): süre açılış çökmelerine gitti, aramaya hiç sıra gelmedi."""
    driver, graph = ChaosDriver(ChaosConfig()), ScreenGraph()
    driver.on_flow(flow(path="/notes"), 1.0, 1, None, launched=True)
    for where, path in (("far", "/login"), ("home", "/search"), ("home", "/search/page")):
        driver.on_flow(flow(path=path), 1.0, 1, tap(where), launched=False)
    first = driver.next_action(screen("home"), graph)
    assert first is not None
    assert first.type is ActionType.RESET
    driver.launch_crashed()
    driver.abort()
    second = driver.next_action(screen("home"), graph)
    assert second is not None
    assert (second.type, second.screen_hash_before) == (ActionType.TAP, "home")
    assert driver.next_action(screen("home"), graph) is None  # ulaşılabilen yeni uç nokta yok: keşif
    third = driver.next_action(screen("home"), graph)
    assert third is not None
    assert third.type is ActionType.RESET  # açılış bütünüyle bırakılmaz


def test_after_a_launch_crash_all_reachable_endpoints_are_tried_first() -> None:
    driver, graph = ChaosDriver(ChaosConfig()), ScreenGraph()
    driver.on_flow(flow(path="/notes"), 1.0, 1, None, launched=True)
    names = ("a", "b", "c")
    for name in names:
        driver.on_flow(flow(path=f"/{name}"), 1.0, 1, tap(name), launched=False)
    driver.launch_crashed()
    turns = [driver.next_action(screen(name), graph) for name in names]
    assert [a.screen_hash_before for a in turns if a is not None] == list(names)


def test_loading_is_not_awaited_when_the_phase_ends_first() -> None:
    driver = ChaosDriver(ChaosConfig(loading_timeout_s=15))
    driver.on_flow(flow(chaos=True), 10.0, 1, None, launched=False)
    feed = screen("feed", progress=True)
    assert driver.watch(feed, 10.0, True, left_s=12.0) == (None, None)
    assert driver.watch(feed, 10.0, True, left_s=20.0)[0] is not None
    assert driver.watch(feed, 16.0, True, left_s=14.0)[0] is not None  # başlayan bekleme sürer


def _asked() -> ChaosDriver:
    """Arama düğmesine az önce dokunuldu; yanıt henüz gelmedi."""
    driver = ChaosDriver(ChaosConfig(loading_timeout_s=15))
    driver.on_flow(flow(path="/search"), 1.0, 1, tap("search"), launched=False)
    assert driver.next_action(screen("search"), ScreenGraph()) is not None
    return driver


def test_late_answer_is_awaited_before_leaving_the_screen() -> None:
    driver = _asked()
    loading = screen("search", progress=True)
    assert driver.watch(loading, 10.0, active=True)[0] is not None
    assert driver.watch(loading, 14.0, active=True)[0] is not None
    driver.on_flow(flow(path="/search", chaos=True), 15.0, 9, None, launched=False)  # 5 sn gecikti
    now, found = 15.5, None
    while found is None:
        wait, found = driver.watch(loading, now, active=True)
        assert wait is not None or found is not None
        now += 1
    assert found["chaos"][0]["seq"] == 9


def test_answer_that_never_comes_is_not_awaited_forever() -> None:
    driver = _asked()
    loading = screen("search", progress=True)
    assert driver.watch(loading, 10.0, active=True)[0] is not None
    assert driver.watch(loading, 10.0 + PENDING_S, active=True) == (None, None)
    # Göstergesi olmayan ekranda ya da istek yokken beklenmez
    driver = _asked()
    assert driver.watch(screen("search"), 10.0, active=True) == (None, None)
    assert driver.watch(loading, 11.0, active=True) == (None, None)


def test_endless_loading_is_reported_once() -> None:
    driver = ChaosDriver(ChaosConfig(loading_timeout_s=3))
    driver.on_flow(flow(chaos=True), 10.0, 7, None, launched=False)
    now, waits, found = 10.5, 0, None
    while found is None:
        wait, found = driver.watch(screen("feed", progress=True), now, active=True)
        waits += wait is not None
        now += 1
    assert waits == 3
    assert (found["window_name"], found["waited_s"], found["chaos"][0]["seq"]) == (".feed", 3.0, 7)
    driver.on_flow(flow(chaos=True), now, 8, None, launched=False)
    assert driver.watch(screen("feed", progress=True), now, active=True) == (None, None)


def test_loading_that_ends_or_is_usual_is_not_reported() -> None:
    driver = ChaosDriver(ChaosConfig(loading_timeout_s=3))
    for now in (1.0, 2.0):  # kaos yokken de hep duran gösterge (ör. ilerleme çubuğu)
        driver.watch(screen("player", progress=True), now, active=False)
    driver.on_flow(flow(chaos=True), 10.0, 1, None, launched=False)
    assert driver.watch(screen("player", progress=True), 10.0, active=True) == (None, None)
    assert driver.watch(screen("feed", progress=True), 10.0, active=True)[0] is not None
    assert driver.watch(screen("feed"), 12.0, active=True) == (None, None)  # bitti
    assert driver.watch(screen("feed", progress=True), 13.5, active=True)[1] is None  # yeniden sayılır
    assert driver.watch(screen("other", progress=True), 60.0, active=False) == (None, None)
