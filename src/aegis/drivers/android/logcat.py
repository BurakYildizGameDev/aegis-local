"""Logcat olay toplama — TDD-2 §6.7.

Üç katman:

1. **Saf ayrıştırıcılar** — `parse_line` (`-v epoch` biçimi), `parse_am_event` (events buffer) ve
   fixture'larla test edilen kolaylık fonksiyonları `parse_crash_buffer`, `parse_events_buffer`,
   `parse_anr_main`.
2. **`EventAssembler`** — saatsiz, deterministik durum makinesi. Akışlardan gelen satırları bloklara
   toplar (Java çökmesi, native tombstone, `ANR in`), `am_*` olaylarıyla **tek olaya birleştirir**
   (`pid` + zaman penceresi) ve hedef paket dışındaki süreçleri eler (ör. boot sırasında çöken
   systemui). Zaman yalnızca satırların cihaz zaman damgasından ve `poll(now)` argümanından gelir.
3. **`LogcatHub`** — üç okuyucu thread (`crash`, `events`, `main`); akış koparsa üstel geri çekilmeyle
   (0.5 → 8 sn) `-T <son zaman>` ile yeniden başlar ve `log_stream_restarted` bildirimi bırakır
   (ADR 0018). Thread'ler yalnızca kuyruğa yazar; ayrıştırma `drain` çağıranın thread'inde olur
   (ADR 0004).

`logcat --pid` kullanılmaz: uygulama yeniden başlayınca PID değişir. Hedef süreç, satırın içindeki
süreç adından (`Process: <pkg>`, `>>> <pkg> <<<`, `ANR in <pkg>`, `am_*` alanı) tanınır.
"""

from __future__ import annotations

import collections
import contextlib
import queue
import re
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from typing import IO, Any, Protocol

from aegis.core.fingerprint import anr_category
from aegis.core.models import DeviceEvent, DeviceEventType
from aegis.core.textsearch import AhoCorasick
from aegis.drivers.android.adb import AdbClient

BACKGROUND_START_REFUSED = re.compile(
    r"^(?:Caused by: )?(?:"
    r"android\.app\.(?:Background|Foreground)ServiceStartNotAllowedException\b"  # API 31+
    r"|java\.lang\.IllegalStateException: Not allowed to start service Intent"  # API 26-30
    r")",
    re.MULTILINE,
)

RAW_LIMIT = 64 * 1024
CRASH_SILENCE_S = 0.5  # blok sonu: aynı kaynaktan 500 ms sessizlik
DEDUP_WINDOW_S = 2.0  # çökme bloğu ↔ am_crash eşleme penceresi
ANR_WINDOW_S = 10.0  # am_anr ↔ "ANR in" bloğu (trace dökümü saniyeler sürebilir)
# Yüklü cihazda "ANR in" bloğu daha da geç gelebilir (cihaz testi 51643485021'deki çift kaydın açıklaması):
# tek başına yayımlanmış am_anr'nin bloğu bu süre boyunca aynı donma sayılır.
LATE_ANR_S = 60.0
HOLD_S = 2.5  # am_* ve ölüm adayları eşleşme için bu kadar bekletilir
LIBC_FALLBACK_S = 3.0  # DEBUG tombstone gelmezse libc "Fatal signal" satırı tek başına olay olur
ANR_BLOCK_MAX_LINES = 60

CONTEXT_LINES = 20_000  # kanıt log penceresi için okuyucuda tutulan en fazla satır
# Log penceresine giren akışlar: `FATAL EXCEPTION` + stack yalnızca crash tamponunda (main/system'de yok).
CONTEXT_STREAMS = frozenset({"main", "crash"})
STREAMS: dict[str, tuple[str, ...]] = {
    "crash": ("logcat", "-b", "crash", "-v", "epoch"),
    "events": (
        *("logcat", "-b", "events", "-v", "epoch"),
        *("am_anr:*", "am_crash:*", "am_proc_died:*", "am_proc_start:*", "am_kill:*", "*:S"),
    ),
    "main": ("logcat", "-b", "main,system", "-v", "epoch"),
}

_LINE = re.compile(
    r"^\s*(?P<ts>\d+\.\d+)\s+(?P<pid>\d+)\s+(?P<tid>\d+)\s+(?P<level>[VDIWEFAS])\s+"
    r"(?P<tag>[^:]*?)\s*: ?(?P<msg>.*)$"
)
_PROCESS = re.compile(r"^Process: (?P<proc>\S+?),? PID: (?P<pid>\d+)")
# ACRA'nın yakaladığı istisna. Kotlin eşyordamında istisna uygulamanın işleyicisine doğrudan verilir, sistemin
# "FATAL EXCEPTION" satırı hiç yazılmaz; çökmenin tek kaydı budur (ADR 0099).
_ACRA = re.compile(r"^ACRA caught an? \S+ for (?P<proc>\S+)$")
_EXC = re.compile(r"^(?:Caused by:\s*)?(?P<cls>[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)+)(?::\s*(?P<msg>.*))?$")
_NATIVE_PID = re.compile(r"pid: (?P<pid>\d+), tid: \d+, name: .*?>>> (?P<proc>\S+) <<<")
_SIGNAL = re.compile(r"signal (?P<num>\d+) \((?P<sig>SIG\w+)\)")
_ABORT = re.compile(r"Abort message: '(?P<msg>.*)'")
_LIBC_FATAL = re.compile(
    r"Fatal signal (?P<num>\d+) \((?P<sig>SIG\w+)\).*?pid (?P<pid>\d+) \((?P<name>[^)]*)\)"
)
# `Process.killProcess(myPid())`: uygulama kendini kapatıyor (Godot oyunu geri tuşunda böyle çıkar).
# exit-info bunu `SIGNALED` yazar; EXIT_SELF ile aynı anlama gelir. Satırı süreç kendisi yazar.
_SENT_SIGNAL = re.compile(r"^Sending signal\. PID: (?P<pid>\d+) SIG: 9$")
# Yerel çökmede dökümü almak için süreç kendi kopyasını açar: birkaç saniye aynı adla `pidof`'ta görünür.
CRASH_COPY_S = 10.0
_COMPONENT = re.compile(r"\b(?P<pkg>[A-Za-z]\w*(?:\.\w+)+)/(?P<cls>[\w.$]+)")
_ANR_IN = re.compile(r"^ANR in (?P<proc>\S+)(?: \((?P<component>[^)]+)\))?")
# Hedef uygulamanın dış bir web adresini açması: `START u0 {act=… dat=https://host/... cmp=pkg/cls} … from
# uid N`. Sistem adresin yolunu ve sorgusunu kendisi gizler; host yeterlidir.
_START = re.compile(r"^START u\d+ \{(?P<intent>.*)\} (?:with \S+ )?from uid (?P<uid>\d+)")
_WEB_DATA = re.compile(r"\bdat=(?P<scheme>https?)://(?P<host>[^/\s:?#}]+)")
_START_CMP = re.compile(r"\bcmp=(?P<pkg>[^/\s}]+)/")
_LMK = re.compile(r"lmk|low ?mem|oom|lowmemorykiller", re.IGNORECASE)
# Sistemin arka plandaki boş/önbellekteki süreci budaması (ActivityManager `am_kill` sebebi, exit-info OTHER
# açıklaması): ekranı ve servisi olmayan süreç olağan yaşam döngüsünde öldürülür, kullanıcı fark etmez
# (A17 körlemesine tur). Bulgu değildir.
CACHED_TRIM = re.compile(r"^\s*(too many (empty|cached)|(empty|cached) #\d+|trim empty)", re.IGNORECASE)


# ---------------------------------------------------------------- satırlar
@dataclass(frozen=True)
class LogLine:
    ts: float  # cihaz epoch saniyesi
    pid: int
    tid: int
    level: str
    tag: str
    msg: str


def parse_line(line: str) -> LogLine | None:
    """`-v epoch` satırı; başlık (`--------- beginning of crash`) ve bozuk satırlar → None."""
    match = _LINE.match(line.rstrip("\r\n"))
    if not match:
        return None
    return LogLine(
        ts=float(match["ts"]),
        pid=int(match["pid"]),
        tid=int(match["tid"]),
        level=match["level"],
        tag=match["tag"].strip(),
        msg=match["msg"],
    )


def _enrich(event: DeviceEvent, am: AmEvent) -> None:
    """Crash buffer'da yalnızca başlık kaldıysa ("FATAL EXCEPTION", "Process:") istisna sınıfı ve mesajı
    am_crash'ten alınır. A17 geniş turunda kendi hata işleyicisi olan bir uygulamanın çökmesi böyle
    "unknown" başlıkla raporlandı. Olay değişmez: metadata işaretlenir, `_with_am_line` kopyasını üretir."""
    if am.tag != "am_crash" or event.type is not DeviceEventType.CRASH_MANAGED:
        return
    exception = am.fields.get("exception", "").strip()
    if not exception or exception == "Native crash" or event.metadata.get("exception"):
        return
    event.metadata["exception"] = event.metadata["root_exception"] = exception
    event.metadata["am_line"] = f"{exception}: {am.fields.get('message', '').strip()}".strip(": ")


def _with_am_line(event: DeviceEvent) -> DeviceEvent:
    line = event.metadata.pop("am_line", None)
    if not line:
        return event
    raw = f"{event.raw}\n{line}" if event.raw else line
    return event.model_copy(update={"summary": line[:300], "raw": _cap(raw)})


@dataclass(frozen=True)
class AmEvent:
    """Events buffer kaydı (`am_crash: [...]`)."""

    tag: str
    ts: float
    pid: int
    process: str
    fields: dict[str, str]


def _split_am(tag: str, inner: str) -> tuple[int, str, dict[str, str]] | None:
    if tag == "am_crash":
        # API 31+: [pid, user, process, flags, exception, message…, file, line, recoverable]
        # API 30:  [pid, user, process, flags, exception, message…, file, line]
        # Mesajda virgül olabilir: baştan 5, sondan 2–3 alan alınır, kalan mesajdır.
        parts = inner.split(",")
        tail = 3 if len(parts) >= 9 and parts[-1].strip().isdigit() and parts[-2].strip().isdigit() else 2
        if len(parts) < 6 + tail - 1 or not parts[-tail + 1].strip().lstrip("-").isdigit():
            return None
        middle = parts[4:-tail]
        if not middle:
            return None
        fields = {
            "exception": middle[0],
            "message": ",".join(middle[1:]),
            "file": parts[-tail],
            "line": parts[-tail + 1],
        }
        return int(parts[0]), parts[2], fields
    if tag == "am_anr":
        parts = inner.split(",", 4)  # [user, pid, process, flags, reason]
        return (int(parts[1]), parts[2], {"reason": parts[4]}) if len(parts) == 5 else None
    if tag == "am_kill":
        parts = inner.split(",", 4)  # [user, pid, process, adj, reason]
        return (int(parts[1]), parts[2], {"adj": parts[3], "reason": parts[4]}) if len(parts) == 5 else None
    if tag == "am_proc_start":
        parts = inner.split(",", 5)  # [user, pid, uid, process, type, component]
        if len(parts) < 5:
            return None
        return int(parts[1]), parts[3], {"type": parts[4], "component": parts[5] if len(parts) > 5 else ""}
    if tag == "am_proc_died":
        parts = inner.split(",")  # [user, pid, process, oom_adj?, proc_state?]
        return (int(parts[1]), parts[2], {}) if len(parts) >= 3 else None
    return None


def parse_am_event(line: LogLine) -> AmEvent | None:
    msg = line.msg.strip()
    if not line.tag.startswith("am_") or not (msg.startswith("[") and msg.endswith("]")):
        return None
    try:
        split = _split_am(line.tag, msg[1:-1])
    except ValueError:
        return None
    if split is None:
        return None
    pid, process, fields = split
    return AmEvent(tag=line.tag, ts=line.ts, pid=pid, process=process.strip(), fields=fields)


def belongs_to(process: str, package: str) -> bool:
    """`com.x` ve `com.x:remote` hedefe aittir; `com.x.helper` ayrı uygulamadır."""
    return process == package or process.startswith(package + ":")


def _cap(text: str) -> str:
    if len(text) <= RAW_LIMIT:
        return text
    return text[:RAW_LIMIT] + f"\n… [{len(text) - RAW_LIMIT} karakter kesildi]"


# ---------------------------------------------------------------- PID takibi
@dataclass
class PidTracker:
    """Hedef paketin PID'leri (`am_proc_start` + periyodik `pidof`) ve aracın kendi öldürdükleri.

    `pidof` birden çok PID döndürebilir: çökmeden hemen sonra sistem uygulamayı yeniden başlatırken
    eski süreç henüz toplanmamıştır ve sıra değişkendir (API 30'da ölçüldü). Ölüm bu yüzden tek bir
    "şu anki PID" değişiminden değil, canlı küme farkından çıkarılır.
    """

    current: int | None = None
    known: set[int] = field(default_factory=set)
    tool_killed: set[int] = field(default_factory=set)
    announced: set[int] = field(default_factory=set)  # `am_proc_start` ile bildirilenler
    alive: set[int] = field(default_factory=set)
    _order: list[int] = field(default_factory=list)

    def started(self, pid: int) -> None:
        if pid not in self.known:
            self.known.add(pid)
            self._order.append(pid)
        self.current = pid

    def primary(self, pids: Iterable[int]) -> int | None:
        """Kümedeki en son başlayan PID (bilinmiyorsa en büyüğü)."""
        candidates = set(pids)
        for pid in reversed(self._order):
            if pid in candidates:
                return pid
        return max(candidates) if candidates else None

    def observe(self, pids: Iterable[int]) -> list[int]:
        """`pidof` sonucu (tüm PID'ler). Önceki ölçümde canlı olup artık olmayanları döndürür."""
        now = set(pids)
        gone = sorted(self.alive - now)
        self.alive = now
        for pid in sorted(now - self.known):
            self.started(pid)
        self.current = self.primary(now)
        return gone

    def mark_tool_kill(self, pids: Iterable[int]) -> None:
        """Araç bu PID'leri kendisi durdurdu (force-stop, reset, teardown): ölüm bulgu değildir."""
        self.tool_killed.update(pids)


# ---------------------------------------------------------------- birleştirici
@dataclass
class _Block:
    kind: str  # java | acra | native | anr
    pid: int
    tid: int
    tag: str
    last: float
    lines: list[LogLine]


@dataclass
class _Death:
    pid: int
    ts: float
    source: str  # am_proc_died | am_kill | pidof
    reason: str = ""
    survivors: frozenset[int] = frozenset()  # (pidof) önceki ölçümde de olup yaşamayı sürdürenler


@dataclass
class _Emitted:
    type: DeviceEventType
    pid: int | None
    process: str
    ts: float
    awaits_block: bool = False  # am_anr tek başına yayımlandı, ayrıntılı bloğu henüz gelmedi


class EventAssembler:
    """Logcat satırlarından tekilleştirilmiş `DeviceEvent`'ler üretir (saatsiz, deterministik)."""

    def __init__(self, package: str, to_host: Callable[[float], float] | None = None) -> None:
        self.package = package
        self.uid: int | None = None  # hedef uygulamanın kullanıcı kimliği (sürücü kurulumdan sonra verir)
        self.pids = PidTracker()
        self._to_host = to_host or (lambda ts: ts)
        self._blocks: dict[tuple[int, int], _Block] = {}
        self._am_pending: list[AmEvent] = []
        self._deaths: list[_Death] = []
        self._trimmed: set[int] = set()  # sistemin budadığı boş süreçler (CACHED_TRIM)
        self._kills: list[tuple[int, int]] = []  # (gönderen, hedef) PID, _SENT_SIGNAL
        self._libc: list[tuple[LogLine, re.Match[str]]] = []
        self._acra: list[DeviceEvent] = []  # sistemin kendi çökme kaydını bekleyen ACRA kayıtları
        self._emitted: list[_Emitted] = []
        self._ready: list[DeviceEvent] = []
        self._watch: AhoCorasick = AhoCorasick(())
        self.latest = 0.0  # görülen en yeni cihaz zamanı

    # ---- giriş
    def watch(self, values: Iterable[str]) -> None:
        self._watch = AhoCorasick(values)

    def feed_many(self, stream: str, lines: Iterable[str]) -> None:
        for line in lines:
            self.feed(stream, line)

    def feed(self, stream: str, raw_line: str) -> None:
        line = parse_line(raw_line)
        if line is None:
            return
        self.latest = max(self.latest, line.ts)
        if stream == "events":
            event = parse_am_event(line)
            if event is not None:
                self._on_am(event)
            return
        if stream == "main" and self._watch:
            self._match_watch(line)
        if line.tag == "ActivityTaskManager":
            self._on_start(line)
            return
        self._on_log(line)

    def note_pidof(self, pids: Iterable[int], now: float) -> None:
        alive = set(pids)
        survivors = frozenset(self.pids.alive & alive)
        for gone in self.pids.observe(alive):
            if gone not in self.pids.tool_killed:
                self._deaths.append(_Death(gone, now, "pidof", survivors=survivors))

    # ---- çıkış
    def poll(self, now: float, force: bool = False) -> list[DeviceEvent]:
        """Kapanan blokları ve bekleme süresi dolan adayları olaya çevirir (`now`: cihaz zamanı)."""
        for key, block in list(self._blocks.items()):
            if force or block.last + CRASH_SILENCE_S <= now:
                del self._blocks[key]
                self._close(block)
        self._flush_libc(now, force)
        self._flush_acra(now, force)
        self._flush_am(now, force)
        self._flush_deaths(now, force)
        ready = sorted(self._ready, key=lambda e: (e.timestamp, e.type.value))
        self._ready = []
        return ready

    def pending(self) -> bool:
        return bool(self._blocks or self._am_pending or self._deaths or self._libc or self._acra)

    def crash_pending(self) -> bool:
        """Tamamlanmamış çökme/ANR bloğu ya da eşleşme bekleyen am_crash/am_anr/libc kaydı var mı?"""
        return bool(self._blocks or self._am_pending or self._libc or self._acra)

    # ---- satır işleme
    def _match_watch(self, line: LogLine) -> None:
        """İzlenen değerler (Aho-Corasick, ADR 0010). Hedef dışı süreçteki eşleşme de raporlanır
        (`own=False` → PRIV-LOG-003): sızıntı uygulamadan değil sistemden olabilir (TDD-2 §6.7)."""
        found = self._watch.found_values(line.msg)
        if not found:
            return
        own = line.pid in self.pids.known
        if not own and line.tag in TOOL_LOG_TAGS:
            return  # aracın kendi girdisi (uiautomator2: "UiObject2: Setting text to '…'")
        for value in found:
            self._ready.append(
                DeviceEvent(
                    type=DeviceEventType.LOG_MATCH,
                    timestamp=self._to_host(line.ts),
                    pid=line.pid,
                    summary=f"{line.tag}: izlenen değer logda göründü",
                    raw=_cap(f"{line.level} {line.tag}: {line.msg}"),
                    metadata={
                        "value": value,
                        "tag": line.tag,
                        "level": line.level,
                        "device_ts": line.ts,
                        "own": own,
                    },
                )
            )

    def _on_start(self, line: LogLine) -> None:
        """Hedef uygulamanın kendisinin dışarıda açtığı web adresi → LEFT_TARGET_APP (ADR 0027)."""
        start = _START.match(line.msg)
        if start is None or self.uid is None or int(start["uid"]) != self.uid:
            return
        web = _WEB_DATA.search(start["intent"])
        component = _START_CMP.search(start["intent"])
        opened_by = component["pkg"] if component else ""
        if web is None or opened_by == self.package:
            return
        host = web["host"].lower()
        self._ready.append(
            DeviceEvent(
                type=DeviceEventType.LEFT_TARGET_APP,
                timestamp=self._to_host(line.ts),
                summary=f"uygulama dış adres açtı: {web['scheme']}://{host}",
                metadata={
                    "source": "activity_start",
                    "scheme": web["scheme"],
                    "host": host,
                    "foreground_app": opened_by,
                    "device_ts": line.ts,
                },
            )
        )

    def _on_log(self, line: LogLine) -> None:
        key = (line.pid, line.tid)
        block = self._blocks.get(key)
        start = self._block_start(line)
        if block is not None:
            if start is None and line.tag == block.tag and len(block.lines) < 20_000:
                if block.kind == "anr" and len(block.lines) >= ANR_BLOCK_MAX_LINES:
                    return
                block.lines.append(line)
                block.last = line.ts
                return
            del self._blocks[key]  # aynı kaynaktan farklı etiket ya da yeni blok: önceki biter
            self._close(block)
        if start is not None:
            self._blocks[key] = _Block(start, line.pid, line.tid, line.tag, line.ts, [line])
            return
        sent = _SENT_SIGNAL.match(line.msg) if line.tag == "Process" else None
        if sent:
            self._kills.append((line.pid, int(sent["pid"])))
        fatal = _LIBC_FATAL.search(line.msg) if line.tag == "libc" else None
        if fatal:
            self._libc.append((line, fatal))

    def _killed_by_app(self, pid: int) -> bool:
        """Süreci kendisi ya da uygulamanın başka bir süreci mi kapattı? Yeniden başlatma kitaplığı
        (ProcessPhoenix) ana süreci `:phoenix` sürecinden kapatır. Gönderenin kime ait olduğu ölüm işlenirken
        bakılır: `am_proc_start` ayrı akıştan, daha geç gelebilir."""
        return any(
            target == pid and (sender == pid or sender in self.pids.known) for sender, target in self._kills
        )

    @staticmethod
    def _block_start(line: LogLine) -> str | None:
        if line.tag == "AndroidRuntime" and line.msg.startswith("FATAL EXCEPTION"):
            return "java"
        if line.tag == "ACRA" and _ACRA.match(line.msg):
            return "acra"
        if line.tag == "DEBUG" and line.msg.startswith("*** *** ***"):
            return "native"
        if line.tag == "ActivityManager" and line.msg.startswith("ANR in "):
            return "anr"
        return None

    def _on_am(self, event: AmEvent) -> None:
        if not belongs_to(event.process, self.package):
            return
        if event.tag == "am_proc_start":
            self.pids.announced.add(event.pid)
            self.pids.started(event.pid)
        elif event.tag in ("am_crash", "am_anr"):
            if not self._confirm_emitted(event):
                self._am_pending.append(event)
        elif event.pid in self.pids.tool_killed:
            return  # aracın kendi durdurduğu süreç: bekletmeden düş
        elif event.tag == "am_proc_died":
            self._deaths.append(_Death(event.pid, event.ts, "am_proc_died"))
        elif event.tag == "am_kill" and event.fields.get("reason", "").startswith(f"stop {self.package} "):
            # `am force-stop`: yalnızca araç yapar. Yeni doğan süreci `pidof` henüz göremediği için PID'i
            # önceden işaretlenmemiş olabilir (çöken servisin yeniden başlatılması, A12'de ölçüldü).
            self.pids.mark_tool_kill((event.pid,))
        elif event.tag == "am_kill" and CACHED_TRIM.search(event.fields.get("reason", "")):
            self._trimmed.add(event.pid)  # aynı PID'nin am_proc_died'ı da düşer
        elif event.tag == "am_kill":
            self._deaths.append(_Death(event.pid, event.ts, "am_kill", event.fields.get("reason", "")))

    # ---- blok → olay
    def _close(self, block: _Block) -> None:
        if block.kind == "acra":
            if (caught := self._java(block)) is not None:
                self._acra.append(caught)
            return
        event = {"java": self._java, "native": self._native, "anr": self._anr}[block.kind](block)
        if event is None:
            return
        if self._duplicate(event):
            return
        event = _with_am_line(event)
        self._ready.append(event)
        process = str(event.metadata.get("process", ""))
        self._emitted.append(_Emitted(event.type, event.pid, process, float(event.metadata["device_ts"])))

    def _java(self, block: _Block) -> DeviceEvent | None:
        msgs = [line.msg for line in block.lines]
        raw = _cap("\n".join(msgs))
        process, pid = "", block.pid
        if acra := _ACRA.match(msgs[0]) if block.kind == "acra" else None:
            process = acra["proc"]
            raw = _cap("\n".join(msgs[1:]))
        for msg in msgs[1:3]:
            if match := _PROCESS.match(msg):
                process, pid = match["proc"], int(match["pid"])
        if not belongs_to(process, self.package):
            return None
        exc_lines = [m for m in msgs[1:] if not m.startswith("Process:") and not m.lstrip().startswith("at ")]
        top = next((m for m in exc_lines if _EXC.match(m.strip())), "")
        causes = [m.strip() for m in msgs if m.startswith("Caused by:")]
        top_match = _EXC.match(top.strip()) if top else None
        root_line = causes[-1] if causes else top.strip()
        root_match = _EXC.match(root_line)
        frames = sum(1 for m in msgs if m.lstrip().startswith("at "))
        return DeviceEvent(
            type=DeviceEventType.CRASH_MANAGED,
            timestamp=self._to_host(block.lines[0].ts),
            pid=pid,
            summary=(top.strip() or "FATAL EXCEPTION")[:300],
            raw=raw,
            metadata={
                "source": "acra" if acra else "crash_buffer",
                "process": process,
                "thread": "" if acra else msgs[0].partition(":")[2].strip(),
                "exception": top_match["cls"] if top_match else "",
                "root_exception": root_match["cls"] if root_match else "",
                "caused_by": len(causes),
                "frames": frames,
                "device_ts": block.lines[0].ts,
                "confirmed_by": [],
                **({"background_start_refused": True} if BACKGROUND_START_REFUSED.search(raw) else {}),
            },
        )

    def _native(self, block: _Block) -> DeviceEvent | None:
        text = "\n".join(line.msg for line in block.lines)
        who = _NATIVE_PID.search(text)
        if who is None or not belongs_to(who["proc"], self.package):
            return None
        signal = _SIGNAL.search(text)
        abort = _ABORT.search(text)
        name = signal["sig"] if signal else "SIG?"
        summary = f"{name}: {abort['msg']}" if abort else name
        pid = int(who["pid"])
        self._libc = [(line, m) for line, m in self._libc if int(m["pid"]) != pid]
        return DeviceEvent(
            type=DeviceEventType.CRASH_NATIVE,
            timestamp=self._to_host(block.lines[0].ts),
            pid=pid,
            summary=summary[:300],
            raw=_cap(text),
            metadata={
                "source": "tombstone",
                "process": who["proc"],
                "signal": name,
                "abort_message": abort["msg"] if abort else "",
                "device_ts": block.lines[0].ts,
                "confirmed_by": [],
            },
        )

    def _anr(self, block: _Block) -> DeviceEvent | None:
        head = _ANR_IN.match(block.lines[0].msg)
        if head is None or not belongs_to(head["proc"], self.package):
            return None
        pid: int | None = None
        reason = ""
        for line in block.lines[1:]:
            if line.msg.startswith("PID: ") and line.msg[5:].strip().isdigit():
                pid = int(line.msg[5:].strip())
            elif line.msg.startswith("Reason: "):
                reason = line.msg[8:].strip()
        component = head["component"] or ""
        return DeviceEvent(
            type=DeviceEventType.ANR,
            timestamp=self._to_host(block.lines[0].ts),
            pid=pid,
            summary=f"ANR in {head['proc']}" + (f" ({component})" if component else ""),
            raw=_cap("\n".join(line.msg for line in block.lines)),
            metadata={
                "source": "activity_manager",
                "process": head["proc"],
                "activity": component,
                "reason": reason[:500],
                "category": anr_category(reason),
                "device_ts": block.lines[0].ts,
                "confirmed_by": [],
            },
        )

    # ---- tekilleştirme
    def _matches(
        self, event_type: DeviceEventType, pid: int | None, process: str, ts: float, am: AmEvent
    ) -> bool:
        if am.tag == "am_anr":
            return event_type is DeviceEventType.ANR and pid == am.pid and abs(ts - am.ts) <= ANR_WINDOW_S
        if event_type not in (DeviceEventType.CRASH_MANAGED, DeviceEventType.CRASH_NATIVE):
            return False
        if abs(ts - am.ts) > DEDUP_WINDOW_S:
            return False
        if am.fields.get("exception") == "Native crash":
            # Native am_crash'te pid alanı system_server'dır; süreç adı + zaman yeterli.
            return event_type is DeviceEventType.CRASH_NATIVE and belongs_to(process, am.process)
        return pid == am.pid

    def _confirm_emitted(self, am: AmEvent) -> bool:
        for emitted in self._emitted:
            if self._matches(emitted.type, emitted.pid, emitted.process, emitted.ts, am):
                for i, event in enumerate(self._ready):  # henüz teslim edilmediyse doğrulamayı ekle
                    if event.metadata.get("device_ts") == emitted.ts and event.type is emitted.type:
                        event.metadata["confirmed_by"].append(am.tag)
                        _enrich(event, am)
                        self._ready[i] = _with_am_line(event)
                return True
        return False

    def _duplicate(self, event: DeviceEvent) -> bool:
        """Blok, bekleyen bir am_* ile eşleşirse onu tüketir; zaten tek başına yayımlandıysa düşer."""
        ts = float(event.metadata["device_ts"])
        process = str(event.metadata.get("process", ""))
        for am in list(self._am_pending):
            if self._matches(event.type, event.pid, process, ts, am):
                self._am_pending.remove(am)
                event.metadata["confirmed_by"].append(am.tag)
                _enrich(event, am)
        for emitted in self._emitted:
            same_pid = emitted.pid == event.pid or (
                event.type is DeviceEventType.CRASH_NATIVE and emitted.process == process
            )
            window = ANR_WINDOW_S if event.type is DeviceEventType.ANR else DEDUP_WINDOW_S
            if emitted.type is not event.type or not same_pid:
                continue
            # Kendi am_anr satırı olan blok yeni bir donmadır; geç kalmış blok sayılmaz.
            late = (
                emitted.awaits_block
                and not event.metadata["confirmed_by"]
                and 0 <= ts - emitted.ts <= LATE_ANR_S
            )
            if late or abs(emitted.ts - ts) <= window:
                emitted.awaits_block = False
                return True
        return False

    def _flush_acra(self, now: float, force: bool) -> None:
        """Aynı çökmenin sistem kaydı ayrı akıştan gelir, daha ayrıntılıdır: önce o beklenir."""
        for event in list(self._acra):
            ts = float(event.metadata["device_ts"])
            known = any(
                e.type is event.type and e.pid == event.pid and abs(e.ts - ts) <= DEDUP_WINDOW_S
                for e in self._emitted
            )
            if not known and not force and ts + HOLD_S > now:
                continue
            self._acra.remove(event)
            if known or self._duplicate(event):
                continue
            self._ready.append(event)
            self._emitted.append(_Emitted(event.type, event.pid, str(event.metadata["process"]), ts))

    def _flush_am(self, now: float, force: bool) -> None:
        for am in list(self._am_pending):
            if not force and am.ts + HOLD_S > now:
                continue
            self._am_pending.remove(am)
            if self._confirm_emitted(am):
                continue
            event = self._from_am(am)
            self._ready.append(event)
            self._emitted.append(
                _Emitted(event.type, event.pid, am.process, am.ts, awaits_block=am.tag == "am_anr")
            )

    def _from_am(self, am: AmEvent) -> DeviceEvent:
        """Crash buffer kaçırıldıysa (akış kopması) events buffer kaydı tek başına olay olur."""
        base: dict[str, Any] = {
            "source": am.tag,
            "process": am.process,
            "device_ts": am.ts,
            "confirmed_by": [],
        }
        if am.tag == "am_anr":
            reason = am.fields.get("reason", "")
            activity = component_in(reason)  # ayrıntılı blok gelmedi: ekran adı yalnız burada geçer
            return DeviceEvent(
                type=DeviceEventType.ANR,
                timestamp=self._to_host(am.ts),
                pid=am.pid,
                summary=f"ANR in {am.process}" + (f" ({activity})" if activity else ""),
                raw=reason,
                metadata={
                    **base,
                    "reason": reason[:500],
                    "category": anr_category(reason),
                    "activity": activity,
                },
            )
        exception = am.fields.get("exception", "")
        native = exception == "Native crash"
        return DeviceEvent(
            type=DeviceEventType.CRASH_NATIVE if native else DeviceEventType.CRASH_MANAGED,
            timestamp=self._to_host(am.ts),
            pid=None if native else am.pid,
            summary=f"{exception}: {am.fields.get('message', '')}".strip(": ")[:300],
            raw="" if native else f"{exception}: {am.fields.get('message', '')}",
            metadata={**base, "exception": exception, "root_exception": exception, "signal": "SIG?"},
        )

    def _flush_libc(self, now: float, force: bool) -> None:
        for line, fatal in list(self._libc):
            if not force and line.ts + LIBC_FALLBACK_S > now:
                continue
            self._libc.remove((line, fatal))
            pid = int(fatal["pid"])
            if pid not in self.pids.known:
                continue  # süreç adı kısaltılmış ("om.aegis.target"); yalnızca bilinen PID'lere güven
            event = DeviceEvent(
                type=DeviceEventType.CRASH_NATIVE,
                timestamp=self._to_host(line.ts),
                pid=pid,
                summary=fatal["sig"],
                raw=_cap(f"signal {fatal['num']} ({fatal['sig']})\n{line.msg}"),
                metadata={
                    "source": "libc",
                    "process": self.package,
                    "signal": fatal["sig"],
                    "device_ts": line.ts,
                    "confirmed_by": [],
                },
            )
            if not self._duplicate(event):
                self._ready.append(event)
                self._emitted.append(_Emitted(event.type, pid, self.package, line.ts))

    def _flush_deaths(self, now: float, force: bool) -> None:
        # Çökmesi zaten yayımlanmış sürecin ölümü yeni bilgi değildir: bekletilirse her çökme ~2,5 sn uzar.
        known = {e.pid for e in self._emitted}
        self._deaths = [d for d in self._deaths if d.pid not in known]
        handled: set[int] = set()
        for death in sorted(self._deaths, key=lambda d: d.ts):
            if not force and death.ts + HOLD_S > now:
                continue
            self._deaths.remove(death)
            if death.pid in handled or self._explained(death.pid):
                continue
            handled.add(death.pid)
            if death.pid in self.pids.tool_killed | self._trimmed or self._killed_by_app(death.pid):
                continue
            if self._crash_copy(death) or self._helper(death):
                continue
            oom = death.source == "am_kill" and bool(_LMK.search(death.reason))
            event = DeviceEvent(
                type=DeviceEventType.OOM_KILL if oom else DeviceEventType.PROCESS_DIED,
                timestamp=self._to_host(death.ts),
                pid=death.pid,
                summary=f"süreç {death.pid} sonlandı ({death.source}"
                + (f": {death.reason}" if death.reason else "")
                + ")",
                raw=death.reason,
                metadata={
                    "source": death.source,
                    "process": self.package,
                    "reason": death.reason,
                    "device_ts": death.ts,
                },
            )
            self._ready.append(event)
            self._emitted.append(_Emitted(event.type, death.pid, self.package, death.ts))
        # Aynı PID'nin geride kalan (henüz beklemedeki) diğer kayıtları da aynı ölümdür.
        self._deaths = [d for d in self._deaths if d.pid not in handled]

    def _crash_copy(self, death: _Death) -> bool:
        """Sistemin hiç başlatmadığı, yalnız `pidof`'ta ve yerel çökmenin hemen ardından görünen süreç."""
        return (
            death.source == "pidof"
            and death.pid not in self.pids.announced
            and any(
                e.type is DeviceEventType.CRASH_NATIVE and 0 <= death.ts - e.ts <= CRASH_COPY_S
                for e in self._emitted
            )
        )

    def _helper(self, death: _Death) -> bool:
        """Uygulamanın kendi açtığı kısa ömürlü yan süreç: sistem onu hiç başlatmadı (`am_proc_start` yok) ve
        sistemin başlattığı asıl süreç yaşıyor (tur 52019574849: tarayıcının süreci ölmemişti)."""
        announced = self.pids.announced
        return death.pid not in announced and bool(death.survivors & announced)

    def _explained(self, pid: int) -> bool:
        """Bu PID'nin ölümü zaten bir çökme/ANR/önceki ölüm olayıyla açıklandı mı (ya da bekleniyor mu)?"""
        if any(e.pid == pid for e in self._emitted):
            return True
        if any(am.pid == pid for am in self._am_pending) or any(e.pid == pid for e in self._acra):
            return True
        if any(int(m["pid"]) == pid for _, m in self._libc):
            return True
        return any(self._block_pid(b) == pid for b in self._blocks.values())

    @staticmethod
    def _block_pid(block: _Block) -> int | None:
        if block.kind in ("java", "acra"):
            return block.pid
        text = "\n".join(line.msg for line in block.lines[:6])
        match = _NATIVE_PID.search(text) if block.kind == "native" else None
        return int(match["pid"]) if match else None


# ---------------------------------------------------------------- kolaylık ayrıştırıcıları
def parse_crash_buffer(text: str, package: str) -> list[DeviceEvent]:
    """Crash buffer dökümü → çökme olayları (Java + native)."""
    assembler = EventAssembler(package)
    assembler.feed_many("crash", text.splitlines())
    return assembler.poll(assembler.latest, force=True)


def parse_events_buffer(text: str) -> list[AmEvent]:
    events: list[AmEvent] = []
    for raw in text.splitlines():
        line = parse_line(raw)
        if line is not None and (event := parse_am_event(line)) is not None:
            events.append(event)
    return events


def component_in(reason: str) -> str:
    """ANR nedenindeki `paket/Sınıf`, sistemin kısa yazımıyla (`com.x/.Main`); yoksa boş."""
    match = _COMPONENT.search(reason)
    if match is None:
        return ""
    package, name = match["pkg"], match["cls"]
    return f"{package}/{name.removeprefix(package) if name.startswith(package + '.') else name}"


def parse_anr_main(text: str, package: str) -> list[DeviceEvent]:
    assembler = EventAssembler(package)
    assembler.feed_many("main", text.splitlines())
    return [e for e in assembler.poll(assembler.latest, force=True) if e.type is DeviceEventType.ANR]


# ---------------------------------------------------------------- okuyucu thread'leri
class _Stream(Protocol):
    stdout: IO[bytes] | None

    def terminate(self) -> None: ...

    def wait(self, timeout: float | None = None) -> int: ...


StreamOpener = Callable[[Sequence[str]], _Stream]


_RING = re.compile(r"^(?P<buf>\w+): ring buffer is (?P<n>\d+(?:\.\d+)?) ?(?P<unit>[KMG]i?B|B)", re.MULTILINE)
_UNIT = {"B": 1, "KiB": 1024, "KB": 1024, "MiB": 1024**2, "MB": 1024**2, "GiB": 1024**3, "GB": 1024**3}
BUFFER_TARGET = 16 * 1024**2


def parse_buffer_sizes(text: str) -> dict[str, int]:
    """`logcat -g` → tampon başına bayt (`main: ring buffer is 256 KiB (…)`)."""
    return {m["buf"]: int(float(m["n"]) * _UNIT[m["unit"]]) for m in _RING.finditer(text)}


# Aracın kendi UI otomasyon sürecinin etiketleri: girdiğimiz metni loglarlar (A7 cihaz ölçümü, API 34:
# her set_text için `D UiObject2: Setting text to '<değer>'`). Ekranı okurken görünmeyen öğeleri de
# metinleriyle yazar (`AccessibilityNodeInfoDumper: Skipping invisible child: …`).
# Uzun metin panodan yapıştırılır; Google klavyesi panodakini loglar (`AutoPasteSuggestionHelper`).
# Bunlar uygulamanın sızıntısı değildir.
TOOL_LOG_TAGS = frozenset(
    {
        "AccessibilityNodeInfoDumper",
        "AutoPasteSuggestionHelper",
        "ByMatcher",
        "InteractionController",
        "QueryController",
        "UiAutomation",
        "UiDevice",
        "UiObject",
        "UiObject2",
        "uidumper",
    }
)


def _main_filter(line: str, watch: AhoCorasick) -> bool:
    """`main,system` akışı saniyede binlerce satır: kuyruğa yalnızca işe yarayanlar girer."""
    return (
        "ActivityManager" in line
        or "AndroidRuntime" in line
        or " ACRA " in line
        or "ActivityTaskManager: START " in line
        or "Sending signal. PID: " in line
        or watch.contains_any(line)
    )


class LogcatHub:
    """Üç logcat akışını okuyan thread'ler. Yalnızca kuyruğa yazar; ayrıştırma `drain` tarafında."""

    def __init__(
        self,
        adb: AdbClient,
        opener: StreamOpener | None = None,
        sleep: Callable[[float], None] = time.sleep,
        backoff: tuple[float, float] = (0.5, 8.0),
        streams: dict[str, tuple[str, ...]] | None = None,
    ) -> None:
        self.adb = adb
        self._open: StreamOpener = opener or (lambda argv: adb.popen_stream(*argv))
        self._sleep = sleep
        self._backoff = backoff
        self._streams = dict(streams or STREAMS)
        self._lines: queue.SimpleQueue[tuple[str, str]] = queue.SimpleQueue()
        self._notices: queue.SimpleQueue[dict[str, Any]] = queue.SimpleQueue()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._procs: dict[str, _Stream] = {}
        self._lock = threading.Lock()
        self._watch_ac = AhoCorasick(())
        self._restore_sizes: dict[str, int] = {}
        # (A9) Kanıt log penceresi: süzgeçten ÖNCEKİ main satırları, sınırlı (en eskiler düşer).
        self._context: collections.deque[str] = collections.deque(maxlen=CONTEXT_LINES)

    @property
    def watch(self) -> tuple[str, ...]:
        return self._watch_ac.values

    @watch.setter
    def watch(self, values: Iterable[str]) -> None:
        # Okuyucu thread'i referansı tek adımda görür (atama atomik); otomaton değişmezdir.
        self._watch_ac = AhoCorasick(values)

    def start(self, clear: bool = True) -> None:
        if clear:
            self.adb.run("logcat", "-b", "all", "-c", check=False)
            self._grow_buffers()
        for name, argv in self._streams.items():
            thread = threading.Thread(
                target=self._read, args=(name, argv), name=f"logcat-{name}", daemon=True
            )
            self._threads.append(thread)
            thread.start()

    def _grow_buffers(self) -> None:
        """Tamponları 16 MB'a büyütür (küçültmez); özgün boyutlar `stop()`'ta geri yüklenir.
        `logcat -G` bu imajlarda kalıcı değildir (persist.* yazmaz) ama koşu cihazı bulduğu gibi bırakır."""
        sizes = parse_buffer_sizes(self.adb.run("logcat", "-g", check=False).stdout)
        small = {buf: size for buf, size in sizes.items() if size < BUFFER_TARGET}
        if not small:
            return
        if self.adb.run("logcat", "-G", "16M", check=False).rc == 0:  # desteklenmezse sessizce geç
            self._restore_sizes = small

    def _restore_buffers(self) -> None:
        for buf, size in sorted(self._restore_sizes.items()):
            self.adb.run("logcat", "-b", buf, "-G", f"{max(1, size // 1024)}K", check=False)
        self._restore_sizes = {}

    def stop(self, timeout_s: float = 3.0) -> None:
        self._stop.set()
        with self._lock:
            procs = list(self._procs.values())
        for proc in procs:
            with contextlib.suppress(Exception):
                proc.terminate()
        for thread in self._threads:
            if thread is not threading.current_thread():
                thread.join(timeout_s)
        self._threads = []
        with contextlib.suppress(Exception):
            self._restore_buffers()

    def drain_lines(self) -> list[tuple[str, str]]:
        return list(_drain(self._lines))

    def drain_notices(self) -> list[dict[str, Any]]:
        return list(_drain(self._notices))

    def drain_context(self) -> list[str]:
        """Son çağrıdan bu yana okunan TÜM main/system satırları (kanıt için; süzgeçsiz)."""
        out: list[str] = []
        while True:
            try:
                out.append(self._context.popleft())
            except IndexError:
                return out

    def _read(self, name: str, argv: tuple[str, ...]) -> None:
        delay = self._backoff[0]
        last_ts: str | None = None
        seen_at_last: set[str] = set()
        restarts = 0
        while not self._stop.is_set():
            args = list(argv)
            if last_ts is not None:
                args[1:1] = ["-T", last_ts]  # kopmadan sonra yalnızca kaçırılan aralık
            try:
                proc = self._open(args)
            except OSError as exc:
                proc = None
                self._notices.put({"name": "log_stream_restarted", "stream": name, "error": str(exc)})
            got_line = False
            if proc is not None:
                with self._lock:
                    self._procs[name] = proc
                for raw in _lines_of(proc):
                    if self._stop.is_set():
                        break
                    got_line = True
                    ts = raw.lstrip().split(" ", 1)[0]
                    if _is_ts(ts):
                        if ts == last_ts and raw in seen_at_last:
                            continue  # -T son zamanı dahil eder: aynı satırı ikinci kez verme
                        if ts != last_ts:
                            last_ts, seen_at_last = ts, set()
                        seen_at_last.add(raw)
                    if name in CONTEXT_STREAMS:
                        self._context.append(raw)
                    if name == "main" and not _main_filter(raw, self._watch_ac):
                        continue
                    self._lines.put((name, raw))
                with contextlib.suppress(Exception):
                    proc.terminate()
                    proc.wait(timeout=2)
            if self._stop.is_set():
                return
            restarts += 1
            self._notices.put({"name": "log_stream_restarted", "stream": name, "attempt": restarts})
            if got_line:
                delay = self._backoff[0]  # akış bir süre sağlıklı çalıştı: geri çekilme sıfırlanır
            self._sleep(delay)
            delay = min(delay * 2, self._backoff[1])


def _is_ts(token: str) -> bool:
    head, dot, tail = token.partition(".")
    return bool(dot) and head.isdigit() and tail.isdigit()


def _lines_of(proc: _Stream) -> Iterator[str]:
    if proc.stdout is None:
        return
    for chunk in proc.stdout:
        yield chunk.decode("utf-8", errors="replace").rstrip("\r\n")


def _drain(source: queue.SimpleQueue[Any]) -> Iterator[Any]:
    while True:
        try:
            yield source.get_nowait()
        except queue.Empty:
            return


__all__ = [
    "STREAMS",
    "AmEvent",
    "EventAssembler",
    "LogLine",
    "LogcatHub",
    "PidTracker",
    "belongs_to",
    "parse_am_event",
    "parse_anr_main",
    "parse_crash_buffer",
    "parse_events_buffer",
    "parse_line",
]
