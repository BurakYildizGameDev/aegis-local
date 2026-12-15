"""scripts/check_platform_neutral.py birim testleri (W2)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parents[2]


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "check_platform_neutral", REPO / "scripts" / "check_platform_neutral.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _write(base: Path, rel: str, text: str) -> Path:
    target = base / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return target


def _write_config(tmp_path: Path, body: str) -> Path:
    return _write(tmp_path, "rules.yaml", body)


def test_detects_code_string_and_fstring_but_skips_comments_and_docstrings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    mod = _load_script()
    cfg = _write_config(
        tmp_path,
        """
scopes:
  - engine
forbidden:
  - pattern: '\\badb\\b'
    why: android aracı yasak
  - pattern: '\\bandroid\\.permission\\.'
    why: android izni yasak
exempt: []
allow: []
""".lstrip(),
    )
    _write(
        tmp_path,
        "src/aegis/engine/sample.py",
        '''"""Modül docstring: adb ve android.permission.READ."""

class Demo:
    """Sınıf docstring: adb."""

    def işlev(self): """Türkçe tek satır docstring: adb."""

    async def run(self, x: str) -> str:
        """Çok satırlı docstring:
        adb burada geçer.
        """
        # Yorumda adb ve android.permission.CAMERA yok sayılmalı.
        a = adb  # satır sonu yorumda adb
        b = "adb komutu"
        c = f"çalıştır: {x} adb"
        d = android.permission.CAMERA
        return f"{a}{b}{c}{d}"
''',
    )
    code = mod.main(["--root", str(tmp_path), "--config", str(cfg), "--json"])
    assert code == 1
    findings = json.loads(capsys.readouterr().out)
    assert len(findings) == 4
    assert [f["line"] for f in findings] == [13, 14, 15, 16]
    assert [f["match"] for f in findings] == ["adb", "adb", "adb", "android.permission."]
    assert all(f["path"] == "engine/sample.py" for f in findings)


def test_fstring_as_first_statement_is_not_treated_as_docstring(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    mod = _load_script()
    cfg = _write_config(
        tmp_path,
        """
scopes:
  - engine
forbidden:
  - pattern: '\\badb\\b'
    why: yasak
""".lstrip(),
    )
    _write(
        tmp_path,
        "src/aegis/engine/fstr.py",
        'def f(x: str) -> None:\n    f"adb {x}"\n',
    )
    code = mod.main(["--root", str(tmp_path), "--config", str(cfg), "--json"])
    assert code == 1
    findings = json.loads(capsys.readouterr().out)
    assert len(findings) == 1
    assert findings[0]["line"] == 2
    assert findings[0]["match"] == "adb"


def test_multiple_matches_on_same_line_reported_separately(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    mod = _load_script()
    cfg = _write_config(
        tmp_path,
        """
scopes:
  - engine
forbidden:
  - pattern: '\\badb\\b'
    why: yasak
""".lstrip(),
    )
    _write(tmp_path, "src/aegis/engine/multi.py", 'pair = ("adb", "adb")\n')
    code = mod.main(["--root", str(tmp_path), "--config", str(cfg), "--json"])
    assert code == 1
    findings = json.loads(capsys.readouterr().out)
    assert len(findings) == 2
    assert findings[0]["line"] == 1
    assert findings[1]["line"] == 1
    assert findings[0]["col"] < findings[1]["col"]


def test_flags_i_is_case_insensitive_and_default_is_case_sensitive(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    mod = _load_script()
    cfg = _write_config(
        tmp_path,
        """
scopes:
  - engine
forbidden:
  - pattern: '\\badb\\b'
    flags: i
    why: duyarsız
  - pattern: '\\bActivity\\b'
    why: duyarlı
""".lstrip(),
    )
    _write(
        tmp_path,
        "src/aegis/engine/casing.py",
        'a = "ADB"\nb = "activity"\nc = "Activity"\n',
    )
    code = mod.main(["--root", str(tmp_path), "--config", str(cfg), "--json"])
    assert code == 1
    findings = json.loads(capsys.readouterr().out)
    assert [(f["line"], f["match"]) for f in findings] == [(1, "ADB"), (3, "Activity")]


def test_scopes_and_exempt_exclude_files(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    mod = _load_script()
    cfg = _write_config(
        tmp_path,
        """
scopes:
  - engine
forbidden:
  - pattern: '\\badb\\b'
    why: yasak
exempt:
  - path: engine/exact_skip.py
    why: geçici muafiyet
  - path: engine/legacy_*.py
    why: eski uyumluluk katmanı
""".lstrip(),
    )
    _write(tmp_path, "src/aegis/drivers/android.py", 'x = "adb"\n')
    _write(tmp_path, "src/aegis/engine/exact_skip.py", 'x = "adb"\n')
    _write(tmp_path, "src/aegis/engine/legacy_helper.py", 'x = "adb"\n')
    _write(tmp_path, "src/aegis/engine/clean.py", 'x = "device"\n')

    code = mod.main(["--root", str(tmp_path), "--config", str(cfg)])
    assert code == 0
    assert "0 bulgu" in capsys.readouterr().out


def test_allow_only_permits_matching_file_and_pattern(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    mod = _load_script()
    cfg = _write_config(
        tmp_path,
        """
scopes:
  - engine
forbidden:
  - pattern: '\\badb\\b'
    why: adb yasak
  - pattern: '\\blogcat\\b'
    why: logcat yasak
allow:
  - path: engine/runner.py
    pattern: '\\badb\\b'
    why: test için izinli
""".lstrip(),
    )
    _write(tmp_path, "src/aegis/engine/runner.py", 'a = "adb"\nb = "logcat"\n')
    _write(tmp_path, "src/aegis/engine/other.py", 'a = "adb"\n')

    code = mod.main(["--root", str(tmp_path), "--config", str(cfg), "--json"])
    assert code == 1
    findings = json.loads(capsys.readouterr().out)
    assert [(f["path"], f["match"]) for f in findings] == [
        ("engine/other.py", "adb"),
        ("engine/runner.py", "logcat"),
    ]


@pytest.mark.parametrize(
    "section",
    [
        "exempt:\n  - path: engine/a.py\n    why: ''\n",
        "exempt:\n  - path: engine/a.py\n",
        "allow:\n  - path: engine/a.py\n    pattern: '\\badb\\b'\n    why: '   '\n",
        "allow:\n  - path: engine/a.py\n    pattern: '\\badb\\b'\n",
    ],
)
def test_missing_why_in_exempt_or_allow_exits_with_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], section: str
) -> None:
    mod = _load_script()
    cfg = _write_config(
        tmp_path,
        "scopes:\n  - engine\nforbidden:\n  - pattern: '\\badb\\b'\n    why: yasak\n" + section,
    )
    _write(tmp_path, "src/aegis/engine/a.py", 'x = "ok"\n')

    code = mod.main(["--root", str(tmp_path), "--config", str(cfg)])
    captured = capsys.readouterr()
    assert code == 2
    assert "why" in captured.err


def test_exit_codes_report_and_text_output_format(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    mod = _load_script()
    cfg = _write_config(
        tmp_path,
        """
scopes:
  - engine
forbidden:
  - pattern: '\\badb\\b'
    why: android aracı yasak
""".lstrip(),
    )
    _write(tmp_path, "src/aegis/engine/mod.py", 'cmd = "adb"\n')

    assert mod.main(["--root", str(tmp_path), "--config", str(cfg)]) == 1
    out = capsys.readouterr().out
    lines = out.splitlines()
    assert lines[0] == "engine/mod.py:1:8: 'adb' — android aracı yasak"
    assert "\\badb\\b: 1" in out

    assert mod.main(["--root", str(tmp_path), "--config", str(cfg), "--report"]) == 0
    assert "engine/mod.py:1:8:" in capsys.readouterr().out

    assert mod.main(["--root", str(tmp_path), "--config", str(cfg), "--report", "--json"]) == 0
    parsed = json.loads(capsys.readouterr().out)
    assert isinstance(parsed, list)
    assert len(parsed) == 1


def test_templates_are_scanned_but_jinja_comments_are_not(tmp_path: Path) -> None:
    """Rapor şablonundaki metin kullanıcıya görünür: taranır; {# ... #} yorumu taranmaz."""
    tpl = tmp_path / "src" / "aegis" / "reporting" / "templates" / "report.html.j2"
    tpl.parent.mkdir(parents=True)
    tpl.write_text("{# Activity yorum #}\n<b>Activity kapsamı</b>\n", encoding="utf-8")
    cfg = tmp_path / "kurallar.yaml"
    cfg.write_text(
        "scopes: [reporting]\nforbidden:\n  - pattern: '\\bActivity\\b'\n    why: ekran\n", encoding="utf-8"
    )
    cpn = _load_script()
    findings = cpn.scan_root(tmp_path, cpn.load_config(cfg))
    assert [(f.path, f.line) for f in findings] == [("reporting/templates/report.html.j2", 2)]
