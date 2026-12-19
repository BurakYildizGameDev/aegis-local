"""Windows kabul koşusunun pencere kapsamını, beklenen bulgularını ve kapalı oracle'larını denetler."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

EXPECTED = frozenset({"loginForm", "mainForm", "editorForm", "settingsForm", "nativeForm", "leakForm"})


def _events(run_dir: Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    logs = list(run_dir.rglob("events.jsonl")) if run_dir.is_dir() else []
    for path in logs:
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(event, dict):
                out.append(event)
    return out


def found_rules(run_dir: Path) -> set[str]:
    """Koşuda yeni bulgu olarak kaydedilen kural kimlikleri."""
    return {
        str(e["data"]["finding"]["rule_id"])
        for e in _events(run_dir)
        if e.get("kind") == "finding" and e.get("data", {}).get("new")
    }


def disabled_oracles(run_dir: Path) -> list[str]:
    """Sürücü yeteneği eksik olduğu için kapanan oracle'lar."""
    for e in _events(run_dir):
        data = e.get("data", {})
        if e.get("kind") == "technical" and data.get("name") == "oracles_disabled":
            return [str(o) for o in data.get("oracles", [])]
    return []


def coverage(run_dir: Path) -> tuple[float, set[str]]:
    names: set[str] = set()
    for event in _events(run_dir):
        if event.get("kind") != "screen_observed":
            continue
        data = event.get("data", {})
        if data.get("is_target_app") and data.get("window_name"):
            names.add(str(data["window_name"]))
    return len(names & EXPECTED) / len(EXPECTED), names


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--min", type=float, default=0.8, dest="minimum")
    parser.add_argument("--require-rule", action="append", default=[], help="Koşuda bulunması gereken kural")
    parser.add_argument("--no-disabled-oracles", action="store_true", help="Kapalı oracle olmamalı")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # Windows konsolu cp1252: Türkçe karakterler
    ratio, seen = coverage(args.run_dir)
    print(f"Windows ekran kapsamı: {ratio:.1%} ({len(seen & EXPECTED)}/{len(EXPECTED)})")
    print("Görülen hedef pencereler: " + ", ".join(sorted(seen)))
    ok = ratio >= args.minimum
    rules = found_rules(args.run_dir)
    missing = sorted(set(args.require_rule) - rules)
    print("Bulunan kurallar: " + ", ".join(sorted(rules)))
    if missing:
        print("EKSİK beklenen kurallar: " + ", ".join(missing))
        ok = False
    disabled = disabled_oracles(args.run_dir)
    if args.no_disabled_oracles and disabled:
        print("Kapalı oracle'lar: " + ", ".join(disabled))
        ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
