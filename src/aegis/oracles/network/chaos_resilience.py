"""Bozuk yanıta dayanıklılık — TDD-1 §14.3 (NET-CHAOS-001/002), ADR 0033.

- NET-CHAOS-001: aracın bozduğu yanıttan sonra uygulama çöktü. Bağlantıyı motor kurar (olayın `chaos` alanı).
  Çökme bir ayrıştırma ya da ağ istisnasıysa veya istisna bozulan alanı adıyla anıyorsa kesindir; değilse
  zaman yakınlığına dayanır ve güven bir düşer. Aynı stack kaos olmadan da görüldüyse bulgu birleşir ve ilk
  görülen kural kalır (ADR 0027): o çökmenin nedeni ağ değildir.
- NET-CHAOS-002: bozuk yanıttan sonra yüklenme göstergesi kaybolmadı.
"""

from __future__ import annotations

import re
from typing import Any, ClassVar

from aegis.core.events import RunEvent
from aegis.core.findings import Confidence, FindingCandidate, FindingCategory
from aegis.core.fingerprint import normalize_java_stack, normalize_native_backtrace
from aegis.core.models import DeviceEventType
from aegis.oracles.base import Oracle, OracleContext

RULE_CRASH = "NET-CHAOS-001"
RULE_LOADING = "NET-CHAOS-002"
LOADING_EVENT = "chaos_loading_stuck"
EVIDENCE = ("screenshot_now", "log_window:-10s:+2s")
_NETWORK_EXCEPTION = re.compile(
    r"\b(Json(?:Data|Syntax|Encoding|Parse|Mapping|IO)?Exception|JSONException|MalformedJsonException"
    r"|SerializationException|JsonDecodingException|MissingFieldException|UnrecognizedPropertyException"
    r"|MismatchedInputException|InvalidProtocolBufferException|XmlPullParserException"
    r"|SocketTimeoutException|SocketException|ConnectException|EOFException|ProtocolException"
    r"|UnknownHostException|SSL\w*Exception|StreamResetException|HttpException|HttpRetryException)\b"
)


class ChaosResilienceOracle(Oracle):
    rule_ids: ClassVar[tuple[str, ...]] = (RULE_CRASH, RULE_LOADING)

    def on_event(self, ctx: OracleContext, event: RunEvent) -> list[FindingCandidate]:
        culprits: list[dict[str, Any]] = event.data.get("chaos") or []
        if not culprits:
            return []
        if event.kind == "device_event":
            return self._crash(ctx, event, culprits)
        if event.kind == "technical" and event.data.get("name") == LOADING_EVENT:
            return self._loading(event, culprits)
        return []

    @staticmethod
    def _crash(ctx: OracleContext, event: RunEvent, culprits: list[dict[str, Any]]) -> list[FindingCandidate]:
        crash: dict[str, Any] = event.data.get("event") or {}
        kind = crash.get("type")
        if event.data.get("ignored") or kind not in (
            DeviceEventType.CRASH_MANAGED,
            DeviceEventType.CRASH_NATIVE,
        ):
            return []
        raw = str(crash.get("raw", ""))
        meta: dict[str, Any] = crash.get("metadata") or {}
        if kind == DeviceEventType.CRASH_MANAGED:
            key = normalize_java_stack(raw, [ctx.app_id] if ctx.app_id else [])
            if key == "unknown":
                key = str(meta.get("root_exception") or meta.get("exception") or "unknown")
        else:
            key = normalize_native_backtrace(raw)
        root = key.split("|", 1)[0]
        parts = (raw, crash.get("summary"), meta.get("root_exception"), meta.get("exception"))
        text = "\n".join(str(part) for part in parts if part)
        match = _NETWORK_EXCEPTION.search(text)
        cause = culprits[0]
        named = _names(cause, text)
        where = f"{cause['method']} {cause['host']}{cause['path_template']}"
        others = (
            f" Aynı anda {len(culprits) - 1} yanıt daha bozulmuştu ("
            + ", ".join(c["flow_id"] for c in culprits[1:])
            + ")."
            if len(culprits) > 1
            else ""
        )
        exception = match.group(1) if match else root
        message = _message(text, exception)
        link = f"`{cause['rule_id']}` → {cause['detail']} → `{exception}{': ' + message if message else ''}`"
        return [
            FindingCandidate(
                rule_id=RULE_CRASH,
                title=f"Bozuk sunucu yanıtı uygulamayı çökertti: {cause['method']} {cause['path_template']}",
                category=FindingCategory.NETWORK,
                confidence=Confidence.CONFIRMED if match or named else Confidence.LIKELY,
                fingerprint_key=key,
                description=(
                    f"`{where}` yanıtı bilerek bozuldu; {cause['after_s']:.1f} sn sonra uygulama çöktü. "
                    f"{link}.{others} Sunucu hatası, sürüm uyumsuzluğu ya da kötü bağlantı aynı çökmeye "
                    "yol açar: yanıtı ayrıştırırken eksik ve bozuk veriyi yakalayıp hata gösterin."
                ),
                related_seqs=(event.seq, *(c["seq"] for c in culprits)),
                evidence_requests=EVIDENCE,
                cwe="CWE-755",
                merge_key=f"crash|{key}" if "|" in key else None,
                origin="network",
                extra={"root_cause": root, "exception": exception, "chaos": culprits},
            )
        ]

    @staticmethod
    def _loading(event: RunEvent, culprits: list[dict[str, Any]]) -> list[FindingCandidate]:
        cause = culprits[0]
        window = str(event.data.get("window_name") or event.data.get("screen_hash"))
        return [
            FindingCandidate(
                rule_id=RULE_LOADING,
                title=f"Bozuk sunucu yanıtından sonra yüklenme bitmiyor ({window})",
                category=FindingCategory.NETWORK,
                confidence=Confidence.POSSIBLE,
                fingerprint_key=f"loading|{window}",
                description=(
                    f"`{cause['method']} {cause['host']}{cause['path_template']}` yanıtı bozulduktan sonra "
                    f"(`{cause['rule_id']}` → {cause['detail']}) yüklenme göstergesi "
                    f"{event.data.get('waited_s')} sn boyunca kaybolmadı. Kullanıcı hata "
                    "görmeden bekler: istek başarısız olunca göstergeyi kapatıp hatayı gösterin."
                ),
                related_seqs=(event.seq, *(c["seq"] for c in culprits)),
                evidence_requests=("screenshot_now", "ui_tree_now"),
                cwe="CWE-755",
                extra={"window_name": window, "chaos": culprits},
            )
        ]


def _names(cause: dict[str, Any], text: str) -> bool:
    leaf = str(cause.get("field") or "").replace("[]", "").rsplit(".", 1)[-1]
    return bool(leaf) and re.search(rf"(?<!\w){re.escape(leaf)}(?!\w)", text) is not None


def _message(text: str, exception: str) -> str:
    """İstisnanın kendi iletisi: `…JSONException: No value for items` → `No value for items`."""
    found = re.search(rf"{re.escape(exception)}:[ \t]*([^\n]+)", text)
    return found.group(1).strip()[:160] if found else ""
