"""Windows'ta replay, küçültme ve diff kabulü (W-Faz 10): hatalı ve düzeltilmiş AegisTargetWin ile.

Kullanım (yalnız tek kullanımlık makinede; fareyi ve klavyeyi kullanır):
    uv run python scripts/win_replay_acceptance.py HATALI DUZELTILMIS CIKTI [--duration 240] [--seed 41]

1. Hatalı derlemede koşu; keşifte bulunan çökmelerden zinciri en kısa olan seçilir.
2. Replay: çökme `--attempts` denemenin en az yarısında yeniden üretilir.
3. Küçültme: zincir yeniden üretilir ve uzamaz. Bulgunun kendi zinciri üretmezse araç daha uzun zinciri
   dener (ADR 0103); o zaman ölçü odur.
4. Aynı zincir düzeltilmiş derlemede çökme üretmez (en az bir deneme gerçekten çalışır).
5. Düzeltilmiş derlemede koşu; `aegis diff` çökmeyi "kapanan" sayar, "süren" saymaz.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

HEDEF = Path(__file__).resolve().parents[1] / "test-targets/windows/AegisTargetWin"
KURALLAR = frozenset({"STAB-CRASH-001", "STAB-CRASH-002"})
_ORAN = re.compile(r": (\d+)/(\d+) denemede yeniden üretildi")


def pick(findings: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Keşif çökmeleri içinde zinciri en kısa olan (açılışta ve bileşen fazında bulunanlar sayılmaz)."""
    uygun = [f for f in findings if f["rule_id"] in KURALLAR and (f.get("repro") or {}).get("action_ids")]
    return min(uygun, key=lambda f: (len(f["repro"]["action_ids"]), f["finding_id"]), default=None)


def ratio(output: str) -> tuple[int, int]:
    """`aegis replay` çıktısındaki "2/3 denemede yeniden üretildi"; satır yoksa (0, 0)."""
    match = _ORAN.search(output)
    return (int(match[1]), int(match[2])) if match else (0, 0)


def aegis(*args: str, ok: tuple[int, ...] = (0, 1)) -> str:
    print("$ aegis", " ".join(args), flush=True)
    done = subprocess.run(
        [sys.executable, "-m", "aegis", *args],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    print(done.stdout, done.stderr, sep="", flush=True)
    if done.returncode not in ok:
        raise SystemExit(f"aegis {args[0]} çıkış kodu {done.returncode}")
    return done.stdout


def explore(artifact: Path, out: Path, duration: int, seed: int) -> Path:
    config = str(HEDEF / "aegis_setup_flows.yaml")
    aegis(
        *("run", "--platform", "windows", "--artifact", str(artifact), "--config", config),
        *("--duration", str(duration), "--seed", str(seed), "--allow-unisolated", "--out", str(out)),
    )
    return next(p.parent for p in out.glob("*/run.json"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("buggy", type=Path)
    parser.add_argument("fixed", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--duration", type=int, default=240)
    parser.add_argument("--seed", type=int, default=41)
    parser.add_argument("--attempts", type=int, default=3)
    args = parser.parse_args(argv)
    config = str(HEDEF / "aegis_setup_flows.yaml")
    common = ("--config", config, "--allow-unisolated")

    first = explore(args.buggy, args.out / "hatali", args.duration, args.seed)
    finding = pick(json.loads((first / "findings.json").read_text(encoding="utf-8")))
    if finding is None:
        print("KALDI: hatalı derlemede keşif çökmesi bulunamadı")
        return 1
    fid, before = str(finding["finding_id"]), len(finding["repro"]["action_ids"])
    print(f"seçilen bulgu: {fid} {finding['rule_id']} {finding['title']} ({before} adım)")

    attempts = ("--attempts", str(args.attempts))
    again = ratio(
        aegis("replay", str(first), "--until", fid, *attempts, *common, "--out", str(args.out / "replay"))
    )
    mini_out = args.out / "kucultme"
    aegis("minimize", str(first), "--finding", fid, "--max-attempts", "12", *common, "--out", str(mini_out))
    record = json.loads(next(mini_out.glob("*/minimize.json")).read_text(encoding="utf-8"))
    fixed_out = str(args.out / "replay-duzeltilmis")
    healed = ratio(
        aegis(
            *("replay", str(first), "--until", fid, *attempts, *common),
            *("--artifact", str(args.fixed), "--out", fixed_out),
        )
    )
    second = explore(args.fixed, args.out / "duzeltilmis", args.duration, args.seed)
    diff_json = args.out / "diff.json"
    aegis("diff", str(first), str(second), "--json", str(diff_json))
    diff = json.loads(diff_json.read_text(encoding="utf-8"))
    prints = {key: {row["fingerprint"] for row in diff[key]} for key in ("closed", "persisting")}

    minimal = len(record["minimal_action_ids"])
    tried = max(before, int(record["original_steps"]))
    checks = {
        f"replay çökmeyi yeniden üretti ({again[0]}/{again[1]})": again[0] > 0 and again[0] * 2 >= again[1],
        f"küçültme ({tried} -> {minimal} adım)": bool(record["reproduced"]) and minimal <= tried,
        f"düzeltilmiş derlemede üretilmedi ({healed[0]}/{healed[1]})": healed[0] == 0 and healed[1] > 0,
        "diff çökmeyi kapanan saydı": finding["fingerprint"] in prints["closed"]
        and finding["fingerprint"] not in prints["persisting"],
    }
    for name, passed in checks.items():
        print(f"{'GEÇTİ' if passed else 'KALDI'}: {name}")
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    raise SystemExit(main())
