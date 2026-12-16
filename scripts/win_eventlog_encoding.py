"""`wevtutil` XML çıktısının kodlamasını ölçer (ADR 0043, W5 İş 8).

CI'da `AegisKodlama` kaynağıyla Türkçe ve CJK karakterli bir Application kaydı yazıldıktan sonra
çalışır. Çıktıyı bayt olarak alır, UTF-8 ve sistemin tercih ettiği kodlamayla çözer, hangisinin
metni bozmadan verdiğini yazar. `EventLogReader` çıktıyı UTF-8 ile çözer; UTF-8 bozuk çıkarsa
çıkış kodu 1.
"""

from __future__ import annotations

import locale
import subprocess
import sys

EXPECTED = "çğıöşü 测试"
QUERY = "*[System[Provider[@Name='AegisKodlama']]]"


def main() -> int:
    # GitHub Windows koşucusunda stdout cp1252'dir; ölçüm satırı Türkçe karakterle yazılabilsin.
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is not None:
        reconfigure(encoding="utf-8", errors="backslashreplace")
    raw = subprocess.run(
        ["wevtutil", "qe", "Application", f"/q:{QUERY}", "/f:xml", "/rd:true", "/c:1"],
        capture_output=True,
        check=True,
        timeout=30,
    ).stdout
    if not raw.strip():
        print("Event Log kodlama: kayıt bulunamadı")
        return 1
    preferred = locale.getpreferredencoding(False)
    results = {}
    for name in dict.fromkeys(["utf-8", preferred]):
        try:
            results[name] = EXPECTED in raw.decode(name)
        except (LookupError, UnicodeDecodeError):
            results[name] = False
    bom = raw[:3] == b"\xef\xbb\xbf"
    print(f"Event Log kodlama: {len(raw)} bayt, BOM={bom}, tercih={preferred}, doğru çözen={results}")
    return 0 if results.get("utf-8") else 1


if __name__ == "__main__":
    sys.exit(main())
