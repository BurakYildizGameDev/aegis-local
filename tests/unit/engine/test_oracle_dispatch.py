"""Oracle'ların beklediği olaylar motordan gerçekten geçiyor mu?

UX-ADS-001 birim testlerinden geçiyor, gerçek koşuda ise hiç çalışmıyordu: internet iznini `phase_changed`
olayından okuyor, motor bu türü oracle'lara vermiyordu (özel depoda iki gerçek koşuda görüldü).
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

import aegis.oracles
from aegis.cli.commands.run import default_oracles
from aegis.core.config import default_config_dir
from aegis.core.severity import load_severity_rules
from aegis.drivers.fake.driver import FakeDriver
from aegis.engine.orchestrator import _ORACLE_KINDS

from .helpers import run_fake

APP = {
    "app_id": "com.t",
    "start": "home",
    "screens": {
        "home": {
            "elements": [
                {"id": "coins", "type": "button", "text": "Get coins (Rewarded Video)", "goto": "privacy"},
            ]
        },
        "privacy": {
            "elements": [
                {
                    "id": "policy",
                    "type": "button",
                    "text": "Privacy. The app shows ads: Google AdMob may process your advertising ID.",
                    "goto": "home",
                },
            ]
        },
    },
}


@pytest.mark.parametrize(("access", "expected"), [(False, 2), (True, 0), (None, 0)])
def test_offline_ads_rule_works_in_a_real_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, access: bool | None, expected: int
) -> None:
    setup = FakeDriver.setup
    monkeypatch.setattr(
        FakeDriver,
        "setup",
        lambda self, *a: setup(self, *a).model_copy(update={"network_access": access}),
    )
    result, _, _ = run_fake(
        tmp_path,
        APP,
        oracles=default_oracles(),
        severity=load_severity_rules(default_config_dir() / "severity_rules.yaml"),
    )
    assert [f.rule_id for f in result.findings].count("UX-ADS-001") == expected


def _awaited_kinds() -> dict[str, set[str]]:
    """Oracle kaynaklarında `event.kind` ile karşılaştırılan türler → kullanan dosyalar."""
    found: dict[str, set[str]] = {}
    for path in Path(aegis.oracles.__path__[0]).rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Compare) and ast.unparse(node.left) == "event.kind":
                for constant in ast.walk(node):
                    if isinstance(constant, ast.Constant) and isinstance(constant.value, str):
                        found.setdefault(constant.value, set()).add(path.name)
    return found


def test_every_event_an_oracle_waits_for_is_dispatched() -> None:
    awaited = _awaited_kinds()
    assert {"device_event", "phase_changed"} <= awaited.keys()  # tarama çalışıyor
    missing = {kind: files for kind, files in awaited.items() if kind not in _ORACLE_KINDS | {"technical"}}
    assert missing == {}
