"""CI: `docs/schemas/` değiştiyse aynı değişiklik kümesinde bir ADR de değişmiş olmalı.

Kullanım: python scripts/check_schema_adr.py <taban-ref>    (ör. origin/main)

Sözleşme şeması (report/events/config) kullanıcıların araçlarını etkiler; değişiklik gerekçesiz
olmamalı (TDD-2 §5, yol haritası A1 kabul kriteri). Şemaların koddan güncel üretildiğini ayrıca
`aegis schema export --check` denetler.
"""

from __future__ import annotations

import subprocess
import sys

SCHEMA_DIR = "docs/schemas/"
ADR_DIR = "docs/adr/"
NOT_ADR = {"docs/adr/README.md", "docs/adr/0000-sablon.md"}


def changed_files(base: str) -> list[str]:
    out = subprocess.run(
        ["git", "diff", "--name-only", f"{base}...HEAD"], check=True, capture_output=True, text=True
    ).stdout
    return [line.strip() for line in out.splitlines() if line.strip()]


def check(files: list[str]) -> str | None:
    """Hata mesajı ya da None."""
    schemas = [f for f in files if f.startswith(SCHEMA_DIR)]
    if not schemas:
        return None
    adrs = [f for f in files if f.startswith(ADR_DIR) and f.endswith(".md") and f not in NOT_ADR]
    if adrs:
        return None
    return (
        "şema değişti ama hiçbir ADR değişmedi:\n  "
        + "\n  ".join(schemas)
        + f"\nDeğişikliğin gerekçesini {ADR_DIR} altında yeni bir ADR'de "
        "(ya da ilgili ADR'yi güncelleyerek) yazın."
    )


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    error = check(changed_files(argv[1]))
    if error:
        print(error, file=sys.stderr)
        return 1
    print("şema/ADR kontrolü tamam")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
