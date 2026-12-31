"""Küçük dokunma alanı oracle'ı birim sınamaları (ADR 0097, UX-A11Y-002)."""

from __future__ import annotations

from typing import Any

from aegis.cli.commands.run import default_oracles
from aegis.core.findings import Confidence, FindingCategory
from aegis.oracles.small_taps import SmallTapsOracle

from .test_a6_oracles import RecentCtx, ev


def item(
    resource_id: str | None = "p:id/action",
    class_name: str = "android.widget.Button",
    *,
    window_name: str = ".Home",
    width_dp: int = 24,
    height_dp: int = 24,
    count: int = 1,
) -> dict[str, Any]:
    """Sınama için tek bir küçük dokunma alanı öğe sözlüğü üretir."""
    return {
        "window_name": window_name,
        "resource_id": resource_id or "",
        "class_name": class_name,
        "bounds": {"x1": 20, "y1": 40, "x2": 20 + width_dp, "y2": 40 + height_dp},
        "width_dp": width_dp,
        "height_dp": height_dp,
        "count": count,
    }


def test_technical_small_taps_emits_one_stable_candidate() -> None:
    """small_taps olayı UX-A11Y-002, LIKELY ve sabit parmak iziyle tek aday üretir."""
    oracle = SmallTapsOracle()
    first = ev("technical", seq=4, name="small_taps", items=[item("p:id/first")])
    second = ev("technical", seq=9, name="small_taps", items=[item("p:id/other"), item(None)])

    [candidate] = oracle.on_event(RecentCtx([]), first)
    [other] = oracle.on_event(RecentCtx([]), second)

    assert candidate.rule_id == "UX-A11Y-002"
    assert candidate.category is FindingCategory.STABILITY
    assert candidate.confidence is Confidence.LIKELY
    assert candidate.fingerprint_key == "small-taps"
    assert candidate.fingerprint_key == other.fingerprint_key
    assert candidate.related_seqs == (4,)


def test_other_events_and_empty_items_are_ignored() -> None:
    """Başka olay türleri, farklı teknik adlar ve boş liste yok sayılır."""
    oracle = SmallTapsOracle()

    assert oracle.on_event(RecentCtx([]), ev("technical", name="else", items=[item()])) == []
    assert oracle.on_event(RecentCtx([]), ev("technical", name="unnamed_taps", items=[item()])) == []
    assert oracle.on_event(RecentCtx([]), ev("screen_observed", name="small_taps", items=[item()])) == []
    assert oracle.on_event(RecentCtx([]), ev("technical", name="small_taps", items=[])) == []
    assert oracle.on_event(RecentCtx([]), ev("technical", name="small_taps")) == []


def test_description_shows_window_identity_and_dp_size() -> None:
    """Açıklama pencere adını, kaynak ya da sınıf adını ve '24×24 dp' ölçüsünü içerir."""
    oracle = SmallTapsOracle()

    [resource] = oracle.on_event(
        RecentCtx([]),
        ev("technical", name="small_taps", items=[item("p:id/action", width_dp=24, height_dp=24)]),
    )
    [klass] = oracle.on_event(
        RecentCtx([]),
        ev(
            "technical",
            name="small_taps",
            items=[item(None, "android.widget.ImageButton", width_dp=24, height_dp=24)],
        ),
    )

    assert ".Home: action (24×24 dp)" in resource.description
    assert ".Home: ImageButton (24×24 dp)" in klass.description


def test_smallest_elements_are_ordered_first() -> None:
    """Öğe listesi ve açıklama en küçük kısa kenar, eşitlikte en küçük alan önce sıralanır."""
    large = item("p:id/large", width_dp=36, height_dp=36)
    wide = item("p:id/wide", width_dp=24, height_dp=60)
    square = item("p:id/square", width_dp=24, height_dp=24)
    thin = item("p:id/thin", width_dp=20, height_dp=100)

    [candidate] = SmallTapsOracle().on_event(
        RecentCtx([]),
        ev("technical", name="small_taps", items=[large, wide, square, thin]),
    )

    assert candidate.extra["items"] == [thin, square, wide, large]
    desc = candidate.description
    assert desc.index("thin (20×100 dp)") < desc.index("square (24×24 dp)")
    assert desc.index("square (24×24 dp)") < desc.index("wide (24×60 dp)")
    assert desc.index("wide (24×60 dp)") < desc.index("large (36×36 dp)")


def test_title_sums_counts_across_items() -> None:
    """Başlıktaki öğe sayısı kümelerin count toplamını gösterir."""
    rows = [
        item("p:id/first", width_dp=20, height_dp=20, count=3),
        item("p:id/second", width_dp=24, height_dp=24, count=4),
    ]
    [candidate] = SmallTapsOracle().on_event(
        RecentCtx([]),
        ev("technical", name="small_taps", total=2, items=rows),
    )

    assert candidate.title == "Küçük dokunma alanı: 7 öğe"
    assert candidate.extra["buttons"] == 7
    assert candidate.extra["total"] == 2


def test_description_limits_items_to_ten_and_shows_more() -> None:
    """10'dan fazla yerde ilk 10'u yazar ve '2 yer daha' der; extra tümünü ve toplamı korur."""
    rows = [item(f"p:id/tap_{n}", width_dp=12 + n, height_dp=12 + n) for n in range(12)]
    [candidate] = SmallTapsOracle().on_event(
        RecentCtx([]),
        ev("technical", name="small_taps", total=12, items=rows),
    )

    assert "12 öğe" in candidate.title
    assert "2 yer daha" in candidate.description
    assert "tap_9" in candidate.description
    assert "tap_10" not in candidate.description
    assert candidate.extra["items"] == rows
    assert candidate.extra["buttons"] == 12
    assert candidate.extra["total"] == 12

    [larger] = SmallTapsOracle().on_event(
        RecentCtx([]),
        ev("technical", name="small_taps", total=15, items=rows),
    )
    assert "15 öğe" in larger.title
    assert "5 yer daha" in larger.description
    assert larger.extra["buttons"] == 15


def test_grouped_item_count_is_shown_in_title_description_and_extra() -> None:
    """count=12 olan tek küme başlıkta '12 öğe' ve açıklamada 'aynı yerde 12 öğe' olarak geçer."""
    oracle = SmallTapsOracle()
    grouped_item = item(None, "android.widget.ImageButton", width_dp=24, height_dp=24, count=12)

    [grouped] = oracle.on_event(
        RecentCtx([]),
        ev("technical", name="small_taps", total=1, items=[grouped_item]),
    )
    assert "12 öğe" in grouped.title
    assert "aynı yerde 12 öğe" in grouped.description
    assert grouped.extra["buttons"] == 12
    assert grouped.extra["total"] == 1

    single_item = item("p:id/close", width_dp=24, height_dp=24, count=1)
    [single] = oracle.on_event(
        RecentCtx([]),
        ev("technical", name="small_taps", total=1, items=[single_item]),
    )
    assert "1 öğe" in single.title
    assert "aynı yerde" not in single.description
    assert single.extra["buttons"] == 1


def test_description_includes_compliance_disclaimer_and_touch_delegate_note() -> None:
    """Açıklama mevzuat uygunluğu iddiası taşımaz ve TouchDelegate sınırını belirtir."""
    [candidate] = SmallTapsOracle().on_event(
        RecentCtx([]),
        ev("technical", name="small_taps", items=[item()]),
    )

    assert "mevzuatına uygunluğu göstermez" in candidate.description
    assert "TouchDelegate" in candidate.description


def test_default_run_oracles_include_small_taps() -> None:
    """Varsayılan koşu oracle listesi SmallTapsOracle içerir."""
    assert any(isinstance(oracle, SmallTapsOracle) for oracle in default_oracles())
