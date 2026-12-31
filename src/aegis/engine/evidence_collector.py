"""Kanıt toplayıcı — TDD-1 §16.1, TDD-2 §13, ADR 0022.

Kanıt deposu (`evidence/`) ile sürücü ve olay günlüğü arasındaki köprü:

- Her hedef ekran gözleminde politika uygunsa ekran görüntüsü → halka tampon (kalıcı değil).
  İçeriği (UI ağacı) birebir aynı ekranın görüntüsü hâlâ diskteyse yeniden çekilmez,
  o görüntü tamponun sonuna alınır.
- Sürücünün log satırları MASKELENEREK `LogBuffer`'a.
- Yeni bulguda oracle'ın kanıt istekleri karşılanır:
  - `screenshot_now` → ekran görüntüsü + halka tampondaki önceki `pin_preceding` görüntü kalıcı;
  - `ui_tree_now` → ekranın (maskelenmiş) JSON'u;
  - `log_window:-Xs:+Ys` → bekletilir, olaydan Y sn sonra (ya da koşu sonunda) kesilir;
  - cihaz olayında ham blok (stack trace / tombstone / ANR) varsa her zaman ayrı dosya.
- Her bağlama bir `evidence` olayıdır (`finding_id`, `ref`); rapor bulgunun kanıtlarını buradan
  birleştirir (ADR 0003). Kalıcı olmayan halka tampon görüntüleri olay yazmaz.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from aegis.core.clock import Clock
from aegis.core.config import EvidenceSection
from aegis.core.events import RunEvent
from aegis.core.findings import EvidenceKind, EvidenceRef, Finding
from aegis.core.models import AppLogLine, Bounds, Capability, ScreenState
from aegis.drivers.base import BaseDriver
from aegis.engine.authz_phase import put_check
from aegis.engine.screen_abstraction import content_digest
from aegis.evidence.boxes import mark_boxes
from aegis.evidence.log_window import LogBuffer, parse_window
from aegis.evidence.screenshots import SECURE_NOTE, ScreenshotPolicy, looks_black
from aegis.evidence.store import EvidenceStore

_RAW_KINDS = {
    "crash_managed": "stack trace",
    "crash_native": "native çökme kaydı",
    "anr": "ANR kaydı",
    "log_match": "eşleşen log satırı",
}


@dataclass
class _PendingLog:
    finding_id: str
    t0: float
    t1: float
    caption: str


class EvidenceCollector:
    def __init__(
        self,
        config: EvidenceSection,
        run_root: Path,
        driver: BaseDriver,
        capabilities: frozenset[Capability],
        clock: Clock,
        emit: Callable[[str, dict[str, Any]], int],
        redact: Callable[[Any], Any] | None = None,
    ) -> None:
        self.config = config
        self.store = EvidenceStore(run_root, int(config.max_mb * 1024 * 1024), config.ring_size)
        self.policy = ScreenshotPolicy(config)
        self.logs = LogBuffer(config.log_buffer_s)
        self.driver = driver
        self.clock = clock
        self._emit = emit
        self._redact = redact or (lambda value: value)
        self._can_shot = Capability.SCREENSHOT in capabilities
        self._tmp = run_root / "tmp" / "evidence_shot.png"
        self.pending: list[_PendingLog] = []
        self.attached = 0
        self.log_lines = 0
        self.secure_screens = 0
        self._shots: dict[str, str] = {}  # ekran içeriği → son görüntüsünün kanıt kimliği
        self.reused_shots = 0

    # ------------------------------------------------------------ sürekli
    def on_screen(self, screen: ScreenState, new_screen: bool) -> None:
        if not self._can_shot or not screen.is_target_app:
            return
        if not self.policy.should_capture(new_screen):
            return
        known = content_digest(screen) if screen.tree_available and screen.elements else None
        # Aynı ekranda kalınırken yapılan düzenli çekim atlanmaz: ağaçta görünmeyen değişikliği o yakalar.
        if known is not None and new_screen and self.store.reuse_screen(self._shots.get(known, "")):
            self.reused_shots += 1
            return
        shot = self._screenshot(screen, pinned=False)
        if known is not None and shot is not None:
            self._shots[known] = shot.evidence_id

    def on_log_lines(self, lines: list[AppLogLine]) -> None:
        for line in lines:
            self.logs.add(line.timestamp, str(self._redact(line.text)))
            self.log_lines += 1

    def flush(self, force: bool = False) -> None:
        """Süresi dolan log pencerelerini keser (`force`: koşu sonu, hepsi)."""
        if not self.pending:
            return
        now = self.clock.now()
        due = [p for p in self.pending if force or p.t1 <= now]
        self.pending = [p for p in self.pending if p not in due]
        for item in due:
            lines = self.logs.extract(item.t0, item.t1, self.config.max_log_window_lines)
            if not lines:
                continue
            ref = self.store.put(
                ("\n".join(lines) + "\n").encode("utf-8"),
                EvidenceKind.LOG_EXCERPT,
                ext="txt",
                captured_at=now,
                caption=item.caption,
                pinned=True,
            )
            self._attach(item.finding_id, [ref])

    def keep_marked(self, screen: ScreenState, boxes: Sequence[Bounds]) -> dict[str, Any] | None:
        """Ekran görüntüsünde `boxes`'ı çerçeveleyip kalıcı saklar. Bulgu koşu sonunda üretilecekse kanıt, öğe
        ekrandayken alınmalıdır; dönen başvuru olayın `evidence` alanına yazılır."""
        if not self._can_shot:
            return None
        ref = self._screenshot(screen, pinned=True, boxes=boxes)
        return ref.model_dump(mode="json") if ref is not None else None

    # ------------------------------------------------------------ bulgu
    def on_finding(
        self,
        finding: Finding,
        requests: tuple[str, ...],
        event: RunEvent,
        screen: ScreenState | None,
        flows: Sequence[RunEvent] = (),
    ) -> None:
        """`flows`: bulguyla ilgili daha önceki ağ olayları (kaos: özgün ve bozulmuş yanıt birlikte)."""
        now = self.clock.now()
        refs: list[EvidenceRef] = []
        device_event: dict[str, Any] = (event.data.get("event") or {}) if event.kind == "device_event" else {}
        raw = device_event.get("raw")
        if isinstance(raw, str) and raw.strip():
            label = _RAW_KINDS.get(str(device_event.get("type")), "ham cihaz kaydı")
            refs.append(
                self.store.put(
                    raw.encode("utf-8"),  # olay zaten maskelenmiş yazıldı
                    EvidenceKind.STACKTRACE,
                    ext="txt",
                    captured_at=now,
                    caption=label,
                    pinned=True,
                )
            )
        if event.kind == "storage_scan":
            hits = (event.data.get("scan") or {}).get("hits") or []
            if hits:  # alıntılar sürücüde maskelendi («…»), olay da sırlar için maskeli yazıldı
                refs.append(
                    self.store.put(
                        json.dumps(hits, ensure_ascii=False, indent=1).encode("utf-8"),
                        EvidenceKind.FILE_EXCERPT,
                        ext="json",
                        captured_at=now,
                        caption=f"depolama taraması ({event.data.get('trigger', '?')}): {len(hits)} eşleşme",
                        pinned=True,
                    )
                )
        refs += [EvidenceRef.model_validate(ref) for ref in event.data.get("evidence") or []]
        if event.kind == "authz_check":
            refs.append(put_check(self.store, event.data, now))
        for related in (*flows, *((event,) if event.kind == "network_flow" else ())):
            flow = related.data["flow"]  # proxy sürecinde maskelendi
            note = f" — {flow['chaos']['detail']}" if flow.get("chaos") else ""
            refs.append(
                self.store.put(
                    json.dumps(
                        {k: v for k, v in flow.items() if v not in (None, [], {}, "")},
                        ensure_ascii=False,
                        indent=1,
                    ).encode("utf-8"),
                    EvidenceKind.NETWORK_FLOW,
                    ext="json",
                    captured_at=now,
                    caption=f"ağ isteği {flow['flow_id']}: {flow['method']} {flow['path']}{note}",
                    pinned=True,
                )
            )
        anchor = float(device_event.get("timestamp", now)) if device_event else now
        for request in requests:
            if request == "screenshot_now" and self._can_shot:
                preceding = self.store.recent_screens(self.config.pin_preceding)
                refs += self.store.pin([r.evidence_id for r in preceding])
                shot = self._screenshot(screen, pinned=True)
                if shot is not None and shot not in refs:
                    refs.append(shot)
            elif request == "ui_tree_now" and screen is not None:
                tree = self._redact(screen.model_dump(mode="json"))
                refs.append(
                    self.store.put(
                        json.dumps(tree, ensure_ascii=False, indent=1).encode("utf-8"),
                        EvidenceKind.UI_TREE,
                        ext="json",
                        captured_at=now,
                        caption=f"UI ağacı: {screen.window_name or screen.screen_hash}",
                        pinned=True,
                    )
                )
            elif (window := parse_window(request)) is not None:
                self.pending.append(
                    _PendingLog(
                        finding.finding_id,
                        anchor - window.before_s,
                        anchor + window.after_s,
                        f"log penceresi -{window.before_s:g} sn / +{window.after_s:g} sn",
                    )
                )
        self._attach(finding.finding_id, refs)

    # ------------------------------------------------------------ yardımcılar
    def _screenshot(
        self, screen: ScreenState | None, pinned: bool, boxes: Sequence[Bounds] = ()
    ) -> EvidenceRef | None:
        try:
            path = self.driver.capture_screenshot(self._tmp)
            data = path.read_bytes()
        except Exception:  # ekran görüntüsü alınamaması koşuyu durdurmaz
            return None
        caption = screen.window_name if screen is not None and screen.window_name else "ekran"
        if looks_black(data):
            caption = f"{caption} — {SECURE_NOTE}"
            self.secure_screens += 1
        elif boxes:
            data = mark_boxes(data, boxes)
        return self.store.put(
            data,
            EvidenceKind.SCREENSHOT,
            ext="png",
            captured_at=self.clock.now(),
            caption=caption,
            pinned=pinned,
        )

    def _attach(self, finding_id: str, refs: list[EvidenceRef]) -> None:
        seen: set[str] = set()
        for ref in refs:
            if ref.evidence_id in seen:
                continue
            seen.add(ref.evidence_id)
            self.attached += 1
            self._emit("evidence", {"finding_id": finding_id, "ref": ref.model_dump(mode="json")})

    def summary(self) -> dict[str, Any]:
        return {
            "attached": self.attached,
            "files_pinned": self.store.pinned_count,
            "bytes": self.store.total_bytes,
            "max_bytes": self.store.max_bytes,
            "quota_exceeded": self.store.quota_exceeded,
            "removed": self.store.removed,
            "log_lines": self.log_lines,
            "secure_screens": self.secure_screens,
            "reused_shots": self.reused_shots,
        }
