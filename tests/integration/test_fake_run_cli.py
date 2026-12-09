"""A2 kabul kriterleri — `aegis run --platform fake` uçtan uca (CLI üzerinden)."""

from __future__ import annotations

import json
import time
from pathlib import Path

from typer.testing import CliRunner

from aegis.cli.app import app

NOTES = Path(__file__).resolve().parents[1] / "fixtures" / "fake_apps" / "notes.yaml"
runner = CliRunner()


def run(out: Path, *extra: str) -> tuple[int, str, Path]:
    result = runner.invoke(
        app,
        [
            "run",
            "--platform",
            "fake",
            "--artifact",
            str(NOTES),
            "--duration",
            "60",
            "--seed",
            "7",
            "--out",
            str(out),
            *extra,
        ],
    )
    dirs = sorted(p for p in out.iterdir() if p.is_dir()) if out.exists() else []
    return result.exit_code, result.output, dirs[-1] if dirs else out


def test_acceptance_fast_and_finds_rotate_crash(tmp_path: Path) -> None:
    started = time.perf_counter()
    code, output, run_dir = run(tmp_path / "r")
    elapsed = time.perf_counter() - started
    assert elapsed < 5, f"{elapsed:.2f} s"
    assert code == 1, output  # --fail-on high varsayılan; HIGH çökme bulundu
    report = json.loads((run_dir / "report.json").read_text(encoding="utf-8"))
    titles = [f["title"] for f in report["findings"]]
    assert any("IllegalStateException" in t for t in titles), titles  # T03: editörde döndürme
    rotate_crash = next(f for f in report["findings"] if "IllegalStateException" in f["title"])
    events = [
        json.loads(line) for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    by_id = {
        e["data"]["action"]["action_id"]: e["data"]["action"] for e in events if e["kind"] == "action_planned"
    }
    assert any(by_id[a]["type"] == "rotate" for a in rotate_crash["related_action_ids"])
    manifest = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    assert manifest["master_seed"] == 7
    assert manifest["run_id"] == run_dir.name


def test_same_seed_byte_identical_events(tmp_path: Path) -> None:
    _, _, first = run(tmp_path / "a")
    _, _, second = run(tmp_path / "b")
    assert first.name != second.name or first != second
    assert (first / "events.jsonl").read_bytes() == (second / "events.jsonl").read_bytes()


def test_fail_on_and_exit_codes(tmp_path: Path) -> None:
    code, _, _ = run(tmp_path / "n", "--fail-on", "none")
    assert code == 0
    code, _, _ = run(tmp_path / "c", "--fail-on", "critical")
    assert code == 0
    code, output, _ = run(tmp_path / "p", "--platform", "android")
    assert code == 3
    assert "ZIP/APK değil" in output  # android platformu APK ister
    code, output, _ = run(tmp_path / "s", "--strategy", "nope")
    assert code == 3
    assert "random_walk" in output
    result = runner.invoke(
        app, ["run", "--artifact", str(tmp_path / "yok.yaml"), "--out", str(tmp_path / "x")]
    )
    assert result.exit_code == 3


def test_explicit_strategy_has_no_fallback_note(tmp_path: Path) -> None:
    code, output, run_dir = run(tmp_path / "e", "--strategy", "random_walk", "--fail-on", "none")
    assert code == 0
    report = json.loads((run_dir / "report.json").read_text(encoding="utf-8"))
    assert not any("henüz yok" in note for note in report["limitations"])
    assert "uyarı: strateji" not in output
