from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from aegis.core.config import (
    RunConfig,
    config_sha256,
    default_config_dir,
    load_config,
)
from aegis.core.errors import ConfigError

REPO_CONFIG = Path(__file__).resolve().parents[3] / "config"


def _load(**kwargs: object) -> RunConfig:
    kwargs.setdefault("env", {})
    kwargs.setdefault("config_dir", REPO_CONFIG)
    return load_config(**kwargs)  # type: ignore[arg-type]


def test_default_profile_matches_code_defaults() -> None:
    data = yaml.safe_load((REPO_CONFIG / "default_profile.yaml").read_text(encoding="utf-8"))
    assert RunConfig.model_validate(data) == RunConfig()


@pytest.mark.parametrize("mode", ["quick", "standard", "aggressive"])
def test_profiles_are_valid(mode: str) -> None:
    config = _load(mode=mode)
    assert config.run.mode == mode
    assert abs(sum(config.run.phase_ratios.values()) - 1.0) < 1e-9


def test_layer_precedence(tmp_path: Path) -> None:
    # 1 varsayılan (default_profile) < 2 profil < 3 --config < 4 ortam < 5 CLI
    assert _load().run.duration_s == 300
    assert _load(mode="quick").run.duration_s == 120

    user = tmp_path / "user.yaml"
    user.write_text(
        "run: {duration_s: 400, max_findings: 50}\nstress: {rapid_tap: {count: 5}}\n", encoding="utf-8"
    )
    cfg = _load(mode="quick", config_file=user)
    assert cfg.run.duration_s == 400
    assert cfg.stress.rapid_tap.count == 5
    assert cfg.stress.rapid_tap.interval_ms == 50  # iç içe birleşme: kardeş alan korunur

    env = {"AEGIS_RUN__DURATION_S": "500", "AEGIS_RUN__MAX_FINDINGS": "60", "OTHER": "x"}
    cfg = _load(mode="quick", config_file=user, env=env)
    assert (cfg.run.duration_s, cfg.run.max_findings) == (500, 60)

    cfg = _load(
        mode="quick",
        config_file=user,
        env=env,
        cli_overrides={"run.duration_s": 600, "run.master_seed": None},
    )
    assert cfg.run.duration_s == 600
    assert cfg.run.max_findings == 60
    assert cfg.run.master_seed is None


def test_mode_selection_from_lower_layers(tmp_path: Path) -> None:
    assert _load(env={"AEGIS_RUN__MODE": "aggressive"}).stress.rapid_tap.count == 40
    user = tmp_path / "u.yaml"
    user.write_text("run: {mode: quick}\n", encoding="utf-8")
    assert _load(config_file=user).run.duration_s == 120
    assert _load(config_file=user, cli_overrides={"run": {"mode": "standard"}}).run.mode == "standard"


def test_invalid_enum_error_shows_field_path(tmp_path: Path) -> None:
    user = tmp_path / "u.yaml"
    user.write_text("network: {mode: bogus}\n", encoding="utf-8")
    with pytest.raises(ConfigError) as exc:
        _load(config_file=user)
    assert "network.mode" in str(exc.value)
    assert "'bogus'" in str(exc.value)


def test_invalid_mode() -> None:
    with pytest.raises(ConfigError, match=r"run\.mode.*turbo"):
        _load(mode="turbo")


def test_unknown_key_rejected(tmp_path: Path) -> None:
    user = tmp_path / "u.yaml"
    user.write_text("run: {duraton_s: 5}\n", encoding="utf-8")
    with pytest.raises(ConfigError, match=r"run\.duraton_s"):
        _load(config_file=user)


def test_env_reference_resolution_marks_secrets(tmp_path: Path) -> None:
    user = tmp_path / "u.yaml"
    user.write_text('llm: {model: "${env:AEGIS_TEST_MODEL}-x"}\n', encoding="utf-8")
    cfg = _load(config_file=user, env={"AEGIS_TEST_MODEL": "qwen3"})
    assert cfg.llm.model == "qwen3-x"
    assert cfg.secret_values() == ("qwen3",)
    assert _load().secret_values() == ()


def test_env_reference_missing(tmp_path: Path) -> None:
    user = tmp_path / "u.yaml"
    user.write_text('explore: {avoid_patterns: ["${env:NOPE}"]}\n', encoding="utf-8")
    with pytest.raises(ConfigError, match=r"explore\.avoid_patterns\.0.*NOPE"):
        _load(config_file=user)


@pytest.mark.parametrize(
    ("yaml_text", "fragment"),
    [
        ("run: {phase_ratios: {explore: 0.9, fuzz: 0.3, stress: 0, net_chaos: 0}}", "toplamı 1"),
        ("run: {phase_ratios: {explore: 1.5, fuzz: -0.5, stress: 0, net_chaos: 0}}", "negatif"),
        ("llm: {base_url: 'http://192.168.1.5:11434'}", "loopback"),
        ("explore: {avoid_patterns: ['(unclosed']}", "düzenli ifade"),
        ("redaction: {patterns: ['[']}", "düzenli ifade"),
        ("stress: {background_duration_ms: [5000, 200]}", "en az"),
        ("platform: {android: {permission_dialog_policy: {allow: 0.5, deny: 0.2}}}", r"allow \+ deny"),
        ("network: {port: 70000}", "network.port"),
    ],
)
def test_validation_errors(tmp_path: Path, yaml_text: str, fragment: str) -> None:
    user = tmp_path / "u.yaml"
    user.write_text(yaml_text + "\n", encoding="utf-8")
    with pytest.raises(ConfigError, match=fragment):
        _load(config_file=user)


def test_file_errors(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="bulunamadı"):
        _load(config_file=tmp_path / "yok.yaml")
    bad = tmp_path / "bad.yaml"
    bad.write_text("run: [\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="YAML"):
        _load(config_file=bad)
    listy = tmp_path / "list.yaml"
    listy.write_text("- 1\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="eşleme"):
        _load(config_file=listy)
    empty = tmp_path / "empty.yaml"
    empty.write_text("", encoding="utf-8")
    assert _load(config_file=empty) == _load()
    with pytest.raises(ConfigError, match="bulunamadı"):
        load_config(env={}, config_dir=tmp_path)


def test_env_variable_errors() -> None:
    with pytest.raises(ConfigError, match="geçersiz ortam"):
        _load(env={"AEGIS_RUN____X": "1"})
    with pytest.raises(ConfigError, match="ayrıştırılamadı"):
        _load(env={"AEGIS_RUN__OUTPUT_DIR": "[unclosed"})
    assert _load(env={"AEGIS_LLM__MODEL": ""}).llm.model == ""
    assert (
        _load(env={"AEGIS_CONFIG_DIR": "x"}).run.duration_s == 300
    )  # __ içermeyen AEGIS_ değişkeni yok sayılır


def test_config_sha256_is_stable_and_sensitive() -> None:
    assert config_sha256(_load()) == config_sha256(_load())
    assert config_sha256(_load()) != config_sha256(_load(cli_overrides={"run.duration_s": 1}))
    assert len(config_sha256(_load())) == 64
    assert config_sha256(_load()) == config_sha256(_load(cli_overrides={"run.output_dir": "baska"}))


def test_default_config_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("AEGIS_CONFIG_DIR", raising=False)
    assert (default_config_dir() / "default_profile.yaml").is_file()
    monkeypatch.setenv("AEGIS_CONFIG_DIR", str(tmp_path))
    assert default_config_dir() == tmp_path


def test_atomic_dicts_are_replaced_not_merged(tmp_path: Path) -> None:
    # A1 gözden geçirmesinde bulundu: kısmi oran profildeki diğer fazlarla birleşip toplamı bozuyordu.
    user = tmp_path / "u.yaml"
    user.write_text(
        "run: {phase_ratios: {explore: 0.5, fuzz: 0.5}}\n"
        "platform: {android: {permission_dialog_policy: {allow: 1.0, deny: 0.0}}}\n",
        encoding="utf-8",
    )
    cfg = _load(config_file=user)
    assert cfg.run.phase_ratios == {"explore": 0.5, "fuzz": 0.5}
    assert cfg.platform.android.permission_dialog_policy.allow == 1.0
    assert cfg.stress.rapid_tap.count == 20  # diğer sözlükler hâlâ iç içe birleşir


@pytest.mark.parametrize("raw", ["no", "on", "0123", "yes", "1e3"])
def test_env_strings_are_not_yaml_coerced(raw: str) -> None:
    cfg = _load(env={"AEGIS_LLM__MODEL": raw, "AEGIS_PLATFORM__ANDROID__DEVICE_SERIAL": raw})
    assert cfg.llm.model == raw
    assert cfg.platform.android.device_serial == raw


def test_env_values_typed_by_model() -> None:
    cfg = _load(
        env={
            "AEGIS_RUN__DURATION_S": "600",
            "AEGIS_NETWORK__RECORD_OFFLINE_MOCK": "false",
            "AEGIS_RUN__MASTER_SEED": "null",
            "AEGIS_EXPLORE__ABSTRACTION_LEVEL": "2",
            "AEGIS_RUN__PHASES": "[explore, fuzz]",
            "AEGIS_RUN__PHASE_RATIOS": "{explore: 0.6, fuzz: 0.4}",
        }
    )
    assert cfg.run.duration_s == 600
    assert cfg.network.record_offline_mock is False
    assert cfg.run.master_seed is None
    assert cfg.explore.abstraction_level == 2
    assert cfg.run.phases == ["explore", "fuzz"]
    assert cfg.run.phase_ratios == {"explore": 0.6, "fuzz": 0.4}
    with pytest.raises(ConfigError, match="abstraction_level"):
        _load(env={"AEGIS_EXPLORE__ABSTRACTION_LEVEL": "4"})


def test_scalar_section_is_config_error(tmp_path: Path) -> None:
    user = tmp_path / "u.yaml"
    user.write_text("run: 5\n", encoding="utf-8")
    with pytest.raises(ConfigError, match=r"run: bir bölüm"):
        _load(config_file=user)
