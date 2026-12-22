"""Donuk arayüz oracle'ı — TDD-1 §10 (UX-STUCK-001).

Orkestratör, ekran içeriği `explore.stuck_after_actions` ardışık aksiyonda hiç değişmediğinde kurtarma
merdivenine girer (`recovery`, `reason: ui_stuck`) ve önce BACK dener. BACK de ekranı değiştirmediyse
(`back_effective: false`) kullanıcı bu ekranda gerçekten sıkışmıştır: hiçbir aksiyon etki etmiyor ve
geri dönülemiyor. Bu bir UX bulgusudur; aynı pencere için bir kez (parmak izi: pencere adı).

Yanlış pozitif önlemleri:
- Son `ANR_WINDOW_S` içinde ANR/çökme olduysa donukluk onun belirtisidir; ayrı bulgu üretilmez (sebep zaten
  STAB-ANR-001 / STAB-CRASH-*).
- UI ağacı olmayan ekranda (oyun, canvas; kimlik `img:` algısal hash) karar verilmez: ızgara dokunuşları
  küçük düğmeleri ıskalar, 8×8 hash oyun içi değişiklikleri görmez ve oyunlar BACK'i çoğunlukla kendisi
  işler. A17 geniş turunda üç oyunda (2048, Pixel Dungeon, Unciv) beş yanlış pozitif buradan geldi.
  (W9) Ekran görüntüsünün özeti alınamadığında ağaçsız ekran sürücünün kimliğiyle (`s:`) kalır; bu yüzden
  karar `screen_observed.tree_available` alanına da bakar (kör moddaki Swing uygulamasında yanlış pozitif).
- Etkisiz seri yalnızca BACK'ten oluşuyorsa ve ekranda dokunulabilir öğe varsa karar verilmez: tanıtım
  sihirbazı BACK'i bilerek yok sayar, kullanıcı "İleri"yle ilerler (A17 3. tur, Markor). Eski kayıtlarda
  `other_actions` alanı yoksa kural eskisi gibi çalışır.
- Aynı ekranda (aynı ekran kimliği) koşu içinde daha önce bir aksiyon içeriği değiştirdiyse karar verilmez
  (`responsive`). Keşif, etkisi bilinen aksiyonu tekrar seçmeyip etkisizleri denediğinde ekran donuk
  görünüyordu (A17 4. tur ve geniş tur tekrarı). Bedeli: önce çalışıp sonra ağacı değişmeden donan ekran
  bulunmaz; kural kullanıcının hiç ilerleyemediği ekranı arar.
- (W9b) Serideki aksiyonlardan biri uygulamaya hiç ulaşmadıysa (`undelivered`: üstünde başka bir pencere
  vardı) karar verilmez. Joplin'in açtığı Paint, Not Defteri ya da tarayıcı pencereyi örtünce kayıtlı beş
  bulgunun dördü yanlış pozitif çıkmıştı.
"""

from __future__ import annotations

from typing import ClassVar

from aegis.core.events import RunEvent
from aegis.core.findings import Confidence, FindingCandidate, FindingCategory
from aegis.oracles.base import Oracle, OracleContext

RULE = "UX-STUCK-001"
TREELESS_PREFIX = "img:"  # orkestratörün ağaçsız ekran kimliği
ANR_WINDOW_S = 30.0
EVIDENCE = ("screenshot_now", "ui_tree_now")
_CAUSES = frozenset({"anr", "crash_managed", "crash_native"})


class UiStuckOracle(Oracle):
    rule_ids: ClassVar[tuple[str, ...]] = (RULE,)

    def __init__(self) -> None:
        self._windows: dict[str, str] = {}  # screen_hash → pencere adı
        self._treeless: set[str] = set()  # ağacı okunamayan ekranların kimlikleri

    def on_event(self, ctx: OracleContext, event: RunEvent) -> list[FindingCandidate]:
        if event.kind == "screen_observed":
            observed = str(event.data.get("screen_hash"))
            self._windows[observed] = str(event.data.get("window_name") or "")
            if event.data.get("tree_available") is False:
                self._treeless.add(observed)
            return []
        if event.kind != "recovery" or event.data.get("reason") != "ui_stuck":
            return []
        if event.data.get("step") != "back" or event.data.get("back_effective") is not False:
            return []
        recent = ctx.recent_events({"device_event"}, ANR_WINDOW_S)
        if any((e.data.get("event") or {}).get("type") in _CAUSES for e in recent):
            return []
        screen_hash = str(event.data.get("screen_hash") or "")
        if screen_hash.startswith(TREELESS_PREFIX) or screen_hash in self._treeless:
            return []
        if event.data.get("undelivered"):
            return []  # girdi başka pencere yüzünden gönderilmedi: ekranın tepkisi bilinmiyor
        if event.data.get("responsive"):
            return []  # bu ekranda daha önce bir aksiyon etki etti: kullanıcı ilerleyebilir
        if event.data.get("other_actions") == 0 and int(event.data.get("clickable") or 0) > 0:
            return []  # yalnızca BACK denendi, ekranda dokunulacak öğe var: kullanıcı ilerleyebilir
        window = self._windows.get(screen_hash, "")
        actions = event.data.get("actions")
        return [
            FindingCandidate(
                rule_id=RULE,
                title=f"Ekran donuk: aksiyonlar etkisiz ve geri dönülemiyor ({window or screen_hash})",
                category=FindingCategory.STABILITY,
                confidence=Confidence.POSSIBLE,
                fingerprint_key=f"stuck|{window or screen_hash}",
                description=(
                    f"Ekran içeriği art arda {actions} aksiyonda değişmedi ve BACK de ekranı değiştirmedi. "
                    "Kullanıcı bu ekranda sıkışabilir (sonsuz yükleme, kilitli diyalog, işlenmeyen BACK)."
                ),
                related_seqs=(event.seq,),
                evidence_requests=EVIDENCE,
                extra={"screen_hash": screen_hash, "window_name": window, "actions": actions},
            )
        ]
