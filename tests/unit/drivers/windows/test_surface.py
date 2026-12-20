"""surface.py komut çözümleyici ve kayıt defteri giriş noktası keşfi birim testleri."""

from __future__ import annotations

from pathlib import Path

import pytest

from aegis.core.models import EntryPoints
from aegis.drivers.windows import surface
from aegis.drivers.windows.surface import (
    CLASSES_PATH,
    Hive,
    OpenCommand,
    WinClassesReader,
    discover,
    expand_command,
    extension_progids,
    parse_command,
)


class FakeClassesReader:
    """Testler için bellek içi salt okunur `Software\\Classes` okuyucusu."""

    def __init__(self) -> None:
        self._subkeys: dict[tuple[Hive, str], list[str]] = {}
        self._values: dict[tuple[Hive, str, str], str] = {}
        self._val_names: dict[tuple[Hive, str], list[str]] = {}
        self.subkey_calls = 0

    def set_value(self, hive: Hive, rel_path: str, name: str, data: str) -> None:
        parent = CLASSES_PATH
        for part in [p for p in rel_path.split("\\") if p]:
            children = self._subkeys.setdefault((hive, parent.casefold()), [])
            if part not in children:
                children.append(part)
            parent = f"{parent}\\{part}"
        full = f"{CLASSES_PATH}\\{rel_path}".casefold()
        self._values[(hive, full, name.casefold())] = data
        names = self._val_names.setdefault((hive, full), [])
        if name not in names:
            names.append(name)

    def subkeys(self, hive: Hive, path: str) -> list[str]:
        self.subkey_calls += 1
        return list(self._subkeys.get((hive, path.casefold()), ()))

    def default_value(self, hive: Hive, path: str) -> str | None:
        return self.value(hive, path, "")

    def value(self, hive: Hive, path: str, name: str) -> str | None:
        return self._values.get((hive, path.casefold(), name.casefold()))

    def value_names(self, hive: Hive, path: str) -> list[str]:
        return list(self._val_names.get((hive, path.casefold()), ()))


def test_parse_command_quotes_spaces_and_backslashes() -> None:
    cmd = parse_command(r'"C:\a b\app.exe" --url "%1"')
    assert cmd == OpenCommand(exe=r"C:\a b\app.exe", args=("--url", "%1"))

    cmd_tabs = parse_command('  "C:\\My App\\run.exe"\t--flag\t"iki sözcük"  ')
    assert cmd_tabs == OpenCommand(exe=r"C:\My App\run.exe", args=("--flag", "iki sözcük"))

    escaped = parse_command(r'C:\app.exe "a \"b\" c" "C:\dir\\" "a\\\"b" C:\plain\\path ""')
    assert escaped == OpenCommand(
        exe=r"C:\app.exe",
        args=('a "b" c', "C:\\dir\\", 'a\\"b', r"C:\plain\\path", ""),
    )

    doubled = parse_command(r'C:\app.exe "x""y" """"')
    assert doubled == OpenCommand(exe=r"C:\app.exe", args=('x"y', '"'))


def test_parse_command_env_vars_and_broken_templates() -> None:
    env = {"SystemRoot": r"C:\Windows", "ProgramFiles(x86)": r"C:\Program Files (x86)"}

    cmd = parse_command(r'"%ProgramFiles(x86)%\Demo\demo.exe" --open "%1" %SystemRoot%\x', env=env)
    assert cmd == OpenCommand(
        exe=r"C:\Program Files (x86)\Demo\demo.exe",
        args=("--open", "%1", r"C:\Windows\x"),
    )

    unknown = parse_command(r'"%BILINMEYEN%\app.exe" %1 %SystemRoot%\ok', env=env)
    assert unknown == OpenCommand(exe=r"%BILINMEYEN%\app.exe", args=("%1", r"C:\Windows\ok"))

    broken_cases = (
        "",
        "   \t  ",
        '"" --url "%1"',
        r'"C:\kapanmamis\app.exe',
        r'C:\app.exe "kapanmamis',
        "C:\\app.exe\x00--x",
        r'C:\bozuk"yol.exe',
    )
    for broken in broken_cases:
        assert parse_command(broken, env=env) is None


def test_expand_command_placeholders_and_fallback() -> None:
    exe = r"C:\App\demo.exe"

    def _cmd(*args: str) -> OpenCommand:
        return OpenCommand(exe, args)

    assert expand_command(_cmd("--url", "%1"), "aegisnotes://1") == (exe, "--url", "aegisnotes://1")
    assert expand_command(_cmd("%L"), r"C:\Users\1\a.note") == (exe, r"C:\Users\1\a.note")
    assert expand_command(_cmd("%l"), "dosya.txt") == (exe, "dosya.txt")
    assert expand_command(_cmd('"%1"'), "aegisnotes://x") == (exe, "aegisnotes://x")
    assert expand_command(_cmd("--open=%*"), "değer") == (exe, "--open=değer")
    assert expand_command(_cmd("--file"), "not.aegisnote") == (exe, "--file", "not.aegisnote")
    assert expand_command(_cmd(), "tek") == (exe, "tek")


def test_discover_schemes_extensions_precedence_and_filters() -> None:
    exe = Path(r"C:\Program Files\AegisNotes\AegisNotes.exe")
    exe_q = f'"{exe}"'
    alt_q = r'"c:\program files\aegisnotes\..\aegisnotes\aegisnotes.exe"'
    reader = FakeClassesReader()

    def _set(hive: Hive, path: str, val: str, name: str = "") -> None:
        reader.set_value(hive, path, name, val)

    # HKCU/HKLM önceliği ve HKCU'nun HKLM'i ezmesi.
    _set("HKCU", "AegisNotes", "", "URL Protocol")
    _set("HKCU", r"AegisNotes\shell\open\command", f'{alt_q} --hkcu "%1"')
    _set("HKLM", "AegisNotes", "", "URL Protocol")
    _set("HKLM", r"AegisNotes\shell\open\command", f'{exe_q} --hklm "%1"')
    _set("HKCU", "hijacked", "", "URL Protocol")
    _set("HKCU", r"hijacked\shell\open\command", r'"C:\Other\other.exe" "%1"')
    _set("HKLM", "hijacked", "", "URL Protocol")
    _set("HKLM", r"hijacked\shell\open\command", f'{exe_q} "%1"')

    # URL Protocol eksik, yalnız exe adı ve başka exe elenir.
    _set("HKLM", r"NotAProtocol\shell\open\command", f'{exe_q} "%1"')
    _set("HKLM", "onlyname", "", "URL Protocol")
    _set("HKLM", r"onlyname\shell\open\command", r'AegisNotes.exe "%1"')
    _set("HKLM", "otherapp", "", "URL Protocol")
    _set("HKLM", r"otherapp\shell\open\command", r'"C:\Other\AegisNotes.exe" "%1"')

    # Uzantı: varsayılan ProgID, doğrudan komut ve OpenWithProgids.
    _set("HKCU", ".aegisnote", "AegisNotes.File")
    _set("HKLM", r"AegisNotes.File\shell\open\command", f'{exe_q} --file "%1"')
    _set("HKLM", ".direct", "")
    _set("HKLM", r".direct\shell\open\command", f'{exe_q} "%L"')
    _set("HKCU", ".owext", "Other.ProgId")
    _set("HKCU", r".owext\OpenWithProgids", "", "AegisNotes.File")
    _set("HKLM", r"Other.ProgId\shell\open\command", r'"C:\Other\other.exe" "%1"')

    ep = discover(reader, exe, None)
    assert ep.schemes == ("aegisnotes",)
    assert ep.file_types == (".aegisnote", ".direct", ".owext")
    assert ep.commands["aegisnotes"].endswith('--hkcu "%1"')
    assert ep.commands[".aegisnote"].endswith('--file "%1"')
    assert ep.commands[".direct"].endswith('"%L"')
    assert ep.commands[".owext"].endswith('--file "%1"')
    assert extension_progids(reader, ".aegisnote") == ["AegisNotes.File"]
    assert extension_progids(reader, ".owext") == ["Other.ProgId", "AegisNotes.File"]


def test_discover_package_family_and_limits() -> None:
    exe = Path(r"C:\App\app.exe")
    reader = FakeClassesReader()
    for i in range(10):
        name = f"proto{i}"
        reader.set_value("HKCU", name, "URL Protocol", "")
        reader.set_value("HKCU", rf"{name}\shell\open\command", "", r'"C:\App\app.exe" "%1"')

    assert discover(reader, exe, "AegisNotes_12345") == EntryPoints()
    assert discover(reader, None, None) == EntryPoints()
    assert reader.subkey_calls == 0

    assert len(discover(reader, exe, None, max_subkeys=3).schemes) == 3
    ticks = iter([0.0, 0.5, 1.0, 2.0, 4.0, 5.0])
    timed = discover(reader, exe, None, max_seconds=3.0, monotonic=lambda: next(ticks, 10.0))
    assert len(timed.schemes) == 2


def test_win_classes_reader_non_windows_returns_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(surface.win32, "IS_WINDOWS", False)
    reader = WinClassesReader()
    assert reader.subkeys("HKCU", CLASSES_PATH) == []
    assert reader.default_value("HKCU", CLASSES_PATH) is None
    assert reader.value("HKLM", CLASSES_PATH, "URL Protocol") is None
    assert reader.value_names("HKCU", CLASSES_PATH) == []
