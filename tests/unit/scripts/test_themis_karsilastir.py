"""Themis karşılaştırma betiği testleri: günlük ayrıştırma, çökme tekilleştirme ve özet tablo."""

import gzip
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

BETIK = Path(__file__).parents[3] / "scripts" / "ci" / "themis" / "karsilastir.py"


@pytest.fixture(scope="module")
def karsilastir() -> ModuleType:
    spec = importlib.util.spec_from_file_location("themis_karsilastir", BETIK)
    assert spec is not None
    assert spec.loader is not None
    modul = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = modul
    spec.loader.exec_module(modul)
    return modul


def _satir(zaman: float, surec: int, tid: int, duzey: str, etiket: str, metin: str) -> str:
    return f"      {zaman:.3f}  {surec}  {tid} {duzey} {etiket}: {metin}"


def _cokme_satirlari(zaman: float, surec: int, paket: str, istisna: str, cerceve: str) -> list[str]:
    return [
        _satir(zaman, surec, surec, "E", "AndroidRuntime", "FATAL EXCEPTION: main"),
        _satir(zaman, surec, surec, "E", "AndroidRuntime", f"Process: {paket}, PID: {surec}"),
        _satir(zaman, surec, surec, "E", "AndroidRuntime", istisna),
        _satir(zaman + 0.1, surec, surec, "E", "AndroidRuntime", f"\tat {cerceve}"),
    ]


def _yaz_rapor(
    rapor: Path,
    bulgular: list[dict[str, Any]],
    kanitlar: dict[str, str] | None = None,
) -> Path:
    rapor.parent.mkdir(parents=True, exist_ok=True)
    rapor.write_text(json.dumps({"findings": bulgular}), encoding="utf-8")
    for goreli, icerik in (kanitlar or {}).items():
        hedef = rapor.parent / goreli
        hedef.parent.mkdir(parents=True, exist_ok=True)
        hedef.write_text(icerik, encoding="utf-8")
    return rapor


def _yaz_kosu(
    dizin: Path,
    basladi: float,
    gunluk: list[str] | None,
    rapor_bulgulari: list[dict[str, Any]] | None = None,
    kanitlar: dict[str, str] | None = None,
) -> None:
    dizin.mkdir(parents=True, exist_ok=True)
    (dizin / "basladi").write_text(f"{basladi:.3f}\n", encoding="utf-8")
    if gunluk is not None:
        with gzip.open(dizin / "logcat.txt.gz", "wt", encoding="utf-8") as dosya:
            dosya.write("\n".join(gunluk) + "\n")
    if rapor_bulgulari is not None:
        _yaz_rapor(dizin / "cikti" / "report.json", rapor_bulgulari, kanitlar)


def test_satirlar_parses_valid_lines_and_skips_noise(karsilastir: ModuleType) -> None:
    ham = "\n".join(
        [
            "--------- beginning of main",
            "",
            "   ",
            "      1767222222.123  1234  1235 E AndroidRuntime: metin",
            "      1767222222.456  1234  1235 E ACRA    : acra metni",
            "      1767222222.789  1234  1235 E AndroidRuntime: Caused by: java.lang.Error: detay: 1",
            "      1767222223.000  1234  1235 E AndroidRuntime: \tat com.ornek.App.run(App.java:42)",
            "      1767222223.100  1234  1235 E AndroidRuntime:\tat com.ornek.App.go(App.java:7)",
        ]
    )
    okunan = list(karsilastir.satirlar(ham))
    Satir = karsilastir.Satir
    assert okunan == [
        Satir(1767222222.123, 1234, 1235, "AndroidRuntime", "metin"),
        Satir(1767222222.456, 1234, 1235, "ACRA", "acra metni"),
        Satir(1767222222.789, 1234, 1235, "AndroidRuntime", "Caused by: java.lang.Error: detay: 1"),
        Satir(1767222223.000, 1234, 1235, "AndroidRuntime", "\tat com.ornek.App.run(App.java:42)"),
        Satir(1767222223.100, 1234, 1235, "AndroidRuntime", "\tat com.ornek.App.go(App.java:7)"),
    ]


def test_ilk_gorulme_matches_within_window_with_interleaved_and_same_line(karsilastir: ModuleType) -> None:
    Satir = karsilastir.Satir
    kayit = [
        Satir(100.0, 10, 11, "AndroidRuntime", "parca1"),
        Satir(102.0, 99, 99, "Baska", "araya giren satir"),
        Satir(105.0, 10, 11, "AndroidRuntime", "parca2"),
    ]
    assert karsilastir.ilk_gorulme(kayit, ["parca1", "parca2"]) == 100.0

    tek_satir = [Satir(200.5, 10, 11, "AndroidRuntime", "parca1 ve devaminda parca2")]
    assert karsilastir.ilk_gorulme(tek_satir, ["parca1", "parca2"]) == 200.5


@pytest.mark.parametrize(
    "girdi",
    [
        [(100.0, 10, "parca2"), (101.0, 10, "parca1")],
        [(100.0, 10, "parca1"), (101.0, 20, "parca2")],
        [(100.0, 10, "parca1"), (105.1, 10, "parca2")],
    ],
    ids=["reverse_order", "different_process", "over_five_seconds"],
)
def test_ilk_gorulme_returns_none_for_invalid_matches(
    karsilastir: ModuleType, girdi: list[tuple[float, int, str]]
) -> None:
    Satir = karsilastir.Satir
    kayit = [Satir(zaman, surec, surec, "AndroidRuntime", metin) for zaman, surec, metin in girdi]
    assert karsilastir.ilk_gorulme(kayit, ["parca1", "parca2"]) is None


def test_ilk_gorulme_returns_second_attempt_when_first_fails(karsilastir: ModuleType) -> None:
    Satir = karsilastir.Satir
    kayit = [
        Satir(100.0, 10, 11, "AndroidRuntime", "parca1"),
        Satir(101.0, 20, 21, "AndroidRuntime", "parca2"),
        Satir(120.0, 10, 11, "AndroidRuntime", "parca1"),
        Satir(122.0, 10, 11, "AndroidRuntime", "parca2"),
    ]
    assert karsilastir.ilk_gorulme(kayit, ["parca1", "parca2"]) == 120.0


def test_benzersiz_cokmeler_extracts_non_system_frame_and_deduplicates_lines(
    karsilastir: ModuleType,
) -> None:
    Satir = karsilastir.Satir
    kayit = [
        Satir(10.0, 100, 100, "AndroidRuntime", "FATAL EXCEPTION: main"),
        Satir(10.0, 100, 100, "AndroidRuntime", "Process: com.ornek.app, PID: 1"),
        Satir(10.0, 100, 100, "AndroidRuntime", "java.lang.NullPointerException: bos"),
        Satir(10.1, 100, 100, "AndroidRuntime", "\tat android.app.Activity.onCreate(Activity.java:80)"),
        Satir(10.1, 100, 100, "AndroidRuntime", "\tat androidx.fragment.app.Fragment.a(Fragment.java:5)"),
        Satir(10.2, 100, 100, "AndroidRuntime", "\tat com.ornek.app.Main.run(Main.java:10)"),
        Satir(10.2, 100, 100, "AndroidRuntime", "\tat com.ornek.app.App.start(App.java:5)"),
        Satir(20.0, 100, 100, "AndroidRuntime", "FATAL EXCEPTION: main"),
        Satir(20.0, 100, 100, "AndroidRuntime", "Process: com.ornek.app, PID: 1"),
        Satir(20.0, 100, 100, "AndroidRuntime", "java.lang.NullPointerException: bos"),
        Satir(20.1, 100, 100, "AndroidRuntime", "\tat com.ornek.app.Main.run(Main.java:99)"),
    ]
    assert karsilastir.benzersiz_cokmeler(kayit, "com.ornek.app") == {
        ("java.lang.NullPointerException", "com.ornek.app.Main.run"),
    }


def test_benzersiz_cokmeler_uses_innermost_caused_by_exception_and_frame(karsilastir: ModuleType) -> None:
    Satir = karsilastir.Satir
    kayit = [
        Satir(10.0, 100, 100, "AndroidRuntime", "FATAL EXCEPTION: main"),
        Satir(10.0, 100, 100, "AndroidRuntime", "Process: com.ornek.app, PID: 1"),
        Satir(10.0, 100, 100, "AndroidRuntime", "java.lang.RuntimeException: dis"),
        Satir(10.1, 100, 100, "AndroidRuntime", "\tat com.ornek.app.Dis.yap(Dis.java:10)"),
        Satir(10.2, 100, 100, "AndroidRuntime", "Caused by: java.lang.IllegalStateException: ic"),
        Satir(10.2, 100, 100, "AndroidRuntime", "\tat java.util.Objects.requireNonNull(Objects.java:20)"),
        Satir(10.3, 100, 100, "AndroidRuntime", "\tat com.ornek.app.Ic.denetle(Ic.java:30)"),
    ]
    assert karsilastir.benzersiz_cokmeler(kayit, "com.ornek.app") == {
        ("java.lang.IllegalStateException", "com.ornek.app.Ic.denetle"),
    }


def test_benzersiz_cokmeler_filters_other_packages_and_counts_service_and_acra(
    karsilastir: ModuleType,
) -> None:
    Satir = karsilastir.Satir
    kayit = [
        Satir(10.0, 200, 200, "AndroidRuntime", "FATAL EXCEPTION: main"),
        Satir(10.0, 200, 200, "AndroidRuntime", "Process: com.android.launcher3, PID: 200"),
        Satir(10.0, 200, 200, "AndroidRuntime", "java.lang.NullPointerException: baslatici"),
        Satir(10.1, 200, 200, "AndroidRuntime", "\tat com.ornek.baska.Launcher.a(Launcher.java:1)"),
        Satir(20.0, 300, 300, "AndroidRuntime", "FATAL EXCEPTION: bg"),
        Satir(20.0, 300, 300, "AndroidRuntime", "Process: com.ornek.app:servis, PID: 300"),
        Satir(20.0, 300, 300, "AndroidRuntime", "java.lang.IllegalArgumentException: servis"),
        Satir(20.1, 300, 300, "AndroidRuntime", "\tat com.ornek.app.Servis.calis(Servis.java:12)"),
        Satir(30.0, 400, 401, "ACRA", "ACRA caught a RuntimeException for com.ornek.app"),
        Satir(30.1, 400, 401, "ACRA", "java.lang.RuntimeException: acra"),
        Satir(30.2, 400, 401, "ACRA", "\tat com.ornek.app.Ekran.tikla(Ekran.java:22)"),
        Satir(40.0, 500, 501, "ACRA", "ACRA caught a RuntimeException for com.baska.app"),
        Satir(40.1, 500, 501, "ACRA", "java.lang.RuntimeException: baska acra"),
        Satir(40.2, 500, 501, "ACRA", "\tat com.baska.app.Ekran.tikla(Ekran.java:33)"),
    ]
    assert karsilastir.benzersiz_cokmeler(kayit, "com.ornek.app") == {
        ("java.lang.IllegalArgumentException", "com.ornek.app.Servis.calis"),
        ("java.lang.RuntimeException", "com.ornek.app.Ekran.tikla"),
    }


@pytest.mark.parametrize("kural", ["STAB-001", "CMP-002"])
def test_raporda_matches_split_across_finding_and_stacktrace(
    karsilastir: ModuleType, tmp_path: Path, kural: str
) -> None:
    rapor = _yaz_rapor(
        tmp_path / kural / "report.json",
        [
            {
                "rule_id": kural,
                "title": "Cokme",
                "description": "NullPointerException: patladi",
                "evidence": [{"kind": "stacktrace", "path": "evidence/stacks/x.txt"}],
            }
        ],
        {"evidence/stacks/x.txt": "at com.ornek.app.Ekran.ac(Ekran.java:10)\n"},
    )
    assert karsilastir.raporda(rapor, ["NullPointerException: patladi", "com.ornek.app.Ekran.ac("]) is True


def test_raporda_rejects_other_rules_split_findings_and_missing_evidence(
    karsilastir: ModuleType, tmp_path: Path
) -> None:
    imza = ["parca1", "parca2"]

    baska_kural = _yaz_rapor(
        tmp_path / "baska" / "report.json",
        [{"rule_id": "NET-001", "title": "parca1", "description": "parca2", "evidence": []}],
    )
    assert karsilastir.raporda(baska_kural, imza) is False

    ayri_bulgular = _yaz_rapor(
        tmp_path / "ayri" / "report.json",
        [
            {"rule_id": "STAB-001", "title": "parca1", "description": "", "evidence": []},
            {"rule_id": "CMP-001", "title": "parca2", "description": "", "evidence": []},
        ],
    )
    assert karsilastir.raporda(ayri_bulgular, imza) is False

    eksik_kanit = _yaz_rapor(
        tmp_path / "eksik" / "report.json",
        [
            {
                "rule_id": "STAB-001",
                "title": "parca1",
                "description": "",
                "evidence": [{"kind": "stacktrace", "path": "evidence/stacks/yok.txt"}],
            }
        ],
    )
    assert karsilastir.raporda(eksik_kanit, imza) is False


def test_oku_and_tablo_aggregate_runs_and_summary_tables(karsilastir: ModuleType, tmp_path: Path) -> None:
    liste: dict[str, Any] = {
        "a": {
            "paket": "com.ornek.a",
            "hatalar": {
                "101": {"imza": ["NullPointerException: patladi", "com.ornek.a.Ekran.ac("]},
                "102": {"imza": ["IllegalStateException: kilit", "com.ornek.a.Depo.yaz("]},
            },
        },
        "b": {
            "paket": "com.ornek.b",
            "hatalar": {
                "201": {"imza": ["IndexOutOfBoundsException: bos", "com.ornek.b.Liste.al("]},
            },
        },
    }
    t0 = 1767220000.0
    hata_101 = ("java.lang.NullPointerException: patladi", "com.ornek.a.Ekran.ac(Ekran.java:10)")
    hata_101_baska_satir = ("java.lang.NullPointerException: patladi", "com.ornek.a.Ekran.ac(Ekran.java:99)")
    ek_cokme = ("java.lang.ArithmeticException: sifir", "com.ornek.a.Hesap.bol(Hesap.java:5)")
    monkey_cokme = ("java.lang.SecurityException: izin", "com.ornek.a.Izin.sor(Izin.java:8)")
    hata_201 = ("java.lang.IndexOutOfBoundsException: bos", "com.ornek.b.Liste.al(Liste.java:3)")
    normal = [_satir(t0 + 5.0, 900, 900, "I", "Bilgi", "sorun yok")]

    _yaz_kosu(
        tmp_path / "themis-a-aegis-1" / "a-aegis-1",
        t0,
        _cokme_satirlari(t0 + 120.0, 100, "com.ornek.a", *hata_101)
        + _cokme_satirlari(t0 + 150.0, 101, "com.ornek.a", *ek_cokme),
        rapor_bulgulari=[
            {
                "rule_id": "STAB-001",
                "title": "Hata 101",
                "description": "NullPointerException: patladi",
                "evidence": [{"kind": "stacktrace", "path": "evidence/stacks/x.txt"}],
            }
        ],
        kanitlar={"evidence/stacks/x.txt": "at com.ornek.a.Ekran.ac(Ekran.java:10)\n"},
    )
    _yaz_kosu(
        tmp_path / "themis-a-aegis-2" / "a-aegis-2",
        t0,
        _cokme_satirlari(t0 + 360.0, 102, "com.ornek.a", *hata_101_baska_satir),
    )
    _yaz_kosu(
        tmp_path / "themis-a-aegis-3" / "a-aegis-3",
        t0,
        _cokme_satirlari(t0 - 10.0, 103, "com.ornek.a", *hata_101) + normal,
    )
    _yaz_kosu(tmp_path / "themis-a-aegis-4" / "a-aegis-4", t0, None)

    _yaz_kosu(
        tmp_path / "themis-a-monkey-1" / "a-monkey-1",
        t0,
        _cokme_satirlari(t0 + 60.0, 200, "com.ornek.a", *monkey_cokme),
    )
    _yaz_kosu(tmp_path / "themis-a-monkey-2" / "a-monkey-2", t0, normal)
    _yaz_kosu(tmp_path / "themis-a-monkey-3" / "a-monkey-3", t0, normal)
    _yaz_kosu(tmp_path / "themis-a-monkey-4" / "a-monkey-4", t0, None)

    _yaz_kosu(
        tmp_path / "themis-a-betik-101" / "a-betik-101",
        t0,
        _cokme_satirlari(t0 + 15.0, 300, "com.ornek.a", *hata_101),
    )
    _yaz_kosu(tmp_path / "themis-a-betik-102" / "a-betik-102", t0, normal)

    _yaz_kosu(
        tmp_path / "themis-b-aegis-1" / "b-aegis-1",
        t0,
        _cokme_satirlari(t0 + 60.0, 400, "com.ornek.b", *hata_201),
    )

    kosular = karsilastir.oku(tmp_path, liste)
    assert sum(1 for k in kosular if (k.uygulama, k.arac, k.ek) == ("a", "aegis", "1")) == 1
    onceki = next(k for k in kosular if (k.uygulama, k.arac, k.ek) == ("a", "aegis", "3"))
    assert onceki.gunluk is True
    assert onceki.bulunan == {}
    assert onceki.cokmeler == set()

    beklenen = "\n".join(
        [
            "| Hata | Uygulama | Android 11'de üretildi | AegisLocal | Rapora girdi | Monkey |",
            "|---|---|---|---|---|---|",
            "| #101 | a | evet | 2/3 (4 dk) | 1/3 | 0/3 |",
            "| #102 | a | hayır | 0/3 | 0/3 | 0/3 |",
            "| #201 | b | - | 1/1 (1 dk) | 0/1 | 0/0 |",
            "",
            "| Araç | En az bir tohumda bulunan | Bütün benzersiz çökmeler | Ölçülen koşu |",
            "|---|---|---|---|",
            "| aegis | 2/3 | 3 | 4 |",
            "| monkey | 0/3 | 1 | 3 |",
        ]
    )
    assert karsilastir.tablo(kosular, liste) == beklenen + "\n"


def test_main_returns_one_without_measured_runs(
    karsilastir: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    liste_yolu = tmp_path / "themis.yaml"
    liste_yolu.write_text(
        "uygulamalar:\n"
        "  a:\n"
        "    paket: com.ornek.a\n"
        "    hatalar:\n"
        '      "101":\n'
        "        imza: ['NullPointerException: patladi', 'com.ornek.a.Ekran.ac(']\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(karsilastir, "LISTE", liste_yolu)
    bos = tmp_path / "bos"
    _yaz_kosu(bos / "themis-a-aegis-1" / "a-aegis-1", 1767220000.0, None)
    assert karsilastir.main([str(bos)]) == 1


def test_main_returns_zero_and_writes_markdown_file(
    karsilastir: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    liste_yolu = tmp_path / "themis.yaml"
    liste_yolu.write_text(
        "uygulamalar:\n"
        "  a:\n"
        "    paket: com.ornek.a\n"
        "    hatalar:\n"
        '      "101":\n'
        "        imza: ['NullPointerException: patladi', 'com.ornek.a.Ekran.ac(']\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(karsilastir, "LISTE", liste_yolu)
    t0 = 1767220000.0
    dolu = tmp_path / "dolu"
    _yaz_kosu(
        dolu / "themis-a-aegis-1" / "a-aegis-1",
        t0,
        _cokme_satirlari(
            t0 + 60.0,
            100,
            "com.ornek.a",
            "java.lang.NullPointerException: patladi",
            "com.ornek.a.Ekran.ac(Ekran.java:10)",
        ),
    )
    md_yolu = tmp_path / "ozet.md"
    assert karsilastir.main([str(dolu), "--md", str(md_yolu)]) == 0
    assert md_yolu.is_file()
    yazilan = md_yolu.read_text(encoding="utf-8")
    assert "| #101 | a | - | 1/1 (1 dk) | 0/1 | 0/0 |" in yazilan
    assert "| aegis | 1/1 | 1 | 1 |" in yazilan
    assert capsys.readouterr().out.strip() == yazilan.strip()
