"""Windows sürücüsünün modülleri arasında geçen saf veri tipleri (ADR 0042 §1).

`uia.py` UI Automation'dan `RawNode` ağacı üretir; `tree.py` bunu `UIElement`'lere çevirir.
Bu dosya Windows API'si kullanmaz; Linux'ta da içe aktarılabilir.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from aegis.core.text import clean_text

# UIA ControlType kimlikleri (UIAutomationClient.h, UIA_*ControlTypeId).
CONTROL_TYPES: dict[int, str] = {
    50000: "Button",
    50001: "Calendar",
    50002: "CheckBox",
    50003: "ComboBox",
    50004: "Edit",
    50005: "Hyperlink",
    50006: "Image",
    50007: "ListItem",
    50008: "List",
    50009: "Menu",
    50010: "MenuBar",
    50011: "MenuItem",
    50012: "ProgressBar",
    50013: "RadioButton",
    50014: "ScrollBar",
    50015: "Slider",
    50016: "Spinner",
    50017: "StatusBar",
    50018: "Tab",
    50019: "TabItem",
    50020: "Text",
    50021: "ToolBar",
    50022: "ToolTip",
    50023: "Tree",
    50024: "TreeItem",
    50025: "Custom",
    50026: "Group",
    50027: "Thumb",
    50028: "DataGrid",
    50029: "DataItem",
    50030: "Document",
    50031: "SplitButton",
    50032: "Window",
    50033: "Pane",
    50034: "Header",
    50035: "HeaderItem",
    50036: "Table",
    50037: "TitleBar",
    50038: "Separator",
    50039: "SemanticZoom",
    50040: "AppBar",
}

# TogglePattern.ToggleState
TOGGLE_OFF = 0
TOGGLE_ON = 1
TOGGLE_INDETERMINATE = 2


@dataclass(frozen=True)
class RawNode:
    """UIA önbelleğinden okunan tek öğe; dikdörtgen fiziksel ekran pikselidir (x1, y1, x2, y2)."""

    control_type: int
    automation_id: str = ""
    name: str = ""
    class_name: str = ""
    framework_id: str = ""
    help_text: str = ""
    rect: tuple[int, int, int, int] = (0, 0, 0, 0)
    enabled: bool = True
    offscreen: bool = False
    focused: bool = False
    password: bool = False
    pid: int = 0
    hwnd: int = 0  # NativeWindowHandle; pencere olmayan öğelerde 0
    # Desteklenen desenler: "invoke", "value", "toggle", "selection_item", "expand_collapse", "scroll"
    patterns: frozenset[str] = frozenset()
    value: str | None = None  # ValuePattern.Value (parola alanında okunmaz: None)
    value_readonly: bool = True
    toggle_state: int | None = None  # TOGGLE_*
    selected: bool | None = None  # SelectionItemPattern.IsSelected
    scroll_h: bool = False  # ScrollPattern.HorizontallyScrollable
    scroll_v: bool = False  # ScrollPattern.VerticallyScrollable
    children: tuple[RawNode, ...] = ()

    def __post_init__(self) -> None:
        for name in ("automation_id", "name", "class_name", "help_text", "value"):
            text = getattr(self, name)
            if text and not text.isascii():
                object.__setattr__(self, name, clean_text(text))


@dataclass(frozen=True)
class RawTree:
    """Bir pencerenin okunmuş ağacı. `partial_reason` ∈ {None, "timeout", "max_depth", "max_elements"}."""

    root: RawNode
    partial_reason: str | None = None
    read_ms: float = 0.0
    nodes_read: int = 0
    skipped_children: int = 0


@dataclass(frozen=True)
class WindowInfo:
    """Üst düzey pencere (EnumWindows). `rect` fiziksel piksel; `owner` sahip pencere (yoksa 0)."""

    hwnd: int
    pid: int
    process_name: str  # süreç görüntü adı, ör. "AegisTargetWin.exe"
    class_name: str
    title: str
    rect: tuple[int, int, int, int]
    visible: bool = True
    minimized: bool = False
    owner: int = 0
    child_classes: tuple[tuple[str, int], ...] = field(default=())  # (sınıf, pid) — UWP CoreWindow tespiti
