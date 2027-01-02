from __future__ import annotations

import json
from pathlib import Path

from click import unstyle
from typer.testing import CliRunner

from aegis.cli.app import app
from aegis.core.rundir import RunDir

runner = CliRunner()
NOTES = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "fake_apps" / "notes.yaml"


def _run(model: Path, output: Path) -> RunDir:
    """Sahte platformda kısa bir koşu üretir."""
    result = runner.invoke(
        app,
        [
            "run",
            "--platform",
            "fake",
            "--artifact",
            str(model),
            "--duration",
            "120",
            "--seed",
            "4",
            "--out",
            str(output),
            "--fail-on",
            "none",
        ],
    )
    assert result.exit_code == 0, unstyle(result.output)
    [root] = [path for path in output.iterdir() if path.is_dir()]
    return RunDir(root)


def test_replay_rejects_broken_run_directory(tmp_path: Path) -> None:
    """Eksik koşu dosyaları yapılandırma hatası verir."""
    run = tmp_path / "broken"
    run.mkdir()
    (run / "run.json").write_text("{}", encoding="utf-8")
    result = runner.invoke(app, ["replay", str(run)])
    assert result.exit_code == 3
    assert "events.jsonl" in unstyle(result.output)


def test_replay_requires_config_for_masked_secret(tmp_path: Path) -> None:
    """Maskelenmiş sır replay sırasında sessizce kullanılmaz."""
    run = _run(NOTES, tmp_path / "source")
    manifest = json.loads(run.manifest_path.read_text(encoding="utf-8"))
    manifest["config"]["setup_flows"] = {
        "login": {
            "steps": [
                {
                    "action": "input_text",
                    "locator": {"resource_id": "com.example:id/token"},
                    "value": "***REDACTED:0123abcd***",
                }
            ]
        }
    }
    run.manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    result = runner.invoke(app, ["replay", str(run.root)])
    assert result.exit_code == 3
    assert "--config" in unstyle(result.output)


def test_diff_rejects_different_fingerprint_versions(tmp_path: Path) -> None:
    """Farklı parmak izi sürümleri karşılaştırılamaz."""
    a = _run(NOTES, tmp_path / "a")
    b = _run(NOTES, tmp_path / "b")
    for run, version in ((a, 999), (b, 998)):
        report = json.loads(run.report_json_path.read_text(encoding="utf-8"))
        report["fingerprint_version"] = version
        run.report_json_path.write_text(json.dumps(report), encoding="utf-8")
    result = runner.invoke(app, ["diff", str(a.root), str(b.root)])
    assert result.exit_code == 3
    assert "karşılaştırılamaz" in unstyle(result.output)


def test_diff_json_and_fail_on_new(tmp_path: Path) -> None:
    """Yeni bulgular JSON'a yazılır ve istenirse çıkış kodunu yükseltir."""
    baseline = _run(NOTES, tmp_path / "baseline")
    changed = _run(NOTES, tmp_path / "changed")
    after = json.loads(changed.report_json_path.read_text(encoding="utf-8"))
    for item in after["findings"]:
        item["fingerprint"] = "new-" + item["fingerprint"]
    changed.report_json_path.write_text(json.dumps(after), encoding="utf-8")
    output = tmp_path / "comparison.json"
    result = runner.invoke(
        app, ["diff", str(baseline.root), str(changed.root), "--json", str(output), "--fail-on-new"]
    )
    assert result.exit_code == 1, unstyle(result.output)
    comparison = json.loads(output.read_text(encoding="utf-8"))
    assert comparison["new"]
    assert "YENİ" in unstyle(result.output)
