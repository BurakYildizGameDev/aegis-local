"""Windows Electron (`app.asar`) arşivi statik analizi — ADR 0045.

Chromium Pickle tabanlı ASAR başlığını ayrıştırır, betik/metin dosyalarını bellekte çıkarır ve
`STATIC-WIN-013` (`nodeIntegration`, `contextIsolation`) ile `STATIC-WIN-014` (`webSecurity`,
`allowRunningInsecureContent`) kurallarını çalıştırır.
"""

from __future__ import annotations

import json
import re
import struct
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from aegis.core.findings import Confidence
from aegis.core.hints import StaticLocation
from aegis.static.base import finding
from aegis.static.windows.model import MAX_STRING_SCAN_BYTES, ElectronReport

MAX_ASAR_DEPTH = 64
MAX_ASAR_ENTRIES = 20_000
MAX_SCRIPT_BYTES = 16 * 1024 * 1024

SCRIPT_EXTENSIONS = frozenset({".js", ".mjs", ".cjs", ".json", ".html"})

# Dizge sabitlerini koruyarak yalnızca gerçek // satır yorumlarını kaldırır (URL içindeki // korunur).
# Dizge gövdesi "açılmış döngü" biçimindedir (`[^"\\]*(?:\\.[^"\\]*)*`): eski `(?:[^"\\]+|\\.)*` biçimi
# kapanmayan bir tırnakta üstel geri izliyordu (W9 ilk turunda Joplin'in betiklerinde statik aşama bitmedi).
_JS_STRING_OR_LINE_COMMENT = re.compile(
    r'("[^"\\\r\n]*(?:\\.[^"\\\r\n]*)*"'
    r"|'[^'\\\r\n]*(?:\\.[^'\\\r\n]*)*'"
    r"|`[^`\\\r\n]*(?:\\.[^`\\\r\n]*)*`)"
    r"|//[^\r\n]*"
)


def _bool_setting_pattern(name: str, expected: bool) -> re.Pattern[str]:
    val = r"(?:true(?![\w$])|!\s*0(?!\d))" if expected else r"(?:false(?![\w$])|!\s*1(?!\d))"
    key = rf"""(?:(?<![\w$]){name}(?![\w$])|"{name}"|'{name}')"""
    return re.compile(rf"{key}\s*:\s*{val}")


@dataclass(frozen=True)
class _WebPrefRule:
    rule_id: str
    setting: str
    pattern: re.Pattern[str]
    title: str
    description: str
    cwe: str


_WEB_PREF_RULES: tuple[_WebPrefRule, ...] = (
    _WebPrefRule(
        rule_id="STATIC-WIN-013",
        setting="nodeIntegration",
        pattern=_bool_setting_pattern("nodeIntegration", True),
        title="Electron nodeIntegration etkin",
        description=(
            "Renderer sürecinde nodeIntegration etkin görünüyor; XSS durumunda yerel komut "
            "çalıştırmaya (RCE) yol açabilir. nodeIntegration: false ve preload betiği kullanın."
        ),
        cwe="CWE-94",
    ),
    _WebPrefRule(
        rule_id="STATIC-WIN-013",
        setting="contextIsolation",
        pattern=_bool_setting_pattern("contextIsolation", False),
        title="Electron contextIsolation kapalı",
        description=(
            "Renderer sürecinde contextIsolation kapalı görünüyor; web içeriği preload ve "
            "Electron iç nesnelerine erişebilir. contextIsolation: true yapın."
        ),
        cwe="CWE-94",
    ),
    _WebPrefRule(
        rule_id="STATIC-WIN-014",
        setting="webSecurity",
        pattern=_bool_setting_pattern("webSecurity", False),
        title="Electron webSecurity kapalı",
        description=(
            "webSecurity kapalı görünüyor; aynı kaynak ilkesi (SOP) devre dışı kalır ve siteler "
            "arası veri erişimine izin verilir. Üretimde webSecurity: true tutun."
        ),
        cwe="CWE-346",
    ),
    _WebPrefRule(
        rule_id="STATIC-WIN-014",
        setting="allowRunningInsecureContent",
        pattern=_bool_setting_pattern("allowRunningInsecureContent", True),
        title="Electron güvensiz içerik (HTTP) izni açık",
        description=(
            "allowRunningInsecureContent etkin görünüyor; HTTPS sayfası içinde düz HTTP betik ve "
            "kaynak çalıştırılmasına izin verir. allowRunningInsecureContent: false yapın."
        ),
        cwe="CWE-319",
    ),
)


def analyze_asar(data: bytes, rel_path: str) -> ElectronReport:
    """ASAR arşiv baytlarını ayrıştırır, betikleri toplar ve `webPreferences` kurallarını uygular.

    Bozuk başlıklar veya güvensiz girdiler yükseltilmez; `skipped` listesine yazılır.
    """
    report = ElectronReport(rel_path=rel_path)

    parsed = _parse_asar_header(data, rel_path, report)
    if parsed is None:
        return report
    root_files, data_base = parsed

    _walk_asar(data, data_base, root_files, rel_path, report)

    for script_path, text in report.scripts:
        _scan_script(rel_path, script_path, text, report)

    return report


def _parse_asar_header(
    data: bytes,
    rel_path: str,
    report: ElectronReport,
) -> tuple[dict[Any, Any], int] | None:
    if len(data) < 16:
        report.skipped.append(f"{rel_path}: ASAR başlığı çok kısa ({len(data)} bayt)")
        return None

    size_payload_raw, hdr_pickle_raw, hdr_payload_raw, json_len_raw = struct.unpack_from("<IIII", data, 0)
    size_payload = int(size_payload_raw)
    hdr_pickle_size = int(hdr_pickle_raw)
    hdr_payload_size = int(hdr_payload_raw)
    json_len = int(json_len_raw)

    if size_payload != 4:
        report.skipped.append(f"{rel_path}: geçersiz ASAR boyut Pickle başlığı ({size_payload})")
        return None

    data_base = 8 + hdr_pickle_size
    if (
        hdr_pickle_size < 8
        or data_base > len(data)
        or hdr_payload_size < 4
        or hdr_payload_size > hdr_pickle_size - 4
        or json_len > hdr_payload_size - 4
        or 16 + json_len > data_base
    ):
        report.skipped.append(f"{rel_path}: geçersiz veya kesilmiş ASAR başlık boyutları")
        return None

    try:
        header: Any = json.loads(data[16 : 16 + json_len].decode("utf-8"))
    except (ValueError, RecursionError) as exc:  # çok uzun tam sayı da ValueError verir
        report.skipped.append(f"{rel_path}: ASAR JSON başlığı ayrıştırılamadı: {exc}")
        return None

    if not isinstance(header, dict):
        report.skipped.append(f"{rel_path}: ASAR başlığı JSON nesnesi değil")
        return None
    files = header.get("files")
    if not isinstance(files, dict):
        report.skipped.append(f"{rel_path}: ASAR başlığında 'files' nesnesi yok")
        return None
    return files, data_base


def _walk_asar(
    data: bytes,
    data_base: int,
    root_files: dict[Any, Any],
    rel_path: str,
    report: ElectronReport,
) -> None:
    total_len = len(data)
    entries_seen = 0
    total_script_bytes = 0
    scan_limit_noted = False
    stack: list[tuple[dict[Any, Any], str, int]] = [(root_files, "", 0)]

    while stack:
        current_files, prefix, depth = stack.pop()
        sub_dirs: list[tuple[dict[Any, Any], str, int]] = []
        for raw_name, node in current_files.items():
            entries_seen += 1
            if entries_seen > MAX_ASAR_ENTRIES:
                report.skipped.append(f"{rel_path}: ASAR girdi sayısı sınırını ({MAX_ASAR_ENTRIES}) aşıyor")
                return

            if not _valid_entry_name(raw_name):
                report.skipped.append(f"{rel_path}: geçersiz veya yol geçişli ASAR girdisi: {raw_name!r}")
                continue

            name = str(raw_name)
            child_path = f"{prefix}/{name}" if prefix else name
            if not isinstance(node, dict):
                report.skipped.append(f"{rel_path}!/{child_path}: geçersiz ASAR girdi düğümü")
                continue

            if "files" in node:
                sub_files = node["files"]
                if not isinstance(sub_files, dict):
                    report.skipped.append(f"{rel_path}!/{child_path}: geçersiz ASAR dizin düğümü")
                    continue
                if depth >= MAX_ASAR_DEPTH:
                    report.skipped.append(
                        f"{rel_path}!/{child_path}: ASAR dizin derinliği sınırını ({MAX_ASAR_DEPTH}) aşıyor"
                    )
                    continue
                sub_dirs.append((sub_files, child_path, depth + 1))
                continue

            if bool(node.get("unpacked")) or "link" in node:
                continue

            size_raw = node.get("size")
            offset_raw = node.get("offset")
            if (
                isinstance(size_raw, bool)
                or not isinstance(size_raw, int)
                or size_raw < 0
                or isinstance(offset_raw, bool)
                or not isinstance(offset_raw, (str, int))
            ):
                report.skipped.append(f"{rel_path}!/{child_path}: geçersiz ASAR dosya konumu/boyutu")
                continue
            try:
                offset = int(offset_raw)
            except ValueError:
                report.skipped.append(f"{rel_path}!/{child_path}: geçersiz ASAR dosya konumu")
                continue

            start = data_base + offset
            end = start + size_raw
            if offset < 0 or end > total_len:
                report.skipped.append(f"{rel_path}!/{child_path}: ASAR dosya konumu arşiv sınırını aşıyor")
                continue

            if PurePosixPath(child_path).suffix.lower() not in SCRIPT_EXTENSIONS:
                continue
            if size_raw > MAX_SCRIPT_BYTES:
                report.skipped.append(f"{rel_path}!/{child_path}: betik boyutu 16 MB sınırını aşıyor")
                continue
            if total_script_bytes + size_raw > MAX_STRING_SCAN_BYTES:
                if not scan_limit_noted:
                    report.skipped.append(
                        f"{rel_path}: toplam betik boyutu sınırını "
                        f"({MAX_STRING_SCAN_BYTES // (1024 * 1024)} MB) aşıyor"
                    )
                    scan_limit_noted = True
                continue

            total_script_bytes += size_raw
            text = data[start:end].decode("utf-8", errors="replace")
            report.scripts.append((child_path, text))

        stack.extend(reversed(sub_dirs))


def _valid_entry_name(name: Any) -> bool:
    if not isinstance(name, str) or not name or name.startswith(("/", "\\")):
        return False
    parts = name.replace("\\", "/").split("/")
    return not any(p in {"", ".", ".."} or p.endswith(":") for p in parts)


def _strip_line_comments(text: str) -> str:
    return _JS_STRING_OR_LINE_COMMENT.sub(lambda m: m.group(1) or "", text)


def _scan_script(rel_path: str, script_path: str, text: str, report: ElectronReport) -> None:
    cleaned = _strip_line_comments(text)
    file_loc = f"{rel_path}!/{script_path}"
    for rule in _WEB_PREF_RULES:
        match = rule.pattern.search(cleaned)
        if match is None:
            continue
        report.findings.append(
            finding(
                rule.rule_id,
                rule.title,
                rule.description,
                StaticLocation(
                    file=file_loc,
                    element=f"webPreferences.{rule.setting}",
                    excerpt=match.group(0)[:120],
                ),
                confidence=Confidence.POSSIBLE,
                cwe=rule.cwe,
            )
        )
