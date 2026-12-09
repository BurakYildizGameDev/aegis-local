from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from aegis.core.errors import ConfigError
from aegis.drivers.fake.app_model import FakeAppModel, load_app_model

FIXTURE = Path(__file__).resolve().parents[2] / "fixtures" / "fake_apps" / "notes.yaml"


def model(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "start": "home",
        "screens": {
            "home": {
                "elements": [{"id": "go", "type": "button", "goto": "next"}, {"id": "field", "type": "input"}]
            },
            "next": {},
        },
    }
    data.update(overrides)
    return data


def test_fixture_loads() -> None:
    m = load_app_model(FIXTURE)
    assert m.start == "home"
    assert {b.id for b in m.bugs} == {"T01", "T02", "T03", "T06"}
    assert m.screens["home"].elements[1].clickable
    assert m.screens["editor"].elements[0].editable


@pytest.mark.parametrize(
    ("overrides", "fragment"),
    [
        ({"start": "nope"}, "start ekranı"),
        ({"screens": {"home": {"elements": [{"id": "a", "goto": "x"}]}}}, "goto tanımsız"),
        ({"screens": {"home": {"elements": [{"id": "a"}, {"id": "a"}]}}}, "benzersiz"),
        ({"deep_links": {"app://x": "nope"}}, "tanımsız ekran"),
        ({"bugs": [{"when": {"screen": "zzz", "rotate": True}, "then": "anr"}]}, "tanımsız ekran"),
        ({"bugs": [{"when": {"screen": "home", "tap": "nope"}, "then": "anr"}]}, "öğe yok"),
        (
            {"bugs": [{"when": {"screen": "home", "rotate": True, "background": True}, "then": "anr"}]},
            "tam olarak bir",
        ),
        ({"bugs": [{"when": {"screen": "home"}, "then": "anr"}]}, "tam olarak bir"),
        (
            {
                "bugs": [
                    {
                        "when": {"screen": "home", "rapid_tap": {"element": "go", "count_gt": 2}},
                        "then": "duplicate_request",
                    }
                ]
            },
            "endpoint",
        ),
        (
            {"bugs": [{"when": {"screen": "home", "input": {"element": "field"}}, "then": "crash_managed"}]},
            "length_gt veya contains",
        ),
        ({"bugs": [{"when": {"screen": "home", "rotate": True}, "then": "explode"}]}, "then"),
    ],
)
def test_invalid_models(overrides: dict[str, Any], fragment: str) -> None:
    with pytest.raises(ValidationError, match=fragment):
        FakeAppModel.model_validate(model(**overrides))


def test_load_errors(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="bulunamadı"):
        load_app_model(tmp_path / "yok.yaml")
    bad = tmp_path / "bad.yaml"
    bad.write_text("screens: [\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="YAML"):
        load_app_model(bad)
    invalid = tmp_path / "invalid.yaml"
    invalid.write_text("start: x\nscreens: {}\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="start ekranı"):
        load_app_model(invalid)
