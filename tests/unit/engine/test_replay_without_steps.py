"""Adımsız replay ve gizlilik sınırlarının kullanıcıya görünen davranışları."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from click import unstyle
from typer.testing import CliRunner

from aegis.cli.app import app
from aegis.core.clock import FakeClock
from aegis.core.errors import ConfigError
from aegis.core.events import EventWriter
from aegis.core.models import Action
from aegis.core.redaction import Redactor
from aegis.engine.replay import load_script

runner = CliRunner()


def _events(run_dir: Path, repro: dict[str, Any] | None) -> None:
    """Tek aksiyonlu test koşusunun olaylarını yazar."""
    with EventWriter(run_dir / "events.jsonl", FakeClock()) as writer:
        writer.write("run_started", {"master_seed": 11})
        writer.write(
            "action_planned",
            {"action": Action(action_id="A000001", type="tap", origin="explorer").model_dump(mode="json")},
        )
        writer.write(
            "finding",
            {
                "new": True,
                "finding": {
                    "finding_id": "UX-A11Y-001",
                    "fingerprint": "fingerprint",
                    "rule_id": "A11Y-TEXT-001",
                    "title": "Erişilebilir metin",
                    "first_seen_seq": 2,
                    "repro": repro,
                },
            },
        )


def test_null_repro_requires_full_and_cli_does_not_claim_reproduction(tmp_path: Path) -> None:
    """Null repro açıkça tüm koşu seçilmeden adım adım oynatılamaz."""
    _events(tmp_path, None)
    with pytest.raises(ConfigError) as raised:
        load_script(tmp_path, "UX-A11Y-001")
    message = str(raised.value)
    assert "UX-A11Y-001" in message
    assert "A11Y-TEXT-001" in message
    assert "--full" in message
    assert load_script(tmp_path, "UX-A11Y-001", full=True).action_ids == ("A000001",)


def test_empty_repro_relaunches_at_end(tmp_path: Path) -> None:
    """Boş zincir, açılışta görülen hatayı yeniden başlatmayla sınar."""
    _events(tmp_path, {"action_ids": []})
    script = load_script(tmp_path, "UX-A11Y-001")
    assert script.relaunch_at_end is True


def test_sensitive_canary_placeholder_is_preserved_but_secret_is_masked() -> None:
    """Tam yer tutucu korunur; içine gömülen yer tutucu ve parola gizlenir."""
    redacted = Redactor(secrets=["canary", "hunter2"]).redact_obj(
        {"password": "{canary}", "token": "x{canary}", "secret": "hunter2"}
    )
    assert redacted["password"] == "{canary}"
    assert redacted["token"] == "***REDACTED:" + hashlib.sha256(b"x{canary}").hexdigest()[:8] + "***"
    assert redacted["secret"] == "***REDACTED:" + hashlib.sha256(b"hunter2").hexdigest()[:8] + "***"


def test_fake_run_replay_config_warning_tracks_manifest_config(tmp_path: Path) -> None:
    """Sahte platform replay'i aynı ayarla uyarısız, değiştirilmiş ayarla uyarılı çalıştırır."""
    model_path = tmp_path / "app.yaml"
    model_path.write_text(
        yaml.safe_dump({"app_id": "fake.test", "start": "home", "screens": {"home": {"window": ".Home"}}}),
        encoding="utf-8",
    )
    run = runner.invoke(
        app,
        [
            "run",
            "--platform",
            "fake",
            "--artifact",
            str(model_path),
            "--duration",
            "1",
            "--seed",
            "3",
            "--out",
            str(tmp_path / "original"),
            "--fail-on",
            "none",
        ],
    )
    assert run.exit_code == 0, run.output
    [run_dir] = [path for path in (tmp_path / "original").iterdir() if path.is_dir()]

    replay = runner.invoke(app, ["replay", str(run_dir), "--out", str(tmp_path / "replay")])
    assert "yapılandırma özgün koşununkinden farklı" not in unstyle(replay.output)

    manifest_path = run_dir / "run.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["config"]["run"]["duration_s"] += 1
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    changed = runner.invoke(app, ["replay", str(run_dir), "--out", str(tmp_path / "replay_changed")])
    assert "yapılandırma özgün koşununkinden farklı" in unstyle(changed.output)
