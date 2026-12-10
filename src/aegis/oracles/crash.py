"""Çökme oracle'ı — TDD-1 §10 (STAB-CRASH-001/002/003), TDD-2 §11.

Olay tabanlıdır: sürücünün bildirdiği `CRASH_MANAGED` / `CRASH_NATIVE` cihaz olaylarından aday
üretir. Başlatma sırasında (orkestratör olayı `context: "launch"` ile işaretler) olan çökme
STAB-CRASH-003'tür. Parmak izi anahtarı `core/fingerprint.py` ile normalize edilir (ADR 0013);
şiddet burada belirlenmez (ADR 0006).

Çökme döngüsü (A6, TDD-1 §11.1): kurtarma merdiveni aynı başlatma çökmesini art arda gördüğünde
`recovery` olayı (`step: crash_loop_detected`) yazar; bu ayrı bir STAB-CRASH-003 bulgusudur ("kalıcı
bozuk durum": uygulama çoğunlukla bozuk veriyi diske yazmıştır).

Cihaz log akışı koptuğunda olay yalnızca `am_crash` ya da exit-info'dan gelebilir (stack yok): anahtar
bu durumda olayın `metadata.exception` / `metadata.signal` alanından kurulur.
"""

from __future__ import annotations

from typing import Any, ClassVar

from aegis.core.events import RunEvent
from aegis.core.findings import Confidence, FindingCandidate, FindingCategory
from aegis.core.fingerprint import normalize_java_stack, normalize_native_backtrace
from aegis.core.models import Capability, DeviceEventType
from aegis.oracles.base import Oracle, OracleContext

MANAGED = "STAB-CRASH-001"
NATIVE = "STAB-CRASH-002"
ON_LAUNCH = "STAB-CRASH-003"
EVIDENCE = ("screenshot_now", "log_window:-5s:+2s")


class CrashOracle(Oracle):
    rule_ids: ClassVar[tuple[str, ...]] = (MANAGED, NATIVE, ON_LAUNCH)
    required_capabilities: ClassVar[frozenset[Capability]] = frozenset({Capability.CRASH_EVENTS})

    def on_event(self, ctx: OracleContext, event: RunEvent) -> list[FindingCandidate]:
        if event.kind == "recovery":
            return self._crash_loop(event)
        if event.kind != "device_event":
            return []
        device_event: dict[str, Any] = event.data.get("event") or {}
        kind = device_event.get("type")
        if kind not in (DeviceEventType.CRASH_MANAGED, DeviceEventType.CRASH_NATIVE):
            return []
        raw = str(device_event.get("raw", ""))
        summary = str(device_event.get("summary", "")) or "çökme"
        on_launch = event.data.get("context") == "launch"
        meta: dict[str, Any] = device_event.get("metadata") or {}
        if kind == DeviceEventType.CRASH_MANAGED:
            key = normalize_java_stack(raw, [ctx.app_id] if ctx.app_id else [])
            if key == "unknown":
                key = str(meta.get("root_exception") or meta.get("exception") or "unknown")
            rule = ON_LAUNCH if on_launch else MANAGED
            root = key.split("|", 1)[0]
            title = f"Uygulama çöktü: {root}"
        else:
            key = normalize_native_backtrace(raw)
            if key == "SIG?" and meta.get("signal"):
                key = str(meta["signal"])
            rule = ON_LAUNCH if on_launch else NATIVE
            root = key.split("|", 1)[0]
            title = f"Native çökme: {root}"
        if on_launch:
            title += " (başlatma sırasında)"
        return [
            FindingCandidate(
                rule_id=rule,
                title=title,
                category=FindingCategory.STABILITY,
                confidence=Confidence.CONFIRMED,
                fingerprint_key=key,
                description=summary,
                related_seqs=(event.seq,),
                evidence_requests=EVIDENCE,
                cwe="CWE-248" if kind == DeviceEventType.CRASH_MANAGED else None,
                extra={
                    "root_cause": root,
                    "pid": device_event.get("pid"),
                    "source": meta.get("source"),
                    "confirmed_by": meta.get("confirmed_by"),
                },
            )
        ]

    @staticmethod
    def _crash_loop(event: RunEvent) -> list[FindingCandidate]:
        if event.data.get("step") == "crash_loop_detected":
            key = str(event.data.get("fingerprint_key") or "unknown")
            launches = event.data.get("launches")
            return [
                FindingCandidate(
                    rule_id=ON_LAUNCH,
                    title=f"Çökme döngüsü: her başlatmada aynı çökme ({key.split('|', 1)[0]})",
                    category=FindingCategory.STABILITY,
                    confidence=Confidence.CONFIRMED,
                    fingerprint_key=f"crash_loop|{key}",
                    description=(
                        f"Uygulama art arda {launches} başlatmada aynı şekilde çöktü: kalıcı bozuk durum. "
                        "Uygulama büyük olasılıkla bozuk veriyi diske yazdı ve her açılışta okuyor; "
                        "kullanıcı uygulamayı ancak verisini silerek kullanabilir."
                    ),
                    related_seqs=(event.seq,),
                    evidence_requests=EVIDENCE,
                    extra={"root_cause": key.split("|", 1)[0], "crash_loop": True, "launches": launches},
                )
            ]
        return []
