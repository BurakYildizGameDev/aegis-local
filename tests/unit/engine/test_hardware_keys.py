"""Donanım tuşları stratejisi (HardwareKeys) ve UnvisitedFirst birleşimi için birim testleri."""

from __future__ import annotations

import random

import pytest

from aegis.core.models import (
    Action,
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
from aegis.engine.screen_graph import ScreenGraph
from aegis.engine.strategies.hardware_keys import HardwareKeys
from aegis.engine.strategies.unvisited_first import UnvisitedFirst


def _device(width: int = 1080, height: int = 2400) -> DeviceInfo:
    """Testler için varsayılan 1080x2400 cihaz bilgisi üretir."""
    return DeviceInfo(
        platform=Platform.ANDROID,
        device_id="emu-1",
        os_version="14",
        screen_width=width,
        screen_height=height,
        is_emulator=True,
    )


def _el(
    element_type: ElementType,
    box: tuple[int, int, int, int],
    *,
    element_id: str = "e0",
    text: str = "",
    clickable: bool = False,
) -> UIElement:
    """Verilen tür ve sınırlarla küçük bir UIElement oluşturur."""
    bounds = Bounds(x1=box[0], y1=box[1], x2=box[2], y2=box[3])
    return UIElement(
        element_id=element_id,
        element_type=element_type,
        text=text,
        bounds=bounds,
        clickable=clickable,
        locator=Locator(
            resource_id=f"app:id/{element_id}",
            text=text or None,
            class_name=element_type.value,
            structural_path=element_id,
            bounds=bounds,
        ),
    )


def _screen(
    screen_hash: str,
    *elements: UIElement,
    window: str = "Main",
    is_target_app: bool = True,
) -> ScreenState:
    """Testler için hedef veya dış uygulama ekran durumu üretir."""
    return ScreenState(
        screen_hash=screen_hash,
        abstraction_level=1,
        foreground_app="com.example.app" if is_target_app else "com.android.systemui",
        window_name=window,
        is_target_app=is_target_app,
        elements=elements,
        captured_at=0.0,
    )


def _menu(screen_hash: str, window: str = "Main") -> ScreenState:
    """Kısa kenardan dar, liste içeren açılır menü ekranı üretir."""
    return _screen(screen_hash, _el(ElementType.LIST, (400, 100, 1000, 600)), window=window)


def _keys() -> HardwareKeys:
    """1080x2400 cihaz bilgisi yüklenmiş HardwareKeys örneği döndürür."""
    hk = HardwareKeys()
    hk.on_device(_device())
    return hk


def _assert_key(action: Action | None, key: str) -> None:
    """Dönen aksiyonun beklenen donanım tuşu olduğunu doğrular."""
    assert action is not None
    assert action.type is ActionType.KEY
    assert action.origin == "explorer"
    assert action.params == {"key": key}


class _FakeBudget:
    """UnvisitedFirst için en küçük bütçe görünümü."""

    @property
    def remaining_s(self) -> float:
        return 60.0

    @property
    def actions_done(self) -> int:
        return 0


def test_volume_keys_trigger_once_per_window_after_threshold() -> None:
    """Ses tuşları 5. kararda açılır, ekran değişse de çiftlenir, pencere başına bir kez denenir."""
    hk = _keys()
    first = _screen("s:1", _el(ElementType.BUTTON, (0, 0, 1080, 200)))
    second = _screen("s:2", _el(ElementType.BUTTON, (0, 0, 1080, 200)))

    for decisions in range(5):
        assert hk.next_action(first, "Main", decisions) is None

    _assert_key(hk.next_action(first, "Main", 5), "volume_up")
    _assert_key(hk.next_action(second, "Main", 6), "volume_down")
    assert hk.next_action(first, "Main", 7) is None
    assert hk.next_action(second, "Main", 20) is None

    other = _screen("s:3", _el(ElementType.BUTTON, (0, 0, 1080, 200)), window="Settings")
    assert hk.next_action(other, "Settings", 4) is None
    _assert_key(hk.next_action(other, "Settings", 5), "volume_up")
    _assert_key(hk.next_action(other, "Settings", 6), "volume_down")
    assert hk.next_action(other, "Settings", 7) is None


@pytest.mark.parametrize(
    ("is_target_app", "window"),
    [(False, "Main"), (True, "")],
)
def test_outside_target_or_empty_window_returns_none_and_drops_pending_volume_down(
    is_target_app: bool, window: str
) -> None:
    """Hedef dışı ekranda veya boş pencere adında None döner ve bekleyen volume_down düşer."""
    hk = _keys()
    normal = _screen("s:main", _el(ElementType.BUTTON, (0, 0, 1080, 200)))
    blocked = _screen("s:blocked", _el(ElementType.BUTTON, (0, 0, 1080, 200)), is_target_app=is_target_app)

    assert hk.next_action(blocked, window, 5) is None

    _assert_key(hk.next_action(normal, "Main", 5), "volume_up")
    assert hk.next_action(blocked, window, 6) is None
    assert hk.next_action(normal, "Main", 7) is None


def test_menu_sends_dpad_sequence_on_second_sight_and_never_volume_keys() -> None:
    """Açılır menüde ilk görülüş None, ikinci görülüş dpad_down/dpad_left verir; ses tuşu gönderilmez."""
    hk = _keys()
    menu = _menu("s:menu1")

    assert hk.next_action(menu, "Main", 50) is None
    _assert_key(hk.next_action(menu, "Main", 50), "dpad_down")
    _assert_key(hk.next_action(menu, "Main", 50), "dpad_left")
    assert hk.next_action(menu, "Main", 50) is None
    assert hk.next_action(menu, "Main", 50) is None


def test_menu_drops_dpad_left_when_screen_changes() -> None:
    """dpad_down sonrasında ekran değişirse bekleyen dpad_left gönderilmez."""
    hk = _keys()
    menu = _menu("s:menu1")
    other = _screen("s:other", _el(ElementType.BUTTON, (0, 0, 1080, 200)))

    assert hk.next_action(menu, "Main", 1) is None
    _assert_key(hk.next_action(menu, "Main", 2), "dpad_down")
    assert hk.next_action(other, "Main", 3) is None
    assert hk.next_action(menu, "Main", 4) is None


def test_menu_limit_is_four_per_window_with_separate_quota_per_window() -> None:
    """Pencere başına en çok 4 menü denenir; başka pencerenin kendi hakkı vardır."""
    hk = _keys()
    for i in range(4):
        menu = _menu(f"s:main-menu-{i}", window="Main")
        assert hk.next_action(menu, "Main", 50) is None
        _assert_key(hk.next_action(menu, "Main", 50), "dpad_down")
        _assert_key(hk.next_action(menu, "Main", 50), "dpad_left")

    fifth = _menu("s:main-menu-4", window="Main")
    assert hk.next_action(fifth, "Main", 50) is None
    assert hk.next_action(fifth, "Main", 50) is None

    other_menu = _menu("s:settings-menu-0", window="Settings")
    assert hk.next_action(other_menu, "Settings", 50) is None
    _assert_key(hk.next_action(other_menu, "Settings", 50), "dpad_down")
    _assert_key(hk.next_action(other_menu, "Settings", 50), "dpad_left")


@pytest.mark.parametrize(
    ("with_device", "elements"),
    [
        pytest.param(True, (_el(ElementType.LIST, (0, 0, 1080, 1800)),), id="full_width_list"),
        pytest.param(True, (_el(ElementType.BUTTON, (200, 300, 800, 900)),), id="narrow_dialog_no_list"),
        pytest.param(False, (_el(ElementType.LIST, (200, 100, 800, 700)),), id="narrow_list_no_device"),
        pytest.param(
            True,
            (
                _el(ElementType.CONTAINER, (0, 0, 2400, 1080), element_id="root"),
                _el(ElementType.LIST, (100, 100, 600, 900), element_id="list"),
            ),
            id="landscape_root_list",
        ),
    ],
)
def test_non_menu_screens_fall_through_to_volume_keys(
    with_device: bool, elements: tuple[UIElement, ...]
) -> None:
    """Tam genişlikte liste, listesiz dar diyalog, cihazsız durum ve yatay ekran menü sayılmaz."""
    hk = _keys() if with_device else HardwareKeys()
    screen = _screen("s:regular", *elements)

    assert hk.next_action(screen, "Main", 1) is None
    assert hk.next_action(screen, "Main", 2) is None
    _assert_key(hk.next_action(screen, "Main", 5), "volume_up")


@pytest.mark.parametrize(
    ("extra_caps", "expected_keys"),
    [
        pytest.param(frozenset({Capability.HARDWARE_KEYS}), ["volume_up", "volume_down"], id="enabled"),
        pytest.param(frozenset(), [], id="disabled"),
    ],
)
def test_unvisited_first_emits_volume_keys_only_when_capability_present(
    extra_caps: frozenset[Capability], expected_keys: list[str]
) -> None:
    """UnvisitedFirst, HARDWARE_KEYS yeteneği varken volume_up/volume_down üretir; yokken üretmez."""
    strategy = UnvisitedFirst(frozenset({Capability.TAP, Capability.BACK}) | extra_caps)
    strategy.on_device(_device())
    graph = ScreenGraph()
    budget = _FakeBudget()
    rng = random.Random(1)
    screen = _screen("s:main", _el(ElementType.BUTTON, (0, 0, 1080, 120), text="Aç", clickable=True))
    graph.observe(screen.screen_hash, window_name=screen.window_name)

    key_actions: list[Action] = []
    for _ in range(10):
        action = strategy.next_action(screen, graph, rng, budget)
        assert action is not None
        graph.record(screen.screen_hash, action, screen.screen_hash)
        if action.type is ActionType.KEY:
            key_actions.append(action)

    assert [a.params for a in key_actions] == [{"key": key} for key in expected_keys]
    assert all(a.origin == "explorer" for a in key_actions)
