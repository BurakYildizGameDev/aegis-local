"""`aegis run --enable-proxy` yapılandırması (A13.2)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from aegis.cli import network
from aegis.cli.app import app
from aegis.cli.commands.replay import _source
from aegis.cli.commands.run import default_oracles, network_lines
from aegis.core.config import RunConfig
from aegis.core.errors import ConfigError, ProxyError
from aegis.core.models import Platform
from aegis.core.rundir import RunDir

NOTES = Path(__file__).resolve().parents[2] / "fixtures/fake_apps/notes.yaml"


def cfg(**values: object) -> RunConfig:
    return RunConfig.model_validate({"network": {"enabled": True, **values}})


def test_wanted_only_when_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(network, "network_available", lambda: True)
    assert network.capture_wanted(cfg(), Platform.ANDROID)
    assert not network.capture_wanted(cfg(mode="none"), Platform.ANDROID)
    assert not network.capture_wanted(RunConfig(), Platform.FAKE)


@pytest.mark.parametrize(
    ("values", "platform", "text"),
    [
        ({}, Platform.FAKE, "--platform android"),
        ({"mode": "wireguard"}, Platform.ANDROID, "wireguard"),
        ({"ca_strategy": "apex_inject"}, Platform.ANDROID, "apex_inject"),
    ],
)
def test_unsupported_choices_fail_early(values: dict[str, object], platform: Platform, text: str) -> None:
    with pytest.raises(ConfigError, match=text):
        network.capture_wanted(cfg(**values), platform)


def test_missing_extra_is_explained(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(network, "network_available", lambda: False)
    with pytest.raises(ProxyError, match="--extra network"):
        network.capture_wanted(cfg(), Platform.ANDROID)


def test_fake_platform_creates_no_run_dir(tmp_path: Path) -> None:
    out = tmp_path / "out"
    result = CliRunner().invoke(app, ["run", "-a", str(NOTES), "--enable-proxy", "-o", str(out)])
    assert result.exit_code == 3, result.output
    assert not out.exists()


def test_capture_takes_run_settings(tmp_path: Path) -> None:
    manager = network.build_capture(cfg(port=9123, record_offline_mock=False), RunDir(tmp_path), "com.t")
    assert (manager.network_dir, manager.title) == (tmp_path / "network", "com.t")
    assert manager.raw_flows_path.name == "flows.mitm"


def test_network_oracles_only_with_capture() -> None:
    def rules(on: bool) -> set[str]:
        return {rule for oracle in default_oracles(network=on) for rule in oracle.rule_ids}

    assert rules(True) - rules(False) == {
        "NET-TLS-001",
        "NET-CLEAR-001",
        "NET-CLEAR-002",
        "NET-DUP-001",
        "NET-5XX-001",
        "NET-5XX-002",
        "NET-REFL-001",
        "PRIV-3P-001",
    }


def test_scope_file_defines_first_party_hosts(tmp_path: Path) -> None:
    scope = tmp_path / "scope.yaml"
    config = RunConfig.model_validate({"authz": {"scope_file": str(scope)}})
    assert network.first_party_hosts(config) == ()
    scope.write_text("network: {allowed_hosts: ['*.ornek.test']}\n", encoding="utf-8")
    assert network.first_party_hosts(config) == ("*.ornek.test",)


def test_console_summary() -> None:
    assert network_lines(None) == []
    summary = {"flows": 3, "endpoints": 2, "https_status": "reddedildi", "rejected_hosts": ["api.test"]}
    assert network_lines(summary) == [
        "ağ: 3 akış, 2 uç nokta; HTTPS yakalama: reddedildi",
        "  CA'ya güvenmeyen bağlantılar: api.test",
    ]


def test_replay_keeps_capture_given_on_the_command_line(tmp_path: Path) -> None:
    """`--enable-proxy` ile kaydedilen koşu, `--config` verilse de ağ yakalamayla oynatılır."""
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "events.jsonl").write_text("", encoding="utf-8")
    recorded = {"platform": "android", "master_seed": 3, "artifact": "a.apk"}
    recorded["config"] = cfg().model_dump(mode="json")
    (run_dir / "run.json").write_text(json.dumps(recorded), encoding="utf-8")
    extra = tmp_path / "ek.yaml"
    extra.write_text("network: {upstream_insecure: true}\n", encoding="utf-8")
    config = _source(run_dir, extra, None, tmp_path).config
    assert config.network.enabled
    assert config.network.upstream_insecure
