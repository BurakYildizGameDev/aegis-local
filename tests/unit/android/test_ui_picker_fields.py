from __future__ import annotations

import random

import pytest

from aegis.core.models import ActionType, Capability, ElementType, ScreenState
from aegis.drivers.android.ui import parse_hierarchy
from aegis.engine.strategies.candidates import ActionPolicy, build_candidates


def _parse(class_name: str, attrs: str = ""):
    xml = (
        '<hierarchy><node package="com.example.app" '
        f'class="{class_name}" text="June 12" resource-id="com.example.app:id/date" '
        f'bounds="[10,20][210,80]" {attrs} /></hierarchy>'
    )
    return parse_hierarchy(xml, "com.example.app")[0]


@pytest.mark.parametrize(
    ("clickable", "kind"),
    [("true", ElementType.BUTTON), ("false", ElementType.TEXT)],
)
def test_non_focusable_edit_text_is_not_editable(clickable: str, kind: ElementType) -> None:
    """Odaklanamayan tarih alanı yazı girdisi olarak sunulmaz."""
    element = _parse("android.widget.EditText", f'focusable="false" clickable="{clickable}"')

    assert element.editable is False
    assert element.element_type is kind
    assert element.clickable is (clickable == "true")
    assert element.text == "June 12"
    assert element.locator.text is None


@pytest.mark.parametrize(
    "attrs",
    ['focusable="true"', ""],
    ids=["focusable", "attribute-absent"],
)
def test_edit_text_that_can_receive_focus_remains_an_input(attrs: str) -> None:
    """Odaklanabilen ve eski biçimli giriş alanları yazılabilir kalır."""
    element = _parse("android.widget.EditText", attrs)

    assert (element.element_type, element.editable) == (ElementType.INPUT, True)
    assert element.text == "June 12"
    assert element.locator.text is None


@pytest.mark.parametrize(
    "class_name",
    [
        "com.google.android.material.textfield.TextInputEditText",
        "android.widget.AutoCompleteTextView",
    ],
)
def test_other_android_text_fields_respect_non_focusable_state(class_name: str) -> None:
    """Diğer Android metin alanları da odak kapalıyken yazılabilir sayılmaz."""
    element = _parse(class_name, 'focusable="false" clickable="true"')

    assert (element.element_type, element.editable, element.clickable) == (
        ElementType.BUTTON,
        False,
        True,
    )
    assert element.text == "June 12"
    assert element.locator.text is None


@pytest.mark.parametrize(
    ("class_name", "attrs", "kind"),
    [
        ("android.widget.Button", 'focusable="false" clickable="true"', ElementType.BUTTON),
        ("android.widget.TextView", 'focusable="false" clickable="false"', ElementType.TEXT),
    ],
)
def test_non_edit_text_controls_keep_their_text_locator(
    class_name: str, attrs: str, kind: ElementType
) -> None:
    """EditText olmayan kontrollerin odak niteliği metin kimliğini değiştirmez."""
    element = _parse(class_name, attrs)

    assert element.element_type is kind
    assert element.editable is False
    assert element.locator.text == "June 12"


def test_picker_candidate_taps_instead_of_entering_text() -> None:
    """Tarih seçicisi için keşif adayı dokunma olur, metin girişi olmaz."""
    element = _parse("android.widget.EditText", 'focusable="false" clickable="true"')
    screen = ScreenState(
        screen_hash="picker-screen",
        abstraction_level=1,
        foreground_app="com.example.app",
        is_target_app=True,
        elements=(element,),
        captured_at=0.0,
    )

    candidates = build_candidates(
        screen,
        frozenset({Capability.INPUT_TEXT, Capability.TAP}),
        ActionPolicy(),
        random.Random(7),
        include_back=False,
    )

    assert [candidate.action.type for candidate in candidates] == [ActionType.TAP]
