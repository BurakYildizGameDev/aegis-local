"""Stres modu — TDD-1 §9, TDD-2 §10; ADR 0021.

Stres fazında aksiyonları bu motor seçer: her seferinde bir **senaryo** seçilir ve adımları sırayla
döndürülür. Önce etkin her senaryo tohumlu bir sırayla bir kez denenir, sonra seçim tohumlu
ağırlıklarla yapılır. Hedef seçimi gönderim adaylarına öncelik verir (kaydet/gönder: çift
gönderim ve yarış hataları orada anlamlıdır). Senaryolar:

- `rapid_tap`: gönderim adayına `RAPID_TAP` (yetenek yoksa ardışık `TAP` — zamanlama garantisiz).
- `tap_rotate`: gönderim dokunuşundan `rotate_after_tap_ms` sonra döndürme (sürücü içinde, tek aksiyon:
  motorun ekran okuması araya girmesin) → doğal yöne geri döndürme.
- `background`: `BACKGROUND` (rastgele süre) → `FOREGROUND`.
- `rapid_back`: art arda `BACK`.
- `memory_pressure`: `SYSTEM trim_memory`.
- `process_death`: formdaki ilk alana işaret değeri (canary) → `BACKGROUND` → `SYSTEM kill_background`
  (sürücü hedef öndeyse reddeder) → son görevlerden `FOREGROUND` → geri yüklenen ekran ve alan
  karşılaştırılır. Yazılan metin aynı formda iki denemede de kaybolduysa bildirilir (ADR 0092).

- `setting_change`: aynı işaret değeri → sistem teması, sonra yazı boyutu değişir → ikisi de geri
  alınır → form karşılaştırılır (ADR 0093). Kayıp yine iki denemeden sonra bildirilir.

Uygulama arka plandayken (`holds_background`) orkestratör kurtarma yapmaz, sıradaki adımı çalıştırır.
Gerçekleşen zamanlamalar (`achieved`) özetlenip `run_finished` → `report.stress`'e gider. Saat ya da
global rastgelelik kullanılmaz (K3): bütün seçimler `derive_seed(master_seed, "stress")`'ten.
"""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from aegis.core.config import StressSection
from aegis.core.models import (
    TRIM_LEVEL_SPENT,
    Action,
    ActionResult,
    ActionType,
    Capability,
    Locator,
    ScreenState,
    UIElement,
)
from aegis.core.seeds import derive_seed
from aegis.engine.field_inference import classify_text, infer_field_type
from aegis.engine.fuzzer import form_identity, is_submit
from aegis.engine.navigation import find_path
from aegis.engine.strategies.base import ScreenGraphView
from aegis.engine.strategies.candidates import ActionPolicy

SCENARIOS: tuple[str, ...] = (
    "rapid_tap",
    "tap_rotate",
    "background",
    "rapid_back",
    "memory_pressure",
    "process_death",
    "resize",
    "dpi_change",
    "theme_change",
    "second_instance",
    "paste",
    "setting_change",
)
# `setting_change` ikisini arka arkaya değiştirir: 10 dakikalık koşuda senaryoya çoğu zaman bir kez sıra
# geliyor (24 uygulamanın 23'ünde yalnız ilk ayar denenmişti; koşu 52843959420).
SETTINGS = ("theme", "font_size")
SETTING_HOLD_MS = 1500  # ayar bu kadar değişik kalır: ekran yeniden kurulabilsin
_FORM_SCENARIOS = frozenset({"process_death", "setting_change"})  # alanlı ekran ister
_WINDOWS_SCENARIOS = ("resize", "dpi_change", "theme_change", "second_instance", "paste")
_NEEDS_TARGET = frozenset({"rapid_tap", "tap_rotate"})
MAX_NAV_FAILURES = 2
MAX_LEAVES = 2  # stres altında bu kadar kez uygulamadan çıkaran düğme bir daha hedef olmaz
TEXT_LOSSES = 2  # metin aynı formda bu kadar kez kaybolunca bildirilir
TEXT_RECHECK_MS = 1500  # geri gelen form alanı geç doldurabilir: boş görünürse bir kez daha bakılır
_UNKEPT_FIELDS = frozenset({"password", "search"})  # boş dönmesi olağan alanlar
_DROPDOWN = "android.widget.Spinner"  # açılır liste de düzenlenebilir görünür
FALLBACK_TAPS_MAX = 10  # RAPID_TAP yeteneği yoksa en fazla bu kadar ardışık TAP


@dataclass
class _Step:
    action: Action
    background_ok: bool = False  # uygulama arka plandayken de çalıştırılır (kurtarma yok)


@dataclass
class _Restore:
    """Formu karşılaştıracak senaryonun (süreç ölümü, ayar değişimi) bekleyen bilgisi."""

    screen_hash: str
    form: str
    marker: str | None
    scenario: str = "process_death"
    pending: bool = False  # uygulama ya da ayar geri geldi; bir sonraki ekran karşılaştırılacak
    field: Locator | None = None  # metni korunması beklenen alan
    typed: bool = False  # metin, uygulama arka plana alınmadan ya da ayar geri gelmeden alanda görüldü
    kept: bool = False  # sistem kayıtlı durumu geri verir (son görevler ya da yeniden kurulan ekran)
    rechecked: bool = False


@dataclass
class _Stats:
    scenarios: Counter[str] = field(default_factory=Counter)
    interrupted: Counter[str] = field(default_factory=Counter)
    rapid_intervals: list[int] = field(default_factory=list)
    rapid_targets: list[int] = field(default_factory=list)
    rapid_fallback: int = 0
    back_intervals: list[int] = field(default_factory=list)
    rotate_delays: list[int] = field(default_factory=list)
    background_ms: list[int] = field(default_factory=list)
    trim_levels: Counter[str] = field(default_factory=Counter)
    failures: Counter[str] = field(default_factory=Counter)
    kills: int = 0
    kill_refused: int = 0
    restore_methods: Counter[str] = field(default_factory=Counter)
    restores: list[dict[str, Any]] = field(default_factory=list)
    resize_sizes: Counter[str] = field(default_factory=Counter)
    dpi_values: list[int] = field(default_factory=list)
    theme_toggles: int = 0
    second_runs: int = 0
    second_stayed: int = 0
    paste_chars: list[int] = field(default_factory=list)
    settings: Counter[str] = field(default_factory=Counter)


class StressEngine:
    def __init__(
        self,
        config: StressSection,
        master_seed: int,
        capabilities: frozenset[Capability],
        policy: ActionPolicy | None = None,
        marker: Callable[[str], str] | None = None,
    ) -> None:
        """`marker(screen_hash)` süreç ölümü senaryosunda forma yazılacak işaret değerini (canary) verir."""
        self.config = config
        self.caps = capabilities
        self.policy = policy or ActionPolicy()
        self.marker = marker
        self.rng = random.Random(derive_seed(master_seed, "stress"))
        self.weights = self._weights()
        # Önce etkin her senaryo bir kez (tohumlu sırayla), sonra ağırlıklı seçim: kısa koşuda düşük
        # olasılıklı senaryo (ör. süreç ölümü %10) hiç denenmeden kalmasın.
        self._first_pass = [n for n in SCENARIOS if self.weights.get(n, 0) > 0]
        self.rng.shuffle(self._first_pass)  # listeden yalnızca gerçekten kurulunca çıkar
        self.queue: list[_Step] = []
        self.current: str | None = None
        self.form_screens: dict[str, bool] = {}  # gönderim adayı görülen ekran → düzenlenebilir alan var mı
        self._text_screens: set[str] = set()  # metni saklanması beklenen alanı görülen ekranlar
        self._search_only: set[str] = set()  # gönderimi yalnız arama olan ekranlar
        self.senders: dict[str, set[str]] = {}  # ekran → sunucuda değişiklik yapan istek gönderen düğmeler
        self._form_of: dict[
            str, str
        ] = {}  # ekran → form kimliği (içerik değişince ekran değişir, form değişmez)
        # (senaryo, form) → kaç kez yapıldı. Formda başka bir senaryo yapılmış olması sırayı değiştirmez:
        # her senaryo önce istek gönderen formda, sonra diğerlerinde denenir.
        self.done_on: Counter[tuple[str, str]] = Counter()
        self.nav_failures: Counter[str] = Counter()
        self._window_of: dict[str, str] = {}
        self._leaves: Counter[tuple[str, str, str]] = Counter()  # (pencere, düğme, metni) → uygulamadan çıkış
        self._nav: list[Action] = []
        self._goal: str | None = None
        self._want: str | None = None  # hedef ekran bekleyen senaryo
        self._restore: _Restore | None = None
        self._spent_trims: set[str] = set()  # süreç bu bellek seviyelerini artık kabul etmez
        # (senaryo, form, alan) → metnin kaybolduğu deneme
        self._text_losses: Counter[tuple[str, str, str]] = Counter()
        self._changed: list[str] = []  # değiştirilmiş, geri alınmamış ayarlar
        self._lost_text: list[dict[str, Any]] = []  # bildirilmeyi bekleyen kayıplar
        self._form_retried = False  # formu kapanan süreç ölümü senaryosu bir kez yinelendi
        self.stats = _Stats()

    # ------------------------------------------------------------ durum
    @property
    def enabled(self) -> bool:
        return any(w > 0 for w in self.weights.values())

    def holds_background(self) -> bool:
        return bool(self.queue) and self.queue[0].background_ok

    def _weights(self) -> dict[str, float]:
        c, caps = self.config, self.caps
        others = {
            "tap_rotate": c.rotate_probability if Capability.ROTATE in caps else 0.0,
            "background": c.background_probability if Capability.BACKGROUND_FOREGROUND in caps else 0.0,
            "rapid_back": c.rapid_back_probability if Capability.BACK in caps else 0.0,
            "memory_pressure": c.memory_pressure_probability
            if Capability.MEMORY_PRESSURE in caps and c.trim_memory_levels
            else 0.0,
            "process_death": c.process_death_probability
            if {Capability.PROCESS_KILL, Capability.BACKGROUND_FOREGROUND} <= caps
            else 0.0,
            "setting_change": c.setting_change_probability if Capability.SETTING_CHANGE in caps else 0.0,
        }
        windows = {
            "resize": c.resize_probability if Capability.WINDOW_RESIZE in caps else 0.0,
            "dpi_change": c.dpi_change_probability if Capability.DPI_CHANGE in caps else 0.0,
            "theme_change": c.theme_change_probability if Capability.THEME_CHANGE in caps else 0.0,
            "second_instance": c.second_instance_probability if Capability.SECOND_INSTANCE in caps else 0.0,
            "paste": c.paste_probability if {Capability.CLIPBOARD, Capability.INPUT_TEXT} <= caps else 0.0,
        }
        configured = (
            c.rotate_probability
            + c.background_probability
            + c.rapid_back_probability
            + c.memory_pressure_probability
            + c.process_death_probability
            + others["setting_change"]
        )
        configured += sum(windows.values())
        if configured > 1:
            scale = 1 / configured
            others = {k: v * scale for k, v in others.items()}
            windows = {k: v * scale for k, v in windows.items()}
            configured = 1.0
        rapid = max(0.0, 1.0 - configured) if Capability.TAP in caps else 0.0
        return {"rapid_tap": rapid, **others, **windows}

    # ------------------------------------------------------------ gözlem
    def observe(self, screen: ScreenState) -> None:
        """Her hedef ekran gözleminde çağrılır: gönderim adaylı ekranları öğrenir, geri yüklemeyi ölçer."""
        if screen.is_target_app:
            self._window_of[screen.screen_hash] = screen.window_name
            if any(e.editable and e.enabled and _keeps_text(e, screen) for e in screen.elements):
                self._text_screens.add(screen.screen_hash)
                self._form_of[screen.screen_hash] = form_identity(screen)
            if (submit := self._submit(screen)) is not None:
                if is_submit(submit) and not is_submit(submit, has_fields=False):
                    self._search_only.add(screen.screen_hash)
                self.form_screens[screen.screen_hash] = any(e.editable and e.enabled for e in screen.elements)
                self._form_of[screen.screen_hash] = form_identity(screen)
            elif self._leaves:  # tek adayı uygulamadan çıkarıyordu
                self.form_screens.pop(screen.screen_hash, None)
        restore = self._restore
        if restore is not None and not restore.pending and self._kept_text(screen, restore):
            restore.typed = True
        if restore is not None and restore.pending and not self.queue:
            lost = self._text_lost(screen, restore)
            if lost and not restore.rechecked:
                restore.rechecked = True
                self.current = restore.scenario
                self.queue = [
                    _Step(_bare(ActionType.WAIT, {"ms": TEXT_RECHECK_MS, "stress": restore.scenario}))
                ]
                return
            self._restore = None
            if lost:
                self._note_lost_text(screen, restore)
            if restore.scenario != "process_death":
                return
            texts = " ".join(e.text or "" for e in screen.elements)
            self.stats.restores.append(
                {
                    "restored": screen.is_target_app,
                    "same_screen": screen.screen_hash == restore.screen_hash,
                    "field_restored": (restore.marker in texts) if restore.marker else None,
                }
            )
            if restore.marker is not None and self._fields_gone(screen):
                self._retry_process_death(restore)

    @staticmethod
    def _field_text(screen: ScreenState, restore: _Restore) -> str | None:
        """Metin yazılan alanın şimdiki metni; ekranda o alan yoksa None."""
        want = restore.field
        if want is None or not screen.is_target_app or form_identity(screen) != restore.form:
            return None
        same = [e for e in screen.elements if e.editable and _field_key(e.locator) == _field_key(want)]
        return same[0].text if len(same) == 1 else None  # aynı kimlikte iki alan ayırt edilemez

    def _kept_text(self, screen: ScreenState, restore: _Restore) -> bool:
        return bool(restore.marker) and str(restore.marker) in (self._field_text(screen, restore) or "")

    def _text_lost(self, screen: ScreenState, restore: _Restore) -> bool:
        """Aynı form geri geldi ama yazılan metin yok. Başka ekran açıldıysa karar verilmez: uygulama metni
        kaydedip formu kapatmış olabilir."""
        text = self._field_text(screen, restore) if restore.typed and restore.kept else None
        return text is not None and str(restore.marker) not in text

    def _note_lost_text(self, screen: ScreenState, restore: _Restore) -> None:
        assert restore.field is not None
        key = (restore.scenario, restore.form, _field_key(restore.field))
        self._text_losses[key] += 1
        if self._text_losses[key] < TEXT_LOSSES:
            self.done_on[restore.scenario, restore.form] -= 1  # ikinci deneme aynı formda, hemen
            self._want = restore.scenario
        elif self._text_losses[key] == TEXT_LOSSES:
            self._lost_text.append(
                {
                    "window_name": screen.window_name,
                    "field": restore.field.resource_id or restore.field.content_desc or "",
                    "attempts": TEXT_LOSSES,
                    "scenario": restore.scenario,
                }
            )

    def take_lost_text(self) -> list[dict[str, Any]]:
        found, self._lost_text = self._lost_text, []
        return found

    def note_request(self, action: Action) -> None:
        """(A13) `action` bir POST/PUT/PATCH/DELETE isteği tetikledi: düğme, adı ne olursa olsun gönderim
        adayıdır ve ekranı stres hedefleri arasında öne geçer.

        Hızlı dokunmadan öğrenilmez: ilk dokunuş ekran değiştirirse isteği yeni ekrandaki düğme gönderir.
        Ağacı okunamayan ekran (`img:`) da atlanır: oraya güvenilir gidilemez."""
        here = action.screen_hash_before
        if action.type is not ActionType.TAP or action.target is None or here is None:
            return
        if action.params.get("rapid_fallback") or here.startswith("img:"):
            return
        self.senders.setdefault(here, set()).add(_ident(action.target))
        self.form_screens.setdefault(here, False)

    def note_left(self, action: Action) -> None:
        """`action`'dan sonra (çökme olmadan) başka bir uygulama öne geçti: dosya seçici, tarayıcı…

        Ölçüldü: KeePassDX'te tek gönderim adayı dosya seçiciyi açıyordu; 135 saniyelik fazın 97 saniyesi onu
        yeniden açıp geri dönmekle geçti."""
        if action.params.get("stress") not in _NEEDS_TARGET or action.target is None:
            return
        self._leaves[self._leave_key(action.screen_hash_before or "", action.target)] += 1

    def _leave_key(self, screen_hash: str, locator: Locator) -> tuple[str, str, str]:
        return self._window_of.get(screen_hash, screen_hash), _ident(locator), locator.text or ""

    def abort(self) -> None:
        """Kurtarma başladı: yarım senaryo bırakılır."""
        if self.current is not None and self.queue:
            self.stats.interrupted[self.current] += 1
        restore = self._restore
        if restore is not None and restore.pending and restore.scenario == "process_death":
            self.stats.restores.append({"restored": False, "same_screen": False, "field_restored": None})
        self._spent_trims.clear()  # kurtarma süreci yeniden başlatmış olabilir
        self.queue = []
        self.current = None
        self._restore = None
        self._nav = []
        self._goal = None
        self._want = None

    # ------------------------------------------------------------ seçim
    def next_action(self, screen: ScreenState, graph: ScreenGraphView) -> Action | None:
        if self.queue and self._restore is not None and self._form_closed(screen):
            self._retry_process_death(self._restore)
        if self.queue:
            step = self.queue.pop(0)
            if not self.queue:
                self.current = None
            return step.action
        if not screen.is_target_app or not self.enabled:
            return None
        if (undo := self.undo_setting()) is not None:
            return undo
        scenario = self._want or self._pick()
        self._want = None
        for target in self._target_screens(scenario):
            if target == screen.screen_hash or self._form_of.get(target) == form_identity(screen):
                break  # varıldı; aynı formun başka içerikli hâli de olur
            # Yol yoksa (ör. oturum açıkken giriş ekranı) senaryo burada harcanmaz, sıradaki hedef denenir.
            nav = self._navigate(screen, target, graph)
            if nav is not None:
                self._want = scenario
                return nav
        self._nav, self._goal = [], None
        steps = self._build(scenario, screen)
        if scenario in self._first_pass:
            # Kurulamadıysa (düğme yok) sona alınır; kurulduysa ilk turdan çıkar. Hedef ekrana giderken
            # kurtarma araya girerse (`abort`) senaryo listede kalır.
            self._first_pass.remove(scenario)
            if not steps:
                self._first_pass.append(scenario)
        if not steps:
            return None
        self.stats.scenarios[scenario] += 1
        self.done_on[scenario, form_identity(screen)] += 1
        self.current = scenario
        self.queue = steps[1:]
        if not self.queue:
            self.current = None
        return steps[0].action

    def undo_setting(self) -> Action | None:
        """Yarıda kalan senaryonun değiştirdiği ayarı geri alan aksiyon. Bir kez denenir: olmazsa sürücü
        yeniden başlatırken ve koşu sonunda geri yükler."""
        if not self._changed:
            return None
        self.abort()
        return _bare(ActionType.SYSTEM, _setting_params(self._changed.pop(), restore=True))

    def _form_closed(self, screen: ScreenState) -> bool:
        """Süreç ölümü için metin yazılan form, uygulama arka plana alınmadan kapandı mı? (T16, tohum 93:
        önceki senaryonun kaydı 1,5 sn sonra formu kapattı; süreç liste ekranında öldürüldü, taslağı geri
        yüklerken çöken form hiç denenmedi.)"""
        return (
            self.current == "process_death"
            and self.queue[0].action.type is ActionType.BACKGROUND
            and self._restore is not None
            and self._restore.marker is not None
            and self._fields_gone(screen)
        )

    @staticmethod
    def _fields_gone(screen: ScreenState) -> bool:
        return (
            screen.is_target_app
            and screen.tree_available
            and not any(e.editable and e.enabled for e in screen.elements)
        )

    def _retry_process_death(self, restore: _Restore) -> None:
        """Senaryo bir kez baştan kurulur; form yine kapanırsa olduğu gibi sürer. Form arka plandayken de
        kapanabilir: o zaman geri yüklenen ekranda alan yoktur."""
        if self._form_retried:
            return
        self._form_retried = True
        self.done_on["process_death", restore.form] -= 1  # o form yeniden sıranın başına geçer
        self.stats.interrupted["process_death"] += 1
        self.queue = []
        self.current = None
        self._restore = None
        self._want = "process_death"

    def _pick(self) -> str:
        if self._first_pass:
            return self._first_pass[0]
        names = [n for n in SCENARIOS if self.weights.get(n, 0) > 0]
        if not self._trims() and len(names) > 1:
            names = [n for n in names if n != "memory_pressure"]
        return self.rng.choices(names, weights=[self.weights[n] for n in names])[0]

    def _trims(self) -> list[str]:
        return [level for level in self.config.trim_memory_levels if level not in self._spent_trims]

    def _target_screens(self, scenario: str) -> list[str]:
        """Gönderim adaylı (form karşılaştıran senaryoda: alanlı) ekranlar, en az stres görmüş olandan
        başlayarak. Yolda olunan hedef başta kalır.

        Form karşılaştıran senaryo düğme aramaz: kendiliğinden kaydeden ya da düğmesinin adı olmayan ekranda
        da metin kaybolur. Ölçüldü (52849638463): 24 uygulamanın 9'unda hiçbir hedefe gidilmedi, 109 denemenin
        yalnız 72'sinde metin yazıldı."""
        if scenario in _NEEDS_TARGET:
            pool = [h for h in self.form_screens if self.nav_failures[h] < MAX_NAV_FAILURES]
        elif scenario in _FORM_SCENARIOS:
            known = {h for h, fields in self.form_screens.items() if fields} | self._text_screens
            pool = [h for h in known if self.nav_failures[h] < MAX_NAV_FAILURES]
        else:
            return []

        # İstek gönderdiği görülen ekran bir senaryo önde başlar; diğerleri yine sıraya girer. Eşitlikte arama
        # kutusu sona kalır. Ölçüldü (52392982455): kısa koşuda `tap_rotate` bir kez yapılabiliyor, üç koşuda
        # da "Ara"ya gitti; "Kaydet"ten hemen sonra döndürünce çöken form ikisinde hiç denenmedi (T03).
        # Form karşılaştıran senaryoda istek göndermek fark etmez ve faza 1–4 deneme sığar: her form önce bir
        # kez denenir.
        def order(h: str) -> tuple[bool, int, bool, bool, bool, str]:
            sends = h in self.senders
            ahead = sends and scenario not in _FORM_SCENARIOS
            done = self.done_on[scenario, self._form_of.get(h, h)] - ahead
            return h != self._goal, done, not sends, h in self._search_only, h not in self.form_screens, h

        return sorted(pool, key=order)

    def _navigate(self, screen: ScreenState, goal: str, graph: ScreenGraphView) -> Action | None:
        here = screen.screen_hash
        if self._nav and self._goal == goal:
            template = self._nav.pop(0)
            if template.screen_hash_before in (None, here):
                return self._fresh(template)
            self.nav_failures[goal] += 1
        elif self._goal == goal:
            self.nav_failures[goal] += 1  # yol bitti ama hedefe varılmadı
        elif self._goal is not None:
            self.nav_failures[self._goal] += 1
        self._nav, self._goal = [], None
        if self.nav_failures[goal] >= MAX_NAV_FAILURES:
            return None
        path = find_path(graph, screen, goal)
        if not path:
            return None  # buradan yol yok; başka bir ekrandan olabilir, hedef elenmez
        self._goal = goal
        self._nav = list(path[1:])
        return self._fresh(path[0])

    @staticmethod
    def _fresh(template: Action) -> Action:
        return template.model_copy(update={"action_id": "", "origin": "stress"})

    def _buttons(self, screen: ScreenState) -> list[UIElement]:
        return [
            e
            for e in screen.elements
            if e.enabled
            and e.clickable
            and not e.editable
            and self.policy.classify(e) == "ok"
            and self._leaves[self._leave_key(screen.screen_hash, e.locator)] < MAX_LEAVES
        ]

    def _submit(self, screen: ScreenState) -> UIElement | None:
        buttons = self._buttons(screen)
        known = self.senders.get(screen.screen_hash, set())
        sender = next((e for e in buttons if _ident(e.locator) in known), None)
        has_fields = any(e.editable and e.enabled for e in screen.elements)
        return sender or next((e for e in buttons if is_submit(e, has_fields)), None)

    def _any_button(self, screen: ScreenState) -> UIElement | None:
        buttons = self._buttons(screen)
        return self.rng.choice(buttons) if buttons else None

    # ------------------------------------------------------------ senaryolar
    def _build(self, scenario: str, screen: ScreenState) -> list[_Step]:
        c = self.config
        if scenario in _NEEDS_TARGET:
            element = self._submit(screen) or self._any_button(screen)
            if element is None:
                return []
            known = self.senders.get(screen.screen_hash, set())
            has_fields = any(e.editable and e.enabled for e in screen.elements)
            submit = is_submit(element, has_fields) or _ident(element.locator) in known
            if scenario == "rapid_tap":
                return self._rapid_tap(element, submit)
            delay = self.rng.randint(*c.rotate_after_tap_ms)
            return [
                _Step(
                    _action(
                        ActionType.TAP,
                        element,
                        {"submit": submit, "stress": "tap_rotate", "rotate_after_ms": delay},
                    )
                ),
                _Step(_bare(ActionType.ROTATE, {"orientation": "natural", "stress": "tap_rotate"})),
            ]
        if scenario == "background":
            duration = self.rng.randint(*c.background_duration_ms)
            return [
                _Step(_bare(ActionType.BACKGROUND, {"duration_ms": duration, "stress": "background"})),
                _Step(_bare(ActionType.FOREGROUND, {"stress": "background"}), background_ok=True),
            ]
        if scenario == "rapid_back":
            return [
                _Step(
                    _bare(
                        ActionType.BACK,
                        {
                            "count": c.rapid_back.count,
                            "interval_ms": c.rapid_back.interval_ms,
                            "stress": "rapid_back",
                        },
                    )
                )
            ]
        if scenario == "memory_pressure":
            level = self.rng.choice(self._trims() or c.trim_memory_levels)
            return [
                _Step(
                    _bare(
                        ActionType.SYSTEM,
                        {"command": "trim_memory", "level": level, "stress": "memory_pressure"},
                    )
                )
            ]
        if scenario == "process_death":
            return self._process_death(screen)
        if scenario == "setting_change":
            return [
                *self._type_marker(screen, scenario),
                *(_Step(_bare(ActionType.SYSTEM, _setting_params(s, restore=False))) for s in SETTINGS),
                _Step(_bare(ActionType.WAIT, {"ms": SETTING_HOLD_MS, "stress": scenario})),
                *(_Step(_bare(ActionType.SYSTEM, _setting_params(s, restore=True))) for s in SETTINGS[::-1]),
            ]
        if scenario == "resize":
            size = self.rng.choice(("tiny", "huge", "max", "min", "restore"))
            steps = [_Step(_bare(ActionType.SYSTEM, {"command": "resize", "size": size, "stress": scenario}))]
            if size == "min":
                steps.append(
                    _Step(
                        _bare(
                            ActionType.SYSTEM, {"command": "resize", "size": "restore", "stress": scenario}
                        ),
                        background_ok=True,
                    )
                )
            return steps
        if scenario == "dpi_change":
            return [
                _Step(_bare(ActionType.SYSTEM, {"command": "dpi_change", "stress": scenario})),
                _Step(_bare(ActionType.SYSTEM, {"command": "dpi_change", "dpi": 96, "stress": scenario})),
            ]
        if scenario == "theme_change":
            return [
                _Step(_bare(ActionType.SYSTEM, {"command": "theme_toggle", "stress": scenario})),
                _Step(_bare(ActionType.WAIT, {"ms": 1500, "stress": scenario})),
                _Step(_bare(ActionType.SYSTEM, {"command": "theme_toggle", "stress": scenario})),
            ]
        if scenario == "second_instance":
            return [_Step(_bare(ActionType.SYSTEM, {"command": "second_instance", "stress": scenario}))]
        if scenario == "paste":
            element = next((e for e in screen.elements if e.enabled and e.editable), None)
            if element is None:
                return []
            payload = self.rng.choice(
                ("A" * 100000, "%s%n" * 1000, "\u202e" * 5000, "' OR '1'='1" * 200, "\r\n" * 20000)
            )
            return [
                _Step(_action(ActionType.TAP, element, {"stress": scenario})),
                _Step(
                    Action(
                        action_id="",
                        type=ActionType.SYSTEM,
                        target=element.locator,
                        payload=payload,
                        params={"command": "paste", "stress": scenario},
                        origin="stress",
                    )
                ),
            ]
        return []

    def _rapid_tap(self, element: UIElement, submit: bool) -> list[_Step]:
        c = self.config.rapid_tap
        params = {"submit": submit, "stress": "rapid_tap"}
        if Capability.RAPID_TAP in self.caps:
            return [
                _Step(
                    _action(
                        ActionType.RAPID_TAP,
                        element,
                        {**params, "count": c.count, "interval_ms": c.interval_ms},
                    )
                )
            ]
        self.stats.rapid_fallback += 1
        taps = min(c.count, FALLBACK_TAPS_MAX)
        return [
            _Step(_action(ActionType.TAP, element, {**params, "rapid_fallback": True})) for _ in range(taps)
        ]

    def _type_marker(self, screen: ScreenState, scenario: str) -> list[_Step]:
        """Formun bir alanına işaret metni yazar (alan yoksa adım çıkmaz) ve karşılaştırmayı hazırlar."""
        steps: list[_Step] = []
        marker: str | None = None
        fields = [e for e in screen.elements if e.editable and e.enabled]
        judged = next((e for e in fields if _keeps_text(e, screen)), None)
        field_el = judged or next(iter(fields), None)
        if field_el is not None and self.marker is not None and Capability.INPUT_TEXT in self.caps:
            marker = self.marker(screen.screen_hash)
            steps.append(
                _Step(
                    Action(
                        action_id="",
                        type=ActionType.INPUT_TEXT,
                        target=field_el.locator,
                        payload=marker,
                        params={"canary": marker, "stress": scenario},
                        origin="stress",
                    )
                )
            )
        self._restore = _Restore(
            screen.screen_hash,
            form_identity(screen),
            marker,
            field=judged.locator if judged is not None else None,
            scenario=scenario,
        )
        return steps

    def _process_death(self, screen: ScreenState) -> list[_Step]:
        tag = {"stress": "process_death"}
        return [
            *self._type_marker(screen, "process_death"),
            _Step(
                _bare(ActionType.BACKGROUND, {**tag, "duration_ms": self.config.process_death_background_ms})
            ),
            _Step(_bare(ActionType.SYSTEM, {**tag, "command": "kill_background"}), background_ok=True),
            _Step(_bare(ActionType.FOREGROUND, {**tag, "via": "recents"}), background_ok=True),
        ]

    # ------------------------------------------------------------ sonuç
    def on_result(self, action: Action, result: ActionResult) -> None:
        kind = str(action.params.get("stress") or "")
        if not kind:
            return
        achieved = result.achieved or {}
        if not result.ok:
            self.stats.failures[f"{kind}:{action.type.value}:{result.error_code or '?'}"] += 1
        if action.type is ActionType.RAPID_TAP and result.ok:
            self.stats.rapid_intervals += [int(v) for v in achieved.get("intervals_ms") or []]
            self.stats.rapid_targets.append(int(action.params.get("interval_ms", 0)))
        elif action.type is ActionType.BACK and result.ok:
            self.stats.back_intervals += [int(v) for v in achieved.get("intervals_ms") or []]
        elif action.type is ActionType.TAP and "rotate_after_ms" in action.params and result.ok:
            delay = achieved.get("rotate_after_ms")
            if isinstance(delay, int | float):
                self.stats.rotate_delays.append(round(delay))
        elif action.type is ActionType.BACKGROUND and kind == "background" and result.ok:
            self.stats.background_ms.append(
                int(achieved.get("duration_ms", action.params.get("duration_ms", 0)))
            )
        elif action.type is ActionType.SYSTEM:
            command = action.params.get("command")
            if command == "trim_memory":
                level = str(action.params.get("level"))
                if result.ok:
                    self.stats.trim_levels[level] += 1
                self._spent_trims.update(achieved.get("spent_levels") or ())
                if result.error_code == TRIM_LEVEL_SPENT:
                    self._spent_trims.add(level)
            elif command == "kill_background":
                if result.ok and achieved.get("killed"):
                    self.stats.kills += 1
                    self._spent_trims.clear()
                else:
                    self.stats.kill_refused += 1
                    if self._restore is not None:  # öldürülmedi: geri yükleme ölçülmez
                        self._restore = None
            elif command == "change_setting":
                self._note_setting(action, result)
            elif result.ok and command == "resize":
                self.stats.resize_sizes[str(action.params.get("size"))] += 1
            elif result.ok and command == "dpi_change":
                self.stats.dpi_values.append(int(achieved.get("to") or action.params.get("dpi") or 0))
            elif result.ok and command == "theme_toggle":
                self.stats.theme_toggles += 1
            elif command == "second_instance":
                self.stats.second_runs += 1
                self.stats.second_stayed += int(bool(achieved.get("second_stayed")))
            elif result.ok and command == "paste":
                self.stats.paste_chars.append(len(action.payload or ""))
        elif action.type is ActionType.FOREGROUND and kind == "process_death":
            self.stats.restore_methods[
                str(achieved.get("method") or ("failed" if not result.ok else "?"))
            ] += 1
            if self._restore is not None:
                if result.ok:
                    self._restore.pending = True
                    self._restore.kept = achieved.get("method") == "recents"
                else:
                    self._restore = None
                    self.stats.restores.append(
                        {"restored": False, "same_screen": False, "field_restored": None}
                    )

    def _note_setting(self, action: Action, result: ActionResult) -> None:
        setting = str(action.params.get("setting"))
        if not action.params.get("restore"):
            self._changed.append(setting)  # komut hata verse de uygulanmış olabilir: geri alınır
            if result.ok:
                self.stats.settings[setting] += 1
            else:
                self.abort()
            return
        if setting in self._changed:
            self._changed.remove(setting)
        if self._restore is not None and self._restore.scenario == "setting_change":
            if not result.ok:
                self._restore = None
            elif not self._changed:  # son ayar da geri geldi
                self._restore.pending = self._restore.kept = True

    def summary(self) -> dict[str, Any]:
        s = self.stats
        out: dict[str, Any] = {
            "scenarios": dict(sorted(s.scenarios.items())),
            "interrupted": dict(sorted(s.interrupted.items())),
            "weights": {k: round(v, 3) for k, v in self.weights.items()},
        }
        if s.rapid_targets or s.rapid_fallback:
            out["rapid_tap"] = {
                "runs": len(s.rapid_targets),
                "target_interval_ms": sorted(set(s.rapid_targets)),
                **_interval_stats(s.rapid_intervals),
                "fallback_runs": s.rapid_fallback,
            }
        if s.rotate_delays:
            out["tap_rotate"] = {
                "runs": len(s.rotate_delays),
                "target_ms": list(self.config.rotate_after_tap_ms),
                "min_ms": min(s.rotate_delays),
                "mean_ms": round(sum(s.rotate_delays) / len(s.rotate_delays), 1),
                "max_ms": max(s.rotate_delays),
            }
        if s.back_intervals:
            out["rapid_back"] = {
                "target_interval_ms": self.config.rapid_back.interval_ms,
                **_interval_stats(s.back_intervals),
            }
        if s.background_ms:
            out["background"] = {
                "runs": len(s.background_ms),
                "min_ms": min(s.background_ms),
                "max_ms": max(s.background_ms),
            }
        if s.trim_levels:
            out["memory_pressure"] = dict(sorted(s.trim_levels.items()))
        if s.scenarios.get("process_death"):
            out["process_death"] = {
                "runs": s.scenarios["process_death"],
                "killed": s.kills,
                "kill_refused": s.kill_refused,
                "restore_methods": dict(sorted(s.restore_methods.items())),
                "restored": sum(1 for r in s.restores if r["restored"]),
                "same_screen": sum(1 for r in s.restores if r["same_screen"]),
                "field_lost": sum(1 for r in s.restores if r["field_restored"] is False),
            }
        if s.settings:
            out["setting_change"] = dict(sorted(s.settings.items()))
        if s.failures:
            out["failures"] = dict(sorted(s.failures.items()))
        if any(s.scenarios.get(n) for n in _WINDOWS_SCENARIOS):
            out["windows"] = {
                "resize_sizes": dict(s.resize_sizes),
                "dpi_values": s.dpi_values,
                "theme_toggles": s.theme_toggles,
                "second_instance": {"runs": s.second_runs, "stayed": s.second_stayed},
                "paste_chars": s.paste_chars,
            }
        return out


def _field_key(locator: Locator) -> str:
    """Alanın yazılan metinle değişmeyen kimliği (Compose alanlarının çoğunda resource-id yoktur)."""
    return locator.resource_id or locator.content_desc or f"{locator.class_name}@{locator.structural_path}"


def _keeps_text(field: UIElement, screen: ScreenState) -> bool:
    """Yazılan metnin geri gelmesi beklenir mi? Açılır listeye kullanıcı yazmaz; arama penceresinin alanı
    çoğu zaman adsızdır, onu "Ara" düğmesi ele verir."""
    if field.locator.class_name == _DROPDOWN or infer_field_type(field, screen) in _UNKEPT_FIELDS:
        return False
    return not any(
        e.clickable and not e.editable and not e.checkable and classify_text((e.text,)) == "search"
        for e in screen.elements
    )


def _ident(locator: Locator) -> str:
    return locator.resource_id or locator.content_desc or locator.text or locator.structural_path or ""


def _interval_stats(values: list[int]) -> dict[str, Any]:
    if not values:
        return {"intervals": 0}
    ordered = sorted(values)
    p95 = ordered[min(len(ordered) - 1, round(0.95 * (len(ordered) - 1)))]
    return {
        "intervals": len(values),
        "mean_interval_ms": round(sum(values) / len(values), 1),
        "p95_interval_ms": p95,
        "max_interval_ms": ordered[-1],
    }


def _action(kind: ActionType, element: UIElement, params: dict[str, Any]) -> Action:
    return Action(action_id="", type=kind, target=element.locator, params=params, origin="stress")


def _setting_params(setting: str, restore: bool) -> dict[str, Any]:
    return {"command": "change_setting", "setting": setting, "restore": restore, "stress": "setting_change"}


def _bare(kind: ActionType, params: dict[str, Any]) -> Action:
    return Action(action_id="", type=kind, params=params, origin="stress")
