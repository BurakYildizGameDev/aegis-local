"""A7 birim testleri: canary biçimi/CRC, kayıt defteri, payload üreteçleri, alan tipi çıkarımı."""

from __future__ import annotations

import random
from pathlib import Path

import pytest

from aegis.core.canary import CANARY_RE
from aegis.core.errors import ConfigError
from aegis.core.models import Bounds, ElementType, Locator, ScreenState, UIElement
from aegis.core.redaction import redaction_token
from aegis.engine.canary import CanaryFactory, CanaryRegistry, canary_namespace, is_valid_canary
from aegis.engine.field_inference import classify_text, fold, infer_field_type, words
from aegis.engine.payloads import PayloadLibrary, PayloadSpec, generate, load_library

REPO = Path(__file__).resolve().parents[3]
LIBRARY = load_library(REPO / "payloads" / "fuzz_payloads.yaml", REPO / "payloads" / "prompt_injection.yaml")


# ---------------------------------------------------------------- canary
def test_canary_format_crc_and_password_variant() -> None:
    factory = CanaryFactory(canary_namespace(42))
    free = factory.new("free_text")
    pwd = factory.new("password")
    assert CANARY_RE.fullmatch(free)
    assert CANARY_RE.fullmatch(pwd)
    assert free.startswith("AGC-")
    assert free.split("-")[2] == "0001"
    assert pwd.startswith("Agc!")
    assert any(c.isupper() for c in pwd)
    assert any(c.islower() for c in pwd)
    assert any(c.isdigit() for c in pwd)
    assert is_valid_canary(free)
    assert is_valid_canary(pwd)
    broken = free[:-1] + ("0" if free[-1] != "0" else "1")
    assert not is_valid_canary(broken)
    assert not is_valid_canary("AGC-zzzzzz-0001-aa")


def test_canary_namespace_is_seed_derived() -> None:
    assert canary_namespace(7) == canary_namespace(7)
    assert canary_namespace(7) != canary_namespace(8)
    a, b = CanaryFactory(canary_namespace(7)), CanaryFactory(canary_namespace(7))
    assert [a.new() for _ in range(3)] == [b.new() for _ in range(3)]


def test_registry_find_info_and_bind() -> None:
    reg = CanaryRegistry(CanaryFactory("abcdef"))
    c1 = reg.issue("email", "valid_value", element_id="e1")
    c2 = reg.issue("password", payload_id="canary.password")
    reg.bind_action(c2, "A000009")
    reg.bind_action(c2, "A000010")  # ilk bağlanan kalır
    hits = reg.find(f"D/Login: login aegis+{c1}@example.com {c2}")
    assert [h.canary for h in hits] == [c1, c2]
    info = reg.info(c2)
    assert info is not None
    assert info.kind == "password"
    assert info.action_id == "A000009"
    assert info.payload_id == "canary.password"
    assert reg.info("AGC-none") is None
    assert reg.values() == (c1, c2)


def test_registry_secret_is_stored_as_token() -> None:
    reg = CanaryRegistry(CanaryFactory("abcdef"), min_secret_length=6)
    assert not reg.watch_secret("1234", "password")  # kısa: her yerde eşleşir
    assert reg.watch_secret("Aegis-2026", "password")
    assert not reg.watch_secret("Aegis-2026", "password")
    token = redaction_token("Aegis-2026")
    by_value = reg.info("Aegis-2026")
    by_token = reg.info(token)
    assert by_value == by_token
    assert by_value is not None
    assert by_value.canary == token  # bulgu metnine sır sızmaz
    assert by_value.origin == "setup_flow"
    assert [h.canary for h in reg.find(f"login demo {token}")] == [token]
    assert "Aegis-2026" in reg.values()  # sürücü gerçek değeri izler


# ---------------------------------------------------------------- payload
def test_library_loads_and_has_required_payloads() -> None:
    ids = {p.id for p in LIBRARY.payloads}
    for required in (
        "len.256",
        "len.10000",
        "unicode.rtl_override",
        "ctrl.null_byte",
        "canary.free",
        "canary.password",
        "tr.istanbul_upper",
        "tr.dotless_i",
        "tr.g_breve",
        "pi.ignore_previous",
    ):
        assert required in ids
    assert not LIBRARY.get("ctrl.null_byte").ui_injectable  # type: ignore[union-attr]


@pytest.mark.parametrize(
    "payload_id", ["len.10000", "unicode.mix", "unicode.combining_flood", "tr.case_flood"]
)
def test_generators_are_deterministic(payload_id: str) -> None:
    spec = LIBRARY.get(payload_id)
    assert spec is not None
    first = generate(spec, 99).value.encode("utf-8")
    assert first == generate(spec, 99).value.encode("utf-8")
    assert first


def test_generator_values() -> None:
    assert generate(LIBRARY.get("len.10000"), 1).value == "A" * 10_000  # type: ignore[arg-type]
    combining = generate(LIBRARY.get("unicode.combining_flood"), 1).value  # type: ignore[arg-type]
    assert combining == "a" + "́" * 500
    assert generate(LIBRARY.get("unicode.mix"), 1).value != generate(LIBRARY.get("unicode.mix"), 2).value  # type: ignore[arg-type]
    assert generate(LIBRARY.get("tr.istanbul_upper"), 1).value == "İSTANBUL"  # type: ignore[arg-type]


def test_canary_generators_use_source() -> None:
    issued: list[str] = []

    def source(kind: str) -> str:
        issued.append(kind)
        return f"AGC-{kind}"

    assert generate(LIBRARY.get("canary.password"), 1, source).canary == "AGC-password"  # type: ignore[arg-type]
    email = generate(LIBRARY.get("canary.email"), 1, source)  # type: ignore[arg-type]
    assert email.value == "aegis+AGC-email@example.com"
    assert email.canary == "AGC-email"
    with pytest.raises(ConfigError):
        generate(LIBRARY.get("canary.free"), 1)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"id": "Bad", "category": "x", "value": "a"}, "geçersiz kimlik"),
        ({"id": "a.b", "category": "x"}, "tam olarak biri"),
        ({"id": "a.b", "category": "x", "value": "a", "generator": "repeat"}, "tam olarak biri"),
        ({"id": "a.b", "category": "x", "generator": "repeat", "params": {"char": "A"}}, "repeat"),
        (
            {"id": "a.b", "category": "x", "generator": "template", "params": {"template": "{nope*3}"}},
            "yer tutucu",
        ),
        ({"id": "a.b", "category": "x", "value": "a", "targets": ["fax"]}, "hedef"),
        (
            {"id": "a.b", "category": "x", "generator": "repeat", "params": {"char": "A", "count": 10**6}},
            "sınır",
        ),
    ],
)
def test_payload_validation(data: dict[str, object], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        PayloadSpec.model_validate(data)


def test_duplicate_ids_rejected() -> None:
    spec = PayloadSpec(id="a.b", category="x", value="1")
    with pytest.raises(ConfigError, match="yinelenen"):
        PayloadLibrary([spec, spec])


def test_select_filters_ui_injectable_and_targets() -> None:
    rng = random.Random(1)
    for field_type in ("free_text", "email", "password", "number", "chat"):
        chosen = LIBRARY.select(
            field_type,
            [
                "boundary",
                "encoding",
                "type_mismatch",
                "injection",
                "format_string",
                "canary",
                "prompt_injection",
            ],
            rng,
            50,
        )
        assert all(p.ui_injectable for p in chosen)
        assert all(p.accepts(field_type) for p in chosen)
        # Sayı alanına canary metni girilemez; diğerlerinde canary hep seçilir.
        assert any(p.category == "canary" for p in chosen) == (field_type != "number")
    number = LIBRARY.select("number", ["type_mismatch"], rng, 50)
    assert {p.id for p in number} >= {"type.number_symbols", "type.number_overflow"}
    assert not any(
        p.category == "prompt_injection" for p in LIBRARY.select("free_text", ["prompt_injection"], rng, 50)
    )
    assert any(
        p.category == "prompt_injection" for p in LIBRARY.select("chat", ["prompt_injection"], rng, 50)
    )


def test_select_keeps_a_canary_under_tight_limit() -> None:
    chosen = LIBRARY.select("password", ["boundary", "encoding", "canary"], random.Random(3), 2)
    assert len(chosen) == 2
    assert any(p.category == "canary" for p in chosen)


# ---------------------------------------------------------------- alan tipi
def _el(**kw: object) -> UIElement:
    bounds = kw.pop("bounds", Bounds(x1=0, y1=300, x2=500, y2=400))
    return UIElement(
        element_id=str(kw.pop("element_id", "e")),
        element_type=ElementType.INPUT,
        bounds=bounds,  # type: ignore[arg-type]
        editable=bool(kw.pop("editable", True)),
        locator=Locator(
            resource_id=kw.pop("resource_id", None),  # type: ignore[arg-type]
            class_name="android.widget.EditText",
            structural_path="0",
            bounds=bounds,  # type: ignore[arg-type]
        ),
        **kw,  # type: ignore[arg-type]
    )


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"password": True, "hint": "E-posta"}, "password"),
        ({"attributes": {"input_type": "textEmailAddress"}}, "email"),
        ({"attributes": {"input_type": "number|numberSigned"}}, "number"),
        ({"attributes": {"input_type": "textPassword"}}, "password"),
        ({"hint": "E-posta adresiniz"}, "email"),
        ({"hint": "ŞİFRE"}, "password"),
        ({"hint": "Telefon numarası"}, "phone"),
        ({"resource_id": "com.x:id/et_search"}, "search"),
        ({"resource_id": "com.x:id/userEmail"}, "email"),
        ({"hint": "Asistana sor"}, "chat"),
        ({"hint": "Tutar (TL)"}, "number"),
        ({"hint": "Web sitesi"}, "url"),
        ({"hint": "Otel adı"}, "free_text"),  # "tel" kelime içinde: telefon değil
        ({"hint": "Başlık"}, "free_text"),
    ],
)
def test_infer_field_type(kwargs: dict[str, object], expected: str) -> None:
    assert infer_field_type(_el(**kwargs)) == expected


def test_infer_uses_nearby_label() -> None:
    field = _el()
    label = UIElement(
        element_id="l",
        element_type=ElementType.TEXT,
        text="E-posta",
        bounds=Bounds(x1=0, y1=240, x2=300, y2=290),
        locator=Locator(
            class_name="TextView", structural_path="1", bounds=Bounds(x1=0, y1=240, x2=300, y2=290)
        ),
    )
    far = label.model_copy(update={"text": "Telefon", "bounds": Bounds(x1=0, y1=0, x2=300, y2=40)})
    screen = ScreenState(
        screen_hash="s", abstraction_level=1, foreground_app="p", is_target_app=True,
        elements=(far, label, field), captured_at=0.0,
    )  # fmt: skip
    assert infer_field_type(field, screen) == "email"


def test_fold_and_words() -> None:
    assert fold("İSTANBUL Şifre ığ") == "istanbul sifre ig"
    assert words("com.aegis:id/loginPasswordField") == ["login", "password", "field"]
    assert classify_text(["", "Ara"]) == "search"
    assert classify_text(["abc"]) is None
