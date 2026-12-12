"""A10: minimizasyon — ddmin (son ek araması + parça/tümleyen), deneme ve süre bütçesi, önbellek; fake
sürücüde T01 benzeri çökmenin 605 adımlık zinciri gerçek replay denemeleriyle küçültülür."""

from __future__ import annotations

from pathlib import Path

from aegis.core.clock import FakeClock
from aegis.engine.minimizer import Minimizer, _split
from aegis.engine.replay import load_script, minimization_hints

from .test_a7_scenarios import LIBRARY, _rules  # noqa: F401  (autouse fixture)
from .test_replay import _crash, _original, _replay

CHAIN = tuple(f"A{i:06d}" for i in range(1, 101))


def _needs(*ids: str):  # type: ignore[no-untyped-def]
    calls: list[tuple[str, ...]] = []

    def test(subset: tuple[str, ...]) -> bool:
        calls.append(subset)
        return set(ids) <= set(subset)

    return test, calls


def test_split_keeps_order_and_sizes() -> None:
    parts = _split(tuple("abcdefg"), 3)
    assert parts == [tuple("abc"), tuple("de"), tuple("fg")]
    assert _split(tuple("ab"), 4) == [("a",), ("b",)]


def test_suffix_then_ddmin_finds_one_minimal_set() -> None:
    test, calls = _needs("A000040", "A000099")
    result = Minimizer(test, FakeClock(), max_attempts=60).run(CHAIN)
    assert result.reproduced
    assert result.complete
    assert result.minimal == ("A000040", "A000099")
    assert result.reduction == 0.98
    assert len(calls) == len(set(calls)) == result.attempts  # aynı küme iki kez denenmez


def test_recent_trigger_is_found_by_suffix_search_cheaply() -> None:
    test, _ = _needs("A000100")
    result = Minimizer(test, FakeClock()).run(CHAIN)
    assert result.minimal == ("A000100",)
    assert result.attempts == 2  # tam zincir + son 1


def test_hints_are_tried_smallest_first_before_suffix_search() -> None:
    test, calls = _needs("A000002", "A000099")
    hints = [("A000002", "A000098", "A000099", "A000100"), ("A000050", "A000100")]
    result = Minimizer(test, FakeClock(), hints=hints).run(CHAIN)
    assert calls[1] == ("A000050", "A000100")  # küçük aday önce (çalışmaz)
    assert calls[2] == hints[0]
    assert result.minimal == ("A000002", "A000099")


def test_not_reproducible_keeps_original() -> None:
    result = Minimizer(lambda s: False, FakeClock()).run(CHAIN)
    assert (result.reproduced, result.minimal, result.attempts) == (False, CHAIN, 1)


def test_attempt_budget_returns_smallest_passing_so_far() -> None:
    test, _ = _needs("A000003", "A000050", "A000097")
    result = Minimizer(test, FakeClock(), max_attempts=6).run(CHAIN)
    assert result.attempts == 6
    assert not result.complete
    assert {"A000003", "A000050", "A000097"} <= set(result.minimal)
    assert len(result.minimal) <= len(CHAIN)


def test_time_budget() -> None:
    clock = FakeClock()

    def slow(subset: tuple[str, ...]) -> bool:
        clock.advance(10.0)
        return "A000001" in subset and "A000100" in subset

    result = Minimizer(slow, clock, max_attempts=100, time_budget_s=35.0).run(CHAIN)
    assert result.attempts == 4
    assert not result.complete


def test_minimize_t01_chain_with_real_replays(tmp_path: Path) -> None:
    run_dir, result, _ = _original(tmp_path)
    crash = _crash(result)
    script = load_script(run_dir, crash.finding_id, payloads=LIBRARY)
    counter = iter(range(1000))

    def attempt(subset: tuple[str, ...]) -> bool:
        replayed, _ = _replay(tmp_path, script.subset(subset), f"try{next(counter)}")
        return crash.fingerprint in {f.fingerprint for f in replayed.findings}

    hints = minimization_hints(script)
    assert hints
    minimized = Minimizer(attempt, FakeClock(), max_attempts=30, hints=hints).run(script.action_ids)
    assert minimized.reproduced
    assert minimized.attempts <= 30
    assert minimized.reduction >= 0.70, (len(script.steps), minimized.minimal)
    kept = [s.action for s in script.steps if s.action.action_id in set(minimized.minimal)]
    assert any(a.payload and len(a.payload) > 5000 for a in kept)  # uzun başlık zincirde kalır
