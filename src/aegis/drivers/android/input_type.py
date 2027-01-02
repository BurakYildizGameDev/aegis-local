"""Metin alanının klavye türü (ADR 0105): `dumpsys input_method` çıktısındaki `EditorInfo.inputType`.

UI ağacı bu bilgiyi vermez; alan odaklanınca sistem onu klavyeye bildirir. Android 11 ve 14'te ölçüldü.
"""

from __future__ import annotations

import re

CLASS_MASK, VARIATION_MASK = 0xF, 0xFF0
TEXT, NUMBER, PHONE, DATETIME = 1, 2, 3, 4
SIGNED, DECIMAL = 0x1000, 0x2000
# Android'in kendi süzgeci bu sınıflarda klavyeden gelen harfleri atar.
FILTERED = frozenset({NUMBER, PHONE, DATETIME})
_TEXT_VARIATIONS = {
    0x10: "textUri",
    0x20: "textEmailAddress",
    0x80: "textPassword",
    0x90: "textVisiblePassword",
    0xD0: "textWebEmailAddress",
    0xE0: "textWebPassword",
}
# Android 12+ `mCurrentEditorInfo`, öncesi `mCurrentTextBoxAttribute`
_EDITOR = re.compile(r"(?:mCurrentEditorInfo|mCurrentTextBoxAttribute):\s*\n\s*inputType=0x([0-9a-fA-F]+)")
_SERVED = re.compile(r"^\s*mServedView=[^\n]*?[ :](?:id/)(\w+)", re.MULTILINE)


def parse_input_type(dumpsys: str, resource_id: str | None = None) -> int | None:
    """Odaklı alanın `inputType` değeri; bilinmiyorsa ya da odak başka alandaysa None."""
    editor = _EDITOR.search(dumpsys)
    if editor is None:
        return None
    served = _SERVED.search(dumpsys)
    if resource_id and served is not None and served.group(1) != resource_id.rsplit("/", 1)[-1]:
        return None
    return int(editor.group(1), 16) or None  # 0: klavye istemeyen görünüm


def is_filtered(input_type: int | None) -> bool:
    return input_type is not None and input_type & CLASS_MASK in FILTERED


def describe(input_type: int) -> str | None:
    """Motorun `attributes["input_type"]` adları (XML'deki `android:inputType` gibi); düz metinde None."""
    kind, variation = input_type & CLASS_MASK, input_type & VARIATION_MASK
    if kind == NUMBER:
        names = ["numberPassword" if variation == 0x10 else "number"]
        names += ["numberDecimal"] if input_type & DECIMAL else []
        names += ["numberSigned"] if input_type & SIGNED else []
        return "|".join(names)
    if kind == TEXT:
        return _TEXT_VARIATIONS.get(variation)
    return {PHONE: "phone", DATETIME: "datetime"}.get(kind)
