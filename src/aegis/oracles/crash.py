"""Çökme oracle'ı — TDD-1 §10 (STAB-CRASH-001/002/003), TDD-2 §11.

Olay tabanlıdır: sürücünün bildirdiği `CRASH_MANAGED` / `CRASH_NATIVE` cihaz olaylarından aday
üretir. Başlatma sırasında (orkestratör olayı `context: "launch"` ile işaretler) olan çökme
STAB-CRASH-003'tür. Parmak izi anahtarı `core/fingerprint.py` ile normalize edilir (ADR 0013);
şiddet burada belirlenmez (ADR 0006).

Çökme döngüsü (A6, TDD-1 §11.1): kurtarma merdiveni aynı başlatma çökmesini art arda gördüğünde
`recovery` olayı (`step: crash_loop_detected`) yazar; bu ayrı bir STAB-CRASH-003 bulgusudur ("kalıcı
bozuk durum": uygulama çoğunlukla bozuk veriyi diske yazmıştır).

Bileşen fuzz'ı (A12, ADR 0026): orkestratör çökmeyi dışa açık bir bileşenin doğrudan başlatılmasına
ya da deep link açılmasına bağladıysa olay `context: "component"` ve `component` (ad, tür, girdi) taşır →
CMP-CRASH-001. Aynı stack arayüzden de görülürse `merge_key` ile tek bulguda birleşir (ADR 0027).

Cihaz log akışı koptuğunda olay yalnızca `am_crash` ya da exit-info'dan gelebilir (stack yok): anahtar
bu durumda olayın `metadata.exception` / `metadata.signal` alanından kurulur.
"""

from __future__ import annotations

import re
from typing import Any, ClassVar

from aegis.core.events import RunEvent
from aegis.core.findings import Confidence, FindingCandidate, FindingCategory, component_link
from aegis.core.fingerprint import (
    normalize_apple_stack,
    normalize_dotnet_stack,
    normalize_java_stack,
    normalize_native_backtrace,
)
from aegis.core.models import Capability, DeviceEventType
from aegis.oracles.base import Oracle, OracleContext

MANAGED = "STAB-CRASH-001"
NATIVE = "STAB-CRASH-002"
TRANSLATED = (
    "Uygulama yalnızca ARM için derlenmiş, emülatör kodunu çevirerek çalıştırdı: çökme uygulamadan değil "
    "çeviriciden gelmiş olabilir. Gerçek bir telefonda doğrulayın."
)
FLUTTER_ACCESSIBILITY = (
    "Uygulama Flutter ile yazılmış. Flutter'ın Windows erişilebilirlik kodunda, ekranı okuyan bir program "
    "(ekran okuyucu ya da bu araç) açıkken uygulamayı çökertebilen bilinen hatalar var "
    "(flutter/flutter #195399, #192180); çökme bundan olabilir. "
    "Aynı adımları ekran okuyucu kapalıyken elle deneyin."
)
MISSING_FEATURES = (
    "Uygulama bu cihazda olmayan donanımı şart koşuyor ({}); çökme bundan olabilir. O donanımı olan bir "
    "telefonda doğrulayın."
)
ON_LAUNCH = "STAB-CRASH-003"
COMPONENT = "CMP-CRASH-001"
# Android'in çökmeye eklediği iz: istisna değil, servisi başlatan satır. Yığındaki yeri parmak izinde kalır.
TRACE_ONLY = "android.app.StackTrace"
_FRAMEWORK = (
    "android.",
    "androidx.",
    "java.",
    "kotlin.",
    "kotlinx.",
    "com.android.",
    "com.google.",
    "dalvik.",
    "jdk.",
    "sun.",
    "libcore.",
    "System.",
)


def _place(key: str) -> str:
    """Yığındaki ilk uygulama satırı, kısa biçimde (`Sınıf.metot`): aynı istisnalar ayırt edilsin."""
    own = next((f for f in key.split("|")[1:] if not f.startswith(_FRAMEWORK)), "")
    return ".".join(own.split(".")[-2:])


def _started_at(raw: str) -> str:
    """İzdeki ilk uygulama satırı: servisi başlatan kod."""
    frames = re.findall(
        r"^\s*at\s+(\S+\([^)]*\))", raw.partition(f"Caused by: {TRACE_ONLY}")[2], re.MULTILINE
    )
    return next((f for f in frames if not f.startswith(_FRAMEWORK)), "")


EVIDENCE = ("screenshot_now", "log_window:-5s:+2s")


def _component_text(name: str, component: dict[str, Any], summary: str) -> str:
    entered = component.get("input")
    kind = component.get("kind")
    if kind == "file":  # (W8) Windows dosya ilişkilendirmesi
        return (
            f"`{name}` dosyaları bu uygulamayla açılıyor. Şu dosya açılınca uygulama çöktü: {entered}. Dosya "
            "içeriği doğrulanmıyor; e-postayla ya da indirilerek gelen bozuk bir dosya uygulamayı "
            f"çökertebilir.\n{summary}"
        )
    if kind == "argv":  # (W8) Windows komut satırı
        return (
            f"Uygulama şu komut satırıyla başlatılınca çöktü: {entered}. Argümanlar doğrulanmıyor; kısayol, "
            f"betik ya da başka bir uygulama aynı argümanlarla uygulamayı çökertebilir.\n{summary}"
        )
    if kind == "deep_link":
        who = (
            "bir web sayfası ya da başka bir uygulama" if component.get("browsable") else "başka bir uygulama"
        )
        return (
            f"`{name}` şu adresle açılınca uygulama çöktü: {entered}. Adres doğrulanmıyor; {who} aynı "
            f"bağlantıyla uygulamayı çökertebilir.\n{summary}"
        )
    return (
        f"`{name}` dışa açık: cihazdaki her uygulama onu istediği girdiyle başlatabilir. Şu girdiyle "
        f"başlatılınca uygulama çöktü: {entered}. Neden girdinin kendisi ya da ekranın "
        "uygulama açıkken yeniden başlatılması olabilir; kötü niyetli bir uygulama bunu tekrarlayarak "
        f"uygulamayı kullanılamaz hale getirebilir.\n{summary}"
    )


class CrashOracle(Oracle):
    rule_ids: ClassVar[tuple[str, ...]] = (MANAGED, NATIVE, ON_LAUNCH, COMPONENT)
    required_capabilities: ClassVar[frozenset[Capability]] = frozenset({Capability.CRASH_EVENTS})

    _missing: tuple[str, ...] = ()  # açılış çökmesinde cihazda olmayan zorunlu donanım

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
        if event.data.get("ignored"):
            return []  # sistem davranışı: arka plan kısıtı ya da servisin yeniden başlatılması (ADR 0028)
        started_at = place = ""
        # Aracın bozduğu açılış yanıtı çökerttiyse uygulama "hiç açılmıyor" değildir (ADR 0033).
        on_launch = event.data.get("context") == "launch" and not event.data.get("chaos")
        meta: dict[str, Any] = device_event.get("metadata") or {}
        if kind == DeviceEventType.CRASH_MANAGED:
            app_scope = [ctx.app_id] if ctx.app_id else []
            match meta.get("stack_format"):
                case "dotnet":
                    key = normalize_dotnet_stack(raw, app_scope)
                case "apple":
                    key = normalize_apple_stack(raw)
                case _:
                    key = normalize_java_stack(raw, app_scope)
            if key == "unknown":
                key = str(meta.get("root_exception") or meta.get("exception") or "unknown")
            rule = ON_LAUNCH if on_launch else MANAGED
            root = key.split("|", 1)[0]
            if root == TRACE_ONLY and meta.get("exception"):
                root = str(meta["exception"])
                started_at = _started_at(raw)
            else:
                place = _place(key)
            title = f"Uygulama çöktü: {root}"
        else:
            key = normalize_native_backtrace(raw)
            if key == "SIG?" and meta.get("signal"):
                key = str(meta["signal"])
            rule = ON_LAUNCH if on_launch else NATIVE
            root = key.split("|", 1)[0]
            title = f"Native çökme: {root}"
        if notes := [note for note in (place, "başlatma sırasında" if on_launch else "") if note]:
            title += f" ({', '.join(notes)})"
        message = summary
        if started_at:
            summary = f"{summary}\nServisi başlatan kod: `{started_at}`."
        component: dict[str, Any] = event.data.get("component") or {}
        origin = "launch" if on_launch else "network" if event.data.get("chaos") else "ui"
        if event.data.get("context") == "component" and component:
            rule = COMPONENT
            name = str(component.get("name"))
            origin = "deep_link" if component.get("kind") == "deep_link" else "component"
            summary = _component_text(name, component, summary)
            if origin == "deep_link":
                title = f"Deep link uygulamayı çökertti: {name.rsplit('.', 1)[-1]} ({root})"
            elif component.get("kind") == "file":
                title = f"Bozuk dosya uygulamayı çökertti: {name} ({root})"
            elif component.get("kind") == "argv":
                title = f"Komut satırı argümanı uygulamayı çökertti ({root})"
            else:
                title = f"Dışa açık bileşen çöktü: {name.rsplit('.', 1)[-1]} ({root})"
        if meta.get("translated"):
            summary = f"{summary}\n{TRANSLATED}"
        if meta.get("flutter_accessibility"):
            summary = f"{summary}\n{FLUTTER_ACCESSIBILITY}"
        # Yalnızca açılış: uygulama açılabildiyse donanımın yokluğuna dayanabiliyordur.
        missing = tuple(meta.get("missing_features") or ()) if on_launch else ()
        if missing:
            self._missing = missing
            summary = f"{summary}\n{MISSING_FEATURES.format(', '.join(missing))}"
        return [
            FindingCandidate(
                rule_id=rule,
                title=title,
                category=FindingCategory.STABILITY,
                confidence=Confidence.POSSIBLE
                if meta.get("translated") or meta.get("flutter_accessibility") or missing
                else Confidence.CONFIRMED,
                fingerprint_key=key,
                description=summary,
                message=message,
                related_seqs=(event.seq,),
                evidence_requests=EVIDENCE,
                cwe="CWE-248" if kind == DeviceEventType.CRASH_MANAGED else None,
                masvs="MASVS-PLATFORM-1" if rule == COMPONENT else None,
                # Stack'siz anahtarlar (yalnızca istisna adı) birleştirilmez: aynı hata oldukları söylenemez.
                merge_key=None if on_launch or "|" not in key else f"crash|{key}",
                origin=origin,
                link_key=component_link(str(component["name"])) if rule == COMPONENT else None,
                extra={
                    "root_cause": root,
                    "pid": device_event.get("pid"),
                    "source": meta.get("source"),
                    "confirmed_by": meta.get("confirmed_by"),
                    **({"component": component} if component else {}),
                },
            )
        ]

    def _crash_loop(self, event: RunEvent) -> list[FindingCandidate]:
        if event.data.get("step") == "crash_loop_detected":
            key = str(event.data.get("fingerprint_key") or "unknown")
            launches = event.data.get("launches")
            cause = (
                MISSING_FEATURES.format(", ".join(self._missing))
                if self._missing
                else "Uygulama büyük olasılıkla bozuk veriyi diske yazdı ve her açılışta okuyor; "
                "kullanıcı uygulamayı ancak verisini silerek kullanabilir."
            )
            return [
                FindingCandidate(
                    rule_id=ON_LAUNCH,
                    title=f"Çökme döngüsü: her başlatmada aynı çökme ({key.split('|', 1)[0]})",
                    category=FindingCategory.STABILITY,
                    confidence=Confidence.POSSIBLE if self._missing else Confidence.CONFIRMED,
                    fingerprint_key=f"crash_loop|{key}",
                    description=(
                        f"Uygulama art arda {launches} başlatmada aynı şekilde çöktü"
                        f"{'.' if self._missing else ': kalıcı bozuk durum.'} {cause}"
                    ),
                    related_seqs=(event.seq,),
                    evidence_requests=EVIDENCE,
                    extra={"root_cause": key.split("|", 1)[0], "crash_loop": True, "launches": launches},
                )
            ]
        return []
