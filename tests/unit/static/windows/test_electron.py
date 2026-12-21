"""Electron (`app.asar`) statik analiz birim testleri — ADR 0045."""

from __future__ import annotations

import json
import struct
from typing import Any

from aegis.core.findings import Confidence
from aegis.static.windows.electron import MAX_ASAR_DEPTH, analyze_asar

_UNPACKED = object()


def _build_asar_from_header(header: dict[str, Any], payload: bytes = b"") -> bytes:
    json_bytes = json.dumps(header, separators=(",", ":")).encode("utf-8")
    pad = (4 - (len(json_bytes) % 4)) % 4
    header_payload_size = 4 + len(json_bytes) + pad
    header_pickle = struct.pack("<II", header_payload_size, len(json_bytes)) + json_bytes + (b"\x00" * pad)
    size_pickle = struct.pack("<II", 4, len(header_pickle))
    return size_pickle + header_pickle + payload


def _pack_asar(tree: dict[str, Any]) -> bytes:
    """İç içe sözlükten geçerli ASAR arşivi oluşturur (`bytes`: paketli, `_UNPACKED`: açık)."""
    payload = bytearray()

    def build_node(mapping: dict[str, Any]) -> dict[str, Any]:
        files: dict[str, Any] = {}
        for name, value in mapping.items():
            if isinstance(value, dict):
                files[name] = {"files": build_node(value)}
            elif value is _UNPACKED:
                files[name] = {"size": 128, "unpacked": True}
            else:
                assert isinstance(value, bytes)
                offset = len(payload)
                payload.extend(value)
                files[name] = {"size": len(value), "offset": str(offset)}
        return files

    return _build_asar_from_header({"files": build_node(tree)}, bytes(payload))


def test_asar_normal_minified_commented_unpacked_and_nested() -> None:
    main_js = (
        "// nodeIntegration: true\n"
        "// webSecurity: false\n"
        "const w = new BrowserWindow({\n"
        "  webPreferences: {\n"
        "    nodeIntegration: true,\n"
        "    contextIsolation: false,\n"
        "    webSecurity: false,\n"
        "    allowRunningInsecureContent: true,\n"
        "  }\n"
        "});\n"
        "// Aynı dosyada tekrarlanması tek bulgu üretir\n"
        "const w2 = new BrowserWindow({ webPreferences: { nodeIntegration: true } });\n"
    ).encode()

    minified_js = (
        b'const api="https://example.com/v1";'
        b"new BrowserWindow({webPreferences:{nodeIntegration:!0,contextIsolation:!1,"
        b"webSecurity:!1,allowRunningInsecureContent:!0}});"
    )

    commented_only_js = (
        b"// nodeIntegration: true\n"
        b"  // contextIsolation:!1\n"
        b"const safe = { webPreferences: { nodeIntegration: false, contextIsolation: true } }; "
        b"// webSecurity: false\n"
        b"// allowRunningInsecureContent:!0\n"
    )

    nested_mjs = b'export const host = "https://notes.local";\n'

    asar = _pack_asar(
        {
            "main.js": main_js,
            "dist": {
                "bundle.cjs": minified_js,
                "nested": {
                    "helper.mjs": nested_mjs,
                    "commented.js": commented_only_js,
                },
            },
            "native.node": _UNPACKED,
            "icon.png": b"\x89PNG\r\n\x1a\n",
        }
    )

    report = analyze_asar(asar, "resources/app.asar")

    assert report.skipped == []
    script_paths = [p for p, _ in report.scripts]
    assert script_paths == [
        "main.js",
        "dist/bundle.cjs",
        "dist/nested/helper.mjs",
        "dist/nested/commented.js",
    ]
    assert all("native.node" not in p and "icon.png" not in p for p in script_paths)

    got = {(f.candidate.rule_id, f.location.file, f.location.element) for f in report.findings}
    expected = {
        ("STATIC-WIN-013", "resources/app.asar!/main.js", "webPreferences.nodeIntegration"),
        ("STATIC-WIN-013", "resources/app.asar!/main.js", "webPreferences.contextIsolation"),
        ("STATIC-WIN-014", "resources/app.asar!/main.js", "webPreferences.webSecurity"),
        (
            "STATIC-WIN-014",
            "resources/app.asar!/main.js",
            "webPreferences.allowRunningInsecureContent",
        ),
        ("STATIC-WIN-013", "resources/app.asar!/dist/bundle.cjs", "webPreferences.nodeIntegration"),
        ("STATIC-WIN-013", "resources/app.asar!/dist/bundle.cjs", "webPreferences.contextIsolation"),
        ("STATIC-WIN-014", "resources/app.asar!/dist/bundle.cjs", "webPreferences.webSecurity"),
        (
            "STATIC-WIN-014",
            "resources/app.asar!/dist/bundle.cjs",
            "webPreferences.allowRunningInsecureContent",
        ),
    }
    assert got == expected
    assert len(report.findings) == len(expected)
    assert all(f.candidate.confidence is Confidence.POSSIBLE for f in report.findings)


def test_asar_malformed_headers_and_unsafe_paths_skipped() -> None:
    # 1) Çok kısa / bozuk Pickle boyutu
    r_short = analyze_asar(b"\x04\x00\x00\x00", "short.asar")
    assert r_short.scripts == []
    assert r_short.skipped

    r_bad_magic = struct.pack("<IIII", 8, 16, 12, 2) + b"{}\x00\x00"
    r_magic = analyze_asar(r_bad_magic, "magic.asar")
    assert r_magic.scripts == []
    assert r_magic.skipped

    # 2) Başlık boyutu veri boyutunu aşıyor
    r_trunc = analyze_asar(struct.pack("<IIII", 4, 5000, 4996, 10) + b"{}", "trunc.asar")
    assert r_trunc.scripts == []
    assert r_trunc.skipped

    # 3) Yol geçişi (..) içeren girdi
    traversal = _build_asar_from_header(
        {"files": {"../evil.js": {"size": 4, "offset": "0"}}},
        b"abcd",
    )
    r_trav = analyze_asar(traversal, "trav.asar")
    assert r_trav.scripts == []
    assert r_trav.skipped

    # 4) Dosya konumu arşiv sınırını aşıyor
    oob = _build_asar_from_header(
        {"files": {"main.js": {"size": 100, "offset": "50"}}},
        b"tiny",
    )
    r_oob = analyze_asar(oob, "oob.asar")
    assert r_oob.scripts == []
    assert r_oob.skipped

    # 5) Aşırı derin dizin ağacı (> MAX_ASAR_DEPTH)
    deep: dict[str, Any] = {"leaf.js": {"size": 2, "offset": "0"}}
    for i in range(MAX_ASAR_DEPTH + 5):
        deep = {f"d{i}": {"files": deep}}
    deep_asar = _build_asar_from_header({"files": deep}, b"ok")
    r_deep = analyze_asar(deep_asar, "deep.asar")
    assert r_deep.scripts == []
    assert r_deep.skipped


def test_comment_stripper_is_linear_on_unterminated_strings() -> None:
    """(W9) Kapanmayan tırnak üstel geri izlemeye yol açmamalı (ilk turda Joplin'de statik aşama bitmedi)."""
    import time

    from aegis.static.windows.electron import _strip_line_comments

    text = 'x="' + "a" * 200_000 + "\n" + "y='" + "b\\c" * 50_000 + "\n" + "z=`" + "d" * 100_000
    started = time.perf_counter()
    _strip_line_comments(text)
    assert time.perf_counter() - started < 2.0
    assert _strip_line_comments('a="x//y" // yorum') == 'a="x//y" '
    assert _strip_line_comments("b='it\\'s' //z") == "b='it\\'s' "
    assert _strip_line_comments("c=`t\\`q` // k") == "c=`t\\`q` "
    assert _strip_line_comments('u="http://x"') == 'u="http://x"'
