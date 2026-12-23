"""iOS çökmeleri: `.ips` raporu, uygulamanın hata çıktısı ve ana iş parçacığı örneği — ADR 0052 §5.

Uygulamanın kapandığı anında görülür; rapor ise 1 dakika kadar sonra yazılabilir. Objective-C istisnasında
yığın hata çıktısında hazırdır, rapor beklenmez.

`raw` biçimi (`stack_format: apple`): ilk satır istisna, sonra `at modül!işlev` (uygulama) ve
`in modül!işlev` (sistem) satırları. Sinyallerde ortak native biçim kullanılır.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from aegis.core.models import DeviceEvent, DeviceEventType

MAX_FRAMES = 60
MAX_RAW = 64 * 1024
_UNCAUGHT = re.compile(
    r"Terminating app due to uncaught exception '(?P<name>[^']+)', reason: '(?P<reason>.*?)'\n", re.DOTALL
)
_STDERR_FRAME = re.compile(
    r"^\s*\d+\s+(?P<module>.+?)\s+0x[0-9a-fA-F]+\s+(?P<symbol>.+?)(?: \+ \d+)?\s*$", re.MULTILINE
)
_SWIFT_FATAL = re.compile(r"^(?P<where>\S+?/[^:\n]+:\d+: )?Fatal error: (?P<reason>.+)$", re.MULTILINE)
_THROW = ("__exceptionPreprocess", "objc_exception_throw", "_objc_terminate", "+[NSException raise")


@dataclass(frozen=True)
class Frame:
    module: str
    symbol: str


def read_ips(path: Path) -> dict[str, Any] | None:
    """`.ips`: ilk satır özet, gerisi JSON gövde. Yazımı bitmemiş ya da bozuksa None."""
    try:
        _, _, body = path.read_text(encoding="utf-8", errors="replace").partition("\n")
        parsed = json.loads(body)
    except (OSError, ValueError, RecursionError):
        return None
    return parsed if isinstance(parsed, dict) else None


def find_report(folder: Path, pid: int, since: float) -> dict[str, Any] | None:
    """`since` (dosya zamanı, epoch) sonrasında yazılmış, bu sürece ait rapor."""
    try:
        paths = [p for p in folder.glob("*.ips") if p.stat().st_mtime >= since]
    except OSError:
        return None
    for path in sorted(paths):
        report = read_ips(path)
        if report is not None and report.get("pid") == pid:
            return report
    return None


def _report_frames(report: dict[str, Any], raw: Any) -> list[Frame]:
    images = report.get("usedImages") or []
    out = []
    for item in raw if isinstance(raw, list) else ():
        index = item.get("imageIndex")
        image = images[index] if isinstance(index, int) and 0 <= index < len(images) else {}
        out.append(Frame(str(image.get("name") or "?"), str(item.get("symbol") or "?")))
    return out[:MAX_FRAMES]


def event_from_report(report: dict[str, Any], app: str, at: float) -> DeviceEvent:
    exception = report.get("exception") or {}
    signal = str(exception.get("signal") or "SIG?")
    thrown = _report_frames(report, report.get("lastExceptionBacktrace"))
    if thrown:
        notes = "\n".join(str(x) for lines in (report.get("asi") or {}).values() for x in lines)
        found = _UNCAUGHT.search(notes + "\n")
        name, reason = (found["name"], found["reason"]) if found else ("NSException", notes)
        return _managed(name, reason, thrown, app, at, report.get("pid"), "ips")
    index = report.get("faultingThread")
    threads = report.get("threads") or []
    thread = threads[index] if isinstance(index, int) and 0 <= index < len(threads) else {}
    detail = " ".join(str(exception.get(k) or "") for k in ("type", "subtype")).strip()
    return _native(signal, detail, _report_frames(report, thread.get("frames")), at, report.get("pid"), "ips")


def event_from_signal(signal: str, pid: int, at: float) -> DeviceEvent:
    """Rapor zamanında yazılmadı; yalnızca sinyal biliniyor."""
    return _native(signal, "", [], at, pid, "exit")


def event_from_stderr(text: str, app: str, pid: int, at: float) -> DeviceEvent | None:
    """Yakalanmamış Objective-C istisnası: ad, neden ve yığın uygulamanın hata çıktısındadır."""
    match = next(reversed(list(_UNCAUGHT.finditer(text))), None)
    if match is None:
        return None
    frames = [Frame(m["module"].strip(), m["symbol"]) for m in _STDERR_FRAME.finditer(text, match.end())]
    return _managed(match["name"], match["reason"], frames[:MAX_FRAMES], app, at, pid, "stderr")


def swift_fatal(text: str) -> str | None:
    """Swift `fatalError`/zorla açma iletisi; yığın yalnız rapordadır."""
    found = next(reversed(list(_SWIFT_FATAL.finditer(text))), None)
    return found["reason"].strip()[:500] if found else None


def _managed(
    name: str, reason: str, frames: list[Frame], app: str, at: float, pid: Any, source: str
) -> DeviceEvent:
    kept = [f for f in frames if not f.symbol.startswith(_THROW)]
    lines = [f"  {'at' if f.module == app else 'in'} {f.module}!{f.symbol}" for f in kept]
    return DeviceEvent(
        type=DeviceEventType.CRASH_MANAGED,
        timestamp=at,
        pid=pid if isinstance(pid, int) else None,
        summary=f"{name}: {reason}"[:300],
        raw="\n".join([f"{name}: {reason[:1000]}", *lines])[:MAX_RAW],
        metadata={"stack_format": "apple", "exception": name, "source": source},
    )


def _native(signal: str, detail: str, frames: list[Frame], at: float, pid: Any, source: str) -> DeviceEvent:
    numbers = {"SIGABRT": 6, "SIGBUS": 10, "SIGSEGV": 11, "SIGTRAP": 5, "SIGILL": 4, "SIGKILL": 9}
    lines = [f"signal {numbers.get(signal, 0)} ({signal}) {detail}".rstrip()]
    for index, frame in enumerate(frames):
        module = frame.module.replace(" ", "_")
        lines.append(f"  #{index:02d} pc 0 {module} ({frame.symbol.split('(', 1)[0]})")
    return DeviceEvent(
        type=DeviceEventType.CRASH_NATIVE,
        timestamp=at,
        pid=pid if isinstance(pid, int) else None,
        summary=f"{signal} {detail}".strip()[:300],
        raw="\n".join(lines)[:MAX_RAW],
        metadata={"signal": signal, "source": source},
    )


def main_thread_busy(sample: str) -> list[str] | None:
    """`sample <pid>` çıktısı → ana iş parçacığı olay beklemiyorsa yığını (en alttan en üste), bekliyorsa
    None. Yavaş yanıt tek başına donma sayılmaz: Mac'in kendisi de takılabilir. Ekran ağacını da ana iş
    parçacığı hazırlar (`AXRuntime`); o sıradaki meşguliyet aracın kendi isteğidir."""
    lines = sample.splitlines()
    start = next((i for i, line in enumerate(lines) if "com.apple.main-thread" in line), None)
    if start is None:
        return None
    stack: list[str] = []
    depth = -1
    for line in lines[start + 1 :]:
        match = re.match(
            r"^(?P<lead>[\s+!:|]*)(?P<count>\d+)\s+(?P<symbol>.+?)\s+\(in (?P<module>[^)]+)\)", line
        )
        if match is None or re.match(r"^\s+\d+ Thread_", line):
            break
        if len(match["lead"]) <= depth:
            break  # ilk (en ağır) dal yeter
        depth = len(match["lead"])
        stack.append(f"{match['module']}!{match['symbol']}")
    if not stack or any("__CFRunLoopServiceMachPort" in f or f.startswith("AXRuntime!") for f in stack):
        return None
    return stack[::-1]


def runs_app_code(stack: list[str], executable: str) -> bool:
    """Yığında uygulamanın kendi kodu çalışıyor mu? Giriş noktası (`main` ve altı) her yığında vardır."""
    entry = next((i for i, f in enumerate(stack) if f.endswith(("!UIApplicationMain", "!main"))), len(stack))
    return any(frame.split("!")[0].split(".")[0] == executable for frame in stack[:entry])
