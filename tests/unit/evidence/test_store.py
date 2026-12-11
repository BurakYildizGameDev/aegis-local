"""A9: kanıt deposu (içerik adresli, halka tampon, pin, kota) ve log penceresi."""

from __future__ import annotations

from pathlib import Path

from aegis.core.config import EvidenceSection
from aegis.core.findings import EvidenceKind
from aegis.evidence.log_window import LogBuffer, parse_window
from aegis.evidence.screenshots import ScreenshotPolicy, looks_black
from aegis.evidence.store import EvidenceStore

SHOT = EvidenceKind.SCREENSHOT


def _png(n: int) -> bytes:
    return b"\x89PNG" + n.to_bytes(4, "big") * 10


def test_content_addressed_dedupe_and_relative_paths(tmp_path: Path) -> None:
    store = EvidenceStore(tmp_path, max_bytes=10_000, ring_size=5)
    a = store.put(b"same", EvidenceKind.STACKTRACE, ext="txt", captured_at=1.0, caption="x", pinned=True)
    b = store.put(b"same", EvidenceKind.STACKTRACE, ext="txt", captured_at=2.0)
    assert a == b
    assert a.evidence_id == "E000001"
    assert a.path.startswith("evidence/stacks/")
    assert a.path.endswith(".txt")
    assert (tmp_path / a.path).read_bytes() == b"same"
    assert store.total_bytes == 4
    other = store.put(b"other", EvidenceKind.LOG_EXCERPT, ext="txt", captured_at=3.0)
    assert other.evidence_id == "E000002"


def test_ring_keeps_last_n_unpinned_screens_and_pin_protects(tmp_path: Path) -> None:
    store = EvidenceStore(tmp_path, max_bytes=10**6, ring_size=3)
    refs = [store.put(_png(i), SHOT, ext="png", captured_at=float(i)) for i in range(5)]
    on_disk = [r for r in refs if (tmp_path / r.path).is_file()]
    assert on_disk == refs[2:]
    assert store.removed == 2
    assert store.recent_screens(2) == refs[3:]
    pinned = store.pin([refs[3].evidence_id, refs[0].evidence_id])  # silinmiş olan atlanır
    assert pinned == [refs[3]]
    for i in range(5, 9):
        store.put(_png(i), SHOT, ext="png", captured_at=float(i))
    assert (tmp_path / refs[3].path).is_file()  # kalıcı: halka dönse de silinmez
    assert store.pinned_count == 1


def test_quota_deletes_oldest_unpinned_first(tmp_path: Path) -> None:
    store = EvidenceStore(tmp_path, max_bytes=100, ring_size=100)
    keep = store.put(b"k" * 40, EvidenceKind.STACKTRACE, ext="txt", captured_at=0, pinned=True)
    old = store.put(b"o" * 40, EvidenceKind.LOG_EXCERPT, ext="txt", captured_at=1)
    new = store.put(b"n" * 40, EvidenceKind.LOG_EXCERPT, ext="txt", captured_at=2)
    assert store.quota_exceeded
    assert not (tmp_path / old.path).exists()
    assert (tmp_path / keep.path).is_file()
    assert (tmp_path / new.path).is_file()
    assert store.total_bytes == 80


def test_log_window_parse_and_extract() -> None:
    spec = parse_window("log_window:-5s:+2s")
    assert spec is not None
    assert (spec.before_s, spec.after_s) == (5.0, 2.0)
    assert parse_window("log_window:-10s:+0.5s") is not None
    assert parse_window("screenshot_now") is None
    buffer = LogBuffer(max_age_s=60)
    for t in range(0, 100, 5):
        buffer.add(float(t), f"satır {t}")
    assert len(buffer) == 13  # 40..100 penceresi (son 60 sn)
    assert buffer.extract(50, 60) == ["satır 50", "satır 55", "satır 60"]
    clipped = buffer.extract(0, 100, max_lines=2)
    assert clipped[0].startswith("… (11 satır kesildi)")
    assert clipped[1:] == ["satır 90", "satır 95"]


def test_screenshot_policy_and_black_detection() -> None:
    policy = ScreenshotPolicy(EvidenceSection(screenshot_every_n_actions=3))
    decisions = [policy.should_capture(new) for new in (True, False, False, False, False, True)]
    assert decisions == [True, False, False, True, False, True]
    off = ScreenshotPolicy(EvidenceSection(screenshot_on_new_screen=False, screenshot_every_n_actions=0))
    assert not off.should_capture(True)
    import io

    from PIL import Image

    def png(color: tuple[int, int, int]) -> bytes:
        out = io.BytesIO()
        Image.new("RGB", (32, 64), color).save(out, format="PNG")
        return out.getvalue()

    assert looks_black(png((0, 0, 0)))
    assert not looks_black(png((240, 240, 240)))
    assert not looks_black(b"not a png")


def test_same_screen_after_eviction_is_rewritten_with_same_id(tmp_path: Path) -> None:
    """30 dk koşuda bulundu: halkadan silinen ekran tekrar görülünce ikinci kez listeden çıkarılıyordu."""
    store = EvidenceStore(tmp_path, max_bytes=10**6, ring_size=2)
    first = store.put(_png(0), SHOT, ext="png", captured_at=0)
    for i in range(1, 4):
        store.put(_png(i), SHOT, ext="png", captured_at=float(i))
    assert not (tmp_path / first.path).exists()
    again = store.put(_png(0), SHOT, ext="png", captured_at=9)
    assert again.evidence_id == first.evidence_id
    assert (tmp_path / again.path).is_file()
    for i in range(4, 40):  # tekrar tekrar silinip geri yazılsa da tutarlı kalır
        store.put(_png(i % 5), SHOT, ext="png", captured_at=float(i))
    on_disk = list((tmp_path / "evidence" / "screens").iterdir())
    assert len(on_disk) == 2
    assert store.total_bytes == sum(p.stat().st_size for p in on_disk)
