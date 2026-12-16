"""`wevtutil` XML çıktısının kodlamasını ölçer (ADR 0043, W5 İş 8).

CI'da `AegisKodlama` kaynağıyla Türkçe ve CJK karakterli bir Application kaydı yazıldıktan sonra
çalışır. Çıktıyı bayt olarak alır, UTF-8 ve sistemin tercih ettiği kodlamayla çözer, hangisinin
metni bozmadan verdiğini yazar; `/uni:true` (UTF-16) çıktısını da dener. UTF-16 yolu da bozuksa
çıkış kodu 1.
"""

from __future__ import annotations

import locale
import subprocess
import sys

EXPECTED = "çğıöşü 测试"
QUERY = "*[System[Provider[@Name='AegisKodlama']]]"


def _query(*extra: str) -> bytes:
    return subprocess.run(
        ["wevtutil", "qe", "Application", f"/q:{QUERY}", "/f:xml", "/rd:true", "/c:1", *extra],
        capture_output=True,
        check=True,
        timeout=30,
    ).stdout


def _decodes(raw: bytes, encodings: list[str]) -> dict[str, bool]:
    out = {}
    for name in dict.fromkeys(encodings):
        try:
            out[name] = EXPECTED in raw.decode(name)
        except (LookupError, UnicodeDecodeError):
            out[name] = False
    return out


def main() -> int:
    # GitHub Windows koşucusunda stdout cp1252'dir; ölçüm satırı Türkçe karakterle yazılabilsin.
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is not None:
        reconfigure(encoding="utf-8", errors="backslashreplace")
    preferred = locale.getpreferredencoding(False)
    plain = _query()
    if not plain.strip():
        print("Event Log kodlama: kayıt bulunamadı")
        return 1
    start = plain.find(b"<Data>")
    sample = plain[start : start + 40] if start >= 0 else plain[:40]
    print(
        f"Event Log kodlama (düz): {len(plain)} bayt, tercih={preferred}, "
        f"doğru çözen={_decodes(plain, ['utf-8', preferred, 'oem', 'cp437', 'cp850'])}, örnek={sample!r}"
    )
    uni = _query("/uni:true")
    uni_ok = _decodes(uni, ["utf-16-le", "utf-16"])
    print(f"Event Log kodlama (/uni:true): {len(uni)} bayt, ilk={uni[:4]!r}, doğru çözen={uni_ok}")
    return 0 if any(uni_ok.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
