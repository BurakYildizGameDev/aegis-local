"""IntentExtra: tip/aralık denetimi, uzun değerlerin kısa gösterimi, JSON gidiş-dönüşü (ADR 0026)."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from aegis.core.intents import MAX_EXTRA_CHARS, IntentExtra, padded_uri


@pytest.mark.parametrize(
    ("kind", "value"),
    [
        ("string", ""),
        ("string", "'; rm -rf /"),
        ("uri", "content://x/%%"),
        ("int", -(2**31)),
        ("int", 2**31 - 1),
        ("long", 2**63 - 1),
        ("float", 1.5),
        ("float", 3),
        ("float", "NaN"),
        ("bool", False),
        ("string_array", ("a", "b,c")),
        ("null", None),
    ],
)
def test_valid_values_round_trip(kind: Any, value: Any) -> None:
    extra = IntentExtra(key="k", type=kind, value=value)
    again = IntentExtra.model_validate_json(extra.model_dump_json(exclude_defaults=True))
    assert again == extra
    assert type(again.value) is type(extra.value)


@pytest.mark.parametrize(
    ("kind", "value"),
    [
        ("string", 1),
        ("string", None),
        ("string", "a\x00b"),
        ("string", "\ud800"),
        ("int", 2**31),
        ("int", "1"),
        ("int", True),
        ("long", -(2**63) - 1),
        ("float", "abc"),
        ("float", float("nan")),
        ("float", True),
        ("bool", "true"),
        ("bool", 1),
        ("string_array", ()),
        ("string_array", "a,b"),
        ("string_array", ("a\x00",)),
        ("null", "x"),
    ],
)
def test_invalid_values_are_rejected(kind: Any, value: Any) -> None:
    with pytest.raises(ValidationError):
        IntentExtra(key="k", type=kind, value=value)


def test_key_and_repeat_rules() -> None:
    for key in ("", "a\x00"):
        with pytest.raises(ValidationError):
            IntentExtra(key=key, type="null")
    with pytest.raises(ValidationError):
        IntentExtra(key="k", type="int", value=1, repeat=2)
    with pytest.raises(ValidationError):
        IntentExtra(key="k", type="string", value="A", repeat=MAX_EXTRA_CHARS + 1)
    long = IntentExtra(key="k", type="string", value="AB", repeat=5000)
    assert long.text == "AB" * 5000
    assert len(long.model_dump_json()) < 100  # günlükte kısa kalır


def test_preview() -> None:
    def show(kind: Any, value: Any = None, **kw: Any) -> str:
        return IntentExtra(key="k", type=kind, value=value, **kw).preview()

    assert show("null") == "k=null"
    assert show("string", "") == 'k=""'
    assert show("string", "A", repeat=10000) == f'k="{"A" * 40}…" (10000 karakter)'
    assert show("bool", True) == "k=true (bool)"
    assert show("int", -1) == "k=-1 (int)"
    assert show("string_array", ("a", "b")) == "k=[a, b]"


def test_padded_uri() -> None:
    assert padded_uri("x://h/", 3) == "x://h/AAA"
    assert padded_uri("x://h/") == "x://h/"
    for uri, pad in (("x://h/", MAX_EXTRA_CHARS), ("x://h/", -1), ("x://\x00", 0)):
        with pytest.raises(ValueError, match="deep link"):
            padded_uri(uri, pad)
