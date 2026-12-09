from __future__ import annotations

import pytest

from aegis.core.clock import Clock, FakeClock, SystemClock
from aegis.core.errors import (
    AppNotRunning,
    ConfigError,
    DriverError,
    ExitCode,
    InstallFailed,
    PreflightFailed,
    ScopeViolation,
    exit_code_for,
)
from aegis.core.seeds import RunContext, derive_seed, new_master_seed


def test_fake_clock() -> None:
    clock = FakeClock(start=5.0)
    assert isinstance(clock, Clock)
    clock.sleep(1.5)
    clock.advance(0.5)
    assert clock.now() == 7.0
    with pytest.raises(ValueError, match="geri"):
        clock.advance(-1)


def test_system_clock_is_monotonic() -> None:
    clock = SystemClock()
    assert isinstance(clock, Clock)
    a = clock.now()
    clock.sleep(0)
    assert clock.now() >= a
    with pytest.raises(ValueError, match="negatif"):
        clock.sleep(-0.1)


def test_derive_seed_is_stable_and_label_sensitive() -> None:
    assert derive_seed(42, "fuzzer") == derive_seed(42, "fuzzer")
    assert (
        derive_seed(42, "fuzzer") == 13424928410500542115
    )  # sabit: değişirse eski tohumlar yeniden üretilemez
    assert derive_seed(42, "fuzzer") != derive_seed(43, "fuzzer")
    assert derive_seed(42, "a", "b") != derive_seed(42, "ab")
    assert 0 <= derive_seed(1) < 2**64


def test_rng_streams_are_independent() -> None:
    ctx = RunContext(master_seed=42, clock=FakeClock())
    first = [ctx.rng("fuzzer").random() for _ in range(3)]
    assert first[0] == first[1] == first[2]  # her çağrı aynı başlangıç durumu
    explorer = ctx.rng("explorer")
    seq_a = [explorer.random() for _ in range(5)]
    _ = [ctx.rng("fuzzer").random() for _ in range(100)]  # başka akış kullanımı
    again = ctx.rng("explorer")
    assert [again.random() for _ in range(5)] == seq_a


def test_new_master_seed_range() -> None:
    assert 0 <= new_master_seed() < 2**32


@pytest.mark.parametrize(
    ("exc", "code"),
    [
        (ConfigError("x"), 3),
        (PreflightFailed("x"), 4),
        (KeyboardInterrupt(), 130),
        (ScopeViolation("x"), 2),
        (AppNotRunning("x"), 2),
        (RuntimeError("x"), 2),
    ],
)
def test_exit_codes(exc: BaseException, code: int) -> None:
    assert exit_code_for(exc) == code


def test_install_failed_code() -> None:
    err = InstallFailed("kurulamadı", code="INSTALL_FAILED_VERSION_DOWNGRADE")
    assert isinstance(err, DriverError)
    assert err.code == "INSTALL_FAILED_VERSION_DOWNGRADE"
    assert ExitCode.FINDINGS == 1
