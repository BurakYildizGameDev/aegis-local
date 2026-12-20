"""W7 kabulü (ADR 0045): Windows test hedeflerinin derlemelerini statik analiz eder, beklenen bulguları
denetler ve
platformlar arası karşılaştırma için normalize edilmiş sonucu yazar.

    python scripts/win_static_check.py <hedefler klasörü> <çıktı.json>
    python scripts/win_static_check.py --compare <a.json> <b.json>

`<hedefler klasörü>` "Windows hedefleri" iş akışının yapıtıdır (`AegisTargetWin/out`,
`AegisTargetNative/out`).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

HARDENING = {"STATIC-WIN-001", "STATIC-WIN-002", "STATIC-WIN-003", "STATIC-WIN-004", "STATIC-WIN-005"}
TODAY = dt.date(2026, 12, 19)  # sonuç tarihe bağlı olmasın (imza süresi kuralı)


def _targets(root: Path) -> dict[str, Path]:
    out: dict[str, Path] = {}
    for arch in ("x64", "x86", "arm64"):
        for variant in ("secure", "insecure"):
            path = root / "AegisTargetNative" / "out" / arch / variant
            if path.is_dir():
                out[f"native/{arch}/{variant}"] = path
    for rid in ("win-x64", "win-arm64"):
        for variant in ("buggy", "fixed"):
            path = root / "AegisTargetWin" / "out" / rid / variant
            if path.is_dir():
                out[f"win/{rid}/{variant}"] = path
    return out


def analyze(root: Path) -> dict[str, object]:
    # aegis yalnızca analizde gerekir: --compare kurulumsuz bir python ile de çalışır.
    from aegis.core.config import StaticSection
    from aegis.static.base import StaticContext
    from aegis.static.windows.analyzer import WindowsStaticAnalyzer

    analyzer = WindowsStaticAnalyzer(today=TODAY)
    ctx = StaticContext(StaticSection())
    result: dict[str, object] = {}
    for name, path in sorted(_targets(root).items()):
        static = analyzer.analyze(path, ctx)
        result[name] = {
            "findings": sorted(
                [f.candidate.rule_id, f.location.file.replace("\\", "/"), f.location.element]
                for f in static.findings
            ),
            "own": static.stats.get("binaries_own"),
            "runtime": static.stats.get("binaries_runtime"),
        }
    return result


def check(result: dict[str, object]) -> list[str]:
    errors: list[str] = []
    if not result:
        return ["hedef bulunamadı"]
    for name, data in result.items():
        assert isinstance(data, dict)
        rules = {f[0] for f in data["findings"]}
        if name.startswith("native/"):
            arch, variant = name.split("/")[1:]
            if variant == "secure":
                bad = rules & HARDENING
                if bad:
                    errors.append(
                        f"{name}: secure derlemede sertleştirme bulgusu (yanlış pozitif): {sorted(bad)}"
                    )
            else:
                want = (
                    {"STATIC-WIN-004"}
                    if arch == "arm64"
                    else {"STATIC-WIN-001", "STATIC-WIN-003", "STATIC-WIN-004"}
                )
                if not want <= rules:
                    errors.append(f"{name}: WN02 eksik: {sorted(want - rules)}")
                if arch == "arm64" and rules & {"STATIC-WIN-001", "STATIC-WIN-003"}:
                    errors.append(f"{name}: arm64'te ASLR/DEP kapatılamaz, bulgu yanlış: {sorted(rules)}")
        else:
            variant = name.rsplit("/", 1)[1]
            bad = rules & HARDENING
            if bad:
                errors.append(
                    f"{name}: .NET/apphost/çalışma zamanında sertleştirme bulgusu (yanlış pozitif): "
                    f"{sorted(bad)}"
                )
            if variant == "buggy" and not {"STATIC-WIN-008", "STATIC-SECRET-AWS"} <= rules:
                errors.append(
                    f"{name}: WT08/WT09 eksik: {sorted({'STATIC-WIN-008', 'STATIC-SECRET-AWS'} - rules)}"
                )
            if variant == "fixed" and "STATIC-WIN-008" in rules:
                errors.append(f"{name}: Release derlemede STATIC-WIN-008 (yanlış pozitif)")
            runtime = data["runtime"]
            if not isinstance(runtime, int) or runtime < 100:
                errors.append(f"{name}: çalışma zamanı ikilileri ayrılmadı (runtime={runtime})")
    return errors


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # GitHub Windows konsolu cp1252
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compare", action="store_true")
    parser.add_argument("first", type=Path)
    parser.add_argument("second", type=Path)
    args = parser.parse_args()
    if args.compare:
        a = json.loads(args.first.read_text(encoding="utf-8"))
        b = json.loads(args.second.read_text(encoding="utf-8"))
        if a != b:
            for key in sorted(set(a) | set(b)):
                if a.get(key) != b.get(key):
                    print(
                        f"FARKLI {key}:\n  {args.first.name}: {a.get(key)}"
                        f"\n  {args.second.name}: {b.get(key)}"
                    )
            return 1
        print(f"aynı sonuç: {len(a)} hedef")
        return 0
    result = analyze(args.first)
    args.second.write_text(json.dumps(result, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    for name, data in result.items():
        assert isinstance(data, dict)
        rules = sorted({f[0] for f in data["findings"]})
        print(f"{name}: kendi={data['own']} çalışma zamanı={data['runtime']} kurallar={rules}")
    errors = check(result)
    for line in errors:
        print(f"HATA {line}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
