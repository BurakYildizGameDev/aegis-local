"""Windows kabul koşusunun pencere kapsamını ölçer."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

EXPECTED = frozenset({"loginForm", "mainForm", "editorForm", "settingsForm", "nativeForm", "leakForm"})


def coverage(run_dir: Path) -> tuple[float, set[str]]:
    names: set[str] = set()
    logs = list(run_dir.rglob("events.jsonl")) if run_dir.is_dir() else []
    for path in logs:
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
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
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # Windows konsolu cp1252: Türkçe karakterler
    ratio, seen = coverage(args.run_dir)
    print(f"Windows ekran kapsamı: {ratio:.1%} ({len(seen & EXPECTED)}/{len(EXPECTED)})")
    print("Görülen hedef pencereler: " + ", ".join(sorted(seen)))
    return 0 if ratio >= args.minimum else 1


if __name__ == "__main__":
    sys.exit(main())
