"""Yol haritası Ek B "kırmızı çizgi" kontrolleri ve altın kurallar (K1, K3, K5, K6, K7).

import-linter import sınırlarını denetler; buradaki kurallar import ile yakalanamayan
kaçakları (metin düzeyinde) yakalar. Boş depoda yeşildir; kuralların gerçekten
çalıştığı, her kural için bilerek ihlal içeren örnek dosyalarla ayrıca test edilir.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src" / "aegis"

_ANDROID_WORDS = re.compile(r"\b(adb|logcat|uiautomator2?|androguard)\b", re.IGNORECASE)
_GLOBAL_NONDETERMINISM = re.compile(
    r"\buuid[14]\s*\(|\bos\.urandom\s*\(|\bsecrets\.\w+\s*\("
    r"|\btime\.(time|time_ns|monotonic|monotonic_ns|perf_counter|perf_counter_ns|sleep)\s*\("
    r"|\bdatetime\.(now|utcnow|today)\s*\(|\bdate\.today\s*\("
    r"|\brandom\.(random|randint|randrange|choice|choices|shuffle|uniform|sample|seed|getrandbits)\s*\("
)
_SETTINGS_PUT = re.compile(r"settings[\"',\s]+put\b")
_SHELL_TRUE = re.compile(r"\bshell\s*=\s*True\b")
_SUBPROCESS = re.compile(r"^\s*(import subprocess|from subprocess import)", re.MULTILINE)
_ADB_LITERAL = re.compile(r"[\"']adb[\"']")
_HTTP_CLIENT = re.compile(
    r"^\s*(?:import|from) (?:httpx|requests|aiohttp|urllib3|urllib\.request)\b", re.MULTILINE
)
_SEVERITY = re.compile(r"\bSeverity\b")


@dataclass(frozen=True)
class Rule:
    rule_id: str
    description: str
    scopes: tuple[str, ...]  # src/aegis'e göre klasörler; () = tüm paket
    allowed: tuple[str, ...] = ()  # src/aegis'e göre izinli dosyalar

    def applies_to(self, rel: str) -> bool:
        if rel in self.allowed:
            return False
        return not self.scopes or any(rel.startswith(s + "/") for s in self.scopes)

    def violates(self, text: str) -> bool:
        match self.rule_id:
            case "K1":
                return bool(_ANDROID_WORDS.search(text))
            case "K3":
                return bool(_GLOBAL_NONDETERMINISM.search(text))
            case "K5":
                return bool(_SETTINGS_PUT.search(text))
            case "K6":
                return bool(_SEVERITY.search(text))
            case "K7":
                return bool(_SHELL_TRUE.search(text))
            case "K8":
                return bool(_HTTP_CLIENT.search(text))
            case "ADB":
                return bool(_SUBPROCESS.search(text) and _ADB_LITERAL.search(text))
        raise AssertionError(self.rule_id)


RULES: tuple[Rule, ...] = (
    Rule(
        "K1",
        "engine/oracles/reporting içinde Android kavramı (adb, logcat, uiautomator, androguard)",
        ("engine", "oracles", "reporting"),
    ),
    Rule(
        "K3",
        "motor kodunda global rastgelelik/zaman/bekleme (RunContext.rng, Clock.now/sleep kullanılmalı)",
        ("engine", "oracles"),
    ),
    Rule(
        "K5",
        "guard'sız 'settings put' (yalnızca drivers/android/device_state.py)",
        (),
        ("drivers/android/device_state.py",),
    ),
    Rule("K6", "oracle veya statik kural şiddet (Severity) belirliyor (ADR 0006)", ("oracles", "static")),
    Rule("K7", "shell=True yasak", ()),
    Rule(
        "K8",
        "HTTP istemcisi yalnızca ScopeGuard'lı kapıda (network/scope_guard.py) ve yerel LLM'de",
        (),
        ("network/scope_guard.py", "llm/ollama.py"),
    ),
    Rule(
        "ADB",
        "subprocess ile adb çağrısı yalnızca drivers/android/adb.py'de",
        (),
        ("drivers/android/adb.py",),
    ),
)


def find_violations(root: Path, rules: tuple[Rule, ...] = RULES) -> list[str]:
    found: list[str] = []
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        text = path.read_text(encoding="utf-8")
        found.extend(
            f"{rule.rule_id}: {rel} — {rule.description}"
            for rule in rules
            if rule.applies_to(rel) and rule.violates(text)
        )
    return found


def test_source_tree_respects_red_lines() -> None:
    assert SRC.is_dir()
    assert find_violations(SRC) == []


# ---------------------------------------------------------------- kuralların kendisinin testi
_VIOLATIONS = {
    "K1": ("engine/orchestrator.py", "# logcat satırlarını oku\n"),
    "K3": ("engine/budget.py", "import time\nstart = time.time()\n"),
    "K5": ("drivers/android/input.py", 'adb.shell("settings", "put", "system", "user_rotation", "1")\n'),
    "K6": ("oracles/crash.py", "from aegis.core.findings import Severity\n"),
    "K7": ("drivers/android/emulator.py", "subprocess.run(cmd, shell=True)\n"),
    "K8": ("network/authz/tester.py", "def f() -> None:\n    import httpx\n"),
    "ADB": ("drivers/android/logcat.py", 'import subprocess\nsubprocess.run(["adb", "logcat"])\n'),
}

_ALLOWED = {
    "K5": ("drivers/android/device_state.py", 'adb.shell("settings", "put", "global", "x", "0")\n'),
    "ADB": ("drivers/android/adb.py", 'import subprocess\nsubprocess.run(["adb", "devices"])\n'),
    "K8": ("network/scope_guard.py", "import httpx\n"),
    "K1": ("drivers/android/logcat.py", "# logcat okuyucu — sürücüde serbest\n"),
    "K3": ("core/clock.py", "import time\nnow = time.monotonic()\n"),
}


def _write(root: Path, rel: str, text: str) -> None:
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


@pytest.mark.parametrize("rule_id", sorted(_VIOLATIONS))
def test_rule_catches_violation(tmp_path: Path, rule_id: str) -> None:
    rel, text = _VIOLATIONS[rule_id]
    _write(tmp_path, rel, text)
    violations = find_violations(tmp_path)
    assert any(v.startswith(f"{rule_id}: {rel}") for v in violations), violations


@pytest.mark.parametrize("rule_id", sorted(_ALLOWED))
def test_rule_allows_permitted_location(tmp_path: Path, rule_id: str) -> None:
    rel, text = _ALLOWED[rule_id]
    _write(tmp_path, rel, text)
    assert find_violations(tmp_path) == []


@pytest.mark.parametrize(
    "snippet",
    [
        "time.sleep(0.3)",
        "t = time.perf_counter()",
        "datetime.utcnow()",
        "uuid.uuid1()",
        "os.urandom(8)",
        "secrets.token_hex(4)",
        "date.today()",
    ],
)
def test_k3_catches_hidden_nondeterminism(tmp_path: Path, snippet: str) -> None:
    _write(tmp_path, "engine/orchestrator.py", snippet + "\n")
    assert any(v.startswith("K3") for v in find_violations(tmp_path))


def test_k6_also_covers_static_rules(tmp_path: Path) -> None:
    _write(tmp_path, "static/android_rules/manifest.py", "severity = Severity.HIGH\n")
    assert any(v.startswith("K6: static/") for v in find_violations(tmp_path))


def test_rng_from_run_context_is_not_flagged(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "engine/strategies/random_walk.py",
        "def pick(rng: random.Random):\n    return rng.random(), ctx.rng('explorer').choice([1])\n",
    )
    assert find_violations(tmp_path) == []
