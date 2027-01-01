"""GitHub Action tanımı (action.yml) için birim testleri."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
ACTION_PATH = REPO_ROOT / "action.yml"


@pytest.fixture(scope="module")
def action_data() -> dict[str, Any]:
    raw = yaml.safe_load(ACTION_PATH.read_text(encoding="utf-8"))
    assert isinstance(raw, dict)
    return {str(key): value for key, value in raw.items()}


def _inputs(action_data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    raw_inputs = action_data["inputs"]
    assert isinstance(raw_inputs, dict)
    result: dict[str, dict[str, Any]] = {}
    for name, spec in raw_inputs.items():
        assert isinstance(spec, dict)
        result[str(name)] = spec
    return result


def _steps(action_data: dict[str, Any]) -> list[dict[str, Any]]:
    runs = action_data["runs"]
    assert isinstance(runs, dict)
    raw_steps = runs["steps"]
    assert isinstance(raw_steps, list)
    steps: list[dict[str, Any]] = []
    for step in raw_steps:
        assert isinstance(step, dict)
        steps.append(step)
    return steps


def test_only_apk_input_is_required(action_data: dict[str, Any]) -> None:
    """Yalnızca apk girdisinin zorunlu olarak tanımlandığını doğrular."""
    inputs = _inputs(action_data)
    required = {name for name, spec in inputs.items() if spec.get("required")}
    assert required == {"apk"}
    assert inputs["apk"]["required"] is True


@pytest.mark.parametrize(
    ("input_name", "expected_default"),
    [
        ("sure", "600"),
        ("mod", "quick"),
        ("esik", "high"),
        ("api", "34"),
        ("rapor-yukle", "true"),
        ("rapor-adi", "aegis-rapor"),
    ],
)
def test_input_defaults(action_data: dict[str, Any], input_name: str, expected_default: str) -> None:
    """İsteğe bağlı girdilerin beklenen varsayılan değerlerini doğrular."""
    inputs = _inputs(action_data)
    assert inputs[input_name]["default"] == expected_default


def test_all_inputs_have_descriptions(action_data: dict[str, Any]) -> None:
    """Tüm girdilerin boş olmayan bir açıklamaya sahip olduğunu doğrular."""
    inputs = _inputs(action_data)
    assert inputs
    for name, spec in inputs.items():
        description = spec.get("description")
        assert isinstance(description, str), f"{name} açıklaması metin değil"
        assert description.strip(), f"{name} açıklaması boş"


def test_runs_using_composite(action_data: dict[str, Any]) -> None:
    """Eylemin composite çalışma kipini kullandığını doğrular."""
    runs = action_data["runs"]
    assert isinstance(runs, dict)
    assert runs.get("using") == "composite"


def test_no_expression_injection_in_run_steps(action_data: dict[str, Any]) -> None:
    """Hiçbir run adımında doğrudan ifade enjeksiyonu bulunmadığını doğrular."""
    run_steps = [step for step in _steps(action_data) if "run" in step]
    assert run_steps
    for step in run_steps:
        script = step["run"]
        assert isinstance(script, str)
        assert "${{" not in script


def test_every_run_step_declares_shell(action_data: dict[str, Any]) -> None:
    """Her run adımının bir kabuk (shell) belirttiğini doğrular."""
    run_steps = [step for step in _steps(action_data) if "run" in step]
    assert run_steps
    for step in run_steps:
        shell = step.get("shell")
        assert isinstance(shell, str)
        assert shell.strip()


def test_external_actions_pinned_to_version_tag(action_data: dict[str, Any]) -> None:
    """Dış eylemlerin dal adı yerine sürüm etiketiyle sabitlendiğini doğrular."""
    uses_values = [step["uses"] for step in _steps(action_data) if "uses" in step]
    assert uses_values
    for uses in uses_values:
        assert isinstance(uses, str)
        assert not uses.endswith(("@main", "@master"))
        assert re.fullmatch(r"[^@\s]+@v\d+(?:\.\d+)*", uses) is not None


@pytest.mark.parametrize(
    ("field", "needle"),
    [
        ("run", "eylem_ozeti.py"),
        ("uses", "actions/upload-artifact@"),
    ],
)
def test_summary_and_upload_steps_use_always(
    action_data: dict[str, Any],
    field: str,
    needle: str,
) -> None:
    """Özet ve rapor yükleme adımlarının always() koşuluyla çalıştığını doğrular."""
    matching = [
        step for step in _steps(action_data) if isinstance(step.get(field), str) and needle in step[field]
    ]
    assert len(matching) == 1
    condition = matching[0].get("if")
    assert isinstance(condition, str)
    assert "always()" in condition


def test_last_step_exits_with_saved_code_or_four(action_data: dict[str, Any]) -> None:
    """Son adımın saklanan çıkış koduyla, kod yoksa 4 ile çıktığını doğrular."""
    last_step = _steps(action_data)[-1]
    condition = last_step.get("if")
    assert isinstance(condition, str)
    assert "always()" in condition
    env = last_step.get("env")
    assert isinstance(env, dict)
    code_vars = [
        str(var)
        for var, value in env.items()
        if isinstance(value, str) and "steps.sonuc.outputs.cikis-kodu" in value
    ]
    assert len(code_vars) == 1
    script = last_step.get("run")
    assert isinstance(script, str)
    var_name = re.escape(code_vars[0])
    pattern = r'exit\s+"?\$\{' + var_name + r':-4\}"?'
    assert re.search(pattern, script) is not None
