"""AegisTarget tespit matrisi — TDD-2 §15.2, Doküman 4 A9 kabulü.

Kullanım:
    uv run python scripts/detection_matrix.py RAPOR [RAPOR ...] [--ids T01,T02,...]
        [--min-ratio 0.85] [--min-runs 2]

RAPOR bir `report.json` ya da onu (alt dizinlerde) içeren bir koşu dizinidir; dizinde birden çok rapor
varsa en yenisi alınır.

Her rapor için beklenen hataları (`expected_findings.yaml`; `extra` dahil) bulgularla eşler: kural kimliği
aynı ve (varsa) `match` metni bulgunun başlığında/açıklamasında geçiyorsa "bulundu". `negative`
listesindekiler bulunmamalıdır. Kabul: en az `--min-runs` raporda oran ≥ `--min-ratio` ve hiç negatif yok.
Çıkış kodu 0 = kabul, 1 = ret.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import yaml

EXPECTED = Path(__file__).resolve().parents[1] / "test-targets/android/AegisTarget/expected_findings.yaml"
V01 = ("T01", "T02", "T03", "T04", "T05", "T07", "T08", "T16")


def _hit(item: dict[str, Any], findings: list[dict[str, Any]]) -> bool:
    needle = str(item.get("match") or "").lower()
    for finding in findings:
        rules = {finding["rule_id"], *(m["rule_id"] for m in finding.get("merged") or [])}
        if item["rule_id"] not in rules:
            continue
        parts = [finding.get("title", ""), finding.get("description", ""), *finding.get("other_messages", [])]
        text = " ".join(parts).lower()
        if not needle or needle in text:
            return True
    return False


def _report_path(path: Path) -> Path:
    if path.is_file():
        return path
    reports = sorted(path.rglob("report.json"), key=lambda p: p.stat().st_mtime)
    if not reports:
        raise SystemExit(f"{path}: report.json bulunamadı")
    return reports[-1]


def evaluate(report: dict[str, Any], expected: dict[str, Any], ids: tuple[str, ...]) -> dict[str, Any]:
    findings = list(report.get("findings") or [])
    items = {i["id"]: i for i in [*expected["expected"], *(expected.get("extra") or [])]}
    found = {tid: _hit(items[tid], findings) for tid in ids}
    negatives = [n for n in expected.get("negative") or [] if _hit(n, findings)]
    return {
        "found": found,
        "ratio": sum(found.values()) / len(ids) if ids else 1.0,
        "negatives": [f"{n['rule_id']} ({n.get('match', '')})" for n in negatives],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("reports", nargs="+", type=Path)
    parser.add_argument("--ids", default=",".join(V01))
    parser.add_argument("--min-ratio", type=float, default=0.85)
    parser.add_argument("--min-runs", type=int, default=2)
    parser.add_argument("--expected", type=Path, default=EXPECTED)
    args = parser.parse_args(argv)
    expected = yaml.safe_load(args.expected.read_text(encoding="utf-8"))
    ids = tuple(i.strip() for i in args.ids.split(",") if i.strip())
    passing = 0
    print("rapor".ljust(44) + " ".join(i.ljust(4) for i in ids) + "  oran  negatif")
    for path in map(_report_path, args.reports):
        result = evaluate(json.loads(path.read_text(encoding="utf-8")), expected, ids)
        ok = result["ratio"] >= args.min_ratio and not result["negatives"]
        passing += ok
        cells = " ".join(("✓" if result["found"][i] else "·").ljust(4) for i in ids)
        name = f"{path.parent.parent.name}/{path.parent.name}"[-43:]
        negatives = ", ".join(result["negatives"]) or "-"
        print(f"{name.ljust(44)}{cells}  %{result['ratio'] * 100:.0f}   {negatives}")
    accepted = passing >= args.min_runs
    verdict = "EVET" if accepted else "HAYIR"
    print(f"kabul: {verdict} ({passing}/{len(args.reports)} rapor eşiği geçti, gereken {args.min_runs})")
    return 0 if accepted else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    sys.exit(main())
