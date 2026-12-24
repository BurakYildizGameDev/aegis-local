"""Ağaçsız ekranlar (oyun): görüntüden bölge bulma, ekran kimliği, dokunma sırası (ADR 0056)."""

from __future__ import annotations

import random
from collections.abc import Callable
from pathlib import Path

from PIL import Image, ImageDraw

from aegis.core.config import ExploreSection
from aegis.core.models import (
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
from aegis.engine.screen_abstraction import content_digest
from aegis.engine.screen_graph import ScreenGraph, action_signature
from aegis.engine.strategies.base import BudgetView
from aegis.engine.strategies.coordinate_grid import CoordinateGrid
from aegis.engine.visual_regions import find_regions
from aegis.engine.visual_screen import VisualScreens, is_visual

SIZE = (1080, 2400)
BUTTONS = [(240, 900 + 300 * i, 840, 1080 + 300 * i) for i in range(4)]
Draw = Callable[[ImageDraw.ImageDraw], None]


def _picture(path: Path, draw: Draw, size: tuple[int, int] = SIZE) -> Path:
    image = Image.new("RGB", size, (30, 60, 90))
    draw(ImageDraw.Draw(image))
    image.save(path)
    return path


def _menu(d: ImageDraw.ImageDraw) -> None:
    for box in BUTTONS:
        d.rectangle(box, fill=(240, 180, 40))
        d.text((box[0] + 200, box[1] + 50), "PLAY", fill=(0, 0, 0), font_size=70)


def _board(marked: frozenset[int]) -> Draw:
    def draw(d: ImageDraw.ImageDraw) -> None:
        for i in range(16):
            x, y = 140 + 200 * (i % 4), 800 + 200 * (i // 4)
            fill = (20, 20, 220) if i in marked else (220, 220, 220)
            d.rectangle((x, y, x + 200, y + 200), fill=fill, outline=(0, 0, 0), width=8)

    return draw


def _screen(*elements: UIElement, window: str = ".Game", tree: bool = False) -> ScreenState:
    return ScreenState(
        screen_hash="s",
        abstraction_level=1,
        foreground_app="p",
        window_name=window,
        is_target_app=True,
        elements=elements,
        tree_available=tree,
        captured_at=0,
    )


def _button(name: str, bounds: Bounds) -> UIElement:
    return UIElement(
        element_id=name,
        element_type=ElementType.BUTTON,
        content_desc=name,
        bounds=bounds,
        clickable=True,
        locator=Locator(content_desc=name, class_name="B", structural_path=name, bounds=bounds),
    )


def _hit(regions: list[Bounds], box: tuple[int, int, int, int]) -> int:
    return sum(box[0] <= r.center[0] <= box[2] and box[1] <= r.center[1] <= box[3] for r in regions)


def test_each_drawn_button_is_one_region(tmp_path: Path) -> None:
    regions = find_regions(_picture(tmp_path / "a.png", _menu))
    assert [_hit(regions, box) for box in BUTTONS] == [1, 1, 1, 1]
    assert len(regions) == 4


def test_rows_of_a_popup_are_regions_and_the_popup_is_not(tmp_path: Path) -> None:
    def popup(d: ImageDraw.ImageDraw) -> None:
        d.rectangle((560, 260, 1060, 760), fill=(40, 40, 40), outline=(200, 200, 200), width=6)
        for i, name in enumerate(("New game", "Restart", "Settings")):
            d.text((600, 300 + 150 * i), name, fill=(255, 255, 255), font_size=60)

    regions = find_regions(_picture(tmp_path / "a.png", popup))
    assert [_hit(regions, (580, 280 + 150 * i, 1040, 390 + 150 * i)) for i in range(3)] == [1, 1, 1]
    assert all(r.y2 - r.y1 < 200 for r in regions)


def test_blank_or_broken_image_has_no_regions(tmp_path: Path) -> None:
    assert find_regions(_picture(tmp_path / "a.png", lambda d: None)) == []
    assert find_regions(b"not an image") == []


def test_moves_on_a_board_stay_on_one_screen(tmp_path: Path) -> None:
    visuals = VisualScreens()
    boards = [frozenset({0}), frozenset({0, 5}), frozenset({3, 9, 12}), frozenset(range(8))]
    seen = [
        visuals.apply(_screen(), _picture(tmp_path / f"{i}.png", _board(b)), SIZE)
        for i, b in enumerate(boards)
    ]
    assert len({s.screen_hash for s in seen}) == 1
    assert seen[0].screen_hash.startswith("img:")
    # Kimlik aynı kalsa da hamlenin etkisi görülür: dokunuş "etkisiz" sayılmaz.
    assert len({content_digest(s) for s in seen}) == len(boards)


def test_different_layout_or_window_is_a_different_screen(tmp_path: Path) -> None:
    visuals = VisualScreens()
    board = _picture(tmp_path / "b.png", _board(frozenset()))
    menu = _picture(tmp_path / "m.png", _menu)
    ids = [
        visuals.apply(_screen(), board, SIZE).screen_hash,
        visuals.apply(_screen(), menu, SIZE).screen_hash,
        visuals.apply(_screen(window=".Other"), board, SIZE).screen_hash,
    ]
    assert len(set(ids)) == 3
    assert visuals.apply(_screen(), board, SIZE).screen_hash == ids[0]


def test_identities_are_reproducible(tmp_path: Path) -> None:
    pictures = [_picture(tmp_path / "b.png", _board(frozenset())), _picture(tmp_path / "m.png", _menu)]
    runs = []
    for _ in range(2):
        visuals = VisualScreens()
        runs.append([visuals.apply(_screen(), p, SIZE).screen_hash for p in pictures])
    assert runs[0] == runs[1]


def test_regions_follow_the_touch_coordinates_and_skip_known_buttons(tmp_path: Path) -> None:
    picture = _picture(tmp_path / "m.png", _menu)
    half = VisualScreens().apply(_screen(), picture, (540, 1200))  # iOS: görüntü piksel, dokunma nokta
    found = [e.bounds for e in half.elements if is_visual(e)]
    assert [_hit(found, tuple(v // 2 for v in box)) for box in BUTTONS] == [1] * 4  # type: ignore[arg-type]
    known = _button("Play", Bounds(x1=240, y1=900, x2=840, y2=1080))
    screen = VisualScreens().apply(_screen(known), picture, SIZE)
    assert sum(is_visual(e) for e in screen.elements) == 3


def _film(tmp_path: Path, frames: list[Draw]) -> Callable[[], Path]:
    pictures = iter([_picture(tmp_path / f"f{i}.png", f) for i, f in enumerate(frames)])
    return lambda: next(pictures)


def _scene(step: int, buttons: bool) -> Draw:
    """Kareleri her görüntüde yer değiştiren sahne; istenirse üstünde sabit düğmeler."""

    def draw(d: ImageDraw.ImageDraw) -> None:
        place = random.Random(step)
        for _ in range(6):
            x, y = place.randrange(0, 900), place.randrange(200, 800)
            d.rectangle((x, y, x + 110, y + 110), fill=(200, 30 * (step % 8), 90))
        if buttons:
            _menu(d)

    return draw


def test_live_picture_is_one_screen_and_offers_no_moving_targets(tmp_path: Path) -> None:
    visuals = VisualScreens()
    film = _film(tmp_path, [_scene(i, buttons=False) for i in range(9)])
    seen = [visuals.apply(_screen(), film(), SIZE, film) for _ in range(3)]
    assert len({s.screen_hash for s in seen}) == 1
    assert all(sum(map(is_visual, s.elements)) < 4 for s in seen)


def test_buttons_over_a_moving_scene_are_kept(tmp_path: Path) -> None:
    visuals = VisualScreens()
    film = _film(tmp_path, [_scene(i, buttons=True) for i in range(9)])
    seen = [visuals.apply(_screen(), film(), SIZE, film) for _ in range(3)]
    assert len({s.screen_hash for s in seen}) == 1
    for s in seen:
        found = [e.bounds for e in s.elements if is_visual(e)]
        assert [_hit(found, box) for box in BUTTONS] == [1, 1, 1, 1]


def test_transition_is_read_after_it_settles(tmp_path: Path) -> None:
    film = _film(tmp_path, [_board(frozenset()), _menu, _menu])
    visuals = VisualScreens()
    screen = visuals.apply(_screen(), film(), SIZE, film)
    menu = visuals.apply(_screen(), _picture(tmp_path / "m.png", _menu), SIZE)
    assert screen.screen_hash == menu.screen_hash
    assert sum(map(is_visual, screen.elements)) == 4


class _Budget(BudgetView):
    pass


def test_known_buttons_and_regions_are_tapped_before_the_blind_grid(tmp_path: Path) -> None:
    menu = _button("Menu", Bounds(x1=900, y1=160, x2=980, y2=240))
    danger = _button("Delete account", Bounds(x1=700, y1=160, x2=780, y2=240))
    screen = VisualScreens().apply(_screen(menu, danger), _picture(tmp_path / "m.png", _menu), SIZE)
    grid = CoordinateGrid(frozenset(Capability), ExploreSection())
    graph, rng = ScreenGraph(), random.Random(3)
    order = []
    for _ in range(12):
        action = grid.next_action(screen, graph, rng, _Budget())  # type: ignore[abstract]
        assert action is not None
        target = action.target
        order.append(
            "back" if target is None else target.content_desc or target.structural_path.split("/")[0]
        )
        graph.record(screen.screen_hash, action, screen.screen_hash)
    assert sorted(order[:5]) == ["Menu", "region", "region", "region", "region"]
    assert "back" in order[5:7]  # yeni yer kalmadı: ızgaradan önce geri dönülür
    assert "grid" in order[6:]
    assert "Delete account" not in order


def test_blank_picture_is_recognised_without_the_system_bars(tmp_path: Path) -> None:
    def bars(d: ImageDraw.ImageDraw) -> None:
        d.text((40, 20), "12:45", fill=(255, 255, 255), font_size=50)
        d.rectangle((400, 2360, 680, 2370), fill=(255, 255, 255))

    def score(d: ImageDraw.ImageDraw) -> None:
        d.text((400, 1200), "GAME OVER", fill=(255, 255, 255), font_size=60)

    visuals = VisualScreens()
    visuals.apply(_screen(), _picture(tmp_path / "a.png", bars), SIZE)
    assert visuals.blank is True
    visuals.apply(_screen(), _picture(tmp_path / "b.png", score), SIZE)
    assert visuals.blank is False
    (tmp_path / "c.png").write_bytes(b"bozuk")
    visuals.apply(_screen(), tmp_path / "c.png", SIZE)
    assert visuals.blank is None


def _visits(tmp_path: Path, pictures: Callable[[int], Draw], steps: int, traps: bool = False) -> list[int]:
    """Aynı pencerede kalınırken iki geri tuşu arasındaki karar sayıları."""
    visuals, graph, rng = VisualScreens(), ScreenGraph(), random.Random(5)
    grid = CoordinateGrid(frozenset(Capability), ExploreSection())
    lengths = [0]
    for i in range(steps):
        screen = visuals.apply(_screen(), _picture(tmp_path / "v.png", pictures(i), (540, 1200)), SIZE)
        action = grid.next_action(screen, graph, rng, _Budget())  # type: ignore[abstract]
        assert action is not None
        back = action.type is ActionType.BACK
        graph.record(screen.screen_hash, action, screen.screen_hash if traps or not back else "s:list")
        if back:
            lengths.append(0)
        else:
            lengths[-1] += 1
    return lengths[:-1]


def _tiles(offset: int) -> Draw:
    def draw(d: ImageDraw.ImageDraw) -> None:
        for i in range(40):
            x, y = 30 + 100 * (i % 5) + offset, 130 + 100 * (i // 5)
            d.rectangle((x, y, x + 60, y + 60), fill=(240, 180, 40))

    return draw


def test_unproductive_window_gets_shorter_visits(tmp_path: Path) -> None:
    """Sudoku tahtası: denenmemiş onlarca bölge kalsa da pencereden çıkılır."""
    assert _visits(tmp_path, lambda i: _tiles(0), 60)[:4] == [16, 16, 8, 6]  # ilki yeni ekran gördü


def test_window_that_ignores_back_is_not_pressed_forever(tmp_path: Path) -> None:
    lengths = _visits(tmp_path, lambda i: _tiles(0), 90, traps=True)
    assert len(lengths) <= 5


def _signatures(tmp_path: Path, platform: Platform, steps: int, target_app: bool = True) -> list[str]:
    menu = _button("Menu", Bounds(x1=900, y1=160, x2=980, y2=240))
    danger = _button("Delete account", Bounds(x1=700, y1=160, x2=780, y2=240))
    base = _screen(menu, danger).model_copy(update={"is_target_app": target_app})
    screen = VisualScreens().apply(base, _picture(tmp_path / "m.png", _menu), SIZE)
    grid = CoordinateGrid(frozenset(Capability), ExploreSection())
    grid.on_device(
        DeviceInfo(
            platform=platform,
            device_id="d",
            os_version="1",
            screen_width=SIZE[0],
            screen_height=SIZE[1],
            is_emulator=True,
        )
    )
    graph, rng, out = ScreenGraph(), random.Random(3), []
    for _ in range(steps):
        action = grid.next_action(screen, graph, rng, _Budget())  # type: ignore[abstract]
        assert action is not None
        out.append(action_signature(action))
        graph.record(screen.screen_hash, action, screen.screen_hash)
    return out


def test_game_is_dragged_in_four_directions_and_held(tmp_path: Path) -> None:
    done = _signatures(tmp_path, Platform.ANDROID, 60)
    assert not any(s.startswith("swipe") for s in done[:6])  # önce görünen yerler ve geri dönüş
    assert {s for s in done[:10] if s.startswith("swipe")} == {
        "swipe:left",
        "swipe:right",
        "swipe:up",
        "swipe:down",
    }
    assert not any(s.startswith("long_press") for s in done[:10])  # önce bir kez dokunulur
    assert "long_press:desc=Menu" in done
    assert not any("Delete" in s for s in done)


def test_no_gestures_on_windows_or_in_another_app(tmp_path: Path) -> None:
    for done in (
        _signatures(tmp_path, Platform.WINDOWS, 40),
        _signatures(tmp_path, Platform.ANDROID, 40, target_app=False),
    ):
        assert not any(s.startswith(("swipe", "long_press")) for s in done)
