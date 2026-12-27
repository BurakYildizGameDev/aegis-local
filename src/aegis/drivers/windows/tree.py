"""Windows UI Automation ağaç eşlemesi (ADR 0042 §3, §4).

`RawTree` / `RawNode` yapısını platformdan bağımsız `UIElement` listesine çevirir.
Windows API'si kullanmaz; Linux'ta da içe aktarılabilir.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from aegis.core.models import Bounds, ElementType, Locator, UIElement
from aegis.drivers.locator import element_id_for
from aegis.drivers.windows.types import CONTROL_TYPES, TOGGLE_ON, RawNode, RawTree

TEXT_LIMIT = 4096  # bundan uzun metin kesilir, attributes["text_truncated"] = True

_DROPPED_CONTROL_TYPES = frozenset({"TitleBar", "ScrollBar", "Thumb", "ToolTip", "Separator"})
_CLICKABLE_PATTERNS = frozenset({"invoke", "toggle", "selection_item", "expand_collapse"})
_BUTTON_TYPES = frozenset(
    {
        "Button",
        "SplitButton",
        "Hyperlink",
        "MenuItem",
        "ListItem",
        "TreeItem",
        "TabItem",
        "DataItem",
        "HeaderItem",
    }
)
_CHECKBOX_TYPES = frozenset({"CheckBox", "RadioButton"})
_LIST_TYPES = frozenset({"List", "Tree", "DataGrid", "Table"})
_CONTAINER_TYPES = frozenset(
    {
        "Window",
        "Pane",
        "Group",
        "Tab",
        "ToolBar",
        "StatusBar",
        "Menu",
        "MenuBar",
        "Header",
        "Calendar",
        "AppBar",
        "SemanticZoom",
    }
)


@dataclass(frozen=True)
class TreeResult:
    elements: tuple[UIElement, ...]
    partial_reason: str | None  # None | "timeout" | "max_depth" | "max_elements"


def control_type_name(control_type: int) -> str:
    return CONTROL_TYPES.get(control_type, f"ControlType{control_type}")


def element_type(node: RawNode) -> ElementType:
    """ADR 0042 §3 tablosuna göre UIA düğümünü `ElementType`'a eşler."""
    ct_name = control_type_name(node.control_type)
    # WEBVIEW kuralı INPUT/TEXT kuralından önce uygulanır.
    if ct_name in {"Pane", "Document"} and (
        node.framework_id == "Chrome" or node.class_name == "Chrome_RenderWidgetHostHWND"
    ):
        return ElementType.WEBVIEW
    writable_value = "value" in node.patterns and not node.value_readonly
    if ct_name in {"Edit", "Spinner"} or (ct_name in {"ComboBox", "Document"} and writable_value):
        return ElementType.INPUT
    if ct_name == "Button" and "toggle" in node.patterns:
        return ElementType.SWITCH
    if ct_name in _BUTTON_TYPES or ct_name == "ComboBox":
        return ElementType.BUTTON
    if ct_name in _CHECKBOX_TYPES:
        return ElementType.CHECKBOX
    if ct_name in {"Text", "Document"}:
        return ElementType.TEXT
    if ct_name == "Image":
        return ElementType.IMAGE
    if ct_name in _LIST_TYPES:
        return ElementType.LIST
    if ct_name in _CONTAINER_TYPES:
        return ElementType.CONTAINER
    return ElementType.UNKNOWN


_COUNTER_ID_PREFIXES = ("JavaFX", "WindowsForms10.Window.", "HwndWrapper", "Qt", "SWT_Window")
_TITLE_NUMBER = re.compile(r"\d+")
_SPACES = re.compile(r"\s+")


def window_name(root: RawNode) -> str:
    """Pencere kimliği: automation_id → başlık (name) → class_name (ilk boş olmayan).

    (W9, ADR 0047 §9) Sayaçlı çatı kimlikleri (`JavaFX1491`) atlanır. Başlıktan gelen addaki sayılar `#` olur
    ve boşluklar sadeleşir: başlıkta canlı değer (UVtools "RAM: 171.63 MB") ya da sekme sayacı (Notepad++
    "new 2") her ekranı yeni pencere yapıyordu."""
    automation = root.automation_id.strip()
    base = automation.rstrip("0123456789")
    if base and base != automation and base.startswith(_COUNTER_ID_PREFIXES):
        automation = ""
    else:
        base = ""
    if automation:
        return automation
    title = _SPACES.sub(" ", _TITLE_NUMBER.sub("#", root.name)).strip()
    if title:
        return title
    return root.class_name.strip() or base


def _is_valid_rect(rect: tuple[int, int, int, int]) -> bool:
    return rect[2] > rect[0] and rect[3] > rect[1]


def _intersects(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> bool:
    return a[2] > b[0] and b[2] > a[0] and a[3] > b[1] and b[3] > a[1]


_CAPTION_BUTTON_IDS = frozenset({"Minimize", "Maximize", "Restore", "Close"})


_CAPTION_BUTTON_NAMES = frozenset(
    {
        "minimize",
        "maximize",
        "restore",
        "restore down",
        "close",
        "simge durumuna küçült",
        "ekranı kapla",
        "aşağı geri getir",
        "kapat",
    }
)
_CAPTION_BAND_PX = 56  # özel başlık çubuğu yüksekliği (DPI 96'da ~32 px; pay bırakıldı)
_CAPTION_CORNER_PX = 240  # sağ üst köşede küçült/büyüt/kapat üçlüsünün genişliği


def _is_custom_caption_button(node: RawNode, root_rect: tuple[int, int, int, int] | None) -> bool:
    """(W9) Kendi başlık çubuğunu çizen uygulamaların (ShareX 22.5 ikinci turda) küçült/kapat düğmeleri: ad
    çerçeve düğmesi adı ve pencerenin sağ üst köşesinde. Diyalogun altındaki "Close" düğmesi bu değildir."""
    if root_rect is None or not _is_valid_rect(root_rect) or not _is_valid_rect(node.rect):
        return False
    if node.name.strip().casefold() not in _CAPTION_BUTTON_NAMES:
        return False
    return node.rect[1] < root_rect[1] + _CAPTION_BAND_PX and node.rect[2] > root_rect[2] - _CAPTION_CORNER_PX


def is_window_chrome(node: RawNode, root_rect: tuple[int, int, int, int] | None = None) -> bool:
    """(W9, ADR 0047 §3) Pencere çerçevesi: başlık çubuğu, sistem menüsü, küçült/büyüt/kapat düğmeleri.

    Alt ağacıyla birlikte atılır: keşif bunlara dokunmamalı (kapat, küçült, sistem menüsü) ve boş bir tuval
    ya da oyun penceresi çerçevesi yüzünden "okunabilir ağaç" sayılmamalı. Pencere kaydırma çubukları zaten
    `ScrollBar` olarak atılır."""
    kind = control_type_name(node.control_type)
    if kind == "TitleBar":
        return True
    if kind == "MenuBar" and node.automation_id == "SystemMenuBar":
        return True
    if kind != "Button":
        return False
    return node.automation_id in _CAPTION_BUTTON_IDS or _is_custom_caption_button(node, root_rect)


def has_actionable(elements: tuple[UIElement, ...]) -> bool:
    """(W9) Ağaçta dokunulabilir, yazılabilir, işaretlenebilir ya da kaydırılabilir öğe var mı? Yoksa ekran
    kör moddadır: tek bir boş bölme (Swing, oyun, tuval) okunabilir ağaç sayılmaz."""
    return any(e.clickable or e.editable or e.checkable or e.scrollable for e in elements)


def _to_ui_element(node: RawNode, path: str) -> UIElement:
    ct_name = control_type_name(node.control_type)
    el_type = element_type(node)
    raw_text = ("" if node.password else node.value or "") if el_type is ElementType.INPUT else node.name
    truncated = len(raw_text) > TEXT_LIMIT
    text = raw_text[:TEXT_LIMIT] if truncated else raw_text
    clickable = node.enabled and (
        bool(node.patterns & _CLICKABLE_PATTERNS)
        or el_type in {ElementType.BUTTON, ElementType.SWITCH, ElementType.CHECKBOX}
    )
    editable = el_type is ElementType.INPUT and "value" in node.patterns and not node.value_readonly
    scrollable = "scroll" in node.patterns and (node.scroll_h or node.scroll_v)
    checkable = "toggle" in node.patterns or ct_name == "RadioButton"
    checked = node.toggle_state == TOGGLE_ON or (ct_name == "RadioButton" and node.selected is True)
    x1, y1, x2, y2 = node.rect
    bounds = Bounds(x1=x1, y1=y1, x2=x2, y2=y2)
    locator = Locator(
        resource_id=node.automation_id or None,
        content_desc=node.name or None,
        text=text or None,
        class_name=ct_name,
        structural_path=path,
        bounds=bounds,
    )
    attributes: dict[str, Any] = {
        "automation_id": node.automation_id,
        "class": node.class_name,
        "control_type": ct_name,
        "framework_id": node.framework_id,
        "pid": node.pid,
        "patterns": sorted(node.patterns),
    }
    if node.hwnd:
        attributes["hwnd"] = node.hwnd
    if ct_name == "ProgressBar":
        attributes["progress"] = True
    if truncated:
        attributes["text_truncated"] = True
    return UIElement(
        element_id=element_id_for(locator),
        element_type=el_type,
        text=text,
        hint=node.help_text,
        content_desc=node.name,
        bounds=bounds,
        clickable=clickable,
        long_clickable=False,
        editable=editable,
        scrollable=scrollable,
        checkable=checkable,
        checked=checked,
        enabled=node.enabled,
        focused=node.focused,
        password=node.password,
        locator=locator,
        attributes=attributes,
    )


# (W9) Adsız girdi denetimine komşu etiket: WinForms/Win32'de etiket ayrı bir `Text` öğesidir ve denetimin
# Name'i boştur (gerçek turda adsız dil seçicisi kaçınma kalıbına takılmadı, keşif arayüz dilini değiştirdi).
_LABELABLE = frozenset({"ComboBox", "Edit", "Spinner", "Slider"})
_LABEL_ROW_SLACK_PX = 8  # aynı satır: dikey merkezler bu kadar ve denetim yüksekliğinin yarısı içinde
_LABEL_ABOVE_PX = 40  # üstteki etiket: denetimin üst kenarına en çok bu kadar uzak


def _nearby_label(label: UIElement, control: UIElement) -> bool:
    lb, cb = label.bounds, control.bounds
    label_mid = (lb.y1 + lb.y2) / 2
    control_mid = (cb.y1 + cb.y2) / 2
    same_row = (
        abs(label_mid - control_mid) <= max(_LABEL_ROW_SLACK_PX, (cb.y2 - cb.y1) / 2) and lb.x2 <= cb.x1 + 4
    )
    above = 0 <= cb.y1 - lb.y2 <= _LABEL_ABOVE_PX and lb.x1 < cb.x2 and lb.x2 > cb.x1
    return same_row or above


def _with_inferred_labels(elements: list[UIElement]) -> list[UIElement]:
    """Adı ve yardım metni boş girdi denetimine, ön sırada hemen önündeki yakın `Text` öğesi `hint` olur."""
    out: list[UIElement] = []
    last_label: UIElement | None = None
    for element in elements:
        kind = element.locator.class_name
        if kind == "Text" and element.content_desc.strip():
            last_label = element
        elif (
            kind in _LABELABLE
            and not element.content_desc.strip()
            and not element.hint.strip()
            and last_label is not None
            and _nearby_label(last_label, element)
        ):
            element = element.model_copy(
                update={
                    "hint": last_label.content_desc.strip(),
                    "attributes": {**element.attributes, "label_inferred": True},
                }
            )
            last_label = None
        out.append(element)
    return out


FLUTTER_VIEW_CLASS = "FLUTTERVIEW"
_TAP_GUESS_CHARS = 40
# Simgeli düğme düz yazı değil adlı görüntüdür.
_TAP_GUESS_TYPES = frozenset({"Text", "Group", "Image", "Custom"})


def has_flutter_view(root: RawNode) -> bool:
    stack = [root]
    while stack:
        node = stack.pop()
        if FLUTTER_VIEW_CLASS in (node.class_name, node.name):
            return True
        stack.extend(node.children)
    return False


def _with_flutter_taps(elements: list[UIElement]) -> list[UIElement]:
    """(ADR 0068) Flutter'da anlamı bildirilmemiş düğme UIA'da düz yazıdır (AppFlowy: "Continue with email").
    Kısa adlı öğeler dokunulabilir sayılır; yazı alanları işaretlenir (`input.py` yalnız klavye kullanır)."""
    return [
        e.model_copy(update={"attributes": {**e.attributes, "flutter": True}})
        if e.editable
        else e.model_copy(update={"clickable": True, "attributes": {**e.attributes, "tap_guess": True}})
        if e.locator.class_name in _TAP_GUESS_TYPES
        and e.enabled
        and not (e.clickable or e.editable)
        and 0 < len(e.content_desc.strip()) <= _TAP_GUESS_CHARS
        else e
        for e in elements
    ]


def to_elements(tree: RawTree, *, max_depth: int, max_elements: int) -> TreeResult:
    """`RawTree`'yi ön sıralı gezerek `UIElement` listesine dönüştürür."""
    elements: list[UIElement] = []
    reason: str | None = tree.partial_reason
    root_rect = tree.root.rect
    root_rect_valid = _is_valid_rect(root_rect)

    def record_reason(candidate: str) -> None:
        nonlocal reason
        if reason is None:
            reason = candidate

    def walk(node: RawNode, depth: int, path: str) -> bool:
        if depth > max_depth:
            record_reason("max_depth")
            return True
        ct_name = control_type_name(node.control_type)
        if (
            ct_name in _DROPPED_CONTROL_TYPES
            or is_window_chrome(node, root_rect if root_rect_valid else None)
            or node.offscreen
        ):
            return True
        valid_rect = _is_valid_rect(node.rect)
        if valid_rect and root_rect_valid and not _intersects(node.rect, root_rect):
            return True
        if valid_rect:
            if len(elements) >= max_elements:
                record_reason("max_elements")
                return False
            elements.append(_to_ui_element(node, path))
        for idx, child in enumerate(node.children):
            if not walk(child, depth + 1, f"{path}/{idx}" if path else str(idx)):
                return False
        return True

    for idx, child in enumerate(tree.root.children):
        if not walk(child, 1, str(idx)):
            break

    labelled = _with_inferred_labels(elements)
    if has_flutter_view(tree.root):
        labelled = _with_flutter_taps(labelled)
    return TreeResult(elements=tuple(labelled), partial_reason=reason)
