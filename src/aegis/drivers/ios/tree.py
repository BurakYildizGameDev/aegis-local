"""WebDriverAgent ekran ağacı (JSON) → `UIElement` — ADR 0052 §4. Saf işlevler."""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any

from aegis.core.models import Bounds, ElementType, Locator, UIElement
from aegis.drivers.locator import element_id_for

_FRAME = re.compile(r"\{\{(-?[\d.]+), (-?[\d.]+)\}, \{(-?[\d.]+), (-?[\d.]+)\}\}")
MAX_DEPTH = 80
MAX_ELEMENTS = 2000

TYPES: dict[str, ElementType] = {
    "Button": ElementType.BUTTON,
    "PopUpButton": ElementType.BUTTON,
    "MenuButton": ElementType.BUTTON,
    "MenuItem": ElementType.BUTTON,
    "Link": ElementType.BUTTON,
    "Tab": ElementType.BUTTON,
    "RadioButton": ElementType.BUTTON,
    "TextField": ElementType.INPUT,
    "SecureTextField": ElementType.INPUT,
    "SearchField": ElementType.INPUT,
    "TextView": ElementType.INPUT,
    "StaticText": ElementType.TEXT,
    "Image": ElementType.IMAGE,
    "Icon": ElementType.IMAGE,
    "Table": ElementType.LIST,
    "CollectionView": ElementType.LIST,
    "ScrollView": ElementType.LIST,
    "CheckBox": ElementType.CHECKBOX,
    "Switch": ElementType.SWITCH,
    "Toggle": ElementType.SWITCH,
    "WebView": ElementType.WEBVIEW,
}
_CLICKABLE = frozenset(
    {
        "Button",
        "PopUpButton",
        "MenuButton",
        "MenuItem",
        "Link",
        "Tab",
        "RadioButton",
        "Cell",
        "CheckBox",
        "Switch",
        "Toggle",
    }
)
_CHECKABLE = frozenset({"CheckBox", "Switch", "Toggle"})
_SKIPPED = frozenset({"Keyboard", "StatusBar"})  # klavye tuşları ve saat uygulamanın öğesi değildir
_PROGRESS = frozenset({"ActivityIndicator", "ProgressIndicator"})


@dataclass(frozen=True)
class ParsedTree:
    elements: tuple[UIElement, ...]
    size: tuple[int, int]
    title: str = ""  # gezinme çubuğundaki ya da uyarı penceresindeki ad
    back: Bounds | None = None  # gezinme çubuğundaki geri düğmesi
    bar_bottom: int = 0  # gezinme çubuğunun alt kenarı
    keyboard: bool = False  # ekran klavyesi açık; altındaki öğeleri WebDriverAgent görünmez sayar


def parse(root: dict[str, Any], app_id: str) -> ParsedTree:
    frame = parse_frame(root.get("frame"))
    size = (frame.x2, frame.y2) if frame is not None else (0, 0)
    out: list[UIElement] = []
    title = ""
    back: Bounds | None = None
    bar_bottom = 0
    keyboard = False

    def walk(node: dict[str, Any], path: str, depth: int, button_text: str | None) -> None:
        nonlocal title, back, bar_bottom, keyboard
        for index, child in enumerate(node.get("children") or ()):
            if len(out) >= MAX_ELEMENTS or depth > MAX_DEPTH:
                return
            kind = str(child.get("type") or "")
            keyboard = keyboard or kind == "Keyboard"
            if kind in _SKIPPED or "KeyboardKey" in _text(child.get("traits")):
                continue
            if kind == "Other" and "scroll bar" in _text(child.get("label")):
                continue
            child_path = f"{path}/{index}" if path else str(index)
            bounds = parse_frame(child.get("frame"))
            visible = bounds is not None and _on(child, "isVisible") and _inside(bounds, size)
            if kind == "NavigationBar" and visible and bounds is not None:
                bar_bottom = max(bar_bottom, bounds.y2)
                title = _bar_title(child) or title
                back = _back_button(child, size[0]) or back
            elif kind == "Alert" and visible:
                title = _text(child.get("label")) or title
            text = _text(child.get("label"))
            if visible and bounds is not None and not (kind == "StaticText" and text == button_text):
                element = _element(child, kind, bounds, child_path, app_id)
                if element is not None:
                    out.append(element)
            # Düğmenin içindeki yazı düğmenin kendisidir; ikinci bir öğe olarak sayılmaz.
            walk(child, child_path, depth + 1, text if kind in _CLICKABLE and text else button_text)

    walk(root, "", 0, None)
    return ParsedTree(tuple(out), size, title, back, bar_bottom, keyboard)


def parse_frame(value: Any) -> Bounds | None:
    match = _FRAME.fullmatch(value) if isinstance(value, str) else None
    if match is None:
        return None
    x, y, width, height = (float(part) for part in match.groups())
    return Bounds(x1=round(x), y1=round(y), x2=round(x + width), y2=round(y + height))


def _element(node: dict[str, Any], kind: str, bounds: Bounds, path: str, app_id: str) -> UIElement | None:
    element_type = TYPES.get(kind, ElementType.CONTAINER)
    label = _text(node.get("label"))
    value = _text(node.get("value"))
    hint = _text(node.get("placeholderValue"))
    identifier = _text(node.get("rawIdentifier")) or None
    traits = _text(node.get("traits"))
    editable = element_type is ElementType.INPUT
    clickable = kind in _CLICKABLE or "Button" in traits or "Link" in traits
    if clickable and element_type in (ElementType.CONTAINER, ElementType.TEXT):
        element_type = ElementType.BUTTON
    scrollable = element_type is ElementType.LIST
    progress = kind in _PROGRESS
    text = label or (value if kind == "StaticText" else "")
    if editable:  # boş alan ipucunu değer olarak bildirir
        text = "" if value == hint else value
    if not (clickable or editable or scrollable or text or identifier or progress or element_type in _ALWAYS):
        return None  # anonim kap: gürültü
    locator = Locator(
        resource_id=identifier,
        content_desc=(label or None) if editable else None,
        text=None if editable or not text else text[:500],
        class_name=f"XCUIElementType{kind}",
        structural_path=path,
        bounds=bounds,
    )
    attributes: dict[str, Any] = {"package": app_id}
    if progress:
        attributes["progress"] = True
    if "Selected" in traits:
        attributes["selected"] = True
    return UIElement(
        element_id=element_id_for(locator),
        element_type=element_type,
        text=text,
        hint=hint if editable else "",
        content_desc=label if editable else "",
        bounds=bounds,
        clickable=clickable,
        editable=editable,
        scrollable=scrollable,
        checkable=kind in _CHECKABLE,
        checked=kind in _CHECKABLE and value == "1",
        enabled=_on(node, "isEnabled"),
        focused=_on(node, "isFocused", default=False),
        password=kind == "SecureTextField",
        locator=locator,
        attributes=attributes,
    )


_ALWAYS = frozenset({ElementType.IMAGE, ElementType.WEBVIEW})


def _bar_title(bar: dict[str, Any]) -> str:
    for child in bar.get("children") or ():
        if child.get("type") == "StaticText" and _text(child.get("label")):
            return _text(child.get("label"))
    return _text(bar.get("rawIdentifier")) or _text(bar.get("label"))


def _back_button(bar: dict[str, Any], width: int) -> Bounds | None:
    """Sistem geri düğmesi: gezinme çubuğunun sol ucundaki ilk düğme (kimliği BackButton'dır)."""
    buttons: list[tuple[Bounds, str]] = []

    def collect(node: dict[str, Any]) -> None:
        for child in node.get("children") or ():
            bounds = parse_frame(child.get("frame"))
            if child.get("type") == "Button" and bounds is not None and _on(child, "isVisible"):
                buttons.append((bounds, _text(child.get("rawIdentifier"))))
            collect(child)

    collect(bar)
    named = [b for b, identifier in buttons if identifier == "BackButton"]
    if named:
        return named[0]
    left = min((b for b, _ in buttons), key=lambda b: b.x1, default=None)
    return left if left is not None and left.x1 <= width * 0.1 else None


def _on(node: dict[str, Any], key: str, default: bool = True) -> bool:
    value = node.get(key)
    return default if value is None else str(value) in {"1", "true", "True"}


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def _inside(bounds: Bounds, size: tuple[int, int]) -> bool:
    if not bounds.is_valid:
        return False
    return not size[0] or (bounds.x2 > 0 and bounds.y2 > 0 and bounds.x1 < size[0] and bounds.y1 < size[1])


def screen_hash(app_id: str, title: str, elements: tuple[UIElement, ...]) -> str:
    """L1 özeti; asıl soyutlama motordadır. Aynı türden öğeler 3'te kesilir, metin girmez."""
    counts = Counter(
        (e.locator.class_name, e.locator.resource_id or "")
        for e in elements
        if e.clickable or e.editable or e.scrollable
    )
    parts = sorted(f"{cls}#{rid}x{min(n, 3)}" for (cls, rid), n in counts.items())
    digest = hashlib.sha1("|".join([app_id, title, *parts]).encode("utf-8")).hexdigest()[:8]
    return f"s:{digest}"
