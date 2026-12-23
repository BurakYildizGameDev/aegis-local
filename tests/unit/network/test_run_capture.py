"""`aegis run --enable-proxy` yapılandırması (A13.2)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from aegis.cli import network
from aegis.cli.app import app
from aegis.cli.commands import run
from aegis.cli.commands.replay import _source
from aegis.cli.commands.run import default_oracles, network_lines
from aegis.core.clock import FakeClock
from aegis.core.config import RunConfig
from aegis.core.errors import ConfigError, ProxyError
from aegis.core.models import DeviceInfo, Platform
from aegis.core.rundir import RunDir
from aegis.core.seeds import RunContext
from aegis.drivers.fake.app_model import load_app_model
from aegis.drivers.fake.driver import FakeDriver

NOTES = Path(__file__).resolve().parents[2] / "fixtures/fake_apps/notes.yaml"


def cfg(**values: object) -> RunConfig:
    return RunConfig.model_validate({"network": {"enabled": True, **values}})


def test_wanted_only_when_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(network, "network_available", lambda: True)
    assert network.capture_wanted(cfg(), Platform.ANDROID)
    assert network.capture_wanted(cfg(), Platform.WINDOWS)
    assert not network.capture_wanted(cfg(mode="none"), Platform.ANDROID)
    assert not network.capture_wanted(RunConfig(), Platform.FAKE)


@pytest.mark.parametrize(
    ("values", "platform", "text"),
    [
        ({}, Platform.FAKE, "--platform android"),
        ({"mode": "local_capture"}, Platform.ANDROID, "local_capture"),
        ({"mode": "local_capture"}, Platform.WINDOWS, "system_proxy"),
        ({"mode": "wireguard"}, Platform.WINDOWS, "system_proxy"),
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
        "NET-CHAOS-001",
        "NET-CHAOS-002",
        "NET-DUP-001",
        "NET-5XX-001",
        "NET-5XX-002",
        "NET-REFL-001",
        "PRIV-3P-001",
        "AUTHZ-IDOR-001",
        "AUTHZ-IDOR-002",
        "AUTHZ-NOAUTH-001",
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


def test_device_is_queried_before_the_event_log_opens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Akışların zaman sıfırı `build_capture` anıdır; günlük açıldıktan sonra yapılan cihaz sorgusu onu
    kaydırır ve istekler bir önceki aksiyona bağlanırdı."""
    run_dir = RunDir(tmp_path)
    opened: list[bool] = []

    class Device(FakeDriver):
        def device_info(self) -> DeviceInfo:
            opened.append(run_dir.events_path.exists())
            return super().device_info()

    class Stop(Exception): ...

    def capture(
        _config: RunConfig, _run_dir: RunDir, _title: str, emulator: bool, seed: int, **_kwargs: object
    ) -> None:
        assert (emulator, seed) == (True, 1)
        raise Stop

    monkeypatch.setattr(run, "build_capture", capture)
    ctx = RunContext(1, FakeClock())
    driver = Device(load_app_model(NOTES), ctx.clock)
    with pytest.raises(Stop):
        run._orchestrate(
            driver,
            cfg(),
            ctx,
            run_dir,
            NOTES,
            Platform.ANDROID,
            "com.t",
            "random",
            run.FailOn.NONE,
            run.Metrics(ctx.clock),
            True,
        )
    assert opened == [False]


# ---------------------------------------------------------------- ağ kaosu ve çevrimdışı kayıt (A14)
def test_options_become_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Kaos ve kayıt seçenekleri proxy'yi de açar; yollar mutlaklaşır (replay başka dizinde olabilir)."""
    seen: list[RunConfig] = []

    def stop(config: RunConfig, _platform: Platform) -> bool:
        seen.append(config)
        raise ConfigError("dur")

    monkeypatch.setattr(run, "capture_wanted", stop)
    monkeypatch.chdir(tmp_path)
    base = ["run", "-a", str(NOTES), "--platform", "android"]
    for extra in (
        ["--enable-proxy-chaos", "--chaos-rules", "r.yaml"],
        ["--offline-mock", "f.mitm"],
        ["--enable-proxy-chaos", "--no-proxy"],
        [],
    ):
        assert CliRunner().invoke(app, [*base, *extra]).exit_code == 3
    chaos, mock, off, plain = (c.network for c in seen)
    assert (chaos.enabled, chaos.chaos.enabled, chaos.chaos.rules_file) == (
        True,
        True,
        str(tmp_path / "r.yaml"),
    )
    assert (mock.enabled, mock.chaos.enabled, mock.offline_mock.file) == (
        True,
        False,
        str(tmp_path / "f.mitm"),
    )
    assert not off.enabled
    assert (plain.enabled, plain.chaos.enabled, plain.offline_mock.file) == (False, False, None)


def test_bad_files_fail_before_the_device_is_touched(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(network, "network_available", lambda: True)
    path = tmp_path / "x"
    path.write_text("rules: []", encoding="utf-8")
    for values, text in (
        ({"chaos": {"enabled": True, "rules_file": str(path)}}, "kaos kuralları"),
        ({"offline_mock": {"file": str(path)}}, "akış kaydı değil"),
        ({"offline_mock": {"file": str(tmp_path / "yok.mitm")}}, "okunamadı"),
    ):
        with pytest.raises(ConfigError, match=text):
            network.capture_wanted(cfg(**values), Platform.ANDROID)
    assert network.capture_wanted(cfg(chaos={"enabled": True}), Platform.ANDROID)  # paketle gelen kurallar


def test_replay_keeps_chaos_choices(tmp_path: Path) -> None:
    """`--config` ile yeniden oynatmada komut satırından verilmiş kaos ayarı kaybolmaz."""
    recorded = cfg(chaos={"enabled": True}, offline_mock={"file": "kayit.mitm"})
    manifest = {
        "platform": "android",
        "master_seed": 1,
        "artifact": str(NOTES),
        "config": recorded.model_dump(mode="json"),
    }
    (tmp_path / "run.json").write_text(json.dumps(manifest), encoding="utf-8")
    (tmp_path / "events.jsonl").write_text("", encoding="utf-8")
    given = tmp_path / "c.yaml"
    given.write_text("run: {duration_s: 60}\n", encoding="utf-8")
    settings = _source(tmp_path, given, None, None).config.network
    assert (settings.enabled, settings.chaos.enabled, settings.offline_mock.file) == (
        True,
        True,
        "kayit.mitm",
    )
