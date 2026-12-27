from __future__ import annotations

from typing import Any

import pytest

from aegis.core.models import ElementType
from aegis.drivers.windows.tree import (
    TEXT_LIMIT,
    control_type_name,
    element_type,
    has_actionable,
    is_window_chrome,
    to_elements,
    window_name,
)
from aegis.drivers.windows.types import TOGGLE_INDETERMINATE, TOGGLE_OFF, TOGGLE_ON, RawNode, RawTree

CT_BUTTON = 50000
CT_CALENDAR = 50001
CT_CHECKBOX = 50002
CT_COMBOBOX = 50003
CT_EDIT = 50004
CT_HYPERLINK = 50005
CT_IMAGE = 50006
CT_LISTITEM = 50007
CT_LIST = 50008
CT_MENU = 50009
CT_MENUBAR = 50010
CT_MENUITEM = 50011
CT_PROGRESSBAR = 50012
CT_RADIOBUTTON = 50013
CT_SCROLLBAR = 50014
CT_SLIDER = 50015
CT_SPINNER = 50016
CT_STATUSBAR = 50017
CT_TAB = 50018
CT_TABITEM = 50019
CT_TEXT = 50020
CT_TOOLBAR = 50021
CT_TOOLTIP = 50022
CT_TREE = 50023
CT_TREEITEM = 50024
CT_CUSTOM = 50025
CT_GROUP = 50026
CT_THUMB = 50027
CT_DATAGRID = 50028
CT_DATAITEM = 50029
CT_DOCUMENT = 50030
CT_SPLITBUTTON = 50031
CT_WINDOW = 50032
CT_PANE = 50033
CT_HEADER = 50034
CT_HEADERITEM = 50035
CT_TABLE = 50036
CT_TITLEBAR = 50037
CT_SEPARATOR = 50038
CT_SEMANTICZOOM = 50039
CT_APPBAR = 50040


def _node(ct: int, **kwargs: Any) -> RawNode:
    defaults: dict[str, Any] = {"rect": (10, 10, 110, 50)}
    defaults.update(kwargs)
    return RawNode(control_type=ct, **defaults)


def _win(*children: RawNode, rect: tuple[int, int, int, int] = (0, 0, 800, 600)) -> RawTree:
    return RawTree(root=RawNode(control_type=CT_WINDOW, rect=rect, children=children))


@pytest.mark.parametrize(
    ("node", "expected"),
    [
        (_node(CT_EDIT), ElementType.INPUT),
        (_node(CT_SPINNER), ElementType.INPUT),
        (_node(CT_COMBOBOX, patterns=frozenset({"value"}), value_readonly=False), ElementType.INPUT),
        (_node(CT_COMBOBOX, patterns=frozenset({"value"}), value_readonly=True), ElementType.BUTTON),
        (_node(CT_COMBOBOX), ElementType.BUTTON),
        (_node(CT_DOCUMENT, patterns=frozenset({"value"}), value_readonly=False), ElementType.INPUT),
        (_node(CT_DOCUMENT, patterns=frozenset({"value"}), value_readonly=True), ElementType.TEXT),
        (_node(CT_DOCUMENT), ElementType.TEXT),
        (_node(CT_BUTTON, patterns=frozenset({"toggle"})), ElementType.SWITCH),
        (_node(CT_BUTTON), ElementType.BUTTON),
        (_node(CT_SPLITBUTTON), ElementType.BUTTON),
        (_node(CT_HYPERLINK), ElementType.BUTTON),
        (_node(CT_MENUITEM), ElementType.BUTTON),
        (_node(CT_LISTITEM), ElementType.BUTTON),
        (_node(CT_TREEITEM), ElementType.BUTTON),
        (_node(CT_TABITEM), ElementType.BUTTON),
        (_node(CT_DATAITEM), ElementType.BUTTON),
        (_node(CT_HEADERITEM), ElementType.BUTTON),
        (_node(CT_CHECKBOX), ElementType.CHECKBOX),
        (_node(CT_RADIOBUTTON), ElementType.CHECKBOX),
        (_node(CT_TEXT), ElementType.TEXT),
        (_node(CT_IMAGE), ElementType.IMAGE),
        (_node(CT_LIST), ElementType.LIST),
        (_node(CT_TREE), ElementType.LIST),
        (_node(CT_DATAGRID), ElementType.LIST),
        (_node(CT_TABLE), ElementType.LIST),
        (_node(CT_WINDOW), ElementType.CONTAINER),
        (_node(CT_PANE), ElementType.CONTAINER),
        (_node(CT_GROUP), ElementType.CONTAINER),
        (_node(CT_TAB), ElementType.CONTAINER),
        (_node(CT_TOOLBAR), ElementType.CONTAINER),
        (_node(CT_STATUSBAR), ElementType.CONTAINER),
        (_node(CT_MENU), ElementType.CONTAINER),
        (_node(CT_MENUBAR), ElementType.CONTAINER),
        (_node(CT_HEADER), ElementType.CONTAINER),
        (_node(CT_CALENDAR), ElementType.CONTAINER),
        (_node(CT_APPBAR), ElementType.CONTAINER),
        (_node(CT_SEMANTICZOOM), ElementType.CONTAINER),
        (_node(CT_CUSTOM), ElementType.UNKNOWN),
        (_node(CT_PROGRESSBAR), ElementType.UNKNOWN),
        (_node(CT_SLIDER), ElementType.UNKNOWN),
        (_node(59999), ElementType.UNKNOWN),
    ],
)
def test_element_type_mapping(node: RawNode, expected: ElementType) -> None:
    assert element_type(node) is expected


def test_webview_takes_precedence_over_input_and_text() -> None:
    chrome_doc_writable = _node(
        CT_DOCUMENT,
        framework_id="Chrome",
        patterns=frozenset({"value"}),
        value_readonly=False,
    )
    chrome_doc_readonly = _node(
        CT_DOCUMENT,
        class_name="Chrome_RenderWidgetHostHWND",
        patterns=frozenset({"value"}),
        value_readonly=True,
    )
    chrome_pane = _node(CT_PANE, framework_id="Chrome")
    chrome_pane_hwnd = _node(CT_PANE, class_name="Chrome_RenderWidgetHostHWND")
    chrome_button = _node(CT_BUTTON, framework_id="Chrome")

    assert element_type(chrome_doc_writable) is ElementType.WEBVIEW
    assert element_type(chrome_doc_readonly) is ElementType.WEBVIEW
    assert element_type(chrome_pane) is ElementType.WEBVIEW
    assert element_type(chrome_pane_hwnd) is ElementType.WEBVIEW
    assert element_type(chrome_button) is ElementType.BUTTON


def test_control_type_name_and_window_name() -> None:
    assert control_type_name(CT_BUTTON) == "Button"
    assert control_type_name(59999) == "ControlType59999"

    win_id = RawNode(CT_WINDOW, automation_id=" frmMain ", name="Başlık", class_name="Cls")
    win_name = RawNode(CT_WINDOW, automation_id="  ", name=" Başlık ", class_name="Cls")
    assert window_name(win_id) == "frmMain"
    assert window_name(win_name) == "Başlık"
    assert window_name(RawNode(CT_WINDOW, class_name=" WinClass ")) == "WinClass"
    assert window_name(RawNode(CT_WINDOW)) == ""


@pytest.mark.parametrize("dropped_ct", [CT_TITLEBAR, CT_SCROLLBAR, CT_THUMB, CT_TOOLTIP, CT_SEPARATOR])
def test_dropped_types_drop_entire_subtree(dropped_ct: int) -> None:
    tree = _win(
        _node(dropped_ct, name="Atılacak", children=(_node(CT_BUTTON, name="Gizli düğme"),)),
        _node(CT_BUTTON, name="Kalan"),
    )
    result = to_elements(tree, max_depth=10, max_elements=100)
    assert [e.text for e in result.elements] == ["Kalan"]
    assert result.elements[0].locator.structural_path == "1"


def test_offscreen_and_outside_root_dropped_with_subtree() -> None:
    tree = _win(
        _node(CT_PANE, offscreen=True, children=(_node(CT_BUTTON, name="Offscreen çocuk"),)),
        _node(CT_PANE, rect=(900, 100, 1100, 200), children=(_node(CT_BUTTON, name="Dış çocuk"),)),
        _node(CT_BUTTON, name="Görünür", rect=(750, 550, 850, 620)),  # kısmen kesişir → tutulur
    )
    result = to_elements(tree, max_depth=10, max_elements=100)
    assert [e.text for e in result.elements] == ["Görünür"]
    assert result.elements[0].locator.structural_path == "2"


def test_invalid_rect_skips_node_but_preserves_children_and_raw_indices() -> None:
    tree = _win(
        _node(CT_TITLEBAR, name="Başlık"),  # indeks 0 atlandı
        _node(
            CT_PANE,
            rect=(0, 0, 0, 0),  # indeks 1: geçersiz dikdörtgen, yazılmaz ama çocukları gezilir
            children=(
                _node(CT_TEXT, name="Atlanan", offscreen=True),  # indeks 1/0 atlandı
                _node(CT_BUTTON, name="Bir", rect=(10, 10, 80, 40)),  # indeks 1/1
                _node(CT_BUTTON, name="İki", rect=(90, 10, 160, 40)),  # indeks 1/2
            ),
        ),
        _node(CT_BUTTON, name="Üç", rect=(10, 50, 80, 80)),  # indeks 2
    )
    result = to_elements(tree, max_depth=10, max_elements=100)
    assert [(e.text, e.locator.structural_path) for e in result.elements] == [
        ("Bir", "1/1"),
        ("İki", "1/2"),
        ("Üç", "2"),
    ]


def test_depth_elements_and_partial_reason_precedence() -> None:
    deep = _win(
        _node(
            CT_PANE,
            name="Kat1",
            children=(_node(CT_BUTTON, name="Kat2"),),
        ),
        _node(CT_BUTTON, name="Kardeş"),
    )
    depth_res = to_elements(deep, max_depth=1, max_elements=100)
    assert depth_res.partial_reason == "max_depth"
    assert [e.text for e in depth_res.elements] == ["Kat1", "Kardeş"]

    elem_res = to_elements(deep, max_depth=10, max_elements=2)
    assert elem_res.partial_reason == "max_elements"
    assert [e.text for e in elem_res.elements] == ["Kat1", "Kat2"]

    timeout_tree = RawTree(root=deep.root, partial_reason="timeout")
    timeout_res = to_elements(timeout_tree, max_depth=1, max_elements=1)
    assert timeout_res.partial_reason == "timeout"
    assert len(timeout_res.elements) == 1

    # Önce max_depth görülürse sonraki max_elements nedeni üzerine yazmaz
    both_tree = _win(
        _node(CT_PANE, name="Dal1", children=(_node(CT_BUTTON, name="Derin"),)),
        _node(CT_BUTTON, name="Dal2"),
    )
    both_res = to_elements(both_tree, max_depth=1, max_elements=2)
    assert both_res.partial_reason == "max_depth"


def test_exact_max_elements_is_not_partial_unless_node_is_skipped() -> None:
    exact = _win(
        _node(CT_BUTTON, name="Bir"),
        _node(CT_BUTTON, name="İki"),
        _node(CT_BUTTON, name="Gizli", offscreen=True),
    )
    exact_res = to_elements(exact, max_depth=10, max_elements=2)
    assert exact_res.partial_reason is None
    assert [e.text for e in exact_res.elements] == ["Bir", "İki"]

    over = _win(
        _node(CT_BUTTON, name="Bir"),
        _node(CT_BUTTON, name="İki"),
        _node(CT_BUTTON, name="Üç"),
    )
    over_res = to_elements(over, max_depth=10, max_elements=2)
    assert over_res.partial_reason == "max_elements"
    assert [e.text for e in over_res.elements] == ["Bir", "İki"]


def test_password_truncation_element_fields_and_stable_id() -> None:
    long_value = "a" * 5000
    pwd_node = _node(
        CT_EDIT,
        automation_id="txtPwd",
        name="Parola",
        help_text="Şifrenizi girin",
        password=True,
        value="gizli-sifre",
        patterns=frozenset({"value"}),
        value_readonly=False,
        focused=True,
    )
    long_node = _node(
        CT_EDIT,
        automation_id="txtNote",
        name="Not",
        value=long_value,
        patterns=frozenset({"value"}),
        value_readonly=False,
        hwnd=12345,
        pid=42,
        class_name="WindowsForms10.EDIT",
        framework_id="WinForm",
    )
    switch_node = _node(
        CT_BUTTON,
        name="Bildirimler",
        patterns=frozenset({"toggle"}),
        toggle_state=TOGGLE_ON,
    )
    radio_node = _node(
        CT_RADIOBUTTON,
        name="Seçenek A",
        selected=True,
    )
    indet_box = _node(
        CT_CHECKBOX,
        name="Kısmi",
        patterns=frozenset({"toggle"}),
        toggle_state=TOGGLE_INDETERMINATE,
    )
    scroller = _node(
        CT_LIST,
        name="Liste",
        patterns=frozenset({"scroll", "selection_item"}),
        scroll_h=False,
        scroll_v=True,
    )
    progress = _node(CT_PROGRESSBAR, name="Yükleniyor", toggle_state=TOGGLE_OFF)

    tree = _win(pwd_node, long_node, switch_node, radio_node, indet_box, scroller, progress)
    first = to_elements(tree, max_depth=10, max_elements=100)
    second = to_elements(tree, max_depth=10, max_elements=100)
    assert [e.element_id for e in first.elements] == [e.element_id for e in second.elements]

    el_pwd, el_long, el_sw, el_radio, el_indet, el_scroll, el_prog = first.elements

    assert el_pwd.text == ""
    assert el_pwd.password is True
    assert el_pwd.editable is True
    assert el_pwd.focused is True
    assert el_pwd.content_desc == "Parola"
    assert el_pwd.hint == "Şifrenizi girin"
    assert el_pwd.locator.text is None
    assert "hwnd" not in el_pwd.attributes

    assert len(el_long.text) == TEXT_LIMIT
    assert el_long.attributes["text_truncated"] is True
    assert el_long.attributes["hwnd"] == 12345
    assert el_long.attributes["pid"] == 42
    assert el_long.attributes["class"] == "WindowsForms10.EDIT"
    assert el_long.attributes["control_type"] == "Edit"
    assert el_long.attributes["framework_id"] == "WinForm"
    assert el_long.attributes["patterns"] == ["value"]
    assert "package" not in el_long.attributes

    assert (el_sw.element_type, el_sw.checkable, el_sw.checked, el_sw.clickable) == (
        ElementType.SWITCH,
        True,
        True,
        True,
    )
    assert (el_radio.checkable, el_radio.checked, el_radio.clickable) == (True, True, True)
    assert (el_indet.checkable, el_indet.checked) == (True, False)
    assert (el_scroll.scrollable, el_scroll.clickable, el_scroll.long_clickable) == (True, True, False)
    assert el_prog.attributes["progress"] is True


def test_window_chrome_is_dropped_with_subtree() -> None:
    """(W9) Başlık çubuğu, sistem menüsü, küçült/büyüt/kapat düğmeleri ağaca girmez: keşif dokunmaz."""
    tree = _win(
        _node(CT_MENUBAR, automation_id="SystemMenuBar", children=(_node(CT_MENUITEM, name="Sistem"),)),
        _node(CT_BUTTON, automation_id="Minimize", name="Simge durumuna küçült"),
        _node(CT_BUTTON, automation_id="Close", name="Kapat"),
        _node(CT_MENUBAR, automation_id="MenuStrip", children=(_node(CT_MENUITEM, name="Dosya"),)),
        _node(CT_BUTTON, automation_id="closeButton", name="Kapat"),
    )
    result = to_elements(tree, max_depth=10, max_elements=100)
    assert [e.locator.resource_id for e in result.elements] == ["MenuStrip", None, "closeButton"]
    assert is_window_chrome(_node(CT_TITLEBAR))
    assert not is_window_chrome(_node(CT_BUTTON, automation_id="okButton"))


def test_frame_only_window_has_no_actionable_tree() -> None:
    """(W9) Yalnız çerçevesi ve boş bir bölmesi olan pencere (tuval, oyun, Swing) kör moddadır."""
    blank = _win(
        _node(CT_TITLEBAR, children=(_node(CT_BUTTON, automation_id="Close"),)),
        _node(CT_PANE, name="Tuval"),
    )
    assert not has_actionable(to_elements(blank, max_depth=10, max_elements=100).elements)
    form = _win(_node(CT_PANE, children=(_node(CT_BUTTON, name="Kaydet", patterns=frozenset({"invoke"})),)))
    assert has_actionable(to_elements(form, max_depth=10, max_elements=100).elements)


@pytest.mark.parametrize(
    ("automation_id", "name", "class_name", "expected"),
    [
        ("JavaFX1491", "Preferences", "GlassWndClass-GlassWindowClass-2", "Preferences"),
        ("JavaFX572", "", "", "JavaFX"),
        ("MainWindow", "Ana", "", "MainWindow"),
        ("Button12", "Tamam", "", "Button12"),
        ("", "Ayarlar", "Dialog", "Ayarlar"),
    ],
)
def test_counter_framework_ids_are_not_window_names(
    automation_id: str, name: str, class_name: str, expected: str
) -> None:
    """(W9) JavaFX pencere kimlikleri sayaçlıdır (`JavaFX1491`): her diyalog yeni ad olur, kapsam bozulur."""
    from aegis.drivers.windows.tree import window_name

    node = RawNode(control_type=50032, automation_id=automation_id, name=name, class_name=class_name)
    assert window_name(node) == expected


def test_title_numbers_are_masked_in_window_name() -> None:
    """(W9) Başlıktaki canlı değerler ve sayaçlar pencere kimliğini değiştirmez."""
    from aegis.drivers.windows.tree import window_name

    a = RawNode(control_type=50032, name="UVtools 7.2.3 X64   File: demo.sl1s   RAM: 171.63 MB")
    b = RawNode(control_type=50032, name="UVtools 7.2.3 X64   File: demo.sl1s   RAM: 308.07 MB")
    assert window_name(a) == window_name(b) == "UVtools #.#.# X# File: demo.sl#s RAM: #.# MB"
    assert window_name(RawNode(control_type=50032, name="new 2 - Notepad++")) == "new # - Notepad++"
    assert window_name(RawNode(control_type=50032, automation_id="Form1", name="x 1")) == "Form1"


def test_custom_title_bar_caption_buttons_are_chrome() -> None:
    """(W9) Kendi başlık çubuğunu çizen uygulamada sağ üstteki Minimize/Close düğmeleri çerçevedir; diyalogun
    altındaki "Close" düğmesi değildir (ikinci turda keşif ShareX'i Close ile tepsiye indirdi)."""
    from aegis.drivers.windows.tree import is_window_chrome

    pencere = (0, 0, 1000, 700)
    kapat = RawNode(control_type=50000, name="Close", rect=(950, 4, 990, 32))
    kucult = RawNode(control_type=50000, name="Minimize", rect=(860, 4, 900, 32))
    alttaki_kapat = RawNode(control_type=50000, name="Close", rect=(880, 640, 980, 680))
    soldaki = RawNode(control_type=50000, name="Close", rect=(10, 4, 50, 32))
    assert is_window_chrome(kapat, pencere)
    assert is_window_chrome(kucult, pencere)
    assert not is_window_chrome(alttaki_kapat, pencere)
    assert not is_window_chrome(soldaki, pencere)
    assert not is_window_chrome(kapat)  # pencere dikdörtgeni yoksa yalnız otomasyon kimliğine bakılır


def test_unnamed_input_gets_neighbouring_label_as_hint() -> None:
    """(W9) WinForms'ta etiket ayrı `Text` öğesidir; adsız dil seçicisi kaçınma kalıbına takılmıyordu."""
    tree = _win(
        _node(CT_TEXT, name="Language", rect=(200, 550, 280, 570)),
        _node(CT_COMBOBOX, rect=(300, 545, 500, 579)),  # aynı satır, sağda
        _node(CT_TEXT, name="Name", rect=(200, 100, 260, 118)),
        _node(CT_EDIT, rect=(200, 125, 500, 150)),  # hemen altta
        _node(CT_TEXT, name="Uzak etiket", rect=(200, 300, 260, 318)),
        _node(CT_EDIT, rect=(200, 400, 500, 425)),  # çok aşağıda: etiket verilmez
        _node(CT_TEXT, name="Adlı", rect=(200, 450, 260, 468)),
        _node(CT_EDIT, name="Kendi adı", rect=(270, 450, 500, 470)),  # adı var: dokunulmaz
    )
    elements = {
        e.locator.structural_path: e for e in to_elements(tree, max_depth=5, max_elements=50).elements
    }
    assert elements["1"].hint == "Language"
    assert elements["1"].attributes.get("label_inferred") is True
    assert elements["3"].hint == "Name"
    assert elements["5"].hint == ""
    assert elements["7"].hint == ""


def test_short_flutter_texts_are_tappable() -> None:
    """AppFlowy: "Anonymous" düğmesi UIA'da düz yazı olduğu için araç giriş ekranını geçemiyordu."""

    def window(class_name: str) -> RawTree:
        texts = tuple(
            RawNode(control_type=CT_TEXT, name=name, rect=(10, 10 + i * 30, 90, 30 + i * 30))
            for i, name in enumerate(["Anonymous", "x" * 41, " "])
        )
        icon = RawNode(control_type=CT_GROUP, name="Settings", rect=(10, 200, 90, 220))
        box = RawNode(control_type=CT_GROUP, rect=(0, 0, 800, 600))  # adsız kap denenmez
        children = (*texts, icon, box)
        view = RawNode(control_type=CT_PANE, class_name=class_name, rect=(0, 0, 800, 600), children=children)
        return RawTree(root=RawNode(control_type=CT_WINDOW, rect=(0, 0, 800, 600), children=(view,)))

    def taps(class_name: str) -> list[str]:
        found = to_elements(window(class_name), max_depth=20, max_elements=100).elements
        return [e.content_desc for e in found if e.clickable]

    assert taps("FLUTTERVIEW") == ["Anonymous", "Settings"]  # simgeli düğme adlı gruptur
    assert taps("Edit") == []
