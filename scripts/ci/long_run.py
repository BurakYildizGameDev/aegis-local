"""Uzun koşunun kabulü (TDD-4 A-Faz 16, W-Faz 10): bellek < 1 GB ve sabit, kanıt kotası ve kayıt bölme.

Windows koşusunda ağ kaydı yoktur (W13); kayıt bölme denetimleri yalnız ağ kaydı olan platformda yapılır.

uv run python scripts/ci/long_run.py <çıktı dizini> <istenen süre, sn>
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

MAX_MB = 1024
MAX_GROWTH_MB_PER_H = 30  # ısınma sonrası (son yarı); sızıntı bunun üstünde kalır
MB = 1024 * 1024


def main() -> int:
    runs = list(Path(sys.argv[1]).glob("*/run.json"))
    if len(runs) != 1:
        print(f"tek koşu beklenirdi, {len(runs)} bulundu")
        return 1
    run = runs[0].parent
    manifest = json.loads(runs[0].read_text(encoding="utf-8"))
    report = json.loads((run / "report.json").read_text(encoding="utf-8"))
    limits = manifest["config"]
    memory = manifest["memory"]
    evidence = sum(p.stat().st_size for p in (run / "evidence").rglob("*") if p.is_file())
    raw = sorted((run / "network").glob("flows*.mitm"))
    raw_limit = limits["network"]["raw_log_max_mb"]
    biggest = max((p.stat().st_size for p in raw), default=0)
    logs = [*run.glob("*.log"), *(run / "network").glob("*.log")]
    quota = limits["evidence"]["max_mb"]
    # Kota hiç dolmadıysa bu koşu onu sınamamıştır.
    used = any("kota" in note.lower() for note in report["limitations"])
    checks = [
        ("koşu süresini doldurdu", report["run"]["reason"] == "budget_exhausted", report["run"]["reason"]),
        ("süre", report["run"]["duration_s"] >= float(sys.argv[2]), f"{report['run']['duration_s']:.0f} sn"),
        (f"en yüksek bellek < {MAX_MB} MB", memory["peak_mb"] < MAX_MB, f"{memory['peak_mb']} MB"),
        (
            f"bellek sabit (son yarıda saatte < {MAX_GROWTH_MB_PER_H} MB)",
            memory["late_growth_mb_per_h"] < MAX_GROWTH_MB_PER_H,
            f"{memory['late_growth_mb_per_h']} MB/saat",
        ),
        (f"kanıt ≤ {quota} MB", evidence <= quota * MB, f"{evidence / MB:.1f} MB"),
        ("kota devreye girdi", used, str(used)),
        ("günlükler < 20 MB", sum(p.stat().st_size for p in logs) < 20 * MB, ", ".join(p.name for p in logs)),
    ]
    if manifest.get("platform") != "windows":
        checks += [
            ("ham kayıt bölündü, en çok 3 parça", 2 <= len(raw) <= 3, f"{len(raw)} parça"),
            (f"parça ≤ {raw_limit} MB", biggest <= raw_limit * MB, f"en büyük {biggest / MB:.1f} MB"),
        ]
    for name, ok, detail in checks:
        print(f"{'ok  ' if ok else 'HATA'} {name}: {detail}")
    print("bellek:", json.dumps(memory))
    print("olay günlüğü:", round((run / "events.jsonl").stat().st_size / MB, 1), "MB")
    print("süreler:")
    for name, stats in manifest["timings"].items():
        rest = " ".join(f"{key}={stats[key]:<7}" for key in ("count", "p50", "p95", "max"))
        print(f"  {name:18} {rest}")
    print("bütçe üstü:", *(manifest["over_budget"] or ["yok"]), sep="\n  ")
    return 0 if all(ok for _, ok, _ in checks) else 1


if __name__ == "__main__":
    sys.exit(main())
