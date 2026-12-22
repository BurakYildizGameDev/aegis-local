"""Windows tespit matrisi (Doküman 5, W-Faz 10): WT01–WT12 + WN01–WN02, makine başına üç tohum.

Kullanım:
    uv run python scripts/win_matrix.py KOK [--min-ratio 0.8] [--min-runs 2]

KOK altında `<makine>/seed-<n>/{win,native,insecure}` koşu dizinleri beklenir. Bir tohumun sonucu üç koşunun
birleşimidir: WT'ler AegisTargetWin'de, WN01a/b güvenli, WN02 güvensiz AegisTargetNative derlemesinde aranır.
Negatif kontroller AegisTargetWin'de ve güvenli derlemede denetlenir. Kabul: her makinede en az `--min-runs`
tohum oranı tutturur, hiçbir tohumda negatif yoktur, üç makinenin de sonucu vardır.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from detection_matrix import _report_path, evaluate

ROOT = Path(__file__).resolve().parents[1] / "test-targets/windows"
MACHINES = ("windows-2025", "windows-2022", "windows-11-arm")
WT = tuple(f"WT{n:02d}" for n in range(1, 13))
WN01 = ("WN01a", "WN01b")
# ARM64'te ASLR ve DEP kapatılamaz; güvensiz derlemenin orada tek izi CFG eksikliğidir (ADR 0045).
WN02_RULES = {"windows-11-arm": "STATIC-WIN-004"}


def _load(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data


def _report(run: Path) -> dict[str, Any] | None:
    try:
        path = _report_path(run)
    except (SystemExit, OSError):
        return None
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def seed_result(seed: Path, machine: str) -> dict[str, Any]:
    """Bir tohumun birleşik sonucu; raporu olmayan koşunun hataları bulunamadı sayılır."""
    win = _load(ROOT / "AegisTargetWin/expected_findings_win.yaml")
    native = _load(ROOT / "AegisTargetNative/expected_findings_native.yaml")
    found: dict[str, bool] = {}
    negatives: list[str] = []
    missing: list[str] = []
    for name, expected, ids in (("win", win, WT), ("native", native, WN01)):
        report = _report(seed / name)
        if report is None:
            missing.append(name)
            found.update(dict.fromkeys(ids, False))
            continue
        result = evaluate(report, expected, ids)
        found.update(result["found"])
        negatives.extend(result["negatives"])
    report = _report(seed / "insecure")
    if report is None:
        missing.append("insecure")
    rule = WN02_RULES.get(machine, "STATIC-WIN-001")
    found["WN02"] = any(f["rule_id"] == rule for f in (report or {}).get("findings") or [])
    return {
        "found": found,
        "ratio": sum(found.values()) / len(found),
        "negatives": negatives,
        "missing": missing,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("root", type=Path)
    parser.add_argument("--min-ratio", type=float, default=0.8)
    parser.add_argument("--min-runs", type=int, default=2)
    args = parser.parse_args(argv)
    ids = (*WT, *WN01, "WN02")
    print("| Makine | Tohum | " + " | ".join(ids) + " | Oran | Negatif | Eksik koşu |")
    print("|" + "---|" * (len(ids) + 5))
    accepted = True
    verdicts: list[str] = []
    for machine in MACHINES:
        passing, clean = 0, True
        for seed in sorted((args.root / machine).glob("seed-*")):
            result = seed_result(seed, machine)
            passing += result["ratio"] >= args.min_ratio and not result["missing"]
            clean = clean and not result["negatives"]
            cells = " | ".join("✓" if result["found"][i] else "·" for i in ids)
            negatives = ", ".join(result["negatives"]) or "-"
            missing = ", ".join(result["missing"]) or "-"
            print(
                f"| {machine} | {seed.name[5:]} | {cells} "
                f"| %{result['ratio'] * 100:.0f} | {negatives} | {missing} |"
            )
        ok = passing >= args.min_runs and clean
        accepted = accepted and ok
        verdicts.append(f"- {machine}: {'EVET' if ok else 'HAYIR'} ({passing} tohum eşiği geçti)")
    print()
    print("\n".join(verdicts))
    print(f"\nkabul: {'EVET' if accepted else 'HAYIR'}")
    return 0 if accepted else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    sys.exit(main())
