"""CI özet betiği (scripts/ci/eylem_ozeti.py) için birim testleri."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any, Protocol, cast

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = REPO_ROOT / "scripts" / "ci" / "eylem_ozeti.py"


class _EylemOzetiModule(Protocol):
    def ozet(self, rapor: dict[str, Any] | None, kod: int) -> str: ...
    def main(self, argv: list[str]) -> int: ...


def _load_eylem_ozeti() -> _EylemOzetiModule:
    module_name = "_aegis_test_eylem_ozeti"
    spec = importlib.util.spec_from_file_location(module_name, SCRIPT_PATH)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return cast(_EylemOzetiModule, module)


EYLEM_OZETI = _load_eylem_ozeti()


def _finding_rows(output: str) -> list[list[str]]:
    lines = output.splitlines()
    start = lines.index("|---|---|---|") + 1
    rows: list[list[str]] = []
    for line in lines[start:]:
        if not line.startswith("| "):
            break
        rows.append(line.removeprefix("| ").removesuffix(" |").split(" | "))
    return rows


@pytest.mark.parametrize(
    ("exit_code", "expected"),
    [
        (0, "Eşik üstü bulgu yok."),
        (1, "Eşik üstü bulgu var."),
        (2, "Araç hatası: koşu tamamlanamadı."),
        (3, "Yapılandırma hatası."),
        (4, "Koşu başlayamadı."),
        (99, "Beklenmeyen çıkış kodu: 99."),
    ],
)
def test_exit_code_result_sentence(exit_code: int, expected: str) -> None:
    """Her çıkış kodu için beklenen Türkçe sonuç cümlesini doğrular."""
    output = EYLEM_OZETI.ozet({"findings": [], "summary": {}}, exit_code)
    assert expected in output.splitlines()


def test_severity_counts() -> None:
    """Önem düzeylerinin Türkçe etiketlerle doğru sayıldığını doğrular."""
    counts = (("critical", 1), ("high", 2), ("medium", 3), ("low", 4), ("info", 5))
    findings = [
        {"severity": sev, "rule_id": f"R-{sev}-{idx}", "title": f"Bulgu {idx}"}
        for sev, count in counts
        for idx in range(count)
    ]
    lines = EYLEM_OZETI.ozet({"findings": findings, "summary": {}}, 1).splitlines()
    for expected_row in (
        "| Kritik | 1 |",
        "| Yüksek | 2 |",
        "| Orta | 3 |",
        "| Düşük | 4 |",
        "| Bilgi | 5 |",
    ):
        assert expected_row in lines


def test_findings_sorted_by_severity_preserving_report_order() -> None:
    """Bulguların önem sırasına ve eşit önemde rapor sırasına göre dizildiğini doğrular."""
    findings = [
        {"severity": "low", "rule_id": "L-1", "title": "İlk düşük"},
        {"severity": "high", "rule_id": "H-1", "title": "İlk yüksek"},
        {"severity": "info", "rule_id": "I-1", "title": "Bilgi"},
        {"severity": "critical", "rule_id": "C-1", "title": "Kritik"},
        {"severity": "high", "rule_id": "H-2", "title": "İkinci yüksek"},
        {"severity": "medium", "rule_id": "M-1", "title": "Orta"},
        {"severity": "low", "rule_id": "L-2", "title": "İkinci düşük"},
    ]
    rows = _finding_rows(EYLEM_OZETI.ozet({"findings": findings, "summary": {}}, 1))
    assert [(row[0], row[1]) for row in rows] == [
        ("Kritik", "C-1"),
        ("Yüksek", "H-1"),
        ("Yüksek", "H-2"),
        ("Orta", "M-1"),
        ("Düşük", "L-1"),
        ("Düşük", "L-2"),
        ("Bilgi", "I-1"),
    ]


@pytest.mark.parametrize(
    ("total_findings", "expected_overflow"),
    [
        (10, None),
        (12, "2 bulgu daha var"),
    ],
)
def test_findings_limit_and_overflow_note(
    total_findings: int,
    expected_overflow: str | None,
) -> None:
    """En çok 10 bulgu gösterildiğini ve taşma notunun doğru eklendiğini doğrular."""
    findings = [
        {"severity": "high", "rule_id": f"R-{idx}", "title": f"Bulgu {idx}"}
        for idx in range(1, total_findings + 1)
    ]
    output = EYLEM_OZETI.ozet({"findings": findings, "summary": {}}, 1)
    assert len(_finding_rows(output)) == 10
    if expected_overflow is None:
        assert "bulgu daha var" not in output
    else:
        assert expected_overflow in output


@pytest.mark.parametrize(
    ("raw_title", "expected_title"),
    [
        ("satır1\nsatır2\r\nsatır3", "satır1 satır2 satır3"),
        ("sol|sağ", "sol&#124;sağ"),
        ("[bağlantı]", "&#91;bağlantı&#93;"),
        (r"dizin\dosya", "dizin&#92;dosya"),
        ("<etiket>&değer>", "&lt;etiket&gt;&amp;değer&gt;"),
        ("`kod` içi `metin`", "kod içi metin"),
    ],
)
def test_title_sanitization_escapes_and_normalizes(raw_title: str, expected_title: str) -> None:
    """Başlıktaki satır sonu, geri tik ve özel karakterlerin zararsızlaştırıldığını doğrular."""
    report: dict[str, Any] = {
        "findings": [{"severity": "high", "rule_id": "R-1", "title": raw_title}],
        "summary": {},
    }
    rows = _finding_rows(EYLEM_OZETI.ozet(report, 1))
    assert len(rows) == 1
    assert len(rows[0]) == 3
    assert rows[0][2] == expected_title


def test_title_sanitization_neutralizes_mentions() -> None:
    """Başlıktaki kullanıcı bahsetmelerinin ham hâlde çıktıda yer almadığını doğrular."""
    report: dict[str, Any] = {
        "findings": [{"severity": "high", "rule_id": "R-1", "title": "Merhaba @biri"}],
        "summary": {},
    }
    output = EYLEM_OZETI.ozet(report, 1)
    assert "@biri" not in output
    rows = _finding_rows(output)
    assert "biri" in rows[0][2]


@pytest.mark.parametrize(
    ("raw_title", "expected_title"),
    [
        ("a" * 140, "a" * 140),
        ("a" * 150, "a" * 139 + "…"),
        ("&" * 140, "&amp;" * 140),
        ("&" * 141, "&amp;" * 139 + "…"),
        ("|" * 141, "&#124;" * 139 + "…"),
    ],
)
def test_title_truncation_counts_before_escaping(raw_title: str, expected_title: str) -> None:
    """140 karakter sınırının kaçıştan önce uygulandığını ve üç nokta eklendiğini doğrular."""
    report: dict[str, Any] = {
        "findings": [{"severity": "high", "rule_id": "R-1", "title": raw_title}],
        "summary": {},
    }
    rows = _finding_rows(EYLEM_OZETI.ozet(report, 1))
    assert rows[0][2] == expected_title
    if len(raw_title) > 140:
        assert rows[0][2].endswith("…")


def test_footer_and_screen_action_counts() -> None:
    """Son uyarı satırının ve ekran ile aksiyon sayılarının yazıldığını doğrular."""
    report: dict[str, Any] = {
        "findings": [],
        "summary": {"screens_discovered": 14, "actions": 87},
    }
    output = EYLEM_OZETI.ozet(report, 0)
    assert output.splitlines()[-1] == "Bu sonuç yalnız denenen alanları kapsar."
    assert "Görülen ekran: 14" in output
    assert "Aksiyon: 87" in output


def test_footer_when_report_is_none() -> None:
    """Rapor olmadığında bilgilendirme ve son uyarı satırının üretildiğini doğrular."""
    output = EYLEM_OZETI.ozet(None, 4)
    lines = output.splitlines()
    assert "Rapor üretilemedi." in lines
    assert lines[-1] == "Bu sonuç yalnız denenen alanları kapsar."


def test_main_reads_valid_report(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Geçerli report.json dosyasıyla main işlevinin özeti yazdırıp 0 döndüğünü doğrular."""
    report = {
        "findings": [{"severity": "critical", "rule_id": "R-1", "title": "Kritik bulgu"}],
        "summary": {"screens_discovered": 5, "actions": 22},
    }
    (tmp_path / "report.json").write_text(json.dumps(report), encoding="utf-8")
    exit_code = EYLEM_OZETI.main([str(tmp_path), "1"])
    captured = capsys.readouterr()
    assert exit_code == 0
    assert "Eşik üstü bulgu var." in captured.out
    assert "Görülen ekran: 5" in captured.out
    assert "Aksiyon: 22" in captured.out
    assert captured.out.splitlines()[-1] == "Bu sonuç yalnız denenen alanları kapsar."


@pytest.mark.parametrize("content", [None, "{bozuk json"])
def test_main_handles_missing_or_invalid_report(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    content: str | None,
) -> None:
    """Eksik ya da bozuk report.json durumunda uyarıyla 0 döndüğünü doğrular."""
    if content is not None:
        (tmp_path / "report.json").write_text(content, encoding="utf-8")
    exit_code = EYLEM_OZETI.main([str(tmp_path), "4"])
    captured = capsys.readouterr()
    assert exit_code == 0
    assert "Rapor üretilemedi." in captured.out
    assert captured.out.splitlines()[-1] == "Bu sonuç yalnız denenen alanları kapsar."


@pytest.mark.parametrize("argv", [[], ["rapor"]])
def test_main_returns_two_when_arguments_missing(
    argv: list[str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Eksik komut satırı argümanlarında main işlevinin 2 döndüğünü doğrular."""
    exit_code = EYLEM_OZETI.main(argv)
    captured = capsys.readouterr()
    assert exit_code == 2
    assert captured.err.strip()
