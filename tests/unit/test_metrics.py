"""Süre ve bellek ölçümü, ayar referansı, doctor'ın ek denetimleri (A16, ADR 0037)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from aegis.cli import metrics as module
from aegis.cli.app import app
from aegis.cli.commands import doctor
from aegis.cli.metrics import Metrics, action_key, explore_rate, over_budget, rss_mb, slower
from aegis.core.clock import FakeClock
from aegis.core.config import RunConfig
from aegis.core.events import EventWriter
from aegis.core.models import Action, ActionType

ROOT = Path(__file__).resolve().parents[2]
FAKE_APP = ROOT / "tests" / "fixtures" / "fake_apps" / "notes.yaml"


def test_run_records_timings_and_memory(tmp_path: Path) -> None:
    args = ["run", "-p", "fake", "-a", str(FAKE_APP), "-d", "60", "--seed", "1", "-o", str(tmp_path)]
    result = CliRunner().invoke(app, [*args, "--fail-on", "none"])
    assert result.exit_code == 0, result.output
    run = next(tmp_path.iterdir())
    manifest = json.loads((run / "run.json").read_text(encoding="utf-8"))
    assert manifest["master_seed"] == 1  # önceki alanlar durur
    timings = manifest["timings"]
    assert timings["ui_tree"]["count"] > 20
    assert {"setup", "tap", "telemetry", "report", "overhead"} <= timings.keys()
    assert 10 < manifest["memory"]["tool_peak_mb"] < 1000
    assert manifest["memory"]["proxy_peak_mb"] == 0
    assert "timings" not in (run / "events.jsonl").read_text(encoding="utf-8")


def test_percentiles_and_budget() -> None:
    clock = FakeClock()
    metrics = Metrics(clock)
    for value in [0.1] * 18 + [2.0, 3.0]:
        with metrics.measure("ui_tree"):
            clock.advance(value)
    summary = metrics.summary()
    stats = summary["timings"]["ui_tree"]
    assert (stats["count"], stats["p50"], stats["p95"], stats["max"]) == (20, 0.1, 3.0, 3.0)
    assert summary["over_budget"] == ["ui_tree p95 3.00 sn (hedef 1.2)"]
    assert over_budget({}, 0.4) == ["keşif 0.40 aksiyon/sn (hedef ≥ 1)"]


def test_failed_call_is_measured() -> None:
    clock = FakeClock()
    metrics = Metrics(clock)

    def fail() -> None:
        with metrics.measure("tap"):
            clock.advance(1)
            raise RuntimeError

    with pytest.raises(RuntimeError):
        fail()
    assert metrics.summary()["timings"]["tap"]["count"] == 1


def test_memory_growth_ignores_warm_up(monkeypatch: pytest.MonkeyPatch) -> None:
    def growth(values: list[float]) -> dict[str, float]:
        clock = FakeClock()
        metrics = Metrics(clock, proxy_pid=lambda: 1)
        feed = iter(values)
        monkeypatch.setattr(module, "rss_mb", lambda pid: 50.0 if pid == 1 else next(feed))
        for _ in values:
            metrics.sample_memory()
            clock.advance(60)
        return dict(metrics.summary()["memory"])

    warm = growth([100 + min(i, 20) * 10 for i in range(120)])
    assert (warm["peak_mb"], warm["proxy_peak_mb"]) == (350, 50)
    assert warm["late_growth_mb_per_h"] == 0
    assert warm["timeline"][:2] == [[0, 100, 50.0], [240, 140, 50.0]]  # type: ignore[index]
    assert len(warm["timeline"]) == 30  # type: ignore[arg-type]
    leak = growth([100 + i for i in range(120)])  # dakikada 1 MB
    assert leak["late_growth_mb_per_h"] == pytest.approx(60, rel=0.05)


def test_rss_reads_a_live_process_and_tolerates_a_dead_one() -> None:
    assert rss_mb(os.getpid()) > 10
    with subprocess.Popen([sys.executable, "-c", ""]) as process:
        process.wait()
    assert rss_mb(process.pid) == 0


def test_explore_rate_counts_only_exploration(tmp_path: Path) -> None:
    clock = FakeClock()
    path = tmp_path / "events.jsonl"
    with EventWriter(path, clock) as writer:
        writer.write("phase_changed", {"from": "launch", "to": "explore"})
        for _ in range(30):
            clock.advance(1)
            writer.write("action_performed", {})
        writer.write("phase_changed", {"from": "explore", "to": "fuzz"})
        clock.advance(100)
        writer.write("action_performed", {})
        writer.write("run_finished", {})
    assert explore_rate(path) == pytest.approx(1.0)


def test_long_text_is_measured_separately() -> None:
    short = Action(action_id="", type=ActionType.INPUT_TEXT, payload="a" * 256, origin="fuzzer")
    assert action_key(short) == "input_text"
    assert action_key(short.model_copy(update={"payload": "a" * 257})) == "input_text_long"


def test_slower_compares_two_runs(tmp_path: Path) -> None:
    def manifest(name: str, **p50: float) -> Path:
        path = tmp_path / name
        timings = {k: {"count": 20, "p50": v} for k, v in p50.items()}
        path.write_text(json.dumps({"timings": timings}), encoding="utf-8")
        return path

    before = manifest("a.json", ui_tree=0.3, tap=0.01, screenshot=1.0)
    after = manifest("b.json", ui_tree=0.6, tap=0.05, screenshot=1.2)  # tap: 5 kat ama 40 ms
    assert slower(before, after) == ["ui_tree: medyan 0.30 → 0.60 sn"]
    (tmp_path / "eski.json").write_text("{}", encoding="utf-8")
    assert slower(tmp_path / "eski.json", after) == []
    assert slower(tmp_path / "yok.json", after) == []


# ---------------------------------------------------------------- doctor
def test_doctor_reports_busy_ports(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(doctor, "port_is_free", lambda port: False)
    monkeypatch.setattr(doctor, "udp_port_is_free", lambda port: False)
    [busy] = doctor.port_checks(RunConfig())
    assert (busy.ok, busy.severity) == (False, "info")  # koşu kendisi başka port seçer
    tunnel = RunConfig.model_validate({"network": {"mode": "wireguard"}})
    assert [c.severity for c in doctor.port_checks(tunnel)] == ["info", "blocker"]


def test_doctor_is_silent_about_a_disabled_llm() -> None:
    assert doctor.llm_check(RunConfig()) == []
    [check] = doctor.llm_check(RunConfig.model_validate({"llm": {"enabled": True}}))
    assert not check.ok


def test_doctor_warns_about_low_disk(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    assert doctor.disk_check(tmp_path / "henüz" / "yok").name == "disk"
    monkeypatch.setattr(doctor, "MIN_FREE_GB", 10**9)
    assert doctor.disk_check(tmp_path).fix_hint


# ---------------------------------------------------------------- ayar referansı
def test_config_reference_is_current() -> None:
    """Yeni ayar açıklamasız kalmasın, belge koddan geri kalmasın."""
    process = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "config_reference.py"), "--check"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONUTF8": "1"},
        check=False,
    )
    assert process.returncode == 0, process.stdout + process.stderr
