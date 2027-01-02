"""Sürücü giriş türü ipuçlarının form davranışını belirlediğini doğrular."""

from __future__ import annotations

from pathlib import Path

from aegis.core.config import FuzzSection
from aegis.core.models import Bounds, Capability, ElementType, Locator, ScreenState, UIElement
from aegis.engine.canary import CanaryFactory, CanaryRegistry
from aegis.engine.field_inference import infer_field_type
from aegis.engine.fuzzer import Fuzzer
from aegis.engine.payloads import load_library
from aegis.engine.screen_graph import ScreenGraph

REPO = Path(__file__).resolve().parents[3]
LIBRARY = load_library(REPO / "payloads" / "fuzz_payloads.yaml")


def _field(
    name: str,
    *,
    input_type: str | None = None,
    hint: str = "",
    password: bool = False,
    y: int = 0,
) -> UIElement:
    bounds = Bounds(x1=0, y1=y, x2=300, y2=y + 50)
    attributes = {} if input_type is None else {"input_type": input_type}
    return UIElement(
        element_id=name,
        element_type=ElementType.INPUT,
        hint=hint,
        bounds=bounds,
        editable=True,
        password=password,
        attributes=attributes,
        locator=Locator(
            resource_id=f"app:id/{name}",
            class_name="android.widget.EditText",
            structural_path=name,
            bounds=bounds,
        ),
    )


def _screen(*fields: UIElement) -> ScreenState:
    return ScreenState(
        screen_hash="input-types",
        abstraction_level=1,
        foreground_app="app",
        is_target_app=True,
        elements=fields,
        captured_at=0,
    )


def test_driver_type_overrides_misleading_identity_and_hint() -> None:
    """Sürücü türü, kimlik ve ipucuyla çelişince alan davranışını belirler."""
    numeric_name = _field("name", input_type="number")
    email_hint = _field("phone", input_type="textEmailAddress", hint="Telefon")

    assert infer_field_type(numeric_name) == "number"
    assert infer_field_type(email_hint) == "email"


def test_composite_case_insensitive_input_type_is_recognized() -> None:
    """Birleşik ve büyük harfli Android türleri sayı alanı olarak okunur."""
    field = _field("misc", input_type="NUMBER|NUMBERDECIMAL, NUMBERSIGNED")

    assert infer_field_type(field) == "number"


def test_unknown_and_empty_type_fall_back_to_field_clues() -> None:
    """Boş ya da tanınmayan tür, alan ipucu ve kimlik sınıflandırmasına engel olmaz."""
    empty_type = _field("email", input_type="", hint="Telefon")
    unknown_type = _field("phone", input_type="futureType")

    assert infer_field_type(empty_type) == "email"
    assert infer_field_type(unknown_type) == "phone"


def test_password_flag_takes_priority_over_driver_type() -> None:
    """Parola işaretli alan, sürücünün bildirdiği türden bağımsız parola alanıdır."""
    assert infer_field_type(_field("email", input_type="textEmailAddress", password=True)) == "password"


def test_fuzzer_uses_number_payloads_and_valid_number_for_other_fields() -> None:
    """Sayı alanına sayı payload'ı, aynı formun diğer alanına geçerli sayı yazılır."""
    number = _field("name", input_type="number", y=0)
    other = _field("notes", input_type="text", y=60)
    screen = _screen(number, other)
    fuzzer = Fuzzer(
        LIBRARY,
        FuzzSection(
            max_payloads_per_field=3,
            max_dictionary_per_field=0,
            valid_values={"number": "37", "free_text": "not"},
        ),
        CanaryRegistry(CanaryFactory("abcdef")),
        5,
        frozenset(Capability),
    )

    action = fuzzer.next_action(screen, ScreenGraph())
    assert action is not None
    assert action.target is not None
    assert action.target.resource_id == "app:id/name"
    assert action.params["field_type"] == "number"
    assert action.payload_id is not None
    selected = LIBRARY.get(action.payload_id)
    assert selected is not None
    assert selected.accepts("number")

    fill = fuzzer.next_action(screen, ScreenGraph())
    assert fill is not None
    assert fill.target is not None
    assert fill.target.resource_id == "app:id/notes"
    assert fill.params == {"field_type": "free_text", "fill": True}
    assert fill.payload == "not"
