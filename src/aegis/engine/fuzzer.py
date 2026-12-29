"""Girdi fuzzer'ı — TDD-1 §8.2–8.3.

Bir ekrandaki her düzenlenebilir alan için tohumlu bir alan × payload planı çıkarılır. Her "vaka":

    INPUT_TEXT(alan, payload) → [diğer alanlara geçerli değer] → TAP(gönder)

Gönderim olmadan payload çoğu zaman uygulamanın mantığına hiç ulaşmaz (istemci doğrulaması, kaydet
düğmesi); `submit_after_input` bu yüzden varsayılan açıktır. Gönderim sonrası uygulama başka ekrana
geçerse fuzzer, planı bitmemiş en yakın form ekranına `ScreenGraph.path_to` ile döner. Yapacak işi
kalmadığında `None` döner ve orkestratör keşif stratejisine düşer (yeni formlar bulunsun).

Canary payload'ları ve geçerli değerlerdeki `{canary}` yer tutucuları `CanaryRegistry`'den çekilir;
hangi canary'nin hangi aksiyonla girildiği aksiyon gönderilince bağlanır (`bind_action`).

"Parola tekrarı" alanı eşinin değerini alır (ADR 0055); yalnız kendi tek vakasında farklı değer yazılır.

Satır içi fuzz (`explore.inline_fuzz`): keşif yeni bir form ekranı gördüğünde orkestratör o ekran için
`inline_cases_per_screen` vaka çalıştırır; böylece fuzz yalnızca keşfin sonradan ulaştığı ekranlarla
sınırlı kalmaz. (W9b) Sınır pencere adı başına da uygulanır: fuzz'ın yazdığı metin aynı diyaloğu yeni ekran
kimliklerine böler ve alanlarının kararlı kimliği yoksa her biri ayrı form sayılır. W9 turunda keşif
aksiyonlarının üçte biri aynı birkaç diyaloğun satır içi vakalarına gidiyordu; kalan vakaları fuzz fazı yapar.
Sınama metinleri bittikten sonra form hâlâ karşıdaysa bütün alanları geçerli değerle doldurulup gönderilir
(ADR 0086): kaydı oluşmayan formun arkasındaki ekranlar keşifte hiç görülmüyordu.

Alana ilk yazışta sürücüden klavyeye bildirilen tür istenir (`ask_keyboard`); öğrenilen tür sonraki vakaların
payload'larını ve geçerli değerleri belirler. Gönder düğmesi bulunamazsa klavyenin gönderme tuşuna basılır.
"""

from __future__ import annotations

import random
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import zip_longest
from typing import cast

from aegis.core.canary import CanaryKind
from aegis.core.config import FuzzSection
from aegis.core.models import Action, ActionResult, ActionType, Capability, ScreenState, UIElement
from aegis.core.seeds import derive_seed
from aegis.engine.canary import CanaryRegistry
from aegis.engine.field_inference import (
    CONFIRMED_TYPES,
    FieldType,
    fold,
    infer_field_type,
    is_confirmation,
    nearby_label,
    refine,
)
from aegis.engine.payloads import Generated, PayloadLibrary, PayloadSpec, generate
from aegis.engine.screen_graph import action_signature
from aegis.engine.strategies.base import ScreenGraphView
from aegis.engine.strategies.candidates import ActionPolicy

# Gönderim adayı metinleri (TDD-1 §8.3); kelime düzeyinde, Türkçe sadeleştirilmiş (fold) biçimde.
SUBMIT_WORDS = frozenset(
    {
        "save", "kaydet", "submit", "gonder", "send", "login", "giris", "ok", "tamam", "next", "ileri",
        "continue", "devam", "done", "bitti", "search", "ara", "apply", "uygula", "create", "olustur",
        "add", "ekle", "confirm", "onayla", "sign", "register", "kayit", "update", "guncelle",
    }
)  # fmt: skip
# Alanı olmayan ekranda bu sözcükler gönderim değil gezinmedir (ör. arama ekranını açan "Ara" düğmesi).
_NEEDS_FIELD = frozenset({"search", "ara"})
# Formu göndermeden kapatan düğmeler: tahminle seçilmez (ADR 0071). Latin dışı yazılar alt dizi olarak aranır.
CANCEL_WORDS = frozenset(
    {
        "cancel", "iptal", "vazgec", "close", "kapat", "dismiss", "back", "geri", "clear", "temizle",
        "abbrechen", "schliessen", "annuler", "fermer", "cancelar", "cerrar", "fechar", "annulla", "chiudi",
        "annuleren", "anuluj", "avbryt",
    }
)  # fmt: skip
_CANCEL_PARTS = ("取消", "关闭", "關閉", "キャンセル", "閉じる", "취소", "닫기", "отмена", "закрыть", "إلغاء")
_WORD = re.compile(r"[a-z0-9]+")
MAX_GOAL_FAILURES = 2
ASKS_PER_WINDOW = 12  # klavye türü sorulan alan; kararlı kimliği olmayan alan her ekranda yeni sayılır
ENTER_ACTIONS = frozenset({"go", "search", "send", "done"})  # klavyede gönderme tuşu olan alan
ENTER_FAILURES = 3  # art arda bu kadar etkisiz Enter'dan sonra o pencerede denenmez
VALID_CASES_PER_WINDOW = 8  # kararlı kimliği olmayan form her ekranda yeni sayılır
FORM_SLICE = 8  # bir form art arda bu kadar vakadan sonra sırayı daha az denenmiş forma verir
EXPLORE_SLICE = 32  # ikinci turun iki dilimi arasında keşfe kalan aksiyon
SECOND_ROUND_PATIENCE = 10  # yolu bilinmeyen form için bu kadar kez keşfe fırsat verilir
DICTIONARY_STEP = 3  # her üçüncü vaka uygulamanın kendi sabitlerinden: ilk vakalar genel payload'lara kalır
_CANARY_KINDS: frozenset[str] = frozenset(
    {"password", "email", "phone", "number", "free_text", "search", "url"}
)


@dataclass
class _Field:
    signature: str
    element: UIElement
    field_type: FieldType
    repeats: str | None = None  # "parola tekrarı" alanı: değerini tekrarladığı alanın imzası


@dataclass
class _ScreenPlan:
    pending: list[tuple[str, PayloadSpec]]  # (alan imzası, payload) — sıralı
    rest: list[tuple[str, PayloadSpec]] = field(
        default_factory=list
    )  # alan başına sınırı aşanlar: ikinci tur
    done: int = 0
    inline_done: int = 0
    valid_done: int = 0  # bütünüyle geçerli değerle gönderim
    field_types: dict[str, FieldType] = field(default_factory=dict)
    long_sent: dict[str, int] = field(default_factory=dict)  # düğme → aldığı uzun metin sayısı
    unlocked: set[str] = field(default_factory=set)  # yazmadan önce kapalı, yazınca açılan düğmeler


@dataclass
class _SubmitStep:
    """Vakanın son adımı: düğme, metin yazıldıktan sonraki ekrandan seçilir (ADR 0071)."""

    plan: _ScreenPlan
    before: ScreenState
    case: int
    long: bool
    expected: bool  # yazmadan önce de basılacak bir düğme vardı: ekran değişirse vaka yarım kalmıştır


def _labels(element: UIElement) -> tuple[str, ...]:
    return (element.text, element.content_desc, element.locator.resource_id or "")


def _tokens(label: str) -> set[str]:
    text = label.split(":id/", 1)[1] if ":id/" in label else label
    return set(_WORD.findall(fold(re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text).replace("_", " "))))


def is_submit(element: UIElement, has_fields: bool = True) -> bool:
    if element.editable or not element.clickable or element.checkable:
        return False
    # Arama kutusunun "×" düğmesi (`search_close_btn`, "Clear query") arama yapmaz, metni siler (ADR 0071).
    # "Kaydet ve kapat" ise gönderimdir: kapatma sözcüğü yalnız arama sözcüğünü geçersiz kılar.
    words = SUBMIT_WORDS if has_fields and not is_cancel(element) else SUBMIT_WORDS - _NEEDS_FIELD
    return any(_tokens(label) & words for label in _labels(element) if label)


def is_cancel(element: UIElement) -> bool:
    return any(
        _tokens(label) & CANCEL_WORDS or any(part in label.casefold() for part in _CANCEL_PARTS)
        for label in _labels(element)
        if label
    )


def _with_inner_text(screen: ScreenState, button: UIElement) -> UIElement:
    """Compose düğmesinin yazısı düğmede değil, içindeki tek metin öğesinde durur. Birden çok metin varsa
    öğe düğme değil liste satırıdır: yazısı alınmaz."""
    if button.text or button.content_desc:
        return button
    inside = button.locator.structural_path + "/"
    texts = [e.text for e in screen.elements if e.text and e.locator.structural_path.startswith(inside)]
    return button.model_copy(update={"text": texts[0]}) if len(texts) == 1 else button


LONG_TEXT = 64  # sabit boyutlu arabellekleri taşıran uzunluk


def _buttons_below(screen: ScreenState, buttons: list[UIElement]) -> list[UIElement]:
    """Adı gönderime benzeyen düğme yoksa son alanın altındaki düğmeler, yakından uzağa. Ölçüldü:
    "Çalıştır" düğmeli formda altı koşunun altısında da payload'lar yazıldı ama hiç gönderilmedi (ADR
    0034)."""
    bottoms = [e.bounds.y2 for e in screen.elements if e.editable and e.enabled]
    if not bottoms:
        return []
    below = [e for e in buttons if not e.checkable and e.bounds.y1 >= max(bottoms)]
    return sorted(below, key=lambda e: (e.bounds.y1, e.bounds.x1))


def _guess(candidates: list[UIElement], case: int, long_sent: dict[str, int] | None) -> UIElement | None:
    """(W10) Gönder düğmesi tahminse tek düğmeye bağlanılmaz: tek sayılı vakalar en yakın düğmeyi, çift
    sayılılar sıradaki iki düğmeyi dener. İki eylemli formda ikinci düğme hiçbir metni almıyordu (WN01b).
    (W11) Uzun metin (`long_sent` verilir) en az uzun metin almış düğmeye gider. Ölçüldü: vaka sırası uzun
    metinlerin ikisini de aynı düğmeye düşürüyor, taşan arabelleğe en çok 18 karakter ulaşıyordu."""
    if not candidates:
        return None
    others = candidates[1:3]
    turn = candidates[0] if case % 2 or not others else others[(case // 2 - 1) % len(others)]
    if long_sent is None:
        return turn
    chosen = min([turn, *candidates[:3]], key=lambda e: long_sent.get(_signature(e), 0))
    long_sent[_signature(chosen)] = long_sent.get(_signature(chosen), 0) + 1
    return chosen


def _buttons_beside(screen: ScreenState, buttons: list[UIElement]) -> list[UIElement]:
    """(W10) Altta düğme de yoksa son alanla aynı satırda, sağındaki düğmeler (arama kutusu düzeni).
    Ölçüldü: AegisTargetWin'in "Çalıştır" düğmesi alanın sağında; çökerten metin dört koşuda da yazıldı ama
    hiç gönderilmedi."""
    fields = [e.bounds for e in screen.elements if e.editable and e.enabled]
    if not fields:
        return []
    last = max(fields, key=lambda b: (b.y2, b.x2))
    beside = [
        e
        for e in buttons
        if not e.checkable and e.bounds.x1 >= last.x2 and e.bounds.y1 < last.y2 and e.bounds.y2 > last.y1
    ]
    return sorted(beside, key=lambda e: e.bounds.x1)


def _near_fields(screen: ScreenState, buttons: list[UIElement]) -> list[UIElement]:
    likely = [e for e in buttons if not is_cancel(e)]
    return _buttons_below(screen, likely) or _buttons_beside(screen, likely)


def form_identity(screen: ScreenState) -> str:
    """Formun kimliği: pencere + alanlar + gönder düğmesi. Ekran kimliği içerikle değişir (arama sonucu, hata
    metni); form aynı kalır. Alanların kararlı kimliği (resource-id, açıklama) yoksa ekran kimliği döner:
    iki ayrı form yanlışlıkla birleşmesin."""
    fields = {_signature(e) for e in screen.elements if e.editable and e.enabled}
    if not fields or not all(s.split(":", 1)[1].startswith(("id=", "desc=")) for s in fields):
        return screen.screen_hash
    submit = next((e.locator for e in screen.elements if is_submit(e)), None)
    button = (submit.resource_id or submit.content_desc or submit.text or "") if submit is not None else ""
    return "|".join(["form", screen.window_name or "", *sorted(fields), button])


def _window_key(screen: ScreenState) -> str:
    return f"window:{screen.window_name}" if screen.window_name else screen.screen_hash


def _signature(element: UIElement) -> str:
    return action_signature(
        Action(action_id="", type=ActionType.INPUT_TEXT, target=element.locator, origin="fuzzer")
    )


_FieldKey = tuple[str, str, str]


def _field_key(element: UIElement, screen: ScreenState) -> _FieldKey:
    """Ekran kimliği içerikle değişse de aynı kalan alan kimliği. Kararlı kimliği olmayan alanı (Compose)
    ağaçtaki yeri tek başına ayırmaz: etiketi de katılır."""
    signature = _signature(element)
    stable = signature.split(":", 1)[1].startswith(("id=", "desc="))
    label = "" if stable else element.hint or nearby_label(element, screen) or ""
    return _window_key(screen), signature, label


def _long_text_early(chosen: list[PayloadSpec]) -> None:
    """Bu alan tipini hedefleyen en uzun metin en geç ikinci vakadır; ilk vaka tohuma kalır. Ölçüldü (T01, 22
    kısa koşu): 5001 karakter tohum 91'de sona kaldı, dört koşunun ikisinde hata bulunamadan süre bitti."""
    sizes = [0 if "*" in s.targets else int(s.params.get("count", 0)) for s in chosen]
    longest = max(sizes, default=0)
    index = sizes.index(longest) if longest >= LONG_TEXT else 0
    if index > 1:
        chosen.insert(1, chosen.pop(index))


def _round_robin(per_field: list[list[tuple[str, PayloadSpec]]]) -> list[tuple[str, PayloadSpec]]:
    """Alanlar arasında sırayla: her alan erkenden en az bir payload alır."""
    return [case for row in zip_longest(*per_field) for case in row if case is not None]


class Fuzzer:
    def __init__(
        self,
        library: PayloadLibrary,
        config: FuzzSection,
        registry: CanaryRegistry,
        master_seed: int,
        capabilities: frozenset[Capability],
        policy: ActionPolicy | None = None,
    ) -> None:
        self.library = library
        self.config = config
        self.registry = registry
        self.master_seed = master_seed
        self.capabilities = capabilities
        self.policy = policy or ActionPolicy()
        self.plans: dict[str, _ScreenPlan] = {}  # ekran → plan; aynı formun ekranları planı paylaşır
        self.dictionary: tuple[PayloadSpec, ...] = ()  # (A16) uygulamanın kodundaki sabitler
        self._forms: dict[str, _ScreenPlan] = {}  # form kimliği → plan
        self._queue: list[Action] = []
        self._queue_form: str | None = None
        self._submit_step: _SubmitStep | None = None  # kuyruk bitince basılacak gönder düğmesi
        self._case: tuple[str, PayloadSpec] | None = None  # süren vaka (alan imzası, payload)
        self._case_window: str | None = None  # satır içi vakanın pencere anahtarı
        self._retried: set[tuple[str, str, str]] = set()  # (form, alan, payload): vaka başına tek yineleme
        self._nav: list[Action] = []
        self._goal: str | None = None
        self.goal_failures: dict[str, int] = {}
        self._shortcuts: set[tuple[str, str]] = set()  # denenen (ekran, hedef) kısa yolları
        self._option_defaults: dict[tuple[str, str], bool] = {}  # (form, seçenek imzası) → ilk görülen durum
        self._explore_left = 0  # ikinci turun sıradaki diliminden önce keşfe kalan aksiyon
        self._idle = 0  # bekleyen form var ama yolu yok: art arda kaç kez
        self.cases = 0
        self.payloads_sent: dict[str, int] = {}
        self._inline_windows: dict[str, int] = {}  # (W9b) pencere adı → satır içi vaka sayısı
        self._keyboards: dict[_FieldKey, tuple[str, str]] = {}  # alan → (tür, gönderme tuşu)
        self._asked: set[_FieldKey] = set()
        self._asking: dict[str, tuple[_FieldKey, str]] = {}  # alan imzası → (alan, form): yanıtı beklenen
        self._asks: dict[str, int] = {}  # pencere → sorulan alan
        self._enter_failed: dict[str, int] = {}  # pencere → art arda etkisiz Enter
        self._entered: tuple[str, str] | None = None  # (pencere, ekran): son Enter'ın sonucu bekleniyor
        self._valid_windows: dict[str, int] = {}  # pencere adı → geçerli gönderim sayısı

    # ------------------------------------------------------------ dış arayüz
    @property
    def enabled(self) -> bool:
        return Capability.INPUT_TEXT in self.capabilities and len(self.library) > 0

    def requeue_interrupted(self) -> bool:
        """(W11) Ekran değiştiği için gönderilemeyen vaka bir kez daha denenir (araya giren pencere ya da
        kaydedince gecikmeli kapanan form).
        Ölçüldü: WT01'i üreten metin ARM64'te iki koşuda yazıldı, "Kaydet"ten önce Terminal öne geçti ve metin
        kayboldu."""
        form, case = self._queue_form, self._case
        plan = self._forms.get(form) if form is not None else None
        waiting = self._submit_step is not None and self._submit_step.expected
        if form is None or case is None or plan is None or not (self._queue or waiting):
            return False
        key = (form, case[0], case[1].id)
        if key in self._retried:
            return False
        self._retried.add(key)
        plan.pending.insert(0, case)
        if self._case_window is not None:  # yarım kalan vaka satır içi paydan düşmez
            plan.inline_done -= 1
            self._inline_windows[self._case_window] -= 1
        return True

    def reset_plan(self) -> None:
        """Başlatma/kurtarma sonrası yarım vaka ve gezinme planı geçersizdir."""
        self._case = self._case_window = None
        self._drop_case()
        self._nav = []
        self._goal = None

    @property
    def _unfinished(self) -> bool:
        return bool(self._queue) or self._submit_step is not None

    def _drop_case(self) -> None:
        self._queue = []
        self._queue_form = None
        self._submit_step = None

    def has_work(self, screen: ScreenState) -> bool:
        plan = self._plan_for(screen)
        return plan is not None and bool(plan.pending)

    def wants_inline(self, screen: ScreenState) -> bool:
        """Keşif sırasında bu ekranda satır içi fuzz vakası çalıştırılmalı mı?"""
        if self._unfinished and self._queue_form == form_identity(screen):
            return True
        plan = self._plan_for(screen)
        return plan is not None and (self._inline_left(screen, plan) or self._valid_left(screen, plan))

    def _inline_left(self, screen: ScreenState, plan: _ScreenPlan) -> bool:
        limit = self.config.inline_cases_per_screen
        return (
            bool(plan.pending)
            and plan.inline_done < limit
            and self._inline_windows.get(_window_key(screen), 0) < limit
        )

    def _valid_left(self, screen: ScreenState, plan: _ScreenPlan) -> bool:
        """Yalnız arama kutusu olan ya da gönder düğmesi bulunmayan formda geçerli gönderim yapılmaz."""
        if (
            not self.config.submit_after_input
            or plan.valid_done >= self.config.valid_cases_per_form
            or self._valid_windows.get(_window_key(screen), 0) >= VALID_CASES_PER_WINDOW
            or set(plan.field_types.values()) <= {"search"}
        ):
            return False
        enter = any(e.editable and self._has_enter(e, screen) for e in screen.elements)
        return bool(plan.unlocked) or enter or self._has_submit(screen, self._buttons(screen))

    def next_action(self, screen: ScreenState, graph: ScreenGraphView, inline: bool = False) -> Action | None:
        """Sıradaki fuzz aksiyonu; yapacak iş yoksa None."""
        self._judge_enter(screen)
        if not self.enabled or not screen.is_target_app:
            self.reset_plan()
            return None
        if not screen.tree_available:
            # Burada form doldurulmaz ama forma giden yol oyun ekranından geçebilir. Ölçüldü (51645455557):
            # yol burada unutulunca menüden hep aynı oyuna girildi, aksiyonların %46'sı ona gitti.
            nav, goal = self._nav, self._goal
            self.reset_plan()
            self._nav, self._goal = nav, goal
            return self._next_step(screen)
        if self._unfinished:
            if self._queue_form == form_identity(screen):
                if self._queue:
                    return self._queue.pop(0)
                step, self._submit_step = self._submit_step, None
                submit = self._submit(screen, step) if step is not None else None
                if submit is not None:
                    return submit
            # Vaka ortasında ekran değişti: kalan adımlar geçersiz. Ölçüldü (T01, tohum 91): not kaydedilince
            # form 1,5 sn sonra kapanıyor, sıradaki metin kapanan forma yazılıp kayboluyordu.
            self.requeue_interrupted()
            self._drop_case()
            if inline and not self.wants_inline(screen):
                return None  # gönder düğmesi bulunamadı ve satır içi pay bitti: sıra keşfin
        plan = self._plan_for(screen)
        if not inline and plan is not None and plan.pending and plan.done and plan.done % FORM_SLICE == 0:
            action = self._navigate(screen, graph, below=plan.done)
            if action is not None:
                return action
        if inline and plan is not None and not self._inline_left(screen, plan):
            return self._start_valid(screen, plan) if self._valid_left(screen, plan) else None
        if plan is not None and plan.pending:
            self._nav = []
            self._goal = None
            self._case_window = None
            self._idle = 0
            if inline:
                plan.inline_done += 1
                key = self._case_window = _window_key(screen)
                self._inline_windows[key] = self._inline_windows.get(key, 0) + 1
            return self._start_case(screen, plan)
        if inline:
            return None
        action = self._navigate(screen, graph)
        if action is not None:
            self._idle = 0
            return action
        if not self._second_round(screen, graph):
            return None
        plan = self._plan_for(screen)
        if plan is not None and plan.pending:
            return self._start_case(screen, plan)
        return self._navigate(screen, graph)

    def _second_round(self, screen: ScreenState, graph: ScreenGraphView) -> bool:
        """Ulaşılabilen formların denemeleri bitince alan başına sınırı aşan payload'lar da sıraya girer.
        Ölçüldü (2 saatlik koşu): denemeler fuzz aşamasının 6. dakikasında bitti, kalan 34 dakikada kitaplığın
        yarısı hiç denenmeden yalnız gezildi. Yolu bilinmeyen form sonsuza kadar beklenmez (40 dakikalık koşu:
        14 denemesi kalan böyle bir form ikinci turu hiç başlatmadı).

        Tur, ulaşılabilen en az denenmiş formdan `FORM_SLICE` vakalık dilimlerle ilerler; aralarda
        `EXPLORE_SLICE` aksiyon keşfe kalır. Ölçüldü (gerçek uygulama turu): 20 koşunun 11'inde ikinci tur
        fuzz fazının 96-179 saniyesini birkaç alana harcadı ve keşfi durdurdu; başlamadığı iki uygulamada o
        sürede 35-87 yeni ekran bulundu."""
        if self._explore_left > 0:
            self._explore_left -= 1
            return False
        if any(p.pending and self.goal_failures.get(h, 0) < MAX_GOAL_FAILURES for h, p in self.plans.items()):
            self._idle += 1
            if self._idle < SECOND_ROUND_PATIENCE:
                return False
        self._idle = 0
        here = screen.screen_hash
        near = {here, *graph.reachable(here)}
        plan = min(
            (
                p
                for h, p in self.plans.items()
                if p.rest and h in near and (h == here or self.goal_failures.get(h, 0) < MAX_GOAL_FAILURES)
            ),
            key=lambda p: p.done,
            default=None,
        )
        if plan is None:
            return False
        plan.pending.extend(plan.rest[:FORM_SLICE])
        plan.rest = plan.rest[FORM_SLICE:]
        self._explore_left = EXPLORE_SLICE
        return True

    def on_result(self, action: Action, result: ActionResult) -> None:
        if action.payload_id and action.origin == "fuzzer" and not action.params.get("repeats"):
            self.payloads_sent[action.payload_id] = self.payloads_sent.get(action.payload_id, 0) + 1
        canary = action.params.get("canary")
        if isinstance(canary, str):
            self.registry.bind_action(canary, action.action_id)
        self._learn(action, result)

    def _learn(self, action: Action, result: ActionResult) -> None:
        """Alanın gerçek türü: süren planın o alandaki vakaları da yeni türün payload'larıyla değişir."""
        told, ime = result.achieved.get("input_type"), result.achieved.get("ime_action")
        signature = action_signature(action)
        asked = self._asking.pop(signature, None) if action.params.get("ask_keyboard") else None
        if asked is None or not isinstance(told, str):
            return
        key, form = asked
        self._keyboards[key] = (told, str(ime))
        plan = self._forms.get(form)
        old = plan.field_types.get(signature) if plan is not None else None
        if plan is None or old is None or (new := refine(old, told, str(ime))) == old:
            return
        plan.field_types[signature] = new
        rng = random.Random(derive_seed(self.master_seed, "fuzzer", f"{form}|{signature}|{new}"))
        chosen = self.library.select(new, self.config.categories, rng, self.config.max_payloads_per_field)
        _long_text_early(chosen)
        waiting = iter(chosen)
        plan.pending = [
            (s, next(waiting, spec)) if s == signature and spec.category != "dictionary" else (s, spec)
            for s, spec in plan.pending
        ]
        used = {spec.id for s, spec in plan.pending if s == signature}
        plan.rest = [(s, spec) for s, spec in plan.rest if s != signature] + [
            (signature, spec) for spec in self._left_out(new, chosen) if spec.id not in used
        ]

    def _judge_enter(self, screen: ScreenState) -> None:
        if self._entered is None:
            return
        (window, before), self._entered = self._entered, None
        same = screen.screen_hash == before
        self._enter_failed[window] = self._enter_failed.get(window, 0) + 1 if same else 0

    def summary(self) -> dict[str, int]:
        return {
            "form_screens": len([p for p in self._forms.values() if p.pending or p.done]),
            "cases": self.cases,
            "pending": sum(len(p.pending) for p in self._forms.values()),
            "canaries": self.registry.factory.issued,
        }

    # ------------------------------------------------------------ plan
    def fields(self, screen: ScreenState) -> list[_Field]:
        out: list[_Field] = []
        seen: set[str] = set()
        for element in screen.elements:
            if not element.editable or not element.enabled or self.policy.classify(element) == "avoid":
                continue
            sig = _signature(element)
            if sig in seen:
                continue
            seen.add(sig)
            field_type = infer_field_type(element, screen)
            keyboard = self._keyboards.get(_field_key(element, screen))
            if keyboard is not None and field_type != "password":
                field_type = refine(field_type, *keyboard)
            repeats = None
            if field_type in CONFIRMED_TYPES and is_confirmation(element, screen):
                # En yakın önceki asıl alan: "eski parola, yeni parola, tekrar" formunda yeni parola.
                originals = [f for f in out if f.field_type == field_type and f.repeats is None]
                repeats = originals[-1].signature if originals else None
            out.append(_Field(sig, element, field_type, repeats))
        return out

    def _plan_for(self, screen: ScreenState) -> _ScreenPlan | None:
        here = screen.screen_hash
        plan = self.plans.get(here)
        if plan is not None:
            return plan
        if not screen.is_target_app or not screen.tree_available:
            return None
        fields = self.fields(screen)
        if not fields:
            return None
        form = form_identity(screen)
        if form in self._forms:
            self.plans[here] = self._forms[form]
            return self.plans[here]
        rng = random.Random(derive_seed(self.master_seed, "fuzzer", here))
        per_field: list[list[tuple[str, PayloadSpec]]] = []
        rest: list[list[tuple[str, PayloadSpec]]] = []
        mismatches: list[tuple[str, PayloadSpec]] = []
        for f in fields:
            chosen = self.library.select(
                f.field_type, self.config.categories, rng, self.config.max_payloads_per_field
            )
            if f.repeats is not None:  # uymayan tekrar her değerde aynı hatayı verir: bir vaka, en sonda
                mismatches += [(f.signature, spec) for spec in chosen[:1]]
                continue
            _long_text_early(chosen)
            for n, spec in enumerate(self._dictionary_for(f.field_type), 1):
                chosen.insert(min(n * DICTIONARY_STEP - 1, len(chosen)), spec)
            per_field.append([(f.signature, spec) for spec in chosen])
            rest.append([(f.signature, spec) for spec in self._left_out(f.field_type, chosen)])
        plan = _ScreenPlan(
            pending=_round_robin(per_field) + mismatches,
            rest=_round_robin(rest),
            field_types={f.signature: f.field_type for f in fields},
        )
        self.plans[here] = self._forms[form] = plan
        return plan

    def _dictionary_for(self, field_type: FieldType) -> list[PayloadSpec]:
        return [s for s in self.dictionary if s.accepts(field_type)][: self.config.max_dictionary_per_field]

    def _left_out(self, field_type: FieldType, chosen: list[PayloadSpec]) -> list[PayloadSpec]:
        """İlk tura girmeyenler; bu alan tipini açıkça hedefleyenler önce."""
        used = {spec.id for spec in chosen}
        pool = self.library.ui_candidates(field_type, self.config.categories)
        if self.config.max_dictionary_per_field:
            pool += [s for s in self.dictionary if s.accepts(field_type)]
        return sorted((s for s in pool if s.id not in used), key=lambda s: "*" in s.targets)

    # ------------------------------------------------------------ vaka
    def _start_case(self, screen: ScreenState, plan: _ScreenPlan) -> Action | None:
        fields = {f.signature: f for f in self.fields(screen)}
        while plan.pending:
            signature, spec = plan.pending.pop(0)
            target = fields.get(signature)
            if target is None:
                continue  # alan bu gözlemde yok (ör. klavye örttü); vaka atlanır
            self._case = (signature, spec)
            plan.done += 1
            self.cases += 1
            steps = [self._input(target, spec, screen)]
            if self.config.submit_after_input:
                others = [f for f in fields.values() if f.signature != signature]
                steps += self._fill_all(others, screen, {signature: steps[0]})
                if self.config.toggle_options:
                    steps.extend(self._toggles(screen, first_case=plan.done == 1))
                long = len(steps[0].payload or "") >= LONG_TEXT
                buttons = self._buttons(screen)
                expected = self._has_submit(screen, buttons)
                self._submit_step = _SubmitStep(plan, screen, plan.done, long, expected)
            steps = self._ask(steps, screen)
            self._queue = steps[1:]
            self._queue_form = form_identity(screen)
            return steps[0]
        return None

    def _fill_all(
        self, fields: list[_Field], screen: ScreenState, written: dict[str, Action]
    ) -> list[Action]:
        steps: list[Action] = []
        for f in fields:
            # Eşinin kendisi sınanıyorsa ya da geçerli değer aldıysa aynısı yazılır.
            original = written.get(f.repeats) if f.repeats is not None else None
            fill = self._fill(f, screen) if original is None else self._repeat(f, original)
            written[f.signature] = fill
            steps.append(fill)
        return steps

    def _start_valid(self, screen: ScreenState, plan: _ScreenPlan) -> Action | None:
        """Formu bütünüyle geçerli değerlerle gönderir. Seçeneklere dokunulmaz; yarım kalırsa yinelenmez."""
        steps = self._fill_all(self.fields(screen), screen, {})
        if not steps:
            return None
        self._nav, self._goal = [], None
        self._case = self._case_window = None
        plan.valid_done += 1
        key = _window_key(screen)
        self._valid_windows[key] = self._valid_windows.get(key, 0) + 1
        self._submit_step = _SubmitStep(plan, screen, plan.valid_done, long=False, expected=False)
        steps = self._ask(steps, screen)
        self._queue, self._queue_form = steps[1:], form_identity(screen)
        return steps[0]

    def _ask(self, steps: list[Action], screen: ScreenState) -> list[Action]:
        """Türü bilinmeyen alana ilk yazışta sürücü klavyeye bakar; parola alanını ağaç zaten söyler."""
        form, window = form_identity(screen), _window_key(screen)
        keys = {_signature(e): _field_key(e, screen) for e in screen.elements if e.editable}
        out: list[Action] = []
        for step in steps:
            signature = action_signature(step)
            key = keys.get(signature) if step.type is ActionType.INPUT_TEXT else None
            if (
                key is not None
                and step.params.get("field_type") != "password"
                and key not in self._asked
                and self._asks.get(window, 0) < ASKS_PER_WINDOW
            ):
                self._asked.add(key)
                self._asking[signature] = (key, form)
                self._asks[window] = self._asks.get(window, 0) + 1
                step = step.model_copy(update={"params": {**step.params, "ask_keyboard": True}})
            out.append(step)
        return out

    def _has_enter(self, element: UIElement, screen: ScreenState) -> bool:
        return self._keyboards.get(_field_key(element, screen), ("", ""))[1] in ENTER_ACTIONS

    def _enter(self, screen: ScreenState) -> Action | None:
        """Klavyenin gönderme tuşu ("Ara", "Git", "Bitti"); tuşu olan son alana basılır."""
        window = _window_key(screen)
        if self._enter_failed.get(window, 0) >= ENTER_FAILURES:
            return None
        ready = [f.element for f in self.fields(screen) if self._has_enter(f.element, screen)]
        if not ready:
            return None
        self._entered = (window, screen.screen_hash)
        return Action(
            action_id="",
            type=ActionType.KEY,
            target=ready[-1].locator,
            params={"key": "enter", "submit": True},
            origin="fuzzer",
        )

    def _input(self, target: _Field, spec: PayloadSpec, screen: ScreenState) -> Action:
        generated = generate(spec, self.master_seed, self._canary_source(target, screen, spec.id))
        return self._input_action(target, generated, {"field_type": target.field_type})

    def _fill(self, target: _Field, screen: ScreenState) -> Action:
        template = self.config.valid_values.get(target.field_type)
        if template is None:
            template = self.config.valid_values.get("free_text", "Aegis")
        value, canary = template, None
        if "{canary}" in template:
            kind = cast(CanaryKind, target.field_type if target.field_type in _CANARY_KINDS else "other")
            canary = self.registry.issue(
                kind,
                "valid_value",
                element_id=target.element.element_id,
                screen_hash=screen.screen_hash,
                payload_id=f"valid.{target.field_type}",
            )
            value = template.replace("{canary}", canary)
        generated = Generated(f"valid.{target.field_type}", value, canary)
        return self._input_action(target, generated, {"field_type": target.field_type, "fill": True})

    @staticmethod
    def _repeat(target: _Field, original: Action) -> Action:
        return original.model_copy(
            update={"target": target.element.locator, "params": {**original.params, "repeats": True}}
        )

    def _input_action(self, target: _Field, generated: Generated, params: dict[str, object]) -> Action:
        extra: dict[str, object] = dict(params)
        if generated.canary:
            extra["canary"] = generated.canary
        return Action(
            action_id="",
            type=ActionType.INPUT_TEXT,
            target=target.element.locator,
            payload=generated.value,
            payload_id=generated.payload_id,
            params=extra,
            origin="fuzzer",
        )

    def _canary_source(
        self, target: _Field, screen: ScreenState, payload_id: str
    ) -> Callable[[CanaryKind], str]:
        def issue(kind: CanaryKind) -> str:
            return self.registry.issue(
                kind,
                "fuzzer",
                element_id=target.element.element_id,
                screen_hash=screen.screen_hash,
                payload_id=payload_id,
            )

        return issue

    def _toggles(self, screen: ScreenState, *, first_case: bool) -> list[Action]:
        """(W8) Formun ilk vakası seçenekleri varsayılan durumunda gönderir; sonraki vakalar varsayılandaki
        seçenekleri çevirir ve öyle bırakır. Ayar kalıcıysa koşunun geri kalanı (başka ekranlar da) seçenek
        açıkken çalışır; her vakada çevirmek çift sayıda vakadan sonra seçeneği yine kapalı bırakırdı."""
        form = form_identity(screen)
        out: list[Action] = []
        for e in screen.elements:
            if not e.checkable or not e.enabled or e.editable or self.policy.classify(e) != "ok":
                continue
            default = self._option_defaults.setdefault((form, _signature(e)), e.checked)
            if first_case or e.checked != default:
                continue
            out.append(
                Action(
                    action_id="",
                    type=ActionType.TAP,
                    target=e.locator,
                    params={"toggle_option": True, "was_checked": e.checked},
                    origin="fuzzer",
                )
            )
        return out

    def _buttons(self, screen: ScreenState) -> list[UIElement]:
        labelled = (
            _with_inner_text(screen, e)
            for e in screen.elements
            if e.enabled and e.clickable and not e.editable
        )
        return [e for e in labelled if self.policy.classify(e) == "ok"]

    @staticmethod
    def _has_submit(screen: ScreenState, buttons: list[UIElement]) -> bool:
        return any(is_submit(e) for e in buttons) or bool(_near_fields(screen, buttons))

    def _submit(self, screen: ScreenState, step: _SubmitStep) -> Action | None:
        """Sıra: adı gönderime benzeyen, metin yazılınca açılan, konumdan tahmin edilen düğme. "İptal"
        tahminle seçilmez. Ölçüldü (Study Tracker): "Oluştur" yazmadan önce kapalıydı, düğme o ekrandan
        seçildiği için her vakada "İptal"e basıldı. Klavyenin örttüğü düğme önceki ekrandan alınır.
        Konum tahmininden önce klavyenin gönderme tuşu denenir: AntennaPod'da arama metni "Kuyruk" sekmesine
        basılarak "gönderiliyordu" (ADR 0086)."""
        buttons = self._buttons(screen)
        visible = {_signature(e) for e in screen.elements}
        hidden = [e for e in self._buttons(step.before) if _signature(e) not in visible]
        locked = {_signature(e) for e in step.before.elements if e.clickable and not e.enabled}
        step.plan.unlocked |= locked & {_signature(e) for e in buttons if not is_cancel(e)}
        chosen = next((e for e in [*buttons, *hidden] if is_submit(e)), None) or next(
            (e for e in buttons if _signature(e) in step.plan.unlocked), None
        )
        if chosen is None and (enter := self._enter(screen)) is not None:
            return enter
        if chosen is None:
            long_sent = step.plan.long_sent if step.long else None
            for where, found in ((screen, buttons), (step.before, hidden)):
                chosen = chosen or _guess(_near_fields(where, found), step.case, long_sent)
        if chosen is None:
            return None
        return Action(
            action_id="", type=ActionType.TAP, target=chosen.locator, params={"submit": True}, origin="fuzzer"
        )

    # ------------------------------------------------------------ gezinme
    def _navigate(
        self, screen: ScreenState, graph: ScreenGraphView, below: int | None = None
    ) -> Action | None:
        """Vakası kalan bir forma giden yolun sıradaki adımı. Önce az denenmiş formlar (`FORM_SLICE`'lık
        dilimlerle), eşitlikte en yakını. Ölçüldü (tohum 92): yalnız yakınlığa bakınca fuzz evresinin 100
        saniyesi tek forma gitti, çöken form hiç denenmedi. `below`: yalnız bundan az vakası olan formlar."""
        if (step := self._next_step(screen)) is not None:
            return step
        here = screen.screen_hash
        reachable = graph.reachable(here)
        options = sorted(
            (plan.done // FORM_SLICE, dist, h)
            for h, dist in reachable.items()
            if h != here
            and (plan := self.plans.get(h)) is not None
            and plan.pending
            and (below is None or plan.done < below)
            and self.goal_failures.get(h, 0) < MAX_GOAL_FAILURES
        )
        for _, _, goal in options:
            path = graph.path_to(goal, here)
            if path:
                path = path[self._skip(screen, goal, path) :]
                self._goal = goal
                self._nav = list(path[1:])
                return self._fresh(path[0])
        return None

    def _next_step(self, screen: ScreenState) -> Action | None:
        """Süren yolun sıradaki adımı. Beklenmeyen ekranda yol bırakılır, hedefin başarısızlığı sayılır."""
        if not self._nav:
            return None
        if self._nav[0].screen_hash_before == screen.screen_hash:
            return self._fresh(self._nav.pop(0))
        if self._goal is not None:
            self.goal_failures[self._goal] = self.goal_failures.get(self._goal, 0) + 1
        self._nav = []
        self._goal = None
        return None

    def _skip(self, screen: ScreenState, goal: str, path: list[Action]) -> int:
        """Yolun ilerideki bir düğmesi bu ekranda da varsa aradaki adımlar atlanır. Ölçüldü (T01, tohum 91):
        liste dolunca ana ekranın kimliği değişti; "Yeni not" görünürken eski ana ekrana dönülmeye
        çalışılıyor, iki sapmadan sonra form bırakılıyordu (50 vaka bekliyordu). Her (ekran, hedef) için
        bir kez: işe yararsa yol zaten grafiğe girer."""
        if (screen.screen_hash, goal) in self._shortcuts:
            return 0
        here = {
            action_signature(Action(action_id="", type=ActionType.TAP, target=e.locator, origin="fuzzer"))
            for e in screen.elements
            if e.enabled and e.clickable and (e.locator.resource_id or e.locator.content_desc)
        }
        for index in range(len(path) - 1, 0, -1):
            if path[index].type is ActionType.TAP and action_signature(path[index]) in here:
                self._shortcuts.add((screen.screen_hash, goal))
                return index
        return 0

    @staticmethod
    def _fresh(template: Action) -> Action:
        return template.model_copy(update={"action_id": "", "origin": "fuzzer"})
