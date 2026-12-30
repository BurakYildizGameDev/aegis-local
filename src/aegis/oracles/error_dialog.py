"""Hata diyaloğu oracle'ı — TDD-1 §10 (UX-ERRDLG-001), TDD-2 §10 (Snackbar/Toast).

Hedef uygulamanın ekranında (diyalog, Snackbar, düz metin) kullanıcıya ham ya da genel bir hata metni
gösteriliyorsa bulgu: "beklenmeyen hata", "something went wrong", tek başına "null"/"undefined"/"NaN",
ekrana sızmış istisna adı. Metinler `screen_observed.texts` alanından okunur (motor yalnızca hedef
uygulamanın düzenlenemez metinlerini yazar; kullanıcı girdisi ve parola alanı yoktur).

Parmak izi: pencere adı + eşleşen desenin kimliği: aynı ekrandaki aynı tür hata bir bulgudur.

(W9) Araç son başlatmada komut satırı argümanı denediyse (`start_component`, `kind: argv`) ve hata metni o
argümanı adıyla anıyorsa ("Unknown flag: -x") bulgu üretilmez: uygulama geçersiz girdiyi açıkça reddetmiştir,
mesaj genel değildir. Aynı biçimde, aracın uydurduğu bağlantıdan sonra "Oops! This screen doesn't exist"
diyen ekran doğru davranıştır (kör oyun turu).

(ADR 0064) Genel başlığın yanında neden açıkça yazıyorsa ("An error occurred during a Git operation" +
"Git URL is not set.") bulgu üretilmez. Ham istisna metni yanında neden yazsa da bildirilir.

(ADR 0070) Uygulamanın kendi çökme ekranı bildirilmez: çökme zaten ayrı bir bulgudur. Pencere, çökmenin hemen
ardından ilk kez görüldüyse ve hata metni taşıyorsa çökme ekranıdır.

(ADR 0091) Uygulama çökmesini kendisi yakalayıp kendi çökme ekranını açtıysa sistem çökme bildirmez. İlk kez
görülen pencere çökmeden söz ediyor ve ham istisnayı gösteriyorsa (ya da adı "crash" taşıyıp hata metni
gösteriyorsa) bu bir çökmedir: STAB-CRASH-004, ekran başına tek bulgu. Koşuda aynı istisnayla çökme zaten
bildirildiyse bulgu üretilmez.
"""

from __future__ import annotations

import re
from typing import ClassVar

from aegis.core.events import RunEvent
from aegis.core.findings import Confidence, FindingCandidate, FindingCategory
from aegis.core.models import ActionType
from aegis.oracles.base import Oracle, OracleContext

RULE = "UX-ERRDLG-001"
RULE_CAUGHT = "STAB-CRASH-004"
EVIDENCE = ("screenshot_now", "ui_tree_now", "log_window:-5s:+1s")

# (kimlik, desen) — TR + EN. Tam eşleşme gerektirenler ^…$ ile.
PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "generic_en",
        re.compile(
            r"(?i)\b(something went wrong|unexpected error|an error (has )?occurred|"
            r"unknown error|unfortunately,? .* has stopped|oops)\b"
        ),
    ),
    (
        "generic_tr",
        re.compile(
            r"(?i)(beklenmeyen (bir )?hata|bir hata oluştu|bir şeyler ters gitti|"
            r"hata oluştu|bilinmeyen (bir )?hata)"
        ),
    ),
    ("raw_null", re.compile(r"^\s*(null|undefined|NaN|\[object Object\])\s*$")),
    (
        "raw_exception",
        re.compile(
            r"\b[a-z]\w*(\.[a-z_]\w*)+\.\w*(Exception|Error)\b|"
            r"\b\w+(Exception|Error): "
        ),
    ),
)


# Ağ/TLS kaynaklı metin: bulgu yine geçerli (kullanıcıya ham metin gösteriliyor), ama tetikleyen koşunun ağ
# koşulu olabilir (proxy CA'sı reddedildi, ağ kapalı, ağ kaosu). Rapor okuyucusu bunu bilmeli (A17).
NETWORK_TEXT = re.compile(
    r"(?i)CertPathValidator|SSLHandshake|SSLPeerUnverified|Trust anchor|UnknownHost|"
    r"Unable to resolve host|getaddrinfo|ConnectException|SocketTimeout|timed? ?out|"
    r"Failed to connect|No address associated"
)


# Uygulamanın kendi log görüntüleyicisi: zaman damgası + düzey taşıyan satırlar hata mesajı değil, kaydın
# kendisidir (A17 körlemesine tur: bildirim uygulamasının "Logs" ekranı). `16:21:14.112 ERROR:`, `E/Tag:`.
LOG_TEXT = re.compile(
    r"\d{1,2}:\d{2}:\d{2}(?:[.,:]\d+)?\s*(?:\[[^\]]*\]\s*)?"
    r"(?:[VDIWEF]/|\b(?:TRACE|DEBUG|INFO|WARN(?:ING)?|ERRO(?:R)?|FATAL|VERBOSE)\b)"
)


# Yardım sayfası: "Something went wrong" burada bir sorunun başlığıdır (kör tur: Anti-Vocale).
HELP_PAGE = re.compile(r"(?i)^\s*(frequently asked questions|faqs?|s[ıi]k(ça)? sorulan(lar| sorular))\s*$")


# Uygulama, açılmak istenen sayfanın olmadığını kullanıcıya söylüyor.
NOT_FOUND = re.compile(
    r"(?i)(does(n['’]t| not) exist|not found|no longer exists?|(can['’]?t|could(n['’]t| not)) find|"
    r"\b404\b|bulunamadı|mevcut değil)"
)


# Kullanıcının düzeltebileceği neden: kısa, nokta ile biten tek cümle.
CAUSE_LEN = 80
CAUSE = re.compile(
    r"(?i)^[^.!?]*\b(is|are) (not (set|configured|valid)|missing|required|empty|invalid)\.$|"
    r"^[^.!?]*\b(ayarlanmamış|belirtilmemiş|girilmemiş|eksik|geçersiz|boş olamaz)\.$"
)


# Uygulamanın kendi çökme ekranı: pencere adı ya da ekrandaki çökme sözü ve nitelikli istisna adı.
CRASH_WINDOW = re.compile(r"(?i)crash")
CRASH_TEXT = re.compile(
    r"(?i)\b(crash(ed|es)?|stack ?trace|absturz\w*|abgestürzt|a planté|plantage|cierre inesperado|"
    r"çöktü|çökme\w*)\b"
)
EXCEPTION = re.compile(r"\b[a-z]\w*(?:\.[A-Za-z_]\w*)*\.[A-Z][\w$]*(?:Exception|Error)\b")


def match_error(text: str) -> str | None:
    if LOG_TEXT.search(text):
        return None
    for ident, pattern in PATTERNS:
        if pattern.search(text):
            return ident
    return None


class ErrorDialogOracle(Oracle):
    rule_ids: ClassVar[tuple[str, ...]] = (RULE, RULE_CAUGHT)

    def __init__(self) -> None:
        self._windows: set[str] = set()  # görülen pencereler
        self._crash_screens: set[str] = set()
        self._crashed = False  # son ekrandan beri çökme oldu mu
        self._reported: set[str] = set()  # sistemin bildirdiği çökmelerin istisnaları

    def on_event(self, ctx: OracleContext, event: RunEvent) -> list[FindingCandidate]:
        if event.kind == "device_event":
            device_event = event.data.get("event") or {}
            if str(device_event.get("type") or "").startswith("crash"):
                self._crashed = True
                meta = device_event.get("metadata") or {}
                self._reported |= {str(v) for k in ("exception", "root_exception") if (v := meta.get(k))}
            return []
        if event.kind != "screen_observed":
            return []
        crashed, self._crashed = self._crashed, False
        if not event.data.get("is_target_app"):
            return []
        window = str(event.data.get("window_name") or "")
        # Hiç pencere görülmediyse açılışta çökmüştür: sıradaki ekran uygulamanın olağan ekranı olabilir.
        opened_by_crash = crashed and bool(self._windows) and window not in self._windows
        first_seen = window not in self._windows
        self._windows.add(window)
        if opened_by_crash and any(match_error(str(t)) for t in event.data.get("texts") or []):
            self._crash_screens.add(window)
        if window in self._crash_screens:
            return []
        if first_seen and (caught := self._caught_crash(event, window)) is not None:
            self._crash_screens.add(window)
            return caught
        out: list[FindingCandidate] = []
        seen: set[str] = set()
        injected = _injected_args(ctx)
        texts = [str(t) for t in event.data.get("texts") or []]
        refused = any(NOT_FOUND.search(t) for t in texts) and _opened_made_up_link(ctx)
        help_page = any(HELP_PAGE.search(t) for t in texts)
        explained = any(len(t) <= CAUSE_LEN and CAUSE.search(t.strip()) for t in texts)
        for text in texts:
            ident = match_error(str(text))
            if ident is None or ident in seen:
                continue
            if (refused or help_page or explained) and ident.startswith("generic"):
                continue
            if any(arg in str(text) for arg in injected):
                continue
            seen.add(ident)
            network = bool(NETWORK_TEXT.search(str(text)))
            note = (
                " Metin bir ağ/TLS hatası: koşunun ağ koşulu (proxy sertifikası, kapalı ağ, ağ kaosu) "
                "tetiklemiş olabilir; ham metni kullanıcıya göstermek yine de sorundur."
                if network
                else ""
            )
            out.append(
                FindingCandidate(
                    rule_id=RULE,
                    title=f"Kullanıcıya hata metni gösterildi ({window or 'ekran'}): {str(text)[:80]}",
                    category=FindingCategory.STABILITY,
                    confidence=Confidence.LIKELY,
                    fingerprint_key=f"errdlg|{window}|{ident}",
                    description=(
                        f"Ekranda genel/ham bir hata metni görüldü: {str(text)[:300]!r}. Hata yakalanmış ama "
                        f"kullanıcıya anlamlı bir mesaj ya da kurtarma yolu sunulmamış olabilir.{note}"
                    ),
                    related_seqs=(event.seq,),
                    evidence_requests=EVIDENCE,
                    extra={
                        "pattern": ident,
                        "text": str(text)[:300],
                        "window_name": window,
                        "network_related": network,
                    },
                )
            )
        return out

    def _caught_crash(self, event: RunEvent, window: str) -> list[FindingCandidate] | None:
        """Uygulamanın kendi yakaladığı çökmenin ekranı mı? None: değil; boş liste: çökme zaten bildirildi."""
        texts = [str(t) for t in event.data.get("texts") or []]
        if not any(match_error(t) for t in texts):
            return None
        named = CRASH_WINDOW.search(window.rsplit(".", 1)[-1]) is not None
        names = [m.group(0) for t in texts if (m := EXCEPTION.search(t))]
        if not named and not (names and any(CRASH_TEXT.search(t) for t in texts)):
            return None
        if any(name in text for name in self._reported for text in texts):
            return []
        cause = names[0] if names else ""
        shown = next((t for t in texts if cause and cause in t), next(t for t in texts if match_error(t)))
        return [
            FindingCandidate(
                rule_id=RULE_CAUGHT,
                title=f"Uygulama çöktü ve kendi hata ekranını açtı: {cause or window}",
                category=FindingCategory.STABILITY,
                confidence=Confidence.LIKELY,
                fingerprint_key=f"caught|{cause or window}",
                description=(
                    f"Uygulamanın çökme ekranı (`{window}`) açıldı: {shown[:300]!r}. Uygulama çökmeyi "
                    "kendisi yakaladığı için sistem çökme bildirmedi; kullanıcının işi yine de yarıda kaldı."
                ),
                related_seqs=(event.seq,),
                evidence_requests=EVIDENCE,
                cwe="CWE-248",
                extra={"root_cause": cause or None, "window_name": window, "text": shown[:300]},
            )
        ]


def _opened_made_up_link(ctx: OracleContext) -> bool:
    return any(action.type is ActionType.OPEN_DEEP_LINK for action in ctx.recent_actions(3))


def _injected_args(ctx: OracleContext) -> tuple[str, ...]:
    """Son başlatmada aracın denediği komut satırı argümanları (en az 2 karakterlik olanlar)."""
    for action in reversed(ctx.recent_actions(3)):
        if action.type is ActionType.START_COMPONENT and action.params.get("kind") == "argv":
            return tuple(str(a) for a in action.params.get("args") or () if len(str(a).strip()) >= 2)
    return ()
