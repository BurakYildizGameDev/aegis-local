"""Ekran soyutlama (TDD-1 §7.1), ekran grafiği (§7.2), stratejiler (§7.3) ve setup flow birimleri."""

from __future__ import annotations

import random
from typing import Any

import pytest

from aegis.core.clock import FakeClock
from aegis.core.config import ExploreSection, FlowCondition, FlowLocator, SetupFlow
from aegis.core.models import (
    Action,
    ActionResult,
    ActionType,
    Bounds,
    Capability,
    DeviceInfo,
    ElementType,
    Locator,
    Platform,
    ScreenState,
    UIElement,
)
from aegis.engine.image_hash import average_hash, hamming
from aegis.engine.recovery import crash_key
from aegis.engine.screen_abstraction import (
    ScreenAbstraction,
    content_digest,
    level_hash,
    normalize_text,
    observed_texts,
)
from aegis.engine.screen_graph import ScreenGraph, action_signature
from aegis.engine.setup_flows import SetupFlowRunner, condition_holds, match_locator
from aegis.engine.strategies.candidates import ActionPolicy, build_candidates
from aegis.engine.strategies.coordinate_grid import CoordinateGrid
from aegis.engine.strategies.registry import STRATEGIES
from aegis.engine.strategies.unvisited_first import STALE_LIMIT, UnvisitedFirst, window_key
from aegis.engine.strategies.weighted_novelty import WeightedNovelty

PKG = "com.t"
CAPS = frozenset(Capability)
B = Bounds(x1=0, y1=0, x2=100, y2=50)


def el(
    path: str,
    rid: str | None = None,
    text: str = "",
    cls: str = "android.widget.Button",
    **flags: Any,
) -> UIElement:
    flags.setdefault("clickable", True)
    return UIElement(
        element_id=path,
        element_type=ElementType.BUTTON,
        text=text,
        bounds=B,
        locator=Locator(resource_id=rid, text=text or None, class_name=cls, structural_path=path, bounds=B),
        **flags,
    )


def screen(*elements: UIElement, window: str = ".Main", app: str = PKG, tree: bool = True) -> ScreenState:
    return ScreenState(
        screen_hash="s:driver",
        abstraction_level=1,
        foreground_app=app,
        window_name=window,
        is_target_app=app == PKG,
        elements=elements,
        tree_available=tree,
        captured_at=0.0,
    )


# ---------------------------------------------------------------- normalizasyon / seviyeler
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Sipariş 12345", "Sipariş #"),
        ("ali@example.com yazdı", "<email> yazdı"),
        ("Son giriş 2026-12-10 14:35", "Son giriş <dt>"),
        ("Saat 09:41", "Saat <dt>"),
        ("token eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9", "token <tok>"),
        ("  çok   boşluk  ", "çok boşluk"),
        ("Merhaba AEGIS-CANARY-7f3a", "Merhaba <canary>"),
    ],
)
def test_normalize_text(raw: str, expected: str) -> None:
    assert normalize_text(raw, canaries=["AEGIS-CANARY-7f3a"]) == expected


def test_l1_ignores_texts_and_list_length_l2_sees_static_texts() -> None:
    list_ = el("0/2", "list", cls="RecyclerView", clickable=False, scrollable=True)
    base = [
        el("0/0", "save", "Kaydet"),
        el("0/1", "title", "", cls="EditText", clickable=False, editable=True),
    ]
    items = [el(f"0/2/{i}", "item", f"Not {i}") for i in range(5)]
    a = screen(*base, list_, *items[:3])
    b = screen(*base, list_, *items)  # liste daha uzun
    c = screen(el("0/0", "save", "Gönder"), base[1], list_, *items[:3])  # buton etiketi farklı
    assert level_hash(a, 1) == level_hash(b, 1) == level_hash(c, 1)
    assert level_hash(a, 2) == level_hash(b, 2)  # liste içeriği L2'ye girmez
    assert level_hash(a, 2) != level_hash(c, 2)
    typed = screen(base[0], base[1].model_copy(update={"text": "kullanıcı girdisi"}), list_, *items[:3])
    assert level_hash(typed, 2) == level_hash(a, 2)  # kullanıcı girdisi L2'ye girmez
    assert content_digest(typed) != content_digest(a)  # ama içerik değişti (etki var)


def test_l3_sees_checked_state_and_l0_only_window() -> None:
    off = screen(el("0/0", "dark", "Karanlık", checkable=True, checked=False))
    on = screen(el("0/0", "dark", "Karanlık", checkable=True, checked=True))
    assert level_hash(off, 2) == level_hash(on, 2)
    assert level_hash(off, 3) != level_hash(on, 3)
    assert level_hash(off, 0) == level_hash(screen(el("0/9", "other")), 0)
    assert level_hash(off, 0).startswith("s0:")


def test_foreign_package_elements_do_not_enter_hash() -> None:
    dialog = el("1/0", "android:id/button1", "İzin ver").model_copy(
        update={"attributes": {"package": "com.android.permissioncontroller"}}
    )
    plain = screen(el("0/0", "save", "Kaydet"))
    with_dialog = screen(el("0/0", "save", "Kaydet"), dialog)
    assert level_hash(plain, 2) == level_hash(with_dialog, 2)


def test_adaptive_refinement_switches_one_l1_to_l2() -> None:
    abstraction = ScreenAbstraction("auto", refine_threshold=2)
    variants = [
        screen(el("0/0", "t", cls="TextView", clickable=False, text=f"Başlık {c}"), el("0/1", "go"))
        for c in "ABC"
    ]
    first = [abstraction.identify(s)[1] for s in variants]
    assert first == [1, 1, 2]  # 3. farklı L2 eşiği (2) geçer
    assert abstraction.identify(variants[0]) == (level_hash(variants[0], 2), 2)
    other = screen(el("0/0", "x"), window=".Other")
    assert abstraction.identify(other)[1] == 1  # başka L1 etkilenmez
    fixed = ScreenAbstraction(3)
    assert fixed.identify(variants[0]) == (level_hash(variants[0], 3), 3)
    no_tree = screen(tree=False)
    assert fixed.identify(no_tree) == ("s:driver", 1)
    assert fixed.apply(no_tree) is no_tree


def test_observed_texts_skip_input_and_password() -> None:
    s = screen(
        el("0/0", "msg", "Bir hata oluştu"),
        el("0/1", "pw", "gizli", editable=True, clickable=False),
        el("0/2", "pw2", "••••", password=True),
        el("0/3", "img", "", content_desc="Profil fotoğrafı"),
    )
    assert observed_texts(s) == ["Bir hata oluştu", "Profil fotoğrafı"]


# ---------------------------------------------------------------- grafik
def tap(rid: str, before: str, text: str | None = None) -> Action:
    loc = Locator(resource_id=rid, text=text, class_name="Button", structural_path="0/0", bounds=B)
    return Action(
        action_id="A1", type=ActionType.TAP, target=loc, origin="explorer", screen_hash_before=before
    )


def test_action_signature_is_stable_and_ignores_bounds_and_payload() -> None:
    a = tap("save", "s1")
    moved = a.model_copy(
        update={"target": a.target.model_copy(update={"bounds": Bounds(x1=5, y1=5, x2=9, y2=9)})}
    )  # type: ignore[union-attr]
    assert action_signature(a) == action_signature(moved) == "tap:id=save"
    typed = Action(action_id="", type=ActionType.INPUT_TEXT, target=a.target, payload="x", origin="fuzzer")
    assert action_signature(typed) == action_signature(typed.model_copy(update={"payload": "y"}))
    noid = Locator(text="Tamam", class_name="Button", structural_path="0/3", bounds=B)
    assert action_signature(Action(action_id="", type=ActionType.TAP, target=noid, origin="explorer")) == (
        "tap:Button|text=Tamam"
    )
    back = Action(action_id="", type=ActionType.BACK, origin="explorer")
    assert action_signature(back) == "back"
    scroll = Action(action_id="", type=ActionType.SCROLL, params={"direction": "down"}, origin="explorer")
    assert action_signature(scroll) == "scroll:down"


def test_graph_bfs_path_and_export() -> None:
    g = ScreenGraph()
    for h in ("home", "list", "detail", "settings"):
        g.observe(h)
    g.observe("browser", is_target_app=False)
    g.record("home", tap("open", "home"), "list")
    g.record("list", tap("item", "list"), "detail")
    g.record("home", tap("cfg", "home"), "settings")
    g.record("home", tap("web", "home"), "browser")
    g.record("detail", Action(action_id="", type=ActionType.BACK, origin="recovery"), "list")
    path = g.path_to("detail", "home")
    assert path is not None
    assert [a.target.resource_id for a in path] == ["open", "item"]  # type: ignore[union-attr]
    assert g.path_to("home", "home") == []
    assert g.path_to("home", "detail") is None  # kurtarma aksiyonu yol şablonu değildir
    assert g.path_to("browser", "home") is None  # dış uygulamaya yol planlanmaz
    assert g.reachable("home") == {"home": 0, "list": 1, "settings": 1, "detail": 2}
    assert g.root == "home"
    g.mark_faulty("home", "tap:id=open")
    data = g.to_json()
    assert {e["action"] for e in data["edges"] if e["faulty"]} == {"tap:id=open"}
    assert data["root"] == "home"
    assert g.summary() == {"screens": 4, "nodes": 5, "edges": 5}


# ---------------------------------------------------------------- stratejiler
def test_policy_avoid_and_dangerous_candidates() -> None:
    explore = ExploreSection(avoid_patterns=["(?i)satın al"])
    policy = ActionPolicy.from_config(explore)
    s = screen(el("0/0", "buy", "Satın al"), el("0/1", "logout", "Çıkış"), el("0/2", "ok", "Tamam"))
    cands = build_candidates(s, CAPS, policy, random.Random(1), include_rotate=True)
    sigs = {c.signature: c.dangerous for c in cands}
    assert "tap:id=buy" not in sigs
    assert sigs["tap:id=logout"] is True
    assert sigs["tap:id=ok"] is False
    assert {"rotate", "back"} <= set(sigs)
    risky = next(c for c in cands if c.dangerous)
    assert risky.action.params["dangerous"] is True


def test_policy_reads_field_hint() -> None:
    """(W9) Adsız denetimin komşu etiketi `hint`'tedir (Windows); kaçınma kalıbı ona da bakar."""
    policy = ActionPolicy.from_config(ExploreSection(avoid_patterns=["(?i)^language$"]))
    assert policy.classify(el("0/0", hint="Language")) == "avoid"
    assert policy.classify(el("0/1", hint="Theme")) == "ok"


def test_unvisited_first_tries_new_actions_then_navigates_to_frontier() -> None:
    explore = ExploreSection(dangerous_probability=0.0)
    strategy = UnvisitedFirst(frozenset({Capability.TAP, Capability.BACK}), explore)
    g = ScreenGraph()
    home = screen(el("0/0", "a", "A"), el("0/1", "b", "B"))
    home = home.model_copy(update={"screen_hash": "home"})
    other = screen(el("0/0", "x", "X"), window=".Other").model_copy(update={"screen_hash": "other"})
    g.observe("home")
    rng = random.Random(3)
    picked = set()
    for _ in range(2):
        action = strategy.next_action(home, g, rng, _Budget())
        assert action is not None
        picked.add(action_signature(action))
        g.record(
            "home",
            action.model_copy(update={"screen_hash_before": "home"}),
            "other" if "a" in action_signature(action) else "home",
        )
    assert picked == {"tap:id=a", "tap:id=b"}
    # "other"da denenmemiş aksiyon var, home doymuş değil ama frontier önce: yol planı A ile gider
    g.observe("other")
    strategy.next_action(other, g, rng, _Budget())  # other'ın frontier'ı kaydedilir
    nav = strategy.next_action(home, g, rng, _Budget())
    assert nav is not None
    assert action_signature(nav) == "tap:id=a"


def test_unvisited_first_penalizes_faulty_actions_and_delegates_without_tree() -> None:
    strategy = UnvisitedFirst(
        frozenset({Capability.TAP, Capability.BACK}), ExploreSection(dangerous_probability=0)
    )
    g = ScreenGraph()
    s = screen(el("0/0", "heavy", "Ağır"), el("0/1", "ok", "Tamam")).model_copy(update={"screen_hash": "h"})
    g.observe("h")
    for rid in ("heavy", "ok"):
        g.record("h", tap(rid, "h"), "h")
    g.mark_faulty("h", "tap:id=heavy")
    rng = random.Random(0)
    choices = {
        action_signature(a) for a in (strategy.next_action(s, g, rng, _Budget()) for _ in range(10)) if a
    }
    assert "tap:id=heavy" not in choices
    grid_action = strategy.next_action(screen(tree=False), g, rng, _Budget())
    assert grid_action is not None
    assert grid_action.target is None or grid_action.target.class_name == "grid"


def test_weighted_novelty_and_registry() -> None:
    strategy = WeightedNovelty(CAPS, ExploreSection())
    g = ScreenGraph()
    s = screen(el("0/0", "new", "Yeni"), el("0/1", "old", "Eski")).model_copy(update={"screen_hash": "h"})
    g.observe("h")
    g.observe("ext", is_target_app=False)
    for _ in range(5):
        g.record("h", tap("old", "h"), "ext")
    cands = build_candidates(s, CAPS, strategy.policy, random.Random(0), include_rotate=True)
    weights = {c.signature: strategy.weight("h", c, g) for c in cands}
    assert weights["tap:id=new"] > 10 * weights["tap:id=old"]
    assert strategy.next_action(s, g, random.Random(1), _Budget()) is not None
    assert set(STRATEGIES.names()) >= {
        "random_walk",
        "unvisited_first",
        "weighted_novelty",
        "coordinate_grid",
    }


def test_coordinate_grid_cells_skip_status_bar() -> None:
    grid = CoordinateGrid(CAPS, ExploreSection(grid={"rows": 2, "cols": 3}))
    grid.on_device(
        DeviceInfo(
            platform=Platform.FAKE,
            device_id="d",
            os_version="1",
            screen_width=300,
            screen_height=1000,
            is_emulator=True,
        )
    )
    cells = grid.cells()
    assert len(cells) == 6
    assert min(b.y1 for _, b in cells) == 80
    assert max(b.y2 for _, b in cells) == 1000
    g = ScreenGraph()
    rng = random.Random(2)
    seen = set()
    for _ in range(6):
        action = grid.next_action(screen(tree=False), g, rng, _Budget())
        assert action is not None
        assert action.target is not None
        seen.add(action.target.structural_path)
        g.record("s:driver", action, "s:driver")
    assert len(seen) == 6  # denenmemiş hücreler önce


def test_coordinate_grid_stays_inside_the_window_viewport() -> None:
    """(W9) Windows'ta ızgara hedef pencerenin istemci alanına kurulur (üst pay yok)."""
    grid = CoordinateGrid(CAPS, ExploreSection(grid={"rows": 2, "cols": 2}))
    viewport = Bounds(x1=100, y1=200, x2=500, y2=600)
    cells = grid.cells(viewport)
    assert [p for p, _ in cells] == ["grid/0/0", "grid/0/1", "grid/1/0", "grid/1/1"]
    assert cells[0][1] == Bounds(x1=100, y1=200, x2=300, y2=400)
    assert cells[-1][1] == Bounds(x1=300, y1=400, x2=500, y2=600)
    action = grid.next_action(
        screen(tree=False).model_copy(update={"viewport": viewport}),
        ScreenGraph(),
        random.Random(1),
        _Budget(),
    )
    assert action is not None
    assert action.target is not None
    if action.type is ActionType.TAP:
        assert action.target.bounds is not None
        x, y = action.target.bounds.center
        assert 100 <= x < 500
        assert 200 <= y < 600


def test_average_hash_distinguishes_images() -> None:
    from io import BytesIO

    from PIL import Image

    def png(color_left: int) -> bytes:
        img = Image.new("L", (64, 64), 0)
        for x in range(32):
            for y in range(64):
                img.putpixel((x, y), color_left)
        buf = BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()

    a, b = average_hash(png(255)), average_hash(png(255))
    flipped = average_hash(png(0))
    assert a is not None
    assert a == b
    assert flipped is not None
    assert hamming(a, flipped) > 16
    assert average_hash(b"not an image") is None


# ---------------------------------------------------------------- setup flow birimleri
def test_flow_locator_matching_and_conditions() -> None:
    e = el("0/0", "com.t:id/email", "x@y.z", cls="EditText")
    assert match_locator(e, FlowLocator(resource_id="email"))
    assert match_locator(e, FlowLocator(resource_id="com.t:id/email", class_name="EditText"))
    assert not match_locator(e, FlowLocator(text="başka"))
    assert match_locator(e, FlowLocator(text_contains="Y.Z"))
    s = screen(e, window=".LoginActivity")
    assert condition_holds(
        s, FlowCondition(window_name_contains="Login", element=FlowLocator(resource_id="email"))
    )
    assert not condition_holds(s, FlowCondition(element_gone=FlowLocator(resource_id="email")))
    with pytest.raises(ValueError, match="en az bir"):
        FlowLocator()
    with pytest.raises(ValueError, match="ya action ya da expect"):
        SetupFlow.model_validate({"steps": [{}]})
    with pytest.raises(ValueError, match="locator gerekli"):
        SetupFlow.model_validate({"steps": [{"action": "tap"}]})


class _Budget:
    remaining_s = 100.0
    actions_done = 0


class _Host:
    def __init__(self, screens: list[ScreenState]) -> None:
        self.clock = FakeClock()
        self.screens = screens
        self.performed: list[tuple[Action, bool]] = []
        self.events: list[tuple[str, dict[str, Any]]] = []

    def flow_screen(self) -> ScreenState:
        return self.screens[0] if len(self.screens) == 1 else self.screens.pop(0)

    def flow_perform(self, action: Action, secret: bool) -> ActionResult:
        self.performed.append((action, secret))
        return ActionResult(action_id="", ok=True, started_at=0.0, ended_at=0.0)

    def flow_event(self, name: str, **data: Any) -> None:
        self.events.append((name, data))


def test_flow_runner_waits_for_element_and_expect_timeout() -> None:
    login = screen(el("0/0", "pw", cls="EditText", clickable=False, editable=True), window=".Login")
    home = screen(el("0/0", "x"), window=".Main")
    flow = SetupFlow.model_validate(
        {
            "when": ["after_launch", "after_clear_data"],
            "steps": [
                {"action": "input_text", "locator": {"resource_id": "pw"}, "value": "p", "secret": True},
                {"action": "wait", "ms": 200},
                {"action": "back"},
                {"expect": {"window_name_contains": "Main", "timeout_s": 2}},
            ],
        }
    )
    host = _Host([screen(window=".Splash"), login, login, home])
    runner = SetupFlowRunner({"login": flow}, host)
    assert runner.has(["after_clear_data"])
    assert not runner.has(["after_snapshot"])
    [outcome] = runner.run(["after_clear_data", "after_launch"])
    assert outcome.status == "ok"
    assert [(a.type, s) for a, s in host.performed] == [
        (ActionType.INPUT_TEXT, True),
        (ActionType.BACK, False),
    ]
    assert host.events[-1] == (
        "setup_flow_done",
        {"flow": "login", "triggers": ["after_clear_data", "after_launch"], "steps": 4},
    )
    stuck = _Host([login])
    [outcome] = SetupFlowRunner(
        {
            "f": SetupFlow.model_validate(
                {"steps": [{"expect": {"window_name_contains": "Main", "timeout_s": 1}}]}
            )
        },
        stuck,
    ).run(["after_launch"])
    assert outcome.status == "failed"
    assert stuck.clock.now() >= 1.0


def test_crash_key_normalizes_like_oracle() -> None:
    raw = (
        "FATAL EXCEPTION: main\nProcess: com.t, PID: 1\n"
        "java.lang.IllegalStateException: x 12\n\tat com.t.A.b(A.kt:3)\n"
    )
    a = crash_key({"type": "crash_managed", "raw": raw}, "com.t")
    b = crash_key({"type": "crash_managed", "raw": raw.replace("PID: 1", "PID: 99")}, "com.t")
    assert a == b
    assert a.startswith("java.lang.IllegalStateException")
    assert crash_key({"type": "crash_managed", "raw": "", "summary": "NPE"}, None) == "NPE"
    assert (
        crash_key({"type": "crash_native", "raw": "", "metadata": {"signal": "SIGSEGV"}}, None) == "SIGSEGV"
    )


def test_unreliable_edge_is_not_a_path_and_failing_goal_is_dropped() -> None:
    """A6 cihaz regresyonu: yatay editörde aynı dokunuş 113/115 klavyeye, 2/115 listeye gitti."""
    g = ScreenGraph()
    for h in ("editor", "ime", "list"):
        g.observe(h)
    rare = tap("frame", "editor")
    for _ in range(113):
        g.record("editor", rare, "ime")
    for _ in range(2):
        g.record("editor", rare, "list")
    assert g.path_to("list", "editor") is None
    assert g.path_to("ime", "editor") is not None

    strategy = UnvisitedFirst(
        frozenset({Capability.TAP, Capability.BACK}), ExploreSection(dangerous_probability=0)
    )
    g2 = ScreenGraph()
    for h in ("a", "b"):
        g2.observe(h)
    g2.record("a", tap("go", "a"), "b")
    strategy.frontier["b"] = 1
    a = screen(el("0/0", "go", "Git")).model_copy(update={"screen_hash": "a"})
    for attempt in range(1, 4):
        action = strategy.next_action(a, g2, random.Random(attempt), _Budget())
        assert action is not None
        assert action_signature(action) == "tap:id=go"
        strategy.on_result(action, ActionResult(action_id="", ok=True, started_at=0, ended_at=0), a)  # sapma
        assert strategy.goal_failures["b"] == attempt
    assert strategy._goal_with_frontier("a", g2, strategy.frontier) is None  # hedef bırakıldı


def test_candidate_tiers_opener_navigation_form() -> None:
    """(W9b) "..." ile biten öğe diyalog açar (0), düz düğme gezinme (1), alan ve onay kutusu form (2)."""
    s = screen(
        el("0/0", "prefs", "Preferences..."),
        el("0/1", "save", "Save As…"),
        el("0/2", "ok", "OK"),
        el("0/3", "case", "Match case", checkable=True),
        el("0/4", "query", "", editable=True, clickable=False),
    )
    tiers = {c.signature: c.tier for c in build_candidates(s, CAPS, ActionPolicy(), random.Random(0))}
    assert tiers["tap:id=prefs"] == tiers["tap:id=save"] == 0
    assert tiers["tap:id=ok"] == 1
    assert tiers["tap:id=case"] == 2
    assert [t for sig, t in tiers.items() if sig.startswith("input_text")] == [2]


def test_navigation_first_leaves_form_fields_until_no_navigation_frontier() -> None:
    """(W9b) Formda denenmemiş alanlar varken, gezinme adayı kalmış başka ekran önce gelir; alanlar sonra."""
    caps = frozenset({Capability.TAP, Capability.BACK, Capability.INPUT_TEXT})
    strategy = UnvisitedFirst(caps, ExploreSection(dangerous_probability=0))
    g = ScreenGraph()
    for h in ("main", "dialog"):
        g.observe(h)
    main = screen(el("0/0", "open", "Find..."), el("0/1", "menu", "Edit")).model_copy(
        update={"screen_hash": "main"}
    )
    dialog = screen(
        el("0/0", "close", "Close"),
        el("0/1", "case", "Match case", checkable=True),
        el("0/2", "what", "", editable=True, clickable=False),
        window=".Find",
    ).model_copy(update={"screen_hash": "dialog"})
    rng = random.Random(1)

    first = strategy.next_action(main, g, rng, _Budget())
    assert first is not None
    assert action_signature(first) == "tap:id=open"  # diyalog açan önce
    g.record("main", first.model_copy(update={"screen_hash_before": "main"}), "dialog")

    close = strategy.next_action(dialog, g, rng, _Budget())
    assert close is not None
    assert action_signature(close) == "tap:id=close"  # formdan önce gezinme
    g.record("dialog", close.model_copy(update={"screen_hash_before": "dialog"}), "main")

    # Diyalogda yalnız form adayları kaldı; ana ekranda denenmemiş "Edit" var: oraya gidilir.
    back_to_main = strategy.next_action(dialog, g, rng, _Budget())
    assert back_to_main is not None
    assert action_signature(back_to_main) == "tap:id=close"
    edit = strategy.next_action(main, g, rng, _Budget())
    assert edit is not None
    assert action_signature(edit) == "tap:id=menu"
    g.record("main", edit.model_copy(update={"screen_hash_before": "main"}), "main")

    # Gezinme adayı kalmadı (ana ekranın sınırı ziyaretle tazelenir): form alanları denenir.
    strategy.next_action(main, g, rng, _Budget())
    strategy.reset_plan()
    form = {
        action_signature(a)
        for a in (strategy.next_action(dialog, g, random.Random(i), _Budget()) for i in range(6))
        if a is not None
    }
    assert form
    assert form <= {"tap:id=case", "input_text:id=what"}


def test_navigation_first_off_keeps_previous_order() -> None:
    caps = frozenset({Capability.TAP, Capability.BACK, Capability.INPUT_TEXT})
    s = screen(
        el("0/0", "open", "Find..."),
        el("0/1", "case", "Match case", checkable=True),
        el("0/2", "what", "", editable=True, clickable=False),
    ).model_copy(update={"screen_hash": "h"})
    old = UnvisitedFirst(caps, ExploreSection(dangerous_probability=0, navigation_first=False))
    g = ScreenGraph()
    g.observe("h")
    picks = {
        action_signature(a)
        for a in (old.next_action(s, g, random.Random(i), _Budget()) for i in range(30))
        if a
    }
    assert {"tap:id=case", "input_text:id=what"} & picks  # formlar da ilk turda seçilebilir


def _windowed(h: str, window: str, *rids: str) -> ScreenState:
    return screen(*(el(f"0/{i}", rid, rid.upper()) for i, rid in enumerate(rids)), window=window).model_copy(
        update={"screen_hash": h}
    )


def test_window_share_leaves_a_dialog_that_keeps_changing_screens() -> None:
    """(W9b) Diyalog her aksiyonda yeni ekran kimliği üretse de pencere payı dolunca başka pencereye
    gidilir."""
    caps = frozenset({Capability.TAP, Capability.BACK})
    strategy = UnvisitedFirst(caps, ExploreSection(dangerous_probability=0, max_actions_per_window=3))
    g = ScreenGraph()
    main = _windowed("main", "Main", "open", "other")
    g.observe("main")
    first = strategy.next_action(main, g, random.Random(0), _Budget())
    assert first is not None
    g.record("main", first.model_copy(update={"screen_hash_before": "main"}), "d0")
    picks = []
    for i in range(4):
        dialog = _windowed(f"d{i}", "Settings", *(f"m{i}_{k}" for k in range(5)))
        g.observe(f"d{i}")
        action = strategy.next_action(dialog, g, random.Random(i), _Budget())
        assert action is not None
        picks.append(action.type)
        g.record(f"d{i}", action.model_copy(update={"screen_hash_before": f"d{i}"}), f"d{i + 1}")
    # Üç karar diyalogda; dördüncüde ana pencerede denenmemiş aday var ve yol bilinmiyor: BACK.
    assert picks[:3] == [ActionType.TAP] * 3
    assert picks[3] is ActionType.BACK


def test_window_share_plans_a_path_when_one_is_known_and_ignores_single_window_apps() -> None:
    caps = frozenset({Capability.TAP, Capability.BACK})
    strategy = UnvisitedFirst(caps, ExploreSection(dangerous_probability=0, max_actions_per_window=2))
    g = ScreenGraph()
    for h in ("main", "d0"):
        g.observe(h)
    strategy.window_of["main"] = "Main"
    strategy.frontier["main"] = 1
    g.record(
        "d0",
        Action(
            action_id="",
            type=ActionType.TAP,
            target=el("0/0", "close").locator,
            origin="explorer",
            screen_hash_before="d0",
        ),
        "main",
    )
    dialog = _windowed("d0", "Settings", "close", "a", "b", "c")
    actions = [strategy.next_action(dialog, g, random.Random(i), _Budget()) for i in range(3)]
    assert actions[2] is not None
    assert action_signature(actions[2]) == "tap:id=close"  # bilinen yol

    single = UnvisitedFirst(caps, ExploreSection(dangerous_probability=0, max_actions_per_window=2))
    g2 = ScreenGraph()
    g2.observe("only")
    lone = _windowed("only", "Calc", *(f"k{i}" for i in range(6)))
    kinds = {
        a.type for a in (single.next_action(lone, g2, random.Random(i), _Budget()) for i in range(6)) if a
    }
    assert kinds == {ActionType.TAP}  # başka pencere yok: pay uygulanmaz


def test_back_that_closed_the_app_is_not_an_exploration_candidate() -> None:
    """(W9b) Tek pencereli uygulamada BACK uygulamayı kapatır; o ekranda bir daha keşif adayı olmaz."""
    caps = frozenset({Capability.TAP, Capability.BACK})
    strategy = UnvisitedFirst(caps, ExploreSection(dangerous_probability=0))
    g = ScreenGraph()
    g.observe("home")
    g.observe("s:foreign", is_target_app=False)
    home = _windowed("home", "Main", "a", "b")
    for rid in ("a", "b"):
        for _ in range(3):
            g.record("home", tap(rid, "home"), "home")
    back = Action(action_id="", type=ActionType.BACK, origin="explorer", screen_hash_before="home")
    g.record("home", back, "s:foreign")
    picks = [strategy.next_action(home, g, random.Random(i), _Budget()) for i in range(20)]
    assert all(p is not None and p.type is ActionType.TAP for p in picks)

    grid = CoordinateGrid(caps)
    g.observe("blind")
    g.record("blind", back.model_copy(update={"screen_hash_before": "blind"}), "s:foreign")
    blind = screen(tree=False).model_copy(update={"screen_hash": "blind"})
    kinds = {grid.next_action(blind, g, random.Random(i), _Budget()).type for i in range(40)}  # type: ignore[union-attr]
    assert kinds == {ActionType.TAP}


def test_away_streak_returns_to_the_home_window_across_alternating_dialogs() -> None:
    """(W9b) İki diyalog birbirini açarken pencere adı her kararda değişir; ana pencereden uzak kalma sınırı
    (2 × pencere payı) dolunca ana pencereye dönülür."""
    caps = frozenset({Capability.TAP, Capability.BACK})
    strategy = UnvisitedFirst(caps, ExploreSection(dangerous_probability=0, max_actions_per_window=2))
    g = ScreenGraph()
    main = _windowed("main", "Main", *(f"m{k}" for k in range(4)))
    for h, seen in (
        ("w", _windowed("w", "Welcome", "ok")),
        ("main", main),
        ("d", _windowed("d", "Find", "a")),
    ):
        g.observe(h)
        strategy.next_action(seen, g, random.Random(0), _Budget())
    strategy.next_action(
        main, g, random.Random(0), _Budget()
    )  # ikinci farklı pencereden dönüldü: ana pencere
    strategy.frontier["w"] = 0  # karşılama penceresinde iş kalmadı
    kinds = []
    for i in range(6):
        h = f"d{i}"
        g.observe(h)
        dialog = _windowed(h, "Hotkeys" if i % 2 == 0 else f"Task {i}", *(f"x{i}_{k}" for k in range(4)))
        action = strategy.next_action(dialog, g, random.Random(i), _Budget())
        assert action is not None
        kinds.append(action.type)
    assert kinds[:2] == [ActionType.TAP] * 2  # pencere başına sayaç hiç dolmadı
    assert ActionType.BACK in kinds[2:]  # (W10) dal payı ya da uzak kalma sınırı: yol bilinmiyor, BACK


def test_home_window_is_not_taken_over_by_a_dialog_visited_more_often() -> None:
    strategy = UnvisitedFirst(CAPS, ExploreSection(dangerous_probability=0))
    g = ScreenGraph()
    for h, window in (("w", "Welcome"), ("m", "Main"), ("a", "About"), ("m", "Main"), ("t", "Task settings")):
        g.observe(h)
        strategy.next_action(_windowed(h, window, "x", "y"), g, random.Random(0), _Budget())
    for _ in range(50):
        g.observe("t")
    assert strategy._home_window(g) == "Main"


def _visit(strategy: UnvisitedFirst, g: ScreenGraph, *windows: str) -> None:
    for window in windows:
        g.observe(window)
        strategy.next_action(_windowed(window, window, "x", "y"), g, random.Random(0), _Budget())


def test_home_window_is_not_a_dialog_whose_tabs_have_their_own_names() -> None:
    """(W10) Notepad++: Bul diyaloğunun sekmeleri ayrı pencere adıdır, birbirine geçince Bul'a iki farklı
    pencereden girilmiş olur; kayıtlı 14 koşunun hepsinde ana pencere sanılıyordu."""
    strategy, g = UnvisitedFirst(CAPS, ExploreSection(dangerous_probability=0)), ScreenGraph()
    _visit(strategy, g, "Main", "Find", "Main", "Find", "Replace", "Find")
    assert strategy._home_window(g) == "Main"


def test_home_window_moves_up_when_the_opener_is_returned_to() -> None:
    """(W10) ShareX, UVtools: önce alt pencereye dönüldü; onu açan pencereye dönülünce ana pencere odur."""
    strategy, g = UnvisitedFirst(CAPS, ExploreSection(dangerous_probability=0)), ScreenGraph()
    _visit(strategy, g, "Main", "Settings", "Menu editor", "Settings")
    assert strategy._home_window(g) == "Settings"
    _visit(strategy, g, "Main", "Settings", "Menu editor", "Settings")
    assert strategy._home_window(g) == "Main"


def test_window_key_ignores_the_document_part_of_the_title() -> None:
    assert window_key("new # - Notepad++") == window_key("*new # - Notepad++") == "Notepad++"
    assert window_key("*untitled – JabRef") == window_key("JabRef") == "JabRef"
    assert window_key(".MainActivity") == ".MainActivity"
    assert window_key("***") == "***"


def _dialogs_opened(share: int, steps: int, seed: int = 0) -> int:
    """Notepad++ benzeri uygulama: araç çubuğundan açılan, sekmeleri ayrı adlı beş sekmeli diyalog ve 8 menüde
    6'şar öğenin açtığı, kendi seçenekleri olan 48 diyalog. Açılan farklı diyalog sayısı döner."""
    caps = frozenset({Capability.TAP, Capability.BACK})
    strategy = UnvisitedFirst(caps, ExploreSection(dangerous_probability=0, max_actions_per_window=share))
    g, rng = ScreenGraph(), random.Random(seed)
    main = _windowed("main", "doc - App", *(f"find{k}" for k in range(5)), *(f"menu{m}" for m in range(8)))
    edited = main.model_copy(update={"window_name": "*doc - App"})

    def show(h: str) -> ScreenState:
        kind, _, rest = h.partition("/")
        if kind == "main":
            return edited if g.visit_count("main") % 2 else main
        if kind == "menu":
            return _windowed(h, "", *(f"item{rest}_{k}" for k in range(6)))
        if kind == "tab":  # denenen her seçenek sekmeyi yeni bir ekran kimliğine böler
            tab, version = rest.split("/")
            options = (f"opt{tab}_{version}_{n}" for n in range(12))
            return _windowed(h, f"Tab {tab}", *(f"find{k}" for k in range(5) if str(k) != tab), *options)
        return _windowed(h, f"Dialog {rest}", "close", *(f"set{rest}_{n}" for n in range(6)))

    here, seen = "main", set()
    g.observe(here)
    for _ in range(steps):
        action = strategy.next_action(show(here), g, rng, _Budget())
        assert action is not None
        name = (action.target.resource_id or "").rsplit("/", 1)[-1] if action.target else ""
        after = here
        if action.type is ActionType.BACK or name == "close":
            after = "main"
        elif name.startswith("find"):
            after = f"tab/{name[4:]}/0"
        elif name.startswith("menu"):
            after = f"menu/{name[4:]}"
        elif name.startswith("item"):
            after = f"dialog/{name[4:]}"
        elif name.startswith("opt"):
            _, tab, version = here.split("/")
            after = f"tab/{tab}/{(int(version) + 1) % 8}"
        g.record(here, action.model_copy(update={"screen_hash_before": here}), after)
        here = after
        g.observe(here)
        strategy.on_result(action, _ok(action), show(here))
        if here.startswith("dialog"):
            seen.add(here)
    return len(seen)


def test_tabbed_dialog_does_not_take_a_share_for_every_tab() -> None:
    """(W10) Notepad++: "Bul" diyaloğunun beş sekmesi keşfin üçte ikisini tüketti."""
    assert min(_dialogs_opened(share=40, steps=400, seed=seed) for seed in range(3)) >= 40


def test_trial_climb_is_undone_when_back_closes_the_app() -> None:
    """(W10) Ana pencereyi açan bir karşılama penceresiydi: BACK uygulamayı kapatır, seçim geri alınır."""
    caps = frozenset({Capability.TAP, Capability.BACK})
    strategy = UnvisitedFirst(caps, ExploreSection(dangerous_probability=0, max_actions_per_window=2))
    g = ScreenGraph()
    _visit(strategy, g, "Welcome", "Main", "About", "Main")
    assert strategy._home_window(g) == "Main"
    main = _windowed("Main", "Main", *(f"m{k}" for k in range(40)))
    backs = 0
    for i in range(30):
        g.observe("Main")
        action = strategy.next_action(main, g, random.Random(i), _Budget())
        assert action is not None
        if action.type is ActionType.BACK:
            backs += 1
            g.observe("s:foreign", is_target_app=False)
            g.record("Main", action.model_copy(update={"screen_hash_before": "Main"}), "s:foreign")
    assert backs == 1
    assert strategy._home_window(g) == "Main"


def test_welcome_window_shown_again_after_a_restart_is_not_the_home_window() -> None:
    strategy, g = UnvisitedFirst(CAPS, ExploreSection(dangerous_probability=0)), ScreenGraph()
    _visit(strategy, g, "Welcome", "Main", "About", "Main")
    strategy.reset_plan()
    _visit(strategy, g, "Welcome", "Main")
    assert strategy._home_window(g) == "Main"


def test_unproductive_loop_between_dialogs_retreats_to_the_home_window() -> None:
    """(W9b) Gerçek tur: görev ayarları ile klasör seçici arasında, her seferinde "bilinen yol"
    izleyen planlarla 80 aksiyonluk döngü. BACK diyalogları kapatır; ana pencerede aday kalmıştır."""
    caps = frozenset({Capability.TAP, Capability.BACK})
    strategy = UnvisitedFirst(caps, ExploreSection(dangerous_probability=0))
    g, rng = ScreenGraph(), random.Random(1)
    screens = {
        "w": _windowed("w", "Welcome", "ok"),
        "m": _windowed("m", "Main", *(f"m{k}" for k in range(30))),
        "a": _windowed("a", "About", "close"),
        "t": _windowed("t", "Task settings", "browse"),
        "f": _windowed("f", "Choose folder", "cancel"),
    }
    for h in ("w", "m", "a", "m"):
        g.observe(h)
        strategy.next_action(screens[h], g, rng, _Budget())
    parent = {"f": "t", "t": "m"}
    here, steps = "t", 0
    while here != "m" and steps < 40:
        g.observe(here)
        action = strategy.next_action(screens[here], g, rng, _Budget())
        assert action is not None
        after = parent[here] if action.type is ActionType.BACK else {"t": "f", "f": "t"}[here]
        g.record(here, action.model_copy(update={"screen_hash_before": here}), after)
        strategy.on_result(action, _ok(action), screens[after])
        here, steps = after, steps + 1
    assert here == "m"
    assert steps <= 20


def test_retreat_back_that_does_not_close_the_window_is_not_repeated_at_once() -> None:
    strategy = UnvisitedFirst(CAPS, ExploreSection(dangerous_probability=0))
    g = ScreenGraph()
    strategy._home, strategy._stale = "Main", STALE_LIMIT
    strategy.window_of["m"], strategy.frontier["m"] = "Main", 2
    g.observe("d")
    assert strategy._retreat("d", "Dialog", "Main", g) is not None
    assert strategy._retreat("d", "Dialog", "Main", g) is None
    assert strategy._stale < STALE_LIMIT
    strategy._stale, strategy.frontier["m"] = STALE_LIMIT, 0
    assert strategy._retreat("d", "Dialog", "Main", g) is None  # ana pencerede yapılacak iş yok


def test_untried_screen_is_not_left_before_anything_is_tried_there() -> None:
    """2 saatlik Android koşusu: denenmemiş adayı olan Ayarlar'a gidiliyor, verimsizlik kuralı orada bir şey
    denenmeden geri döndürüyordu. Ana pencerenin yolu bilinmeyen bir hâlinde aday kaldığı için 44 dk sürdü."""
    caps = frozenset({Capability.TAP, Capability.BACK})
    strategy = UnvisitedFirst(caps, ExploreSection(dangerous_probability=0))
    g, rng = ScreenGraph(), random.Random(1)
    screens = {
        "m": _windowed("m", "Main", "settings"),
        "m2": _windowed("m2", "Main", "rare"),  # bir kez görüldü, ona giden yol yok
        "s": _windowed("s", "Settings", "sync", "theme", "about"),
    }
    after = {("m", "settings"): "s"}
    g.observe("m2")
    strategy.window_of["m2"], strategy.frontier["m2"] = "Main", 1
    # Ayarlar daha önce bir kez açılmış, içindekiler denenmemişti.
    opened = tap("settings", "m")
    g.observe("m")
    g.observe("s")
    g.record("m", opened, "s")
    strategy.window_of["s"], strategy.frontier["s"] = "Settings", 3
    strategy._home, strategy._stale = "Main", STALE_LIMIT
    here, tried = "m", set()
    for _ in range(30):
        g.observe(here)
        action = strategy.next_action(screens[here], g, rng, _Budget())
        assert action is not None
        name = action.target.resource_id or "" if action.target is not None else "back"
        tried.add((here, name.removeprefix(f"{PKG}:id/")))
        new = "m" if name == "back" else after.get((here, name.removeprefix(f"{PKG}:id/")), here)
        g.record(here, action.model_copy(update={"screen_hash_before": here}), new)
        strategy.on_result(action, _ok(action), screens[new])
        here = new
    assert {n for h, n in tried if h == "s"} >= {"sync", "theme", "about"}


def test_retreat_that_reaches_a_finished_home_window_starts_the_count_again() -> None:
    caps = frozenset({Capability.TAP, Capability.BACK})
    strategy = UnvisitedFirst(caps, ExploreSection(dangerous_probability=0))
    g, rng = ScreenGraph(), random.Random(1)
    main = _windowed("m", "Main")
    g.observe("m")
    strategy.window_of["m2"], strategy.frontier["m2"] = "Main", 1
    strategy._home, strategy._stale, strategy._retreat_from = "Main", STALE_LIMIT + 5, "Dialog"
    strategy.next_action(main, g, rng, _Budget())
    assert strategy._stale < STALE_LIMIT


def _ok(action: Action) -> ActionResult:
    return ActionResult(action_id=action.action_id, ok=True, started_at=0.0, ended_at=0.0)
