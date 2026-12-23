from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import sys
import zipfile
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import yaml

from aegis.core.config import RunConfig, load_config
from aegis.core.models import Bounds, ElementType, Locator, UIElement
from aegis.engine.strategies.candidates import ActionPolicy

REPO_KOK = Path(__file__).resolve().parents[3]
GERCEK_WIN = REPO_KOK / "scripts" / "ci" / "gercek_win"
LISTE_YOLU = GERCEK_WIN / "uygulamalar.yaml"
TUR_YAML = GERCEK_WIN / "tur.yaml"
TUR_AUMID_YAML = GERCEK_WIN / "tur-aumid.yaml"
WORKFLOW_YAML = REPO_KOK / ".github" / "workflows" / "win-gercek.yml"

GECERLI_TURLER = frozenset(
    {"win32", "winforms", "wpf", "winui", "electron", "qt", "javafx", "swing", "flutter", "avalonia"}
)
GECERLI_BICIMLER = frozenset({"zip", "7z_nsis"})


def _modul_yukle(ad: str, yol: Path) -> ModuleType:
    if ad in sys.modules:
        return sys.modules[ad]
    spec = importlib.util.spec_from_file_location(ad, yol)
    assert spec is not None
    assert spec.loader is not None
    modul = importlib.util.module_from_spec(spec)
    sys.modules[ad] = modul
    spec.loader.exec_module(modul)
    return modul


def _indir_modulu() -> ModuleType:
    return _modul_yukle("_aegis_test_gercek_win_indir", GERCEK_WIN / "indir.py")


def _ozet_modulu() -> ModuleType:
    return _modul_yukle("_aegis_test_gercek_win_ozet", GERCEK_WIN / "ozet.py")


def _zip_olustur(yol: Path, girdiler: dict[str, bytes]) -> str:
    with zipfile.ZipFile(yol, "w") as zf:
        for ad, icerik in girdiler.items():
            zf.writestr(ad, icerik)
    return hashlib.sha256(yol.read_bytes()).hexdigest()


def _oge(metin: str) -> UIElement:
    sinir = Bounds(x1=0, y1=0, x2=100, y2=40)
    return UIElement(
        element_id="e1",
        element_type=ElementType.BUTTON,
        text=metin,
        bounds=sinir,
        clickable=True,
        locator=Locator(
            text=metin,
            class_name="Button",
            structural_path="0/0",
            bounds=sinir,
        ),
    )


def test_uygulamalar_listesi_gecerli() -> None:
    veri = yaml.safe_load(LISTE_YOLU.read_text(encoding="utf-8"))
    assert isinstance(veri, dict)
    uygulamalar = veri.get("uygulamalar")
    assert isinstance(uygulamalar, dict)
    assert len(uygulamalar) >= 1

    for ad, kayit in uygulamalar.items():
        assert isinstance(kayit, dict), ad
        assert kayit.get("tur") in GECERLI_TURLER, ad
        makine = kayit.get("makine")
        assert isinstance(makine, str), ad
        assert makine.strip(), ad
        if "pencereler" in kayit:
            assert isinstance(kayit["pencereler"], list), ad
            assert all(isinstance(p, str) for p in kayit["pencereler"]), ad

        if "aumid" in kayit:
            aumid = kayit["aumid"]
            assert isinstance(aumid, str), ad
            assert "!" in aumid, ad
            assert "_" in aumid.split("!", 1)[0], ad
        else:
            adres = kayit.get("adres")
            sha = kayit.get("sha256")
            bicim = kayit.get("bicim")
            exe = kayit.get("exe")
            assert isinstance(adres, str), ad
            assert adres.startswith("https://"), ad
            assert isinstance(sha, str), ad
            assert re.fullmatch(r"[0-9a-f]{64}", sha), ad
            assert bicim in GECERLI_BICIMLER, ad
            assert isinstance(exe, str), ad
            assert exe.lower().endswith(".exe"), ad


def test_indir_zip_ac_ve_alt_klasorde_exe_bul(tmp_path: Path) -> None:
    mod = _indir_modulu()
    kaynak_zip = tmp_path / "kaynak.zip"
    sha = _zip_olustur(
        kaynak_zip,
        {
            "paket/README.txt": b"merhaba",
            "paket/bin/OrnekUyg.exe": b"MZ-sahte",
        },
    )
    liste = tmp_path / "uygulamalar.yaml"
    liste.write_text(
        yaml.safe_dump(
            {
                "uygulamalar": {
                    "ornek": {
                        "tur": "win32",
                        "adres": "https://example.invalid/ornek.zip",
                        "sha256": sha,
                        "bicim": "zip",
                        "exe": "ornekuyg.exe",
                        "makine": "windows-2025",
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    def sahte_indir(adres: str, hedef: Path) -> None:
        assert adres == "https://example.invalid/ornek.zip"
        hedef.parent.mkdir(parents=True, exist_ok=True)
        hedef.write_bytes(kaynak_zip.read_bytes())

    sonuc = mod.indir("ornek", tmp_path / "cikti", liste_yolu=liste, indirici=sahte_indir)
    assert sonuc.klasor == (tmp_path / "cikti" / "ornek-acilan" / "paket" / "bin").resolve()
    assert sonuc.exe == "OrnekUyg.exe"
    assert sonuc.aumid == ""


@pytest.mark.parametrize(
    "kotu_girdi",
    [
        "../kacis.txt",
        "alt/../../kacis.txt",
        "/mutlak.txt",
        "..\\ters.txt",
        "C:\\kacis.txt",
    ],
)
def test_indir_zip_yol_gecisi_reddedilir(tmp_path: Path, kotu_girdi: str) -> None:
    mod = _indir_modulu()
    zip_yolu = tmp_path / "kotu.zip"
    _zip_olustur(zip_yolu, {kotu_girdi: b"zararli"})
    hedef = tmp_path / "acilan"
    with pytest.raises(ValueError, match=r"yol geçişi|dışına"):
        mod.zip_ac(zip_yolu, hedef)
    assert not (tmp_path / "kacis.txt").exists()


def test_indir_sha256_tutmazsa_siler_ve_hata(tmp_path: Path) -> None:
    mod = _indir_modulu()
    liste = tmp_path / "uygulamalar.yaml"
    liste.write_text(
        yaml.safe_dump(
            {
                "uygulamalar": {
                    "bozuk": {
                        "tur": "win32",
                        "adres": "https://example.invalid/bozuk.zip",
                        "sha256": "0" * 64,
                        "bicim": "zip",
                        "exe": "bozuk.exe",
                        "makine": "windows-2025",
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    indirilen_yol: list[Path] = []

    def sahte_indir(_adres: str, hedef: Path) -> None:
        hedef.parent.mkdir(parents=True, exist_ok=True)
        hedef.write_bytes(b"yanlis-icerik")
        indirilen_yol.append(hedef)

    with pytest.raises(SystemExit, match="SHA-256"):
        mod.indir("bozuk", tmp_path / "cikti", liste_yolu=liste, indirici=sahte_indir)
    assert len(indirilen_yol) == 1
    assert not indirilen_yol[0].exists()


def test_indir_msix_bagimliliklariyla_kurulur(tmp_path: Path) -> None:
    mod = _indir_modulu()
    ozet = hashlib.sha256(b"paket").hexdigest()
    kayit = {
        "aumid": "Files_x!App",
        "adres": "https://example.invalid/a.msixbundle",
        "sha256": ozet,
        "bagimliliklar": [{"adres": "https://example.invalid/b.msix", "sha256": ozet}],
    }
    liste = tmp_path / "liste.yaml"
    liste.write_text(yaml.safe_dump({"uygulamalar": {"files": kayit}}), encoding="utf-8")
    kurulan: list[tuple[str, list[str]]] = []
    sonuc = mod.indir(
        "files",
        tmp_path,
        liste_yolu=liste,
        indirici=lambda _adres, hedef: hedef.write_bytes(b"paket"),
        appx_bul=lambda _aumid: tmp_path,
        appx_kur=lambda paket, ekler: kurulan.append((paket.name, [e.name for e in ekler])),
    )
    assert kurulan == [("a.msixbundle", ["b.msix"])]
    assert (sonuc.klasor, sonuc.aumid) == (tmp_path, "Files_x!App")


def test_indir_exe_bulunamazsa_ilk_uc_duzeyi_yazdirir(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    mod = _indir_modulu()
    kok = tmp_path / "agac"
    (kok / "d1" / "d2" / "d3" / "d4").mkdir(parents=True)
    (kok / "d1" / "d2" / "d3" / "d4" / "derin.txt").write_text("x", encoding="utf-8")
    (kok / "d1" / "baska.txt").write_text("y", encoding="utf-8")

    with pytest.raises(SystemExit, match="exe bulunamadı"):
        mod.exe_bul(kok, "olmayan.exe")

    stderr = capsys.readouterr().err
    assert "d1/" in stderr
    assert "baska.txt" in stderr
    assert "d3/" in stderr
    assert "derin.txt" not in stderr


def test_indir_aumid_ve_7z_nsis(tmp_path: Path) -> None:
    mod = _indir_modulu()
    assert mod.aumid_paket_adi("Microsoft.WindowsCalculator_8wekyb3d8bbwe!App") == (
        "Microsoft.WindowsCalculator"
    )

    liste = tmp_path / "uygulamalar.yaml"
    liste.write_text(
        yaml.safe_dump(
            {
                "uygulamalar": {
                    "hesap": {
                        "tur": "winui",
                        "aumid": "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App",
                        "makine": "windows-11-arm",
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    sahte_konum = tmp_path / "CalcInstall"
    sahte_konum.mkdir()
    sonuc = mod.indir(
        "hesap",
        tmp_path / "cikti",
        liste_yolu=liste,
        appx_bul=lambda _aumid: sahte_konum,
    )
    assert sonuc.klasor == sahte_konum
    assert sonuc.exe == ""
    assert sonuc.aumid == "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"

    # 7z_nsis iki aşamalı açma ($PLUGINSDIR/app-64.7z seçilir)
    cagrilar: list[tuple[str, str]] = []

    def sahte_7z(_arac: str, arsiv: Path, cikis: Path) -> None:
        cagrilar.append((arsiv.name, cikis.name))
        cikis.mkdir(parents=True, exist_ok=True)
        if arsiv.name == "JoplinPortable.exe":
            plugins = cikis / "$PLUGINSDIR"
            plugins.mkdir()
            (plugins / "app-32.7z").write_bytes(b"32")
            (plugins / "app-64.7z").write_bytes(b"64")
        elif arsiv.name == "app-64.7z":
            (cikis / "Joplin.exe").write_bytes(b"MZ")

    arsiv = tmp_path / "JoplinPortable.exe"
    arsiv.write_bytes(b"nsis")
    kok = mod.nsis_ac(arsiv, tmp_path / "nsis_out", calistir=sahte_7z, yedi_zip="7z")
    assert cagrilar == [("JoplinPortable.exe", "_nsis"), ("app-64.7z", "app")]
    klasor, exe = mod.exe_bul(kok, "Joplin.exe")
    assert klasor == kok
    assert exe == "Joplin.exe"


def _sahte_kosu_yaz(
    kok: Path,
    uygulama: str,
    *,
    cikis_kodu: int | str = 0,
    rapor: dict[str, Any] | None = None,
    olaylar: list[dict[str, Any]] | None = None,
) -> None:
    dizin = kok / f"gercek-win-{uygulama}" / uygulama
    dizin.mkdir(parents=True, exist_ok=True)
    (dizin / "cikis_kodu").write_text(str(cikis_kodu), encoding="utf-8")
    kosu_dizini = dizin / "20261220_000000_test"
    kosu_dizini.mkdir(parents=True, exist_ok=True)
    if rapor is not None:
        (kosu_dizini / "report.json").write_text(json.dumps(rapor), encoding="utf-8")
    if olaylar is not None:
        satirlar = "\n".join(json.dumps(o) for o in olaylar) + "\n"
        (kosu_dizini / "events.jsonl").write_text(satirlar, encoding="utf-8")


def test_ozet_iki_sahte_rapor_satir_agac_kapsam_ve_cikis_kodu(tmp_path: Path) -> None:
    mod = _ozet_modulu()
    liste = tmp_path / "uygulamalar.yaml"
    liste.write_text(
        yaml.safe_dump(
            {
                "uygulamalar": {
                    "iyi-uyg": {
                        "tur": "win32",
                        "makine": "windows-2025",
                        "pencereler": ["Ana", "Ayarlar", "Hakkinda"],
                    },
                    "electron-uyg": {
                        "tur": "electron",
                        "makine": "windows-2025",
                        "pencereler": [],
                    },
                }
            }
        ),
        encoding="utf-8",
    )

    indirilen = tmp_path / "indirilen"
    _sahte_kosu_yaz(
        indirilen,
        "iyi-uyg",
        cikis_kodu=0,
        rapor={
            "run": {"reason": "budget_exhausted", "duration_s": 600.0},
            "summary": {"actions": 120, "findings_by_severity": {"high": 1}},
            "findings": [
                {
                    "rule_id": "STAB-CRASH-001",
                    "severity": "high",
                    "title": "GIZLI_BASLIK_YAZILMAMALI",
                    "description": "GIZLI_ACIKLAMA_YAZILMAMALI",
                    "evidence": [{"detail": "GIZLI_KANIT_YAZILMAMALI"}],
                }
            ],
            "limitations": ["Ağ yakalama kapalıydı."],
        },
        olaylar=[
            {
                "kind": "screen_observed",
                "data": {
                    "screen_hash": "h1",
                    "window_name": "Ana",
                    "is_target_app": True,
                    "tree_available": True,
                    "actionable_count": 10,
                    "named_actionable_count": 8,
                },
            },
            {
                "kind": "screen_observed",
                "data": {
                    "screen_hash": "h2",
                    "window_name": "Ayarlar",
                    "is_target_app": True,
                    "tree_available": True,
                    "actionable_count": 20,
                    "named_actionable_count": 12,
                },
            },
            {
                "kind": "screen_observed",
                "data": {
                    "screen_hash": "yabanci",
                    "window_name": "Explorer",
                    "is_target_app": False,
                    "tree_available": True,
                    "actionable_count": 99,
                    "named_actionable_count": 99,
                },
            },
        ],
    )
    _sahte_kosu_yaz(
        indirilen,
        "electron-uyg",
        cikis_kodu=0,
        rapor={
            "run": {"reason": "budget_exhausted", "duration_s": 300.0},
            "summary": {"actions": 45, "findings_by_severity": {}},
            "findings": [],
            "limitations": [],
        },
        olaylar=[
            {
                "kind": "technical",
                "data": {"name": "chromium_accessibility"},
            },
            {
                "kind": "screen_observed",
                "data": {
                    "screen_hash": "e1",
                    "window_name": "Joplin",
                    "is_target_app": True,
                    "tree_available": False,
                },
            },
        ],
    )

    md_yolu = tmp_path / "ozet.md"
    kod = mod.main([str(indirilen), "--liste", str(liste), "--md", str(md_yolu)])
    assert kod == 0

    metin = md_yolu.read_text(encoding="utf-8")
    assert "| iyi-uyg | win32 | evet | 0 | budget_exhausted | 600 sn | 120 | 12.0 |" in metin
    assert "2 (Ana, Ayarlar)" in metin
    assert "%67 (2/3)" in metin
    assert "| 2 | 0 | 15 | %67 | H1 | - |" in metin
    assert "| electron-uyg | electron | evet | 0 | budget_exhausted | 300 sn | 45 | 9.0 |" in metin
    assert "| 1 | 1 | - | - | - | erişilebilirlik bayrağıyla yeniden başlatıldı |" in metin
    assert "| iyi-uyg | win32 | `STAB-CRASH-001` | high | 1 |" in metin
    assert "GIZLI_BASLIK_YAZILMAMALI" not in metin
    assert "GIZLI_ACIKLAMA_YAZILMAMALI" not in metin
    assert "GIZLI_KANIT_YAZILMAMALI" not in metin
    assert "Explorer" not in metin


def test_ozet_kapsam_dusuk_veya_motor_hatasi_cikis_kodu_1(tmp_path: Path) -> None:
    mod = _ozet_modulu()
    liste = tmp_path / "uygulamalar.yaml"
    liste.write_text(
        yaml.safe_dump(
            {
                "uygulamalar": {
                    "iyi-uyg": {
                        "tur": "wpf",
                        "makine": "windows-2025",
                        "pencereler": ["Ana", "Ayarlar", "Hakkinda"],
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    # Kapsam 1/3 (%33 < %60) → çıkış kodu 1
    dusuk = tmp_path / "dusuk"
    _sahte_kosu_yaz(
        dusuk,
        "iyi-uyg",
        cikis_kodu=0,
        rapor={"run": {"reason": "budget_exhausted", "duration_s": 60.0}, "summary": {"actions": 10}},
        olaylar=[
            {
                "kind": "screen_observed",
                "data": {"screen_hash": "h1", "window_name": "Ana", "is_target_app": True},
            }
        ],
    )
    assert mod.main([str(dusuk), "--liste", str(liste)]) == 1

    # Motor hatası (çıkış kodu 2) → çıkış kodu 1
    hatali = tmp_path / "hatali"
    _sahte_kosu_yaz(
        hatali,
        "iyi-uyg",
        cikis_kodu=2,
        rapor={"run": {"reason": "error", "duration_s": 10.0}, "summary": {"actions": 0}},
        olaylar=[
            {
                "kind": "screen_observed",
                "data": {"screen_hash": "h1", "window_name": "Ana", "is_target_app": True},
            },
            {
                "kind": "screen_observed",
                "data": {"screen_hash": "h2", "window_name": "Ayarlar", "is_target_app": True},
            },
        ],
    )
    assert mod.main([str(hatali), "--liste", str(liste)]) == 1


def test_ozet_asili_kosu_notlu_ve_saglamlik_hatasi(tmp_path: Path) -> None:
    mod = _ozet_modulu()
    liste = tmp_path / "uygulamalar.yaml"
    liste.write_text(
        yaml.safe_dump({"uygulamalar": {"asili-uyg": {"tur": "flutter", "makine": "windows-2025"}}}),
        encoding="utf-8",
    )
    kok = tmp_path / "kosu"
    _sahte_kosu_yaz(kok, "asili-uyg", cikis_kodu="zaman_asimi")

    kosular = mod.oku(kok, liste_yolu=liste)
    assert [(k.uygulama, k.cikis_kodu, k.asili) for k in kosular] == [("asili-uyg", -1, True)]
    metin, gecti = mod.markdown(kosular, liste_yolu=liste)
    assert mod.ASILI_NOTU in metin
    assert not gecti


def test_ozet_tekrar_kosulari_ayri_satir_ve_biri_asiliysa_saglam_degil(tmp_path: Path) -> None:
    mod = _ozet_modulu()
    liste = tmp_path / "uygulamalar.yaml"
    liste.write_text(
        yaml.safe_dump({"uygulamalar": {"tekrar-uyg": {"tur": "flutter", "makine": "windows-2025"}}}),
        encoding="utf-8",
    )
    rapor = {"run": {"reason": "budget_exhausted", "duration_s": 600.0}, "summary": {"actions": 5}}
    kok = tmp_path / "kosu"
    for i, kod in ((1, 0), (2, "zaman_asimi"), (3, 0)):
        dizin = kok / f"gercek-win-tekrar-uyg-{i}"
        _sahte_kosu_yaz(dizin, "tekrar-uyg", cikis_kodu=kod, rapor=rapor if kod == 0 else None)
        # Koşu çıktısının içindeki aynı adlı klasör (uygulama kopyası) ayrı koşu sayılmaz.
        (dizin / "gercek-win-tekrar-uyg" / "tekrar-uyg" / "work" / "tekrar-uyg").mkdir(parents=True)

    kosular = mod.oku(kok, liste_yolu=liste)
    assert [k.uygulama for k in kosular] == ["tekrar-uyg", "tekrar-uyg #2", "tekrar-uyg #3"]
    assert [k.asili for k in kosular] == [False, True, False]
    satirlar, gecti = mod.degerlendir(kosular, liste_yolu=liste)
    assert not gecti
    assert "0/1 uygulama" in satirlar[0]
    assert "tekrar-uyg #2" in satirlar[0]


def test_tur_yaml_run_config_uyumlu() -> None:
    tur_veri = yaml.safe_load(TUR_YAML.read_text(encoding="utf-8"))
    cfg = RunConfig.model_validate(tur_veri)
    birlesik = load_config(config_file=TUR_YAML, env={})
    assert cfg.static.depth == "full"
    assert birlesik.platform.windows.launch == "exe"
    assert birlesik.run.phase_ratios["fuzz"] > 0

    aumid_veri = yaml.safe_load(TUR_AUMID_YAML.read_text(encoding="utf-8"))
    aumid_cfg = RunConfig.model_validate(aumid_veri)
    assert aumid_cfg.platform.windows.launch == "aumid"
    assert load_config(config_file=TUR_AUMID_YAML, env={}).platform.windows.launch == "aumid"

    politika = ActionPolicy.from_config(cfg.explore)
    for kacinilan in (
        "Upload",
        "Yükle",
        "Update",
        "Güncelle",
        "Güncelleme",
        "Check for Updates",
        "Donate",
        "Bağış",
        "BAĞIŞ",
        "Sponsor",
        "Sign in",
        "Log in",
        "Oturum aç",
        "Giriş yap",
        "GİRİŞ YAP",
        "Sync",
        "Eşitle",
        "EŞİTLE",
        "Feedback",
        "Geri bildirim",
        "GERİ BİLDİRİM",
        "Report a bug",
        "Telemetry",
    ):
        assert politika.classify(_oge(kacinilan)) == "avoid", kacinilan

    for serbest in ("Send", "Gönder", "Submit", "OK", "Kaydet"):
        assert politika.classify(_oge(serbest)) == "ok", serbest


def test_win_gercek_workflow_gecerli_yaml() -> None:
    veri = yaml.safe_load(WORKFLOW_YAML.read_text(encoding="utf-8"))
    assert isinstance(veri, dict)
    tetikleyiciler = veri["on"] if "on" in veri else veri[True]
    # Düzenli CI'a girmez: yalnız elle ya da PR'a `gercek-tur` etiketi eklenince.
    assert set(tetikleyiciler) == {"workflow_dispatch", "pull_request"}
    assert tetikleyiciler["pull_request"] == {"types": ["labeled"]}
    assert "gercek-tur" in veri["jobs"]["liste"]["if"]
    assert "uygulama" in tetikleyiciler["workflow_dispatch"]["inputs"]
    assert veri["permissions"] == {"contents": "read"}
    isler = veri["jobs"]
    assert set(isler) == {"liste", "gercek", "ozet"}
    assert isler["gercek"]["timeout-minutes"] == 45
    assert isler["gercek"]["strategy"]["fail-fast"] is False
    assert isler["ozet"]["needs"] == "gercek"


def test_ozet_kismen_turde_dusuk_kapsam_bilgidir_turu_dusurmez(tmp_path: Path) -> None:
    """(W10) Ölçüt yalnız "İyi" türleri bağlar; "Kısmen" WinForms turu kırmızı yapıyordu."""
    mod = _ozet_modulu()
    olay = {"screen_hash": "h1", "window_name": "Ana", "is_target_app": True}
    rapor = {"run": {"reason": "budget_exhausted", "duration_s": 60.0}, "summary": {"actions": 10}}
    _sahte_kosu_yaz(
        tmp_path / "kosu", "uyg", rapor=rapor, olaylar=[{"kind": "screen_observed", "data": olay}]
    )
    md = tmp_path / "ozet.md"
    for tur, beklenen in (("winforms", 0), ("win32", 1), ("wpf", 1), ("winui", 1)):
        kayit = {"tur": tur, "makine": "windows-2025", "pencereler": ["Ana", "Ayarlar", "Hakkinda"]}
        liste = tmp_path / f"{tur}.yaml"
        liste.write_text(yaml.safe_dump({"uygulamalar": {"uyg": kayit}}), encoding="utf-8")
        assert mod.main([str(tmp_path / "kosu"), "--liste", str(liste), "--md", str(md)]) == beklenen
        assert f"uyg ({tur}, %33" in md.read_text(encoding="utf-8")  # oran her durumda görünür


def test_ozet_tarayici_hedef_sayilirsa_kaldi(tmp_path: Path) -> None:
    """(W9) İlk turda uygulamanın açtığı Edge hedef sayılmıştı; özet bunu yakalamalı."""
    mod = _ozet_modulu()
    liste = tmp_path / "uygulamalar.yaml"
    liste.write_text(
        yaml.safe_dump({"uygulamalar": {"uyg": {"tur": "winforms", "makine": "windows-2025"}}}),
        encoding="utf-8",
    )
    rapor = {"run": {"reason": "budget_exhausted", "duration_s": 60.0}, "summary": {"actions": 10}}

    def ekran(surec: str) -> dict[str, Any]:
        veri = {"screen_hash": surec, "window_name": surec, "is_target_app": True, "foreground_app": surec}
        return {"kind": "screen_observed", "data": veri}

    temiz = tmp_path / "temiz"
    _sahte_kosu_yaz(temiz, "uyg", rapor=rapor, olaylar=[ekran("Uyg.exe")])
    assert mod.main([str(temiz), "--liste", str(liste)]) == 0
    kirli = tmp_path / "kirli"
    _sahte_kosu_yaz(kirli, "uyg", rapor=rapor, olaylar=[ekran("Uyg.exe"), ekran("msedge.exe")])
    assert mod.main([str(kirli), "--liste", str(liste)]) == 1


def test_ozet_beklenmeyen_surec_hedef_sayilirsa_kaldi(tmp_path: Path) -> None:
    """(W9b) Joplin'in açtığı Paint hedef sayılmıştı; tarayıcı listesinde olmadığı için denetim geçiyordu."""
    mod = _ozet_modulu()
    liste = tmp_path / "uygulamalar.yaml"
    kayit = {"tur": "electron", "makine": "windows-2025", "exe": "Uyg.exe", "surecler": ["yardimci.exe"]}
    liste.write_text(yaml.safe_dump({"uygulamalar": {"uyg": kayit}}), encoding="utf-8")
    rapor = {"run": {"reason": "budget_exhausted", "duration_s": 60.0}, "summary": {"actions": 10}}

    def ekran(surec: str) -> dict[str, Any]:
        veri = {"screen_hash": surec, "window_name": surec, "is_target_app": True, "foreground_app": surec}
        return {"kind": "screen_observed", "data": veri}

    for ad, surecler, beklenen in (
        ("temiz", ["UYG.exe", "Yardimci.exe"], 0),
        ("kirli", ["Uyg.exe", "mspaint.exe"], 1),
    ):
        _sahte_kosu_yaz(tmp_path / ad, "uyg", rapor=rapor, olaylar=[ekran(s) for s in surecler])
        assert mod.main([str(tmp_path / ad), "--liste", str(liste)]) == beklenen


def test_ozet_pencere_kaliplari() -> None:
    """(W9) Referans pencere listesinde `*` kalıbı: başlığı değişen pencereler (Notepad++ dosya adı)."""
    mod = _ozet_modulu()
    assert mod._pencere_eslesir("* - notepad++*", "new 1 - notepad++ [administrator]")
    assert mod._pencere_eslesir("preferences", "preferences")
    assert not mod._pencere_eslesir("preferences", "preferences 2")
    assert not mod._pencere_eslesir("* - notepad++*", "find")
