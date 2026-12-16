"""İş 41 ölçümü: mevcut `core/fingerprint.py` fonksiyonlarının gerçek .NET 1026 ve Windows 1000 çıktıları."""

from __future__ import annotations

from pathlib import Path

from aegis.core.fingerprint import normalize_java_stack, normalize_native_backtrace
from aegis.drivers.windows.eventlog import parse_events

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures" / "windows" / "eventlog"


def test_fingerprint_probe_on_real_windows_events() -> None:
    ev_1026 = parse_events((FIXTURES / "event_1026.xml").read_text(encoding="utf-8"))[0]
    evs_1000 = parse_events((FIXTURES / "event_1000.xml").read_text(encoding="utf-8"))

    # Mevcut Java normalleştiricisi .NET 1026 `Exception Info:` ön ekini tanımaz → 'unknown'
    # (CrashOracle şu anda metadata.root_exception'a düşer; frame'ler parmak izine girmez).
    assert normalize_java_stack(ev_1026.text, ["AegisTargetWin"]) == "unknown"
    assert normalize_java_stack(ev_1026.text) == "unknown"

    # Mevcut Android native backtrace ayrıştırıcısı Windows 1000 metnini tanımaz → 'SIG?'
    # (CrashOracle şu anda sürücünün ürettiği metadata.signal alanına düşer).
    assert len(evs_1000) == 3
    for ev in evs_1000:
        assert normalize_native_backtrace(ev.text) == "SIG?"
