"""Odaktaki metin alanının klavyeye bildirdiği tür ve gönderme tuşu — ADR 0086.

Öğe ağacı alanın giriş türünü vermez. Alan odaklanınca uygulama bunu klavyeye `EditorInfo` ile söyler;
`dumpsys input_method` çıktısında `mInputEditorInfo` bloğunda durur (API 30–36'da ölçüldü). Aynı satırlar
geçmiş kayıtlarında da vardır, bu yüzden yalnız o blok okunur.
"""

from __future__ import annotations

import re

_INFO = re.compile(
    r"mInputEditorInfo:\s+inputType=0x([0-9a-f]+)\s+imeOptions=0x([0-9a-f]+).{0,1500}?packageName=([\w.]+)",
    re.S,
)

_CLASS, _VARIATION = 0xF, 0xFF0
_TEXT = {
    0x10: "textUri",
    0x20: "textEmailAddress",
    0xD0: "textWebEmailAddress",
    0x80: "textPassword",
    0x90: "textVisiblePassword",
    0xE0: "textWebPassword",
}
_DATETIME = {0x10: "date", 0x20: "time"}
_MULTI_LINE, _SIGNED, _DECIMAL = 0x20000, 0x1000, 0x2000
_ACTIONS = {1: "none", 2: "go", 3: "search", 4: "send", 5: "next", 6: "done", 7: "previous"}
_NO_ENTER_ACTION = 0x40000000


def editor_info(dumpsys_input_method: str, package: str) -> dict[str, str] | None:
    """`{"input_type": …, "ime_action": …}`; uygulamanın alanı odakta değilse None."""
    found = _INFO.search(dumpsys_input_method)
    if found is None or found[3] != package or not (kind := int(found[1], 16)):
        return None
    return {"input_type": input_type(kind), "ime_action": _action(kind, int(found[2], 16))}


def input_type(value: int) -> str:
    """Android'in XML'deki adı; alt türü bilinmeyen metin `text` ya da `textMultiLine`."""
    variation = value & _VARIATION
    match value & _CLASS:
        case 1:
            return _TEXT.get(variation) or ("textMultiLine" if value & _MULTI_LINE else "text")
        case 2:
            if variation == 0x10:
                return "numberPassword"
            return "numberDecimal" if value & _DECIMAL else "numberSigned" if value & _SIGNED else "number"
        case 3:
            return "phone"
        case 4:
            return _DATETIME.get(variation, "datetime")
    return "unknown"


def _action(kind: int, options: int) -> str:
    """Enter'ın yaptığı iş. Çok satırlı alanda ya da "Enter gönderim değildir" bayrağında yeni satır açar."""
    if options & _NO_ENTER_ACTION or (kind & _CLASS == 1 and kind & _MULTI_LINE):
        return "newline"
    return _ACTIONS.get(options & 0xFF, "unspecified")
