from __future__ import annotations

from aegis.core.models import Bounds, ElementType, Locator, ScreenState, UIElement
from aegis.drivers.locator import LocatorResolver, Resolution, distance, element_id_for


def _element(
    *,
    resource_id: str | None = None,
    content_desc: str | None = None,
    text: str = "",
    class_name: str = "Button",
    path: str = "0",
    bounds: Bounds | None = None,
) -> UIElement:
    actual_bounds = bounds or Bounds(x1=0, y1=0, x2=100, y2=40)
    locator = Locator(
        resource_id=resource_id,
        content_desc=content_desc,
        text=text or None,
        class_name=class_name,
        structural_path=path,
        bounds=actual_bounds,
    )
    return UIElement(
        element_id=element_id_for(locator),
        element_type=ElementType.BUTTON,
        text=text,
        content_desc=content_desc or "",
        bounds=actual_bounds,
        locator=locator,
    )


def _screen(*elements: UIElement) -> ScreenState:
    return ScreenState(
        screen_hash="s:test",
        abstraction_level=1,
        foreground_app="app",
        window_name="main",
        is_target_app=True,
        elements=elements,
        captured_at=0.0,
    )


def test_locator_resolver_priority() -> None:
    target = _element(
        resource_id="btn_save",
        content_desc="Kaydet açıklaması",
        text="Kaydet",
        class_name="Button",
        path="0/1",
        bounds=Bounds(x1=10, y1=10, x2=110, y2=50),
    )
    decoy = _element(
        resource_id="other_id",
        content_desc="Diğer",
        text="Diğer",
        class_name="Button",
        path="0/2",
        bounds=Bounds(x1=10, y1=60, x2=110, y2=100),
    )
    screen = _screen(decoy, target)

    by_id = LocatorResolver.resolve(target.locator, screen)
    assert by_id == Resolution(target.bounds, "resource_id", target)

    by_desc = LocatorResolver.resolve(target.locator.model_copy(update={"resource_id": None}), screen)
    assert by_desc == Resolution(target.bounds, "content_desc", target)

    by_text = LocatorResolver.resolve(
        target.locator.model_copy(update={"resource_id": None, "content_desc": None}),
        screen,
    )
    assert by_text == Resolution(target.bounds, "text", target)

    by_path = LocatorResolver.resolve(
        target.locator.model_copy(update={"resource_id": None, "content_desc": None, "text": None}),
        screen,
    )
    assert by_path == Resolution(target.bounds, "structural_path", target)

    ghost = Locator(
        class_name="Unknown",
        structural_path="9/9",
        bounds=Bounds(x1=5, y1=5, x2=15, y2=15),
    )
    by_bounds = LocatorResolver.resolve(ghost, screen)
    assert by_bounds == Resolution(ghost.bounds, "bounds", None)

    invalid = ghost.model_copy(update={"bounds": Bounds(x1=0, y1=0, x2=0, y2=0)})
    assert LocatorResolver.resolve(invalid, screen) is None


def test_locator_resolver_disambiguates_and_distance() -> None:
    first = _element(
        resource_id="item",
        path="0/0",
        bounds=Bounds(x1=0, y1=0, x2=100, y2=40),
    )
    second = _element(
        resource_id="item",
        path="0/1",
        bounds=Bounds(x1=0, y1=100, x2=100, y2=140),
    )
    screen = _screen(first, second)

    exact_path = LocatorResolver.resolve(second.locator, screen)
    assert exact_path is not None
    assert exact_path.element == second

    moved_path = second.locator.model_copy(update={"structural_path": "0/9"})
    nearest = LocatorResolver.resolve(moved_path, screen)
    assert nearest is not None
    assert nearest.element == second

    assert distance(Bounds(x1=0, y1=0, x2=10, y2=10), Bounds(x1=10, y1=20, x2=20, y2=30)) == 30


def test_element_id_for_is_deterministic() -> None:
    loc = Locator(
        resource_id="id1",
        content_desc="desc",
        text="Tamam",
        class_name="Button",
        structural_path="0/1",
        bounds=Bounds(x1=0, y1=0, x2=50, y2=20),
    )
    eid = element_id_for(loc)
    assert len(eid) == 12
    assert eid == element_id_for(loc)
    assert eid != element_id_for(loc.model_copy(update={"structural_path": "0/2"}))
