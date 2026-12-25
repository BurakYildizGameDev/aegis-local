"""Resmi süreç çıkış sebebi (`ApplicationExitInfo`, API 30+) — TDD-2 §6.8.

`dumpsys activity exit-info <pkg>` çıktısı sürümden sürüme değişir; ayrıştırıcı **toleranslıdır**:
bilinen alanlar tiplenir, bilinmeyenler `extra`'ya girer, çözülemeyen kayıt ham metniyle saklanır.
Sebep önce sayısal koddan (kararlı API sabiti), yoksa parantez içindeki metinden eşlenir.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from aegis.core.errors import DriverError
from aegis.core.models import DeviceEvent, DeviceEventType
from aegis.drivers.android.adb import AdbClient
from aegis.drivers.android.logcat import BACKGROUND_START_REFUSED, CACHED_TRIM

# android.app.ApplicationExitInfo.REASON_* (API 30–34)
REASONS: dict[int, str] = {
    0: "UNKNOWN",
    1: "EXIT_SELF",
    2: "SIGNALED",
    3: "LOW_MEMORY",
    4: "CRASH",
    5: "CRASH_NATIVE",
    6: "ANR",
    7: "INITIALIZATION_FAILURE",
    8: "PERMISSION_CHANGE",
    9: "EXCESSIVE_RESOURCE_USAGE",
    10: "USER_REQUESTED",
    11: "USER_STOPPED",
    12: "DEPENDENCY_DIED",
    13: "OTHER",
    14: "FREEZER",
    15: "PACKAGE_STATE_CHANGE",
    16: "PACKAGE_UPDATED",
}
_TEXT_REASONS = {
    "APP CRASH(EXCEPTION)": "CRASH",
    "APP CRASH(NATIVE)": "CRASH_NATIVE",
    "USER REQUESTED": "USER_REQUESTED",
    "USER STOPPED": "USER_STOPPED",
    "LOW MEMORY": "LOW_MEMORY",
    "EXIT SELF": "EXIT_SELF",
}
# Araç dışında da olabilen ama çökme sayılmayan "beklenen" sebepler.
# İzin geri alınınca ve bağlı olunan sistem sağlayıcısı ölünce süreci Android bitirir: hata onun değil
# (kör tur: Etar'da kesin alarm izni, Anti-Vocale'de indirme sağlayıcısı).
BENIGN = frozenset(
    {
        "USER_REQUESTED",
        "USER_STOPPED",
        "EXIT_SELF",
        "PACKAGE_UPDATED",
        "PACKAGE_STATE_CHANGE",
        "PERMISSION_CHANGE",
        "DEPENDENCY_DIED",
    }
)

_RECORD = re.compile(r"^\s*ApplicationExitInfo #\d+:\s*$", re.MULTILINE)
_REASON = re.compile(r"\breason=(?P<code>-?\d+)?\s*(?:\((?P<text>[^)]*)\))?")
_SUBREASON = re.compile(r"\bsubreason=(?P<code>-?\d+)?\s*(?:\((?P<text>[^)]*)\))?")
_TIMESTAMP = re.compile(r"\btimestamp=(?P<ts>\d{4}-\d\d-\d\d \d\d:\d\d:\d\d(?:\.\d+)?)")
_DESCRIPTION = re.compile(r"\bdescription=(?P<d>.*?)(?=\s+state=|\s+trace=|\s*$)", re.MULTILINE)
_KV = re.compile(r"\b(?P<k>[a-zA-Z]+)=(?P<v>[^\s]+)")
_SIZE = re.compile(r"^(?P<n>\d+(?:\.\d+)?)(?P<unit>[KMG]B)?$")


@dataclass(frozen=True)
class ExitRecord:
    pid: int | None
    reason: str  # REASONS değerlerinden biri ya da "UNKNOWN"
    reason_code: int | None
    subreason: str = ""
    status: int | None = None
    timestamp: str = ""
    process: str = ""
    description: str = ""
    importance: int | None = None
    pss_kb: int | None = None
    rss_kb: int | None = None
    raw: str = ""
    extra: dict[str, str] = field(default_factory=dict)

    @property
    def is_crash(self) -> bool:
        return self.reason in ("CRASH", "CRASH_NATIVE", "ANR")


def _size_kb(value: str | None) -> int | None:
    match = _SIZE.match(value or "")
    if not match:
        return None
    number = float(match["n"])
    factor = {"KB": 1, "MB": 1024, "GB": 1024 * 1024}.get(match["unit"] or "", 1)
    return int(number * factor)


def _int(value: str | None) -> int | None:
    try:
        return int(value) if value is not None else None
    except ValueError:
        return None


def _parse_record(text: str) -> ExitRecord:
    pairs = {m["k"]: m["v"] for m in _KV.finditer(text)}
    reason_match = _REASON.search(text)
    code = _int(reason_match["code"]) if reason_match else None
    label = (reason_match["text"] or "").strip() if reason_match else ""
    reason = REASONS.get(code, "") if code is not None else ""
    if not reason:
        reason = _TEXT_REASONS.get(label.upper(), label.upper().replace(" ", "_") or "UNKNOWN")
    sub = _SUBREASON.search(text)
    desc = _DESCRIPTION.search(text)
    description = (desc["d"].strip() if desc else "") or ""
    ts = _TIMESTAMP.search(text)
    known = {
        "pid",
        "reason",
        "subreason",
        "status",
        "timestamp",
        "process",
        "description",
        "importance",
        "pss",
        "rss",
    }
    return ExitRecord(
        pid=_int(pairs.get("pid")),
        reason=reason,
        reason_code=code,
        subreason=(sub["text"] or "").strip() if sub else "",
        status=_int(pairs.get("status")),
        timestamp=ts["ts"] if ts else "",
        process=pairs.get("process", ""),
        description="" if description == "null" else description,
        importance=_int(pairs.get("importance")),
        pss_kb=_size_kb(pairs.get("pss")),
        rss_kb=_size_kb(pairs.get("rss")),
        raw=text.strip(),
        extra={k: v for k, v in pairs.items() if k not in known},
    )


def parse_exit_info(text: str, package: str | None = None) -> list[ExitRecord]:
    """`dumpsys activity exit-info` çıktısı → kayıtlar (en yeni önce, dumpsys sırası korunur)."""
    headers = list(_RECORD.finditer(text))
    records: list[ExitRecord] = []
    for i, header in enumerate(headers):
        start = header.end()
        end = headers[i + 1].start() if i + 1 < len(headers) else len(text)
        chunk = text[start:end]
        # Sonraki paket/uid başlığı kayda karışmasın.
        chunk = re.split(r"^\s*(?:package:|Historical Process Exit)", chunk, maxsplit=1, flags=re.MULTILINE)[
            0
        ]
        record = _parse_record(chunk)
        if (
            package is None
            or not record.process
            or record.process == package
            or record.process.startswith(package + ":")
        ):
            records.append(record)
    return records


def fetch(adb: AdbClient, package: str, timeout_s: float = 15.0) -> list[ExitRecord] | None:
    """API 30+. Komut desteklenmiyor/başarısızsa None (çağıran `exit_info_unavailable` bildirir)."""
    try:
        result = adb.shell("dumpsys", "activity", "exit-info", package, timeout_s=timeout_s, check=False)
    except DriverError:
        return None
    if result.rc != 0 or "Unknown" in result.stdout[:200]:
        return None
    return parse_exit_info(result.stdout, package)


_DEATH_TYPES = {
    "CRASH": DeviceEventType.CRASH_MANAGED,
    "CRASH_NATIVE": DeviceEventType.CRASH_NATIVE,
    "ANR": DeviceEventType.ANR,
    "LOW_MEMORY": DeviceEventType.OOM_KILL,
}


def record_for(records: list[ExitRecord], pid: int | None) -> ExitRecord | None:
    if pid is None:
        return None
    return next((r for r in records if r.pid == pid), None)


def enrich_process_death(event: DeviceEvent, records: list[ExitRecord]) -> DeviceEvent | None:
    """`PROCESS_DIED`/`OOM_KILL` olayını resmi sebeple zenginleştirir.

    - Logcat çökmeyi kaçırdıysa (akış kopması) exit-info `CRASH`/`CRASH_NATIVE`/`ANR` → doğru tür.
    - `LOW_MEMORY` → `OOM_KILL`.
    - Beklenen sebepler (`USER_REQUESTED`, `EXIT_SELF`…) → None: bulgu değil, olay düşer.
    - Kayıt yoksa olay değişmeden döner.
    """
    record = record_for(records, event.pid)
    if record is None:
        return event
    if record.reason in BENIGN:
        return None
    if record.reason == "OTHER" and CACHED_TRIM.search(record.description or ""):
        return None  # sistemin boş süreci budaması (am_kill akışı kopmuş olsa bile)
    metadata = {
        **event.metadata,
        "exit_reason": record.reason,
        "exit_subreason": record.subreason,
        "exit_status": record.status,
        "exit_description": record.description,
    }
    new_type = _DEATH_TYPES.get(record.reason, event.type)
    summary = event.summary
    raw = event.raw
    if new_type is DeviceEventType.CRASH_MANAGED and BACKGROUND_START_REFUSED.search(record.raw):
        metadata["background_start_refused"] = True
    if new_type is not event.type:
        summary = f"exit-info: {record.reason}" + (f" ({record.description})" if record.description else "")
        raw = record.raw
        metadata["source"] = "exit_info"
        metadata.setdefault("confirmed_by", [])
        if new_type is DeviceEventType.CRASH_NATIVE:
            metadata["signal"] = _signal_name(record.status)
    return event.model_copy(update={"type": new_type, "summary": summary, "raw": raw, "metadata": metadata})


_SIGNALS = {6: "SIGABRT", 11: "SIGSEGV", 7: "SIGBUS", 4: "SIGILL", 8: "SIGFPE", 9: "SIGKILL"}


def _signal_name(status: int | None) -> str:
    return _SIGNALS.get(status or -1, "SIG?")
