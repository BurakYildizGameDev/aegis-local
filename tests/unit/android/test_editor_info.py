"""Alanın klavyeye bildirdiği tür (ADR 0086)."""

from __future__ import annotations

import pytest

from aegis.drivers.android.editor_info import editor_info, input_type

PKG = "com.aegis.target"


def _record(kind: int, options: int, package: str = PKG) -> str:
    return (
        f"  mInputEditorInfo:\n    inputType=0x{kind:x} imeOptions=0x{options:x} privateImeOptions=null\n"
        f"    packageName={package} autofillId=1\n"
    )


@pytest.mark.parametrize(
    ("value", "name"),
    [
        (0x1, "text"),
        (0x20001, "textMultiLine"),
        (0x21, "textEmailAddress"),
        (0x11, "textUri"),
        (0x81, "textPassword"),
        (0x2, "number"),
        (0x2002, "numberDecimal"),
        (0x3002, "numberDecimal"),
        (0x1002, "numberSigned"),
        (0x12, "numberPassword"),
        (0x3, "phone"),
        (0x14, "date"),
        (0x24, "time"),
    ],
)
def test_names_match_the_xml_attribute(value: int, name: str) -> None:
    assert input_type(value) == name


def test_only_the_field_of_the_tested_app_counts() -> None:
    assert editor_info(_record(0x2, 0x6), PKG) == {"input_type": "number", "ime_action": "done"}
    assert editor_info(_record(0x2, 0x6, "com.other"), PKG) is None
    assert editor_info(_record(0x0, 0x0), PKG) is None
    assert editor_info(_record(0x1, 0x3) + _record(0x2, 0x6, "com.other"), PKG) == {
        "input_type": "text",
        "ime_action": "search",
    }


def test_enter_of_a_multi_line_field_is_a_new_line() -> None:
    assert editor_info(_record(0x20001, 0x6), PKG) == {"input_type": "textMultiLine", "ime_action": "newline"}
    assert editor_info(_record(0x1, 0x40000006), PKG) == {"input_type": "text", "ime_action": "newline"}
