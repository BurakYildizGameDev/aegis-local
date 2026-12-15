"""Windows sanal tuş tabloları ve Unicode klavye olayı üreteci (ADR 0042 §1, §7).

`SendInput` yapılarını oluşturmadan saf `KeyEvent` listeleri üretir; Linux'ta da çalışır.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class KeyEvent:
    vk: int = 0  # sanal tuş kodu; unicode olayda 0
    char: int = 0  # unicode olayda UTF-16 kod birimi
    up: bool = False


KEY_NAMES: dict[str, int] = {
    "enter": 0x0D,
    "return": 0x0D,
    "tab": 0x09,
    "escape": 0x1B,
    "esc": 0x1B,
    "back": 0x1B,
    "backspace": 0x08,
    "del": 0x2E,
    "delete": 0x2E,
    "insert": 0x2D,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "pagedown": 0x22,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "space": 0x20,
    "menu": 0x5D,
    "apps": 0x5D,
    "ctrl": 0x11,
    "control": 0x11,
    "shift": 0x10,
    "alt": 0x12,
    "win": 0x5B,
    **{f"f{i}": 0x70 + i - 1 for i in range(1, 13)},
    **{chr(ord("a") + i): 0x41 + i for i in range(26)},
    **{str(i): 0x30 + i for i in range(10)},
}


def parse_combo(spec: str) -> tuple[int, ...]:
    """`"ctrl+shift+a"` biçimindeki tuş birleşimini sanal tuş kodlarına çevirir."""
    if not spec.strip():
        raise ValueError("boş tuş birleşimi")
    vks: list[int] = []
    for raw_part in spec.split("+"):
        name = raw_part.strip().lower()
        if not name:
            raise ValueError(f"geçersiz tuş birleşimi: {spec!r}")
        vk = KEY_NAMES.get(name)
        if vk is None:
            raise ValueError(f"bilinmeyen tuş adı: {name!r}")
        vks.append(vk)
    return tuple(vks)


def combo_events(spec: str) -> list[KeyEvent]:
    """Tuş birleşimi için sıralı basış ve ters sıralı bırakış olayları üretir."""
    vks = parse_combo(spec)
    presses = [KeyEvent(vk=vk, up=False) for vk in vks]
    releases = [KeyEvent(vk=vk, up=True) for vk in reversed(vks)]
    return presses + releases


def text_events(text: str) -> list[KeyEvent]:
    """Metni `SendInput` için sanal tuş ve UTF-16 kod birimi olaylarına çevirir."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    events: list[KeyEvent] = []
    for ch in normalized:
        if ch == "\n":
            events.append(KeyEvent(vk=0x0D, up=False))
            events.append(KeyEvent(vk=0x0D, up=True))
        elif ch == "\t":
            events.append(KeyEvent(vk=0x09, up=False))
            events.append(KeyEvent(vk=0x09, up=True))
        else:
            raw = ch.encode("utf-16-le")
            for offset in range(0, len(raw), 2):
                unit = int.from_bytes(raw[offset : offset + 2], "little")
                events.append(KeyEvent(char=unit, up=False))
                events.append(KeyEvent(char=unit, up=True))
    return events


def _is_pair(down: KeyEvent, up: KeyEvent) -> bool:
    return not down.up and up.up and down.vk == up.vk and down.char == up.char


def _is_high_surrogate(ev: KeyEvent) -> bool:
    return ev.vk == 0 and 0xD800 <= ev.char <= 0xDBFF and not ev.up


def _is_low_surrogate(ev: KeyEvent) -> bool:
    return ev.vk == 0 and 0xDC00 <= ev.char <= 0xDFFF and not ev.up


def _group_size(events: Sequence[KeyEvent], index: int) -> int:
    if (
        index + 3 < len(events)
        and _is_high_surrogate(events[index])
        and _is_pair(events[index], events[index + 1])
        and _is_low_surrogate(events[index + 2])
        and _is_pair(events[index + 2], events[index + 3])
    ):
        return 4
    if index + 1 < len(events) and _is_pair(events[index], events[index + 1]):
        return 2
    return 1


def chunk_events(events: Sequence[KeyEvent], size: int = 256) -> list[list[KeyEvent]]:
    """Olayları en çok `size` uzunlukta parçalara böler; çiftleri ve vekil çiftleri bölmez."""
    if size < 1:
        raise ValueError("parça boyutu en az 1 olmalı")
    if not events:
        return []
    chunks: list[list[KeyEvent]] = []
    current: list[KeyEvent] = []
    index = 0
    while index < len(events):
        step = _group_size(events, index)
        group = list(events[index : index + step])
        if current and len(current) + len(group) > size:
            chunks.append(current)
            current = group
        else:
            current.extend(group)
        index += step
    if current:
        chunks.append(current)
    return chunks
