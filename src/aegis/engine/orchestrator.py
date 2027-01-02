"""Orkestratör — TDD-1 §6, TDD-2 §10, ADR 0003/0004.

Tek thread'de çalışan ana döngü (ADR 0004). Her gözlem, aksiyon ve cihaz olayı `events.jsonl`'a
yazılır; oracle'lar yazılan olayları okur ve aday üretir (ADR 0003). Platform adı bilinmez;
farklılıklar sürücünün yetenek bayraklarıyla yönetilir (ADR 0005, K1).

A6: ekran kimliği motorda üretilir (`screen_abstraction`, L1 → gerektiğinde L2), gözlemler
`ScreenGraph`'a işlenir, sorunlar kurtarma merdiveninden (`recovery`) geçer ve setup flow'lar
başlatma/sıfırlama/tehlikeli aksiyon sonrası çalışır.
A7: fuzz fazında aksiyonları `Fuzzer` seçer (iş kalmazsa keşif stratejisi); keşifte yeni form ekranında
satır içi fuzz vakaları çalışır. Canary'ler ve setup flow sırları `CanaryRegistry`'de tutulur ve
`watch_strings` ile sürücüye bildirilir; uygulama depolaması yetenek varsa aralıklarla, parola
canary'li gönderimden sonra ve koşu sonunda taranır (`storage_scan` olayı). Cihaz olaylarına ve
tarama sonuçlarına sır değerleri maskelenerek yazılır.

A10: `replay` planı verilirse test fazları yerine `REPLAY` fazı çalışır: kayıtlı aksiyonlar sırayla
yeniden uygulanır, sapmalar `technical/replay_divergence` olarak yazılır ve hedef bulgunun parmak izi
görülünce durulur (ADR 0024).

A12: `components` verilirse ve STATIC ipuçlarında denenecek dışa açık bileşen varsa, keşiften önce
`COMPONENTS` fazı çalışır (ADR 0026): her vaka bileşeni doğrudan başlatır, bekler ve BACK ile kapatır.
Çökme, olay zamanından önceki son aksiyon bir bileşen başlatmasıysa ona bağlanır (`context: component`).
Faz sonunda uygulama yeniden başlatılır: keşif temiz durumdan başlar.

A15: `authz` verilirse test fazları bitince `AUTHZ` fazı çalışır (ADR 0008): uygulama verisi silinip ikinci
kullanıcıyla giriş yapılır, sonra yakalanan istekler onun kimliğiyle ve kimliksiz sunucuya gönderilir. Süresi
koşu bütçesine dahil değildir.

Duvar saati ve koşu kimliği olaylara yazılmaz (run.json'dadır): aynı tohum + aynı sürücü → bayt bayt
aynı `events.jsonl`.
"""

from __future__ import annotations

from collections import Counter, deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any

from aegis import __version__
from aegis.core.adtext import ad_claim
from aegis.core.authz import USER_B_TRIGGER, AuthzRunner
from aegis.core.clock import Clock
from aegis.core.config import RunConfig, config_sha256
from aegis.core.errors import AegisError, DriverError, DriverTimeout, NotLaunchable, ScopeViolation
from aegis.core.events import EventWriter, RunEvent
from aegis.core.findings import Finding, FindingCandidate
from aegis.core.fingerprint import FINGERPRINT_VERSION
from aegis.core.hints import DynamicHints
from aegis.core.models import (
    SCHEMA_VERSION,
    Action,
    ActionResult,
    ActionType,
    AppInfo,
    Capability,
    DeviceEvent,
    DeviceEventType,
    DeviceInfo,
    ElementType,
    EntryPoints,
    NetworkMode,
    NetworkSpec,
    Platform,
    ResetLevel,
    ScreenState,
    TargetSpec,
    TelemetrySnapshot,
    UIElement,
)
from aegis.core.network import MUTATING_METHODS, FlowSummary, NetworkCapture, TrafficOwner
from aegis.core.redaction import Redactor, redaction_token
from aegis.core.seeds import RunContext
from aegis.core.severity import SeverityRules
from aegis.drivers.base import BaseDriver
from aegis.engine.blank_watch import BlankWatch
from aegis.engine.budget import Budget
from aegis.engine.canary import CanaryFactory, CanaryRegistry, canary_namespace
from aegis.engine.component_fuzzer import ComponentFuzzer, ComponentSetup, component_context
from aegis.engine.entry_screens import EntryScreens
from aegis.engine.evidence_collector import EvidenceCollector
from aegis.engine.findings_manager import FindingsManager
from aegis.engine.freeze_probe import PROBE_SAMPLES, PROBE_WAIT_S, PROBE_ZEROS, FreezeProbe
from aegis.engine.fuzzer import Fuzzer
from aegis.engine.leak_probe import LeakProbe
from aegis.engine.net_chaos import ChaosDriver
from aegis.engine.network_monitor import NetworkMonitor
from aegis.engine.payloads import PayloadLibrary, dictionary
from aegis.engine.recovery import Problem, RecoveryLadder, background_start_refused, crash_key
from aegis.engine.replay import ReplayMode, ReplayPlan, ReplayStep
from aegis.engine.screen_abstraction import ScreenAbstraction, content_digest, observed_texts
from aegis.engine.screen_graph import ScreenGraph, action_signature
from aegis.engine.setup_flows import SetupFlowRunner
from aegis.engine.small_taps import SmallTaps
from aegis.engine.state_machine import TEST_PHASES, RunState, StateMachine
from aegis.engine.static_phase import StaticRunner, emit_static, static_summary
from aegis.engine.strategies.base import ExplorationStrategy, leaves_app
from aegis.engine.strategies.candidates import ActionPolicy, trap_exit
from aegis.engine.strategies.coordinate_grid import GRID_CLASS
from aegis.engine.stress import StressEngine
from aegis.engine.unnamed_taps import UnnamedTaps
from aegis.engine.visual_screen import VisualScreens, is_visual
from aegis.engine.win_surface import WinSurfaceFuzzer, WinSurfaceSetup
from aegis.oracles.base import CanaryLookup, Oracle

RECENT_EVENTS = 500
ANR_LOOKBACK_S = 10.0
MAX_TRAP_RESTARTS = 2  # çıkışsız aynı ekran için en çok bu kadar yeniden başlatma (ADR 0065)
COOL_DOWN_AFTER = 3  # uygulamayı geri getirmeyen bu kadar kurtarmadan sonra denemeler arasında beklenir
COOL_DOWN_MAX_S = 6.0
# Uygulama hiç görülmeden bu kadar kurtarma zaman aşımına uğradıysa ve ilkinden beri bu kadar süre geçtiyse
# cihaz kilitlenmiştir (ADR 0077). Kısa donmalar kendiliğinden geçtiği için yalnız sayıya bakılmaz.
HUNG_DEVICE_TIMEOUTS = 3
HUNG_DEVICE_S = 180.0
LAST_EVENTS_WAIT_S = 1.0  # koşu biterken son eylemin geç gelen olayları için
ANR_INPUT_TIMEOUT_S = 5.0  # ANR, tetikleyen girdiden en az bu kadar sonra ilan edilir
# Oracle'lara verilen olay türleri; `finding` gibi motorun kendi ürettikleri geri beslenmez.
_ORACLE_KINDS = frozenset(
    {
        "phase_changed",  # uygulama bilgisi (ör. internet izni) launch geçişiyle gelir
        "device_event",
        "telemetry",
        "action_performed",
        "screen_observed",
        "network_flow",
        "recovery",
        "storage_scan",
        "authz_check",
    }
)
_TLS_FAILURES = frozenset({"tls_failed_client", "tls_failed_server"})
# (W9b) Girdi uygulamaya hiç ulaşmadı (üstünde başka pencere vardı): ekranın tepkisizliğine kanıt değildir.
UNDELIVERED = frozenset({"OUTSIDE_TARGET", "TARGET_NOT_FOREGROUND"})
BLANK_SCREEN = "blank_screen"  # (22b) içerik göstermiş oyun ekranı tek renk kaldı
UNNAMED_TAPS = "unnamed_taps"  # (ADR 0094) koşuda görülen adsız düğmeler, sonda bir kez
MAX_UNNAMED_SHOTS = 6
SMALL_TAPS = "small_taps"  # (ADR 0097) koşuda görülen küçük dokunma alanları, sonda bir kez
MAX_SMALL_SHOTS = 6
FORM_TEXT_LOST = "form_text_lost"  # (ADR 0092) süreç ölümünden dönen formda yazılan metin yok
CHAOS_LOADING = "chaos_loading_stuck"  # (A14) bozuk yanıttan sonra yüklenme göstergesi kaybolmadı
UNSAMPLED = frozenset({RunState.COMPONENTS, RunState.NET_CHAOS, RunState.AUTHZ})  # bellek örneği alınmaz
SCREEN_HOLDERS = "activity_holders"  # (22d, ADR 0061) kapatılmış ekranı bellekte tutan
# `technical` olaylarından oracle'lara verilenler.
_ORACLE_NOTICES = frozenset(
    {
        "tls_failed_client",
        CHAOS_LOADING,
        BLANK_SCREEN,
        SCREEN_HOLDERS,
        FORM_TEXT_LOST,
        UNNAMED_TAPS,
        SMALL_TAPS,
        "app_start",
    }
)
_FAULT_TYPES = frozenset({"crash_managed", "crash_native", "anr"})
# Olay günlüğünde uzun metinler kısaltılır (10.000 karakterlik payload'lar); tam değer payload_id +
# tohumdan yeniden üretilir, uzunluk ve özet `params`/`achieved`'e yazılır.
LOG_TEXT_MAX = 1000
# Ekrandan bağımsız aksiyonlar: bileşeni ya da adresi doğrudan açar (COMPONENTS fazı, A12).
_DIRECT_STARTS = frozenset({ActionType.START_COMPONENT, ActionType.OPEN_DEEP_LINK})
# (W8) Windows yüzey vakaları uygulamayı girdiyle yeniden başlatır: temizlik BACK'i gönderilmez.
_WIN_SURFACE_KINDS = frozenset({"argv", "uri", "file"})
# Bileşen vakasının ilk maliyet tahmini (settle'a ek): başlatma + iki ekran okuması + BACK. Sonra ölçülür.
COMPONENT_OVERHEAD_S = 1.5
LIFECYCLE = frozenset({ActionType.BACKGROUND, ActionType.ROTATE, ActionType.SYSTEM})
BLANK_CAUSE_S = 15.0  # ekran, bu aksiyonlardan en çok bu kadar sonra boşaldıysa nedeni o sayılır
BACKGROUND_OVERHEAD_S = 1.0  # ekranı olmayan bileşen: ekran okunmaz, BACK yok
# Yönlendirme vakasında web görünümü sayfayı (hata sayfası dahil) geç çizebilir: süreçteki ilk açılışta
# settle süresi yetmeyebiliyor. Yalnızca ekranda web görünümü varken beklenir.
WEB_LOAD_WAIT_S = 3.0
# Faz sonundaki yeniden başlatma için ayrılan süre: süreç durdurulur, açılır ve setup flow koşulları yeniden
# denetlenir (cihazda 2,0-2,7 sn). İlk başlatma tek başına ölçü değildir: 0,8 sn de 1,6 sn de sürse (soğuk
# cihaz) yeniden başlatma aynı sürüyor. Daha yavaş cihazda ise ona göre büyür.
RESTART_MIN_S = 2.8
RESTART_MARGIN_S = 1.2
LOG_TEXT_HEAD = 200
# Açılan uygulama öğelerini çizmeden eylem yapılmaz. Ölçüldü (T16, tohum 82): süreç ölümünden sonra BACK boş
# ekrana gitti, uygulama geri yüklerken çökemeden kapandı. Çizim açılıştan 1-2 sn sonra geliyor.
BLANK_WAIT_S = 3.0
BLANK_POLL_S = 0.3
BLANK_CLEANUP_S = 0.5  # bileşen fazında beklemeden sonra gönderilen temizlik BACK'inin payı
_RESET_TRIGGERS: dict[ResetLevel, tuple[str, ...]] = {
    ResetLevel.RESTART: ("after_launch",),
    ResetLevel.CLEAR_DATA: ("after_launch", "after_clear_data"),
    ResetLevel.REINSTALL: ("after_launch", "after_reinstall"),
    ResetLevel.SNAPSHOT: ("after_launch", "after_snapshot"),
}


@dataclass(frozen=True)
class RunResult:
    # budget_exhausted | interrupted | max_recoveries | preflight_blocked | setup_failed | not_launchable
    # | error | replay_complete | replay_reproduced | replay_diverged (A10)
    reason: str
    findings: tuple[Finding, ...]
    actions: int
    master_seed: int
    app: AppInfo | None = None
    device: DeviceInfo | None = None
    report_written: bool = False
    error: str | None = None
    stress: dict[str, Any] | None = None  # stres özeti (report.stress ile aynı)
    replay: dict[str, Any] | None = None  # (A10) replay özeti (run_finished.replay ile aynı)
    static: dict[str, Any] | None = None  # (A11) statik analiz özeti (report.static ile aynı)
    network: dict[str, Any] | None = None  # (A13) ağ yakalama özeti (run_finished.network ile aynı)
    components: dict[str, Any] | None = None  # (A12) bileşen fazı özeti (run_finished.components ile aynı)

    @property
    def preflight_blocked(self) -> bool:
        return self.reason == "preflight_blocked"


class _OracleContext:
    def __init__(self, orchestrator: Orchestrator) -> None:
        self._o = orchestrator

    @property
    def config(self) -> RunConfig:
        return self._o.config

    @property
    def clock(self) -> Clock:
        return self._o.ctx.clock

    @property
    def app_id(self) -> str | None:
        return self._o.app.app_id if self._o.app else None

    def recent_events(self, kinds: set[str], window_s: float) -> list[RunEvent]:
        if not self._o.recent:
            return []
        horizon = self._o.recent[-1].ts - window_s
        return [e for e in self._o.recent if e.kind in kinds and e.ts >= horizon]

    def recent_actions(self, n: int) -> list[Action]:
        return [a for _, a in list(self._o.action_log)[-n:]] if n > 0 else []

    def canary_registry(self) -> CanaryLookup:
        return self._o.registry


class Orchestrator:
    def __init__(
        self,
        driver: BaseDriver,
        oracles: Sequence[Oracle],
        strategy: ExplorationStrategy,
        ctx: RunContext,
        writer: EventWriter,
        config: RunConfig,
        severity: SeverityRules,
        target: TargetSpec,
        capture: NetworkCapture | None = None,
        report_hook: Callable[[], None] | None = None,
        run_info: dict[str, Any] | None = None,
        scratch_dir: Path | None = None,
        payloads: PayloadLibrary | None = None,
        evidence_root: Path | None = None,
        replay: ReplayPlan | None = None,
        static: StaticRunner | None = None,
        components: ComponentSetup | None = None,
        surface: WinSurfaceSetup | None = None,
        authz: AuthzRunner | None = None,
    ) -> None:
        self.driver = driver
        self.authz = authz
        self._authz_summary: dict[str, Any] | None = None
        self.replay = replay
        self.static = static
        self.hints: DynamicHints | None = None  # (A11) STATIC fazının ipuçları; COMPONENTS fazı (A12) tüketir
        self.component_setup = components
        self.surface_setup = surface
        self.components: ComponentFuzzer | None = None  # (A12) ipuçları gelince kurulur
        self._component_budget: dict[str, float] = {}
        self._crashed_cases: set[str] = set()  # çöken doğrudan başlatmalar (aksiyon kimliği)
        self._started_at = 0.0  # son başlatma/sıfırlama isteği: önceki bileşen vakaları artık etkili değil
        self._start_cost = 0.0  # ilk başlatmanın süresi (COMPONENTS sonundaki yeniden başlatma payı)
        self._static_summary: dict[str, Any] | None = None
        self.strategy = strategy
        self.ctx = ctx
        self.writer = writer
        self.config = config
        self.target = target
        self.capture = capture
        self.network: NetworkSpec | None = None  # yakalama başlayınca dolar
        self.net_monitor = NetworkMonitor()
        self._net_summary: dict[str, Any] | None = None
        self._net_check_at: float | None = None  # doğrulama penceresinin sonu (TDD-2 §7.4)
        self._foreign_seen = False  # son ağ okumasından beri önde başka uygulama göründü mü
        self.report_hook = report_hook
        self.run_info = dict(run_info or {})
        self.scratch_dir = scratch_dir
        self._blank = BlankWatch()
        self._freeze = FreezeProbe()
        self.visuals = VisualScreens()  # ağaçsız ekranların kimliği ve görüntüden bulunan bölgeleri
        caps = driver.capabilities()
        self.caps = caps
        self.oracles = [o for o in oracles if o.required_capabilities <= caps]
        self._disabled_oracles = [type(o).__name__ for o in oracles if not o.required_capabilities <= caps]
        self.sm = StateMachine()
        self.budget = Budget(config, ctx.clock)
        self.findings = FindingsManager(writer, severity, ctx.master_seed, config.run.max_findings)
        self.graph = ScreenGraph()
        self._action_policy = ActionPolicy.from_config(config.explore)
        explore = config.explore
        self.abstraction = ScreenAbstraction(explore.abstraction_level, explore.refine_threshold)
        self.flows = SetupFlowRunner(config.setup_flows, _FlowHost(self))
        self.ladder = RecoveryLadder(_RecoveryHost(self), explore.crash_loop_threshold)
        self.recent: deque[RunEvent] = deque(maxlen=RECENT_EVENTS)
        self.action_log: deque[tuple[float, Action]] = deque(maxlen=RECENT_EVENTS)
        self._spans: deque[tuple[float, float, Action]] = deque(maxlen=RECENT_EVENTS)  # başlangıç, bitiş
        self.app: AppInfo | None = None
        self.device: DeviceInfo | None = None
        self._oracle_ctx = _OracleContext(self)
        self._rng = ctx.rng("explorer")
        self._since_reset: list[str] = []  # repro zinciri: son başlatmadan beri aksiyonlar
        self._next_action = 1
        self._stop_requests = 0
        self._last_screen: str | None = None
        self._last_texts: tuple[str, ...] = ()
        self._blank_windows: set[str | None] = set()  # beklenip boş kaldığı görülen pencereler
        self._blank_until: float | None = None  # bileşen fazı: boş ekran en geç bu ana kadar beklenir
        self._current: ScreenState | None = None
        self._was_target = True
        self._stop_reason: str | None = None
        # (önceki ekran, içerik özeti, aksiyon, sonuç): sonraki gözlemde grafiğe ve stratejiye işlenir
        self._pending: tuple[ScreenState, str, Action, ActionResult] | None = None
        self._no_effect = 0  # içeriği değiştirmeyen ardışık aksiyon sayısı
        self._no_effect_other = 0  # bunlardan BACK olmayanlar (yalnızca BACK serisi donukluk değil)
        self._undelivered = 0  # bunlardan uygulamaya ulaşmayanlar
        self._responsive: set[str] = set()  # bir aksiyonun içeriği değiştirdiği ekranlar (donuk sayılmaz)
        self._foreign_actions = 0
        self._trap_restarts: Counter[str] = Counter()  # çıkışsız ekran → yeniden başlatma
        self._futile_recoveries = 0  # uygulama en son görüldüğünden beri yapılan kurtarmalar
        self._recovery_timeouts: list[float] = []  # bunlardan komutu zaman aşımına uğrayanların zamanı
        self._rerun_flows = False
        # Sırlar: `${env:}` ile çözülen değerler + setup flow'da `secret: true` işaretli değerler (düz
        # yazılmış olsa bile). Aksiyonlarda, cihaz olaylarında ve depolama taramasında maskelenir.
        flow_secrets = {
            step.value
            for flow in config.setup_flows.values()
            for step in flow.steps
            if step.secret and step.value
        }
        self._secrets = tuple(sorted({v for v in config.secret_values() if v} | flow_secrets))
        self._device_redactor = Redactor((), self._secrets) if self._secrets else None
        # ---- A7: canary, fuzz, depolama
        self.registry = CanaryRegistry(
            CanaryFactory(canary_namespace(ctx.master_seed)), config.privacy.min_secret_length
        )
        if config.privacy.watch_setup_secrets:
            for flow in config.setup_flows.values():
                for step in flow.steps:
                    if step.secret and step.value:
                        self.registry.watch_secret(step.value, "password")
        self.fuzzer = (
            Fuzzer(
                payloads,
                config.fuzz,
                self.registry,
                ctx.master_seed,
                caps,
                ActionPolicy.from_config(config.explore),
            )
            if payloads is not None
            else None
        )
        self._watched = -1  # sürücüye en son bildirilen izleme listesinin boyu
        self._can_scan = Capability.APP_STORAGE_READ in caps
        self._next_scan = config.privacy.storage_scan_interval_s
        self._scan_due: float | None = None  # parola canary'li gönderim sonrası tarama zamanı
        self._password_typed = False  # son gönderimden beri parola canary'si / sır girildi mi
        self.storage_scans = 0
        # ---- A9: kanıt deposu (koşu dizini yoksa — ör. birim testleri — kapalı)
        redactor = self._device_redactor
        self.evidence = (
            EvidenceCollector(
                config.evidence,
                evidence_root,
                driver,
                caps,
                ctx.clock,
                self._emit,
                redactor.redact_obj if redactor is not None else None,
            )
            if evidence_root is not None and config.evidence.enabled
            else None
        )
        # ---- A8: stres
        self.stress = StressEngine(
            config.stress,
            ctx.master_seed,
            caps,
            ActionPolicy.from_config(config.explore),
            marker=self._stress_marker,
        )
        self.entries = EntryScreens()  # takılan keşfin açabileceği sayfalar
        self.unnamed = UnnamedTaps()  # ekran okuyucunun adını okuyamadığı düğmeler
        self._unnamed_shots: list[dict[str, Any]] = []  # onların çerçeveli ekran görüntüleri
        self.small = SmallTaps()  # 48 dp'den küçük dokunma alanları
        self._small_shots: list[dict[str, Any]] = []
        self.leaks = LeakProbe()  # sızıntı şüphesi olan ekranı yeniden açar
        # ---- A14: ağ kaosu
        self.chaos = ChaosDriver(config.network.chaos)
        self._mocked: Counter[str] = Counter()  # kayıttan verilen / kayıtta bulunamayan yanıtlar
        self._plain_crashes: set[str] = set()  # bozuk yanıt olmadan da görülen çökmeler
        # ---- A10: replay
        self._replay_done = 0  # uygulanan betik adımı
        self._replay_relaunched = -1  # öncesindeki yeniden başlatması yapılmış adım
        self._divergences: list[dict[str, Any]] = []
        if replay is not None:
            for canary in replay.script.canaries:
                self.registry.adopt(canary.value, canary.kind, canary.origin, payload_id=canary.payload_id)

    # ------------------------------------------------------------ dış kontrol
    def request_stop(self) -> int:
        """Sinyal işleyiciden çağrılır (TDD-1 §6.3): 1 → aksiyon bitince dur, 2 → raporu atla.
        Üçüncü istekte çağıran `KeyboardInterrupt` fırlatmalıdır."""
        self._stop_requests += 1
        return self._stop_requests

    # ------------------------------------------------------------ ana akış
    def run(self) -> RunResult:
        reason = "budget_exhausted"
        error: str | None = None
        report_written = False
        try:
            self._start()
            reason = self._preflight_setup_launch() or (
                self._replay_phase() if self.replay is not None else self._test_phases()
            )
            if reason == "budget_exhausted":
                self._authz_phase()
        except KeyboardInterrupt:
            reason = "interrupted"
        except Exception as exc:
            reason = "error"
            error = f"{type(exc).__name__}: {exc}"
            self._emit("technical", {"name": "engine_error", "error": error})
        finally:
            self._teardown(reason)
            # Sıra: TEARDOWN → REPORT geçişi → run_finished (SON olay; find_unfinished_runs buna bakar)
            # → rapor (olaylardan okunur) → DONE (olay yazılmaz: rapor zaten üretildi).
            will_report = self._stop_requests < 2 and self.report_hook is not None
            if will_report:
                self._go(RunState.REPORT)
            self._finish(reason)
            if will_report and self.report_hook is not None:
                self.report_hook()
                report_written = True
            if self.sm.can(RunState.DONE):
                self.sm.go(RunState.DONE)
        return RunResult(
            reason=reason,
            findings=self.findings.findings,
            actions=self.budget.actions_done,
            master_seed=self.ctx.master_seed,
            app=self.app,
            device=self.device,
            report_written=report_written,
            error=error,
            stress=self.stress.summary() if self.stress.stats.scenarios else None,
            replay=self._replay_summary(),
            static=self._static_summary,
            components=self._component_summary(),
            network=self._net_summary,
        )

    def _start(self) -> None:
        self._emit(
            "run_started",
            {
                "master_seed": self.ctx.master_seed,
                "schema_version": SCHEMA_VERSION,
                "fingerprint_version": FINGERPRINT_VERSION,
                "tool_version": __version__,
                "config_sha256": config_sha256(self.config),
                "platform": self.driver.platform.value,
                "mode": self.config.run.mode.value,
                "duration_s": self.config.run.duration_s,
                "strategy": self.strategy.name,
                "oracles": [type(o).__name__ for o in self.oracles],
                "capabilities": sorted(c.value for c in self.caps),
                "phase_plan": [
                    {"phase": s.phase.value, "duration_s": s.duration_s} for s in self.budget.plan
                ],
                **self.run_info,
            },
        )
        if "strategy_requested" in self.run_info:
            self._emit(
                "technical",
                {
                    "name": "strategy_fallback",
                    "requested": self.run_info["strategy_requested"],
                    "used": self.strategy.name,
                },
            )
        if self._disabled_oracles:
            self._emit("technical", {"name": "oracles_disabled", "oracles": self._disabled_oracles})

    def _preflight_setup_launch(self) -> str | None:
        self._go(RunState.PREFLIGHT)
        report = self.driver.preflight()
        self._emit("technical", {"name": "preflight", "report": report.model_dump(mode="json")})
        if report.blocked:
            self._go(RunState.ABORTED)
            return "preflight_blocked"
        if self.static is not None and self.replay is None:
            self._static_phase()
        self._go(RunState.SETUP)
        self.device = self.driver.device_info()
        self._start_capture()
        self.app = self.driver.setup(self.target, self.network)
        self.net_monitor.app_offline = self.app.network_access is False
        self._go(
            RunState.LAUNCH,
            app=self.app.model_dump(mode="json"),
            device=self.device.model_dump(mode="json"),
        )
        self.strategy.on_device(self.device)
        self._sync_watch()
        self._next_scan = self.ctx.clock.now() + self.config.privacy.storage_scan_interval_s
        start = self.replay.reset if self.replay is not None else None
        began = self.ctx.clock.now()
        if start is None:
            try:
                crashes = self._launch(flows=False)
            except NotLaunchable as exc:
                # Keşfedilecek ekran yok: statik analiz ve kurulum yapıldı, koşu araç hatası sayılmadan biter.
                self._emit("technical", {"name": "not_launchable", "error": str(exc)[:300]})
                return "not_launchable"
            triggers: tuple[str, ...] = ("after_launch",)
        else:
            # Replay aynı başlangıç durumundan başlar (TDD-1 §17.1): sıfırla + o seviyenin flow'ları.
            self._drain(context=None)
            self._started_at = self.ctx.clock.now()
            self.driver.reset_app_state(start)
            crashes = self._after_start(())
            triggers = _RESET_TRIGGERS[start]
        self._start_cost = self.ctx.clock.now() - began
        if self.network is not None:
            self._net_check_at = self.ctx.clock.now() + self.config.network.verify_window_s
        if not crashes and self.flows.has(list(triggers)):
            self._go(RunState.SETUP_FLOWS)
            self.flows.run(list(triggers))
        return None

    # ------------------------------------------------------------ ağ yakalama (A13)
    def _start_capture(self) -> None:
        """Proxy'yi cihaz hazırlığından önce başlatır. Başlamazsa koşu ağsız sürer (sınırlama yazılır)."""
        if self.capture is None:
            return
        hosts = self.hints.candidate_hosts if self.hints is not None else ()
        try:
            self.network = self.capture.start()
        except AegisError as exc:
            self.capture = None
            self._emit("technical", {"name": "proxy_start_failed", "error": str(exc)[:500]})
            return
        mode = self.network.mode
        only_app = mode is NetworkMode.WIREGUARD or self.network.app_only
        self.net_monitor = NetworkMonitor(hosts, exclusive=only_app)
        address = {"host": self.network.proxy_host, "port": self.network.proxy_port}
        self._emit("technical", {"name": "proxy_started", "mode": mode.value, **address})

    def _drain_network(self) -> None:
        if self.capture is None or self.network is None:
            return
        away = self._current is not None and not self._current.is_target_app
        foreign = away or self._foreign_seen
        self._foreign_seen = away
        flows, notices = self.capture.drain()
        for flow in flows:
            owner = self.net_monitor.on_flow(flow, foreign)
            if owner in {TrafficOwner.APP, TrafficOwner.FOREIGN}:
                self._emit_flow(flow, owner)
        for notice in notices:
            if notice["name"] in _TLS_FAILURES:
                failed_for = self.net_monitor.on_tls_failure(notice, foreign)
                if failed_for is not None:
                    self._emit_tls_failure(notice, failed_for)
                continue
            self._emit("technical", {**notice, "source": "proxy"})
            if notice["name"] == "proxy_died":
                self._release_network()
        self._check_capture()

    def _emit_flow(self, flow: FlowSummary, owner: TrafficOwner) -> None:
        """Akışı, onu tetikleyen aksiyonla birlikte yazar (TDD-2 §9: UI–ağ korelasyonu)."""
        at = self.writer.started_at + flow.ts_request
        trigger = self._trigger(at)
        data: dict[str, Any] = {
            "flow": flow.model_dump(mode="json"),
            "owner": owner.value,
            "certain": self.net_monitor.certain(flow),
            "triggered_by_action": trigger.action_id if trigger is not None else None,
        }
        tap = self._rapid_tap_at(at)
        if tap is not None:
            data["rapid_tap_action"] = tap
        if trigger is not None and owner is TrafficOwner.APP and flow.method in MUTATING_METHODS:
            self.stress.note_request(trigger)
        seq = self._emit("network_flow", data)
        if flow.mocked is not None:
            self._mocked[flow.mocked] += 1
        if owner is TrafficOwner.APP:
            opened = self.config.run.correlation_window_s
            launched = trigger is None and 0 <= at - self._started_at <= opened
            seen = flow.ts_response if flow.ts_response is not None else flow.ts_request
            self.chaos.on_flow(flow, self.writer.started_at + seen, seq, trigger, launched)

    def _trigger(self, at: float) -> Action | None:
        """İsteği başlatan aksiyon: ondan önce başlamış son aksiyon, bitişinden sonra korelasyon penceresi
        dolmadıysa. Uygulama arada yeniden başlatıldıysa istek açılıştan gelir: aksiyon yok."""
        for started, ended, action in reversed(self._spans):
            if started > at:
                continue
            restarted = started < self._started_at <= at
            fresh = at - ended <= self.config.run.correlation_window_s
            return action if fresh and not restarted else None
        return None

    def _rapid_tap_at(self, at: float) -> str | None:
        """`at` anını kapsayan hızlı dokunma. İstekler sıraya girebilir: pencere dokunma bittikten sonra da
        korelasyon süresi kadar açıktır. Yeni bir dokunuş ya da uygulamanın yeniden başlaması onu kapatır:
        sonraki istek onların olabilir ve aynı içerikli iki ayrı gönderim çift gönderim sanılırdı.
        Yetenek yoksa ardışık tekil dokunuşlar tek hızlı dokunma sayılır."""
        window = self.config.run.correlation_window_s
        for index in range(len(self._spans) - 1, -1, -1):
            started, ended, action = self._spans[index]
            if started > at:
                continue
            if not _is_rapid(action):
                if action.type in _PASSIVE:
                    continue
                return None
            if at - ended > window or started < self._started_at <= at:
                return None
            while action.params.get("rapid_fallback") and index > 0:
                before = self._spans[index - 1][2]
                if not before.params.get("rapid_fallback") or before.target != action.target:
                    break
                index, action = index - 1, before
            return action.action_id
        return None

    def _check_capture(self) -> None:
        """Yakalama çalışıyor mu: ilk çözülen HTTPS akışında ya da pencere dolunca bir kez yazılır."""
        if self._net_check_at is None:
            return
        if self.net_monitor.decrypted or self.ctx.clock.now() >= self._net_check_at:
            self._net_check_at = None
            self._settle_tls()
            self._emit("technical", {"name": "capture_check", **self.net_monitor.summary()})

    def _settle_tls(self) -> None:
        for notice, owner in self.net_monitor.settle():
            self._emit_tls_failure(notice, owner)

    def _emit_tls_failure(self, notice: dict[str, Any], owner: TrafficOwner) -> None:
        self._emit("technical", {**notice, "source": "proxy", "owner": owner.value})

    def _release_network(self) -> None:
        """Proxy öldü: cihaz ona yönlü kalırsa uygulama koşunun kalanında ağsız kalır."""
        self._net_check_at = None
        try:
            self.driver.release_network()
        except DriverError as exc:
            self._emit("technical", {"name": "network_release_failed", "error": str(exc)[:300]})
            return
        self._emit("technical", {"name": "network_released"})

    def _stop_capture(self) -> None:
        """Cihaz proxy'den ayrıldıktan SONRA çağrılır; son akışlar da olay günlüğüne girer."""
        if self.capture is None or self.network is None:
            return
        try:
            outcome = self.capture.stop()
            self._net_check_at = None
            self._drain_network()
            self._settle_tls()
            self._emit("technical", {"name": "proxy_stopped", "outcome": outcome})
            self._net_summary = {
                **self.net_monitor.summary(),
                **self.capture.summarize(self.net_monitor.outside_app),
            }
            chaos = self.chaos.summary()
            if chaos is not None:
                self._net_summary["chaos"] = chaos
            if self._mocked:
                self._net_summary["offline_mock"] = dict(sorted(self._mocked.items()))
        except Exception as exc:  # ağ özeti raporu engellemesin
            self._emit(
                "technical", {"name": "network_summary_failed", "error": f"{type(exc).__name__}: {exc}"[:300]}
            )
            self._net_summary = self.net_monitor.summary()
        if self._authz_summary is not None:
            self._net_summary["authz"] = self._authz_summary

    def _static_phase(self) -> None:
        """(A11) STATIC: cihazdan bağımsız APK analizi. Başarısız olursa dinamik koşu sürer (sınırlama)."""
        assert self.static is not None
        self._go(RunState.STATIC)
        try:
            result = self.static()
        except Exception as exc:  # analizör hatası koşuyu durdurmaz
            self._emit("technical", {"name": "static_failed", "error": f"{type(exc).__name__}: {exc}"})
            return
        store = self.evidence.store if self.evidence is not None else None
        emit_static(result, self._emit, self.findings, self.ctx.clock, store)
        self.hints = result.hints
        if self.fuzzer is not None:
            self.fuzzer.dictionary = tuple(dictionary(result.hints.input_constants))
        self._static_summary = static_summary(result)

    # ------------------------------------------------------------ bileşenler (A12)
    def _components_phase(self) -> None:
        """COMPONENTS: dışa açık bileşenleri bozuk girdilerle doğrudan başlatır (TDD-2 §9, ADR 0026)."""
        setup = self.component_setup
        surface = self.surface_setup
        windows = (
            setup is None
            and surface is not None
            and surface.config.enabled
            and bool({Capability.COMPONENT_LAUNCH, Capability.DEEP_LINK} & self.caps)
        )
        if not windows and (
            setup is None or not setup.config.enabled or Capability.COMPONENT_LAUNCH not in self.caps
        ):
            return
        if not windows and (self.hints is None or self.app is None):
            return
        fuzzer: Any
        phase_config: Any
        if windows:
            assert surface is not None
            try:
                entry = self.driver.entry_points()
            except DriverError:
                entry = EntryPoints()
                self._emit("technical", {"name": "entry_points_failed"})
            fuzzer = WinSurfaceFuzzer(surface, self.hints or DynamicHints(), entry, self.ctx.master_seed)
            phase_config = surface.config
        else:
            assert setup is not None
            assert self.hints is not None
            assert self.app is not None
            fuzzer = ComponentFuzzer(setup, self.hints, self.app, self.ctx.master_seed)
            phase_config = setup.config
        self.components = fuzzer
        if not fuzzer.cases or phase_config.budget_ratio <= 0:
            return
        began = self.ctx.clock.now()
        budget = self.budget.begin_components(phase_config.budget_ratio)
        self._component_budget = {"budget_s": round(budget, 1)}
        self._go(RunState.COMPONENTS)
        self._emit(
            "technical",
            {
                "name": "component_plan",
                "budget_s": round(budget, 1),
                "targets": (list(fuzzer.targets) if windows else [target.name for target in fuzzer.targets]),
                "cases": len(fuzzer.cases),
                "skipped_components": dict(sorted(fuzzer.skipped.items())),
            },
        )
        restart = max(RESTART_MIN_S, self._start_cost + RESTART_MARGIN_S)
        self._blank_until = began + budget - restart - BLANK_CLEANUP_S
        costs: dict[str, float] = {}  # vaka türü → bugüne kadarki en uzun vaka (ilk tahmin ihtiyatlıdır)
        while not self._stop_requests and not self._stop_reason:
            case = fuzzer.next_case()
            if case is None:
                break
            action = case.to_action(phase_config.settle_ms)
            redirect_host = getattr(case, "redirect_host", None)  # yalnız Android vakası
            kind = "redirect" if redirect_host else case.kind
            overhead = COMPONENT_OVERHEAD_S if _opens_screen(action) else BACKGROUND_OVERHEAD_S
            estimate = int(action.params["settle_ms"]) / 1000 + overhead
            cost = costs.setdefault(kind, estimate + (WEB_LOAD_WAIT_S if redirect_host else 0))
            # Faz sonundaki yeniden başlatma da bütçeden düşer. Sığmayan vaka denenmeden geçilir: kalan
            # süreye daha kısa bir tür (ör. provider sorgusu) sığabilir.
            if not self.budget.component_fits(cost + restart):
                continue
            started = self.ctx.clock.now()
            try:
                self._component_case(action)
            except DriverError as exc:
                self._pending = None
                self._recover(Problem.DRIVER, error=f"{type(exc).__name__}: {exc}"[:300])
            costs[kind] = max(cost, self.ctx.clock.now() - started)
        self._blank_until = None
        if not self._stop_requests and not self._stop_reason:
            try:
                self._reset(ResetLevel.RESTART)
            except DriverError as exc:
                self._recover(Problem.DRIVER, error=f"{type(exc).__name__}: {exc}"[:300])
        self._component_budget["elapsed_s"] = round(self.ctx.clock.now() - began, 1)
        self.budget.rebase()
        self._emit(
            "technical",
            {
                "name": "phase_plan_rebased",
                "phase_plan": [
                    {"phase": s.phase.value, "duration_s": round(s.duration_s, 1)} for s in self.budget.plan
                ],
            },
        )

    def _component_case(self, action: Action) -> None:
        fuzzer = self.components
        assert fuzzer is not None
        if self.evidence is not None:
            self.evidence.flush()
        if not _opens_screen(action):
            # Ekranı olmayan bileşen: ekran okunmaz, geri gidilmez. Çöken servisi sistem yeniden başlatır;
            # durdurulmazsa aynı çökme bir sonraki vakaya karışır.
            failures = self._component_failures()
            result = self._perform(action, self._current or self._screen())
            if result.ok and action.params["kind"] == "service":
                stop = {"component": action.params["component"], "kind": "service", "stop": True}
                self._perform(
                    Action(
                        action_id="",
                        type=ActionType.START_COMPONENT,
                        params={**stop, "component_cleanup": True},
                        origin="static",
                    ),
                    self._current or self._screen(),
                )
            if not result.ok or self._component_failures() > failures:
                # Tekrarlayan çökmede sistem diyalog açar ve çöken süreci diyalog kapanana dek donuk tutar;
                # sonraki istek ona gidip zaman aşımına uğrar. Ekran okuması diyaloğu kapatır.
                self._screen()
            return
        before = sum(fuzzer.stats.crashed.values())
        start = self._screen()
        found = self._finding_count()
        result = self._perform(action, start)
        after = self._screen()  # açılan ekran gözlenir (kapsam + ekran görüntüsü)
        if result.ok and action.params.get("redirect_host"):
            after = self._await_web_page(after, found)
        self._drain(context=None)
        if (
            result.ok
            and sum(fuzzer.stats.crashed.values()) == before
            and action.params.get("kind") not in _WIN_SURFACE_KINDS
        ):
            self.entries.note(action, after)
            # Temizlik: açılan bileşen (ya da açtığı dış uygulama) kapatılır. Çökmede kapatacak şey yok.
            self._perform(
                Action(
                    action_id="", type=ActionType.BACK, params={"component_cleanup": True}, origin="static"
                ),
                after,
            )

    def _component_failures(self) -> int:
        stats = self.components.stats if self.components is not None else None
        return sum(stats.crashed.values()) + stats.system_refusals if stats is not None else 0

    def _finding_count(self) -> int:
        return sum(f.occurrences for f in self.findings.findings)

    def _await_web_page(self, screen: ScreenState, found: int) -> ScreenState:
        """Web görünümü ekrandayken bulgu çıkana ya da süre dolana kadar ekranı yeniden gözler."""
        deadline = self.ctx.clock.now() + WEB_LOAD_WAIT_S
        while (
            self._finding_count() == found
            and screen.is_target_app
            and any(e.element_type is ElementType.WEBVIEW for e in screen.elements)
            and self.ctx.clock.now() < deadline
            and not self._stop_requests
        ):
            self.ctx.clock.sleep(0.5)
            screen = self._screen()
        return screen

    def _component_summary(self) -> dict[str, Any] | None:
        if self.components is None:
            return None
        return {**self._component_budget, **self.components.summary()}

    def _component_at(self, timestamp: float) -> dict[str, Any] | None:
        """`timestamp` anındaki çökmenin bağlanacağı bileşen başlatması: ondan önceki son aksiyon (temizlik
        BACK'leri sayılmaz) bir bileşen vakasıysa o; uygulama arada yeniden başlatıldıysa yok. Olay zamanı
        esas alınır: çökme bloğu ~1 sn gecikmeyle, bir sonraki vaka başladıktan sonra da gelebilir."""
        limit = min(timestamp, self.ctx.clock.now())
        for started, action in reversed(self.action_log):
            if started > limit or action.params.get("component_cleanup"):
                continue
            if action.type not in _DIRECT_STARTS or started < self._started_at:
                return None
            return component_context(action)
        return None

    def _test_phases(self) -> str:
        self._components_phase()
        while True:
            if self._stop_requests:
                return "interrupted"
            if self._stop_reason:
                return self._stop_reason
            phase = self.budget.advance_phase()
            if phase is None:
                self._observe_last_action()
                return "budget_exhausted"
            if self.sm.state is not phase:
                self._go(phase)
            self._tick()

    def _observe_last_action(self) -> None:
        """Süre son eylemin sonucu görülmeden dolabilir. Ölçüldü (T16, 6 koşuda 2): son görevlerden dönüşün
        çökmesi, uygulamayı baştan açan yetkilendirme aşamasında okundu ve "başlatma sırasında" sayıldı."""
        if self._pending is None:
            return
        try:
            self._screen()
            self._drain(context=None)
        except DriverError as exc:
            self._abandon_pending()
            self._emit("technical", {"name": "last_action_unobserved", "error": str(exc)[:300]})

    # ------------------------------------------------------------ yetkilendirme (A15)
    def _authz_phase(self) -> None:
        """A'nın istekleri B'nin kimliğiyle ve kimliksiz yeniden gönderilir (ADR 0008). Kapsam ihlali koşuyu
        durdurur; başka bir hata yalnızca bu testi bitirir."""
        if self.authz is None or self.capture is None or self.network is None:
            return
        self._go(RunState.AUTHZ)
        try:
            self._drain(context=None)
            self.authz.freeze_user_a()
            if not self.authz.user_b_ready():
                self._login_user_b(self.authz)
            outcome = self.authz.run(lambda: self._stop_requests > 0)
        except ScopeViolation:
            raise
        except Exception as exc:
            self._emit("technical", {"name": "authz_failed", "error": f"{type(exc).__name__}: {exc}"[:300]})
            return
        self._authz_summary = outcome.summary
        for check in outcome.checks:
            self._emit("authz_check", check.model_dump(mode="json"))

    def _login_user_b(self, authz: AuthzRunner) -> None:
        """Uygulama verisini siler ve yalnızca `authz_user_b` akışlarını çalıştırır: öteki giriş akışları A'yı
        yeniden açardı."""
        if not self.flows.has([USER_B_TRIGGER]):
            return
        if self._can_scan:
            self._scan_storage("final")  # veri silinince A'nın yazdıkları aranamaz
        try:
            self._started_at = self.ctx.clock.now()
            # İkisi de ölçüldü ve T17'yi kaçırttı: stresten kalan çökme kaydı açılışa denk geldi;
            # `am start -W` 60 sn yanıt vermedi.
            crashed: list[str] = []
            for last_try in (False, True):
                try:
                    self.driver.reset_app_state(ResetLevel.CLEAR_DATA)
                    crashed = self._after_start(())
                except DriverError as exc:
                    if last_try:
                        raise
                    self._emit("technical", {"name": "authz_login_retried", "error": str(exc)[:300]})
                    continue
                if not crashed:
                    break
            if crashed:
                self._emit("technical", {"name": "authz_login_failed", "error": "uygulama açılışta çöküyor"})
            self._drain(context=None)
            authz.start_user_b()
            outcomes = [] if crashed else self.flows.run([USER_B_TRIGGER])
            statuses = {o.status for o in outcomes}
            if "ok" not in statuses or "failed" in statuses:
                authz.drop_user_b()  # ör. uygulama A'nın oturumunu kendisi geri açtı, giriş ekranı gelmedi
                return
            deadline = self.ctx.clock.now() + self.config.authz.login_wait_s
            while not authz.user_b_ready() and self.ctx.clock.now() < deadline and not self._stop_requests:
                self.ctx.clock.sleep(0.5)
                self._drain(context=None)
        except DriverError as exc:
            self._emit("technical", {"name": "authz_login_failed", "error": str(exc)[:300]})

    # ------------------------------------------------------------ replay (A10)
    def _replay_phase(self) -> str:
        plan = self.replay
        assert plan is not None
        steps = plan.script.steps
        self._go(RunState.REPLAY)
        while self._replay_done < len(steps):
            if self._stop_requests:
                return "interrupted"
            if self._stop_reason:
                return self._stop_reason
            if plan.stop_on_reproduce and self._reproduced():
                return "replay_reproduced"
            try:
                self._replay_tick(steps[self._replay_done])
            except DriverError as exc:
                self._pending = None
                self._recover(Problem.DRIVER, error=f"{type(exc).__name__}: {exc}"[:300])
        if plan.script.relaunch_at_end:
            self._replay_last_launch()
        if self._stop_reason:
            return self._stop_reason
        # Son adımdan sonra: gecikmeli gelen çökme/ANR (A5: çökme bloğu ~1 sn sonra tamamlanır) ve ekrandan
        # anlaşılan bulgular (A12: ör. web görünümünün hata sayfası) — son adımın ekranı da gözlenir.
        waited = 0.0
        while not self._reproduced() and waited < plan.grace_s and not self._stop_requests:
            try:
                self._screen()
            except DriverError as exc:
                self._emit("technical", {"name": "replay_observe_failed", "error": str(exc)[:300]})
            self.ctx.clock.sleep(0.5)
            waited += 0.5
            self._drain(context=None)
        return "replay_reproduced" if self._reproduced() else "replay_complete"

    def _replay_last_launch(self) -> None:
        """Hata uygulama açılırken görülmüştü: kalıcı durum adımlarla kuruldu, uygulama yeniden başlatılır.
        Çökme döngüsü bulgusu art arda açılış çökmesi ister; kurtarma merdiveni onları sayar."""
        try:
            self._drain(context=None)
            if self._reproduced():
                return
            self._reset(ResetLevel.RESTART)
            for _ in range(self.ladder.threshold):
                if self._reproduced() or self._stop_reason or self._stop_requests:
                    return
                if self.driver.collect_telemetry().process_alive:
                    return
                self._recover(Problem.APP_DIED)
        except DriverError as exc:
            self._emit("technical", {"name": "replay_launch_failed", "error": str(exc)[:300]})

    def _replay_tick(self, step: ReplayStep) -> None:
        plan = self.replay
        assert plan is not None
        if self.evidence is not None:
            self.evidence.flush()
        if step.relaunch and self._replay_relaunched != self._replay_done:
            self._replay_relaunched = self._replay_done
            self._reset(ResetLevel.RESTART)
            return  # açılışta çöktüyse sonraki tur kurtarır; aynı adım yeniden denenir
        self._maybe_scan()
        if self._rerun_flows:
            self._rerun_flows = False
            self.flows.run(["after_launch"])
        screen = self._screen()
        # Bileşen başlatma önceki ekrana bağlı değildir: ekran karşılaştırması ve kurtarma gerekmez.
        standalone = step.action.type in _DIRECT_STARTS
        if step.same_screen_only and screen.screen_hash != step.action.screen_hash_before:
            self._replay_done += 1  # replay o ekranda takılı değil: geri tuşu başka bir ekranı kapatırdı
            return
        if not screen.is_target_app and step.expect_target and not standalone:
            alive = self.driver.collect_telemetry().process_alive
            self._recover(
                Problem.LEFT_APP if alive else Problem.APP_DIED, foreground_app=screen.foreground_app
            )
            return  # aynı adım kurtarmadan sonra yeniden denenir
        recorded = step.action
        expected = recorded.screen_hash_before
        if expected is not None and screen.screen_hash != expected and not standalone:
            divergence = {
                "name": "replay_divergence",
                "step": self._replay_done + 1,
                "replay_of": recorded.action_id,
                "expected": expected,
                "actual": screen.screen_hash,
                "window": screen.window_name,
                "mode": plan.mode.value,
            }
            self._divergences.append(divergence)
            self._emit("technical", divergence)
            if plan.mode is ReplayMode.STRICT:
                self._stop_reason = "replay_diverged"
                return
        replayed = recorded.model_copy(
            update={
                "action_id": "",
                "origin": "replay",
                "params": {**recorded.params, "replay_of": recorded.action_id},
            }
        )
        self._replay_done += 1
        self._perform(replayed, screen)

    def _reproduced(self) -> bool:
        plan = self.replay
        target = plan.script.target if plan is not None else None
        return target is not None and self.findings.seen(target.fingerprint)

    def _replay_summary(self) -> dict[str, Any] | None:
        plan = self.replay
        if plan is None:
            return None
        script = plan.script
        target = script.target
        first = self._divergences[0] if self._divergences else None
        return {
            "of_run": plan.run_id,
            "source": script.source.name,
            "mode": plan.mode.value,
            "reset": plan.reset.value if plan.reset is not None else None,
            "target": (
                {
                    "finding_id": target.finding_id,
                    "fingerprint": target.fingerprint,
                    "rule_id": target.rule_id,
                }
                if target is not None
                else None
            ),
            "reproduced": self._reproduced() if target is not None else None,
            "steps": len(script.steps),
            "performed": self._replay_done,
            "skipped": list(script.skipped),
            "divergences": len(self._divergences),
            "first_divergence": (
                {k: first[k] for k in ("step", "replay_of", "expected", "actual", "window")}
                if first is not None
                else None
            ),
        }

    # ------------------------------------------------------------ tek adım
    def _tick(self) -> None:
        try:
            self._tick_inner()
        except DriverError as exc:
            self._abandon_pending()
            self._recover(Problem.DRIVER, error=f"{type(exc).__name__}: {exc}"[:300])

    def _abandon_pending(self) -> None:
        """(W10) Yapıldı ama sonucu okunamadı (ör. basınca donan düğme): aksiyon yine de denenmiş sayılır.
        Sayılmazsa strateji her yeniden başlatmada aynı düğmeyi seçer."""
        if self._pending is None:
            return
        before, _, action, _ = self._pending
        self._pending = None
        if not (action.params.get("stress") or action.params.get("chaos") or _is_component(action)):
            self.graph.mark_tried(before.screen_hash, action)

    def _tick_inner(self) -> None:
        if self.evidence is not None:
            self.evidence.flush()
        self._maybe_scan()
        if self._rerun_flows:
            self._rerun_flows = False
            self.flows.run(["after_launch"])
        screen = self._screen()
        self.stress.observe(screen)
        for lost in self.stress.take_lost_text():
            self._emit("technical", {"name": FORM_TEXT_LOST, **lost})
        if self.driver.platform in (Platform.ANDROID, Platform.FAKE):
            self._watch_taps(screen)
        self.leaks.observe(screen)
        if self.stress.holds_background():
            # Stres senaryosu uygulamayı bilerek arka plana aldı (ör. süreç ölümü): kurtarma yok.
            step = self.stress.next_action(screen, self.graph)
            if step is not None:
                self._perform(step, screen)
                return
        if not screen.is_target_app:
            alive = self.driver.collect_telemetry().process_alive
            if alive and self._was_target:
                self._emit_device(
                    DeviceEvent(
                        type=DeviceEventType.LEFT_TARGET_APP,
                        timestamp=self.ctx.clock.now(),
                        summary=f"ön planda hedef dışı uygulama: {screen.foreground_app}",
                        metadata={"foreground_app": screen.foreground_app, "window_name": screen.window_name},
                    )
                )
            self._was_target = False
            if alive and self._foreign_ok(screen):
                self._foreign_actions += 1
                action = self.strategy.next_action(screen, self.graph, self._rng, self.budget)
                self._perform(action or Action(action_id="", type=ActionType.BACK, origin="explorer"), screen)
                return
            self._recover(
                Problem.LEFT_APP if alive else Problem.APP_DIED, foreground_app=screen.foreground_app
            )
            return
        self._was_target = True
        self._foreign_actions = self._futile_recoveries = 0
        self._recovery_timeouts = []
        if self._prove_leak():
            return
        wait, stuck = self.chaos.watch(
            screen,
            self.ctx.clock.now(),
            self.sm.state is RunState.NET_CHAOS,
            self.budget.phase_remaining(),
        )
        if stuck is not None:
            self._emit("technical", {"name": CHAOS_LOADING, **stuck})
        if wait is not None:
            self._perform(wait, screen)
            return
        if self._no_effect >= self.config.explore.stuck_after_actions:
            self._confirm_freeze(screen)
            self._recover(
                Problem.STUCK,
                actions=self._no_effect,
                other_actions=self._no_effect_other,
                undelivered=self._undelivered,
                responsive=screen.screen_hash in self._responsive,
                clickable=sum(1 for e in screen.elements if e.clickable or e.editable),
                screen_hash=screen.screen_hash,
            )
            return
        action = self._stress_action(screen) or self._fuzz_action(screen)
        if action is None and self.sm.state is RunState.NET_CHAOS:
            action = self.chaos.next_action(screen, self.graph)
        if action is None and self.sm.state is RunState.EXPLORE:
            action = self.leaks.next_action(screen, self.graph)
            if action is None:
                now, left = self.ctx.clock.now(), self.budget.phase_remaining()
                action = self.entries.next_action(screen, now, left)
                if action is not None:
                    self.strategy.reset_plan()
        if action is None:
            if self.budget.allow_action(screen.screen_hash):
                action = self.strategy.next_action(screen, self.graph, self._rng, self.budget)
            elif self._trapped(screen.screen_hash):
                self._trap_restarts[screen.screen_hash] += 1
                self.budget.forget_streak()
                self._recover(Problem.TRAPPED, screen_hash=screen.screen_hash)
                return
            else:
                action = trap_exit(screen, self.graph, self.caps, self._action_policy, self._rng)
                if (
                    action is None
                    and not screen.tree_available
                    and leaves_app(self.graph, screen.screen_hash, ActionType.BACK.value)
                ):  # (ADR 0068) kör ekranda aday yoktur; BACK uygulamayı kapatıyorsa ızgarayla sürülür
                    action = self.strategy.next_action(screen, self.graph, self._rng, self.budget)
        if action is None:
            action = Action(action_id="", type=ActionType.BACK, origin="explorer")
        self._perform(action, screen)

    def _prove_leak(self) -> bool:
        """Sızıntı kanıtı başka aksiyondan önce toplanır: sonraki dokunuş süreci öldürebilir (ADR 0084)."""
        proved = False
        while self.leaks.wants_sample and self.sm.state not in UNSAMPLED:
            proved = True
            self.ctx.clock.sleep(self.leaks.wait_s(self.ctx.clock.now()))
            snapshot, _ = self._sample_telemetry()
            if not snapshot.process_alive:
                self.leaks.abort()
            self.leaks.on_telemetry(snapshot, may_probe=False)
            if self._drain(context=None):
                self.leaks.abort()
        return proved  # beklerken ekran değişmiş olabilir: yeniden okunur

    def _trapped(self, screen_hash: str) -> bool:
        """Çıkışı hiç görülmemiş ekranda çok uzun kalındı mı (ADR 0065)? Ekran başına en çok
        `MAX_TRAP_RESTARTS` kez: tek ekranlı uygulama boşuna yeniden başlatılmaz."""
        return (
            self.budget.trapped(screen_hash)
            and self._trap_restarts[screen_hash] < MAX_TRAP_RESTARTS
            and Capability.RESET_RESTART in self.caps
            and not self.graph.has_exit(screen_hash)
        )

    def _sample_telemetry(self) -> tuple[TelemetrySnapshot, int | None]:
        """Ölçümü olay günlüğüne yazar; ikinci değer oyun yüzeyinin yeni kare sayısıdır."""
        snapshot = self.driver.collect_telemetry()
        self._emit("telemetry", {"snapshot": snapshot.model_dump(mode="json")})
        return snapshot, self._freeze.observe(snapshot)

    def _confirm_freeze(self, screen: ScreenState) -> None:
        """Takılan oyun ekranı yeniden başlatılmadan önce çizimin durup durmadığına bakılır (ADR 0058)."""
        if screen.tree_available or not self._freeze.wanted(screen.window_name):
            return
        zeros = 0
        for sample in range(PROBE_SAMPLES):
            if sample:
                self.ctx.clock.sleep(PROBE_WAIT_S)
            if self._drain(context=None):
                return
            _, frames = self._sample_telemetry()
            if frames is None or (frames and sample):
                return  # ölçülemedi ya da oyun çiziyor; ilk ölçümde donmadan önceki kareler olabilir
            zeros += frames == 0
            if zeros == PROBE_ZEROS:
                self._freeze.confirm(screen.window_name)
                return

    def _stress_action(self, screen: ScreenState) -> Action | None:
        if self.sm.state is not RunState.STRESS or not self.stress.enabled:
            return self.stress.undo_setting()  # faz, ayar değişikken bitmiş olabilir
        return self.stress.next_action(screen, self.graph)

    def _stress_marker(self, screen_hash: str) -> str:
        return self.registry.issue("free_text", "stress", screen_hash=screen_hash)

    def _fuzz_action(self, screen: ScreenState) -> Action | None:
        """Fuzz fazında fuzzer'ın sıradaki aksiyonu; keşifte yeni form ekranında satır içi vaka."""
        fuzzer = self.fuzzer
        if fuzzer is None or not fuzzer.enabled:
            return None
        if self.sm.state is RunState.FUZZ:
            return fuzzer.next_action(screen, self.graph)
        if (
            self.sm.state is RunState.EXPLORE
            and self.config.explore.inline_fuzz
            and fuzzer.wants_inline(screen)
        ):
            return fuzzer.next_action(screen, self.graph, inline=True)
        return None

    def _foreign_ok(self, screen: ScreenState) -> bool:
        return (
            screen.foreground_app in self.config.explore.allowed_foreign_apps
            and bool(screen.elements)
            and self._foreign_actions < self.config.explore.foreign_app_max_actions
        )

    # ------------------------------------------------------------ gözlem
    def _screen(self) -> ScreenState:
        """Sürücü ekranı → motor kimliği (soyutlama / algısal hash) → gözlem + önceki aksiyonun sonucu."""
        raw = self._drawn(self.driver.get_screen())
        if not raw.tree_available and self.scratch_dir is not None and Capability.SCREENSHOT in self.caps:
            retake = partial(self.driver.capture_screenshot, self.scratch_dir / "screen_hash.png")
            size = (self.device.screen_width, self.device.screen_height) if self.device else None
            raw = self.visuals.apply(raw, retake(), size, retake)
            self._watch_blank(raw, self.visuals.blank if raw.is_target_app else None)
        else:
            self._watch_blank(raw, None)
        screen = self.abstraction.apply(raw)
        new_screen = screen.screen_hash != self._last_screen
        self._current = screen
        self._foreign_seen = self._foreign_seen or not screen.is_target_app
        self._observe(screen)
        if self.evidence is not None:
            self.evidence.on_screen(screen, new_screen)
        self._settle(screen)
        return screen

    def _watch_taps(self, screen: ScreenState) -> None:
        """Adsız düğmeler ve küçük dokunma alanları: kesinleşen öğenin görüntüsü ekrandayken alınır."""
        size = (self.device.screen_width, self.device.screen_height) if self.device else None
        dpi = self.device.density_dpi if self.device else None
        self._mark_taps(screen, self.unnamed.observe(screen, size), self._unnamed_shots, MAX_UNNAMED_SHOTS)
        self._mark_taps(screen, self.small.observe(screen, dpi, size), self._small_shots, MAX_SMALL_SHOTS)

    def _mark_taps(
        self, screen: ScreenState, found: list[UIElement], shots: list[dict[str, Any]], limit: int
    ) -> None:
        if found and self.evidence is not None and len(shots) < limit:
            shot = self.evidence.keep_marked(screen, [e.bounds for e in found])
            if shot is not None:
                shots.append(shot)

    def _watch_blank(self, screen: ScreenState, blank: bool | None) -> None:
        """Oyun ekranı boş kaldıysa bildirilir; öncesindeki son yaşam döngüsü aksiyonu da yazılır."""
        found = self._blank.observe(screen.window_name, blank, self.ctx.clock.now(), self._next_action)
        if found is None:
            return
        since = found.pop("since")
        last = [
            a.type for t, a in self.action_log if since - BLANK_CAUSE_S <= t <= since and a.type in LIFECYCLE
        ]
        self._emit("technical", {"name": BLANK_SCREEN, **found, "after": last[-1].value if last else ""})

    def _drawn(self, screen: ScreenState) -> ScreenState:
        """Hedef uygulamanın öğesiz ekranı: çizilmesi beklenir. Süre dolduysa pencere gerçekten boştur; bir
        öğesi görülene kadar aynı pencere için yeniden beklenmez. Bileşen fazında bekleme, fazın bütçesinden
        yeniden başlatmaya ayrılan süreyi harcamaz."""
        full = self.ctx.clock.now() + BLANK_WAIT_S
        deadline = full if self._blank_until is None else min(full, self._blank_until)
        while screen.is_target_app and screen.tree_available and not screen.elements:
            if screen.window_name in self._blank_windows:
                return screen
            if self.ctx.clock.now() >= deadline:
                if deadline == full:  # erken kesilen bekleme pencerenin boş olduğunu göstermez
                    self._blank_windows.add(screen.window_name)
                return screen
            self.ctx.clock.sleep(BLANK_POLL_S)
            screen = self.driver.get_screen()
        self._blank_windows.discard(screen.window_name)
        return screen

    def _observe(self, screen: ScreenState) -> None:
        texts = tuple(observed_texts(screen)) if screen.is_target_app else ()
        new_screen = screen.screen_hash != self._last_screen
        if not new_screen and texts == self._last_texts:
            return
        self._last_screen = screen.screen_hash
        self._last_texts = texts
        node = self.graph.observe(
            screen.screen_hash,
            window_name=screen.window_name,
            foreground_app=screen.foreground_app,
            is_target_app=screen.is_target_app,
            abstraction_level=screen.abstraction_level,
            seq=self.writer.last_seq + 1,
            new_visit=new_screen,
        )
        data: dict[str, Any] = {
            "screen_hash": screen.screen_hash,
            "abstraction_level": screen.abstraction_level,
            "window_name": screen.window_name,
            "foreground_app": screen.foreground_app,
            "is_target_app": screen.is_target_app,
            "element_count": sum(1 for e in screen.elements if not is_visual(e)),
            "tree_available": screen.tree_available,
            "visits": node.visits,
        }
        if screen.is_target_app:
            # (W9, ADR 0047) Ağaç kalitesi: etkileşimli öğeler ve adı (metin/açıklama/ipucu) olanlar
            regions = sum(1 for e in screen.elements if is_visual(e))
            if regions:
                data["visual_regions"] = regions  # görüntüden bulunan dokunma yerleri; ağaçta yoklar
            actionable = [
                e for e in screen.elements if (e.clickable or e.editable or e.checkable) and not is_visual(e)
            ]
            data["actionable_count"] = len(actionable)
            data["named_actionable_count"] = sum(
                1 for e in actionable if (e.text or e.content_desc or e.hint)
            )
        if texts:
            data["texts"] = list(texts)
        if screen.is_target_app and self.app is not None and self.app.network_access is False:
            # Gizlilik metni uzundur, `texts` başını tutar: reklam cümlesi ayrıca yazılır (ADR 0063).
            claims = (ad_claim(e.text) for e in screen.elements if not e.editable and not e.password)
            claim = next((c for c in claims if c), None)
            if claim:
                data["ad_claim"] = claim
        if self.action_log and _opens_screen(self.action_log[-1][1]):
            component = self._component_at(self.ctx.clock.now())
            if component is not None:
                data["component"] = component  # bu ekranı doğrudan başlatılan bileşen/deep link açtı
        self._emit("screen_observed", data)

    def _settle(self, screen: ScreenState) -> None:
        """Önceki aksiyonun sonucunu işler: grafik kenarı, strateji geri bildirimi, donukluk sayacı."""
        if self._pending is None:
            return
        before, digest, action, result = self._pending
        self._pending = None
        if action.params.get("stress") or action.params.get("chaos") or _is_component(action):
            # Stres senaryosu ve bileşen vakası kenar ya da "etkisiz aksiyon" değildir (gezinme adımı öyle).
            return
        self.graph.record(before.screen_hash, action, screen.screen_hash)
        if action.origin == "explorer":
            self.strategy.on_result(action, result, screen)
        if action.type is ActionType.WAIT or action.origin == "recovery":
            return
        if content_digest(screen) == digest:
            if before.tree_available and action.target and action.target.class_name == GRID_CLASS:
                # (ADR 0090) Kendi çizdiği ekranda dokunuşun etkisi ağaçta görünmez: sayaca girmez, seri
                # donukluk kanıtı da sayılmaz.
                self._undelivered += 1
                return
            self._no_effect += 1
            self._no_effect_other += action.type is not ActionType.BACK
            self._undelivered += result.error_code in UNDELIVERED
        else:
            self._no_effect = self._no_effect_other = self._undelivered = 0
            self._responsive.add(before.screen_hash)
            self.graph.mark_changed(before.screen_hash, action)

    def _perform(self, planned: Action, screen: ScreenState, secret: bool = False) -> ActionResult:
        action = planned.model_copy(
            update={"action_id": f"A{self._next_action:06d}", "screen_hash_before": screen.screen_hash}
        )
        self._next_action += 1
        secret = secret or (action.payload is not None and action.payload in self._secrets)
        canary = action.params.get("canary")
        if isinstance(canary, str):
            self.registry.bind_action(canary, action.action_id)
        self._sync_watch()  # yeni canary sürücüye girdiden ÖNCE bildirilir
        if self._scan_due is not None and action.type is ActionType.TAP:
            # Bekleyen tarama, yeni bir gönderim depodaki değerin üzerine yazmadan önce yapılır.
            self._scan_storage("after_submit")
        logged = _compact_action(action)
        if secret and action.payload:
            logged = logged.model_copy(update={"payload": redaction_token(action.payload)})
        self._emit("action_planned", {"action": logged.model_dump(mode="json", exclude_none=True)})
        started = self.ctx.clock.now()  # korelasyon başlangıca göre: donmuş uygulamada eylem uzun sürer
        result = self.driver.perform(action)
        self._spans.append((started, self.ctx.clock.now(), action))
        self.action_log.append((started, action))  # oracle'lar action_performed'da aksiyonu görebilsin
        shown = _compact_result(result)
        if secret and result.text_after:
            shown = shown.model_copy(update={"text_after": redaction_token(result.text_after)})
        performed: dict[str, Any] = {"result": shown.model_dump(mode="json", exclude_none=True)}
        if action.type in _DIRECT_STARTS:
            self._blank.restarted()
        if action.type is ActionType.START_COMPONENT and action.params.get("kind") == "provider":
            performed["component"] = component_context(action)  # provider'da kanıt sonucun kendisidir
        self._emit("action_performed", performed)
        if action.origin == "fuzzer" and self.fuzzer is not None:
            self.fuzzer.on_result(action, result)
        elif action.origin == "stress":
            self.stress.on_result(action, result)
        elif (
            self.components is not None
            and action.type in _DIRECT_STARTS
            and not action.params.get("component_cleanup")
            and not action.params.get("entry_screen")
        ):
            self.components.on_result(action, result)
        self._note_privacy(action, secret)
        self.budget.record_action(screen.screen_hash)
        reopened = action.type is ActionType.RESET
        if reopened:  # uygulama sıfırdan açıldı: önceki aksiyonlar artık zincire girmez
            self._since_reset = []
            self._started_at = started
            self._rerun_flows = True
        self._since_reset.append(action.action_id)
        self._pending = (screen, content_digest(screen), action, result)
        if action.params.get("dangerous") and result.ok:
            self._rerun_flows = True  # ör. çıkış → setup flow'lar (giriş) yeniden
        settle_ms = self.config.run.settle_ms
        if _is_component(action) and not _opens_screen(action) and action.type is not ActionType.BACK:
            settle_ms = int(action.params.get("settle_ms", 0)) if result.ok else 0  # oturacak ekran yok
        elif result.ok:  # bileşen vakası daha uzun bekler; başlatılamadıysa beklenecek bir şey yok
            settle_ms = max(settle_ms, int(action.params.get("settle_ms", 0)))
        self.ctx.clock.sleep(settle_ms / 1000)
        crashed = self._drain(context="launch" if reopened else None)
        if crashed and not _is_component(action):
            self.graph.mark_tried(screen.screen_hash, action)
        if result.ok and not crashed:
            self.budget.reset_recoveries()
        # COMPONENTS ve NET_CHAOS'ta bellek örneği alınmaz: üst üste açılan örnekler ve aracın şişirdiği
        # yanıtlar sızıntı gibi görünür.
        sampled = self.budget.actions_done % self.config.telemetry.sample_every_n_actions == 0
        if sampled and self.sm.state not in UNSAMPLED:
            snapshot, _ = self._sample_telemetry()
            suspect = self.leaks.on_telemetry(snapshot, may_probe=self.sm.state is RunState.EXPLORE)
            if suspect is not None:
                self._emit("technical", {"name": "leak_probe", **suspect})
        return result

    def _note_privacy(self, action: Action, secret: bool) -> None:
        """Parola canary'si / sır girildikten sonraki ilk dokunuş "gönderim"dir: `after_submit_s` sonra ya
        da (fuzz döngüsünde daha önce gelirse) bir sonraki dokunuştan hemen önce depolama taranır
        (TDD-2 §6.11; ADR 0010)."""
        if action.type is ActionType.INPUT_TEXT:
            canary = action.params.get("canary")
            info = self.registry.info(canary) if isinstance(canary, str) else None
            if secret or (info is not None and info.kind == "password"):
                self._password_typed = True
        elif action.type is ActionType.TAP and self._password_typed:
            self._password_typed = False
            if self._can_scan and self._scan_due is None:
                self._scan_due = self.ctx.clock.now() + self.config.privacy.storage_scan_after_submit_s

    def _sync_watch(self) -> None:
        if len(self.registry) != self._watched:
            self._watched = len(self.registry)
            self.driver.watch_strings(self.registry.values())
            if self.capture is not None:
                self.capture.watch_strings(self.registry.values())

    # ------------------------------------------------------------ depolama taraması
    def _maybe_scan(self) -> None:
        if not self._can_scan:
            return
        now = self.ctx.clock.now()
        if self._scan_due is not None and now >= self._scan_due:
            self._scan_storage("after_submit")
        elif now >= self._next_scan:
            self._scan_storage("interval")

    def _scan_storage(self, trigger: str) -> None:
        self._scan_due = None
        self._next_scan = self.ctx.clock.now() + self.config.privacy.storage_scan_interval_s
        values = self.registry.values()
        if not values:
            return
        scan = self.driver.scan_storage(values)
        self.storage_scans += 1
        data = scan.model_dump(mode="json")
        if self._device_redactor is not None:
            data = self._device_redactor.redact_obj(data)
        self._emit("storage_scan", {"trigger": trigger, "scan": data})

    def _launch(self, flows: bool = True) -> list[str]:
        """Başlatır; başlatma sırasında çökme olduysa anahtarlarını döndürür (çökme döngüsü)."""
        # Önceki süreçten kalan olaylar (ör. gecikmeli gelen çökme bloğu) "launch" sayılmasın.
        self._drain(context=None)
        self._started_at = self.ctx.clock.now()
        self.driver.launch()
        return self._after_start(("after_launch",) if flows else ())

    def _reset(self, level: ResetLevel) -> list[str]:
        self._drain(context=None)
        self._started_at = self.ctx.clock.now()
        self.driver.reset_app_state(level)
        return self._after_start(_RESET_TRIGGERS[level])

    def _after_start(self, triggers: tuple[str, ...]) -> list[str]:
        self._since_reset = []
        self._pending = None
        self._no_effect = self._no_effect_other = self._undelivered = 0
        self.strategy.reset_plan()
        if self.fuzzer is not None:
            self.fuzzer.reset_plan()
        crashes: list[str] = []
        self._drain(context="launch", crash_keys=crashes)
        if not crashes and triggers:
            self.flows.run(triggers)
        return crashes

    def _recover(self, problem: Problem, **detail: Any) -> None:
        resume = self.sm.state if self.sm.state in TEST_PHASES else self.sm.resume_phase
        self._go(RunState.RECOVER)
        self._pending = None
        self._no_effect = self._no_effect_other = self._undelivered = 0
        self._foreign_actions = 0
        self.strategy.reset_plan()
        if self.fuzzer is not None:
            if problem is Problem.LEFT_APP:
                self.fuzzer.requeue_interrupted()
            self.fuzzer.reset_plan()
        if problem is Problem.LEFT_APP and self.action_log:
            last = self.action_log[-1][1]
            if not self.graph.faulty_count(last.screen_hash_before or "", action_signature(last)):
                self.stress.note_left(last)
        self.stress.abort()
        self.chaos.abort()
        self.leaks.abort()
        if not self.budget.record_recovery():
            self._emit(
                "recovery",
                {
                    "reason": problem.value,
                    "step": "give_up",
                    "consecutive": self.budget.consecutive_recoveries,
                },
            )
            self._stop_reason = "max_recoveries"
            return
        self._cool_down()
        if problem is Problem.APP_DIED:
            detail["futile"] = self._futile_recoveries
        try:
            outcome = self.ladder.recover(
                problem, **{**detail, "consecutive": self.budget.consecutive_recoveries}
            )
        except DriverError as exc:
            self._emit(
                "recovery",
                {"reason": problem.value, "step": "failed", "error": f"{type(exc).__name__}: {exc}"[:300]},
            )
            if isinstance(exc, DriverTimeout):
                times = self._recovery_timeouts
                times.append(self.ctx.clock.now())
                if len(times) >= HUNG_DEVICE_TIMEOUTS and times[-1] - times[0] >= HUNG_DEVICE_S:
                    self._stop_reason = "driver_unresponsive"
            return  # sonraki tick yeniden dener (ardışık sayaç sınırı korur)
        if not outcome.ok:
            self._stop_reason = outcome.stop_reason or "unrecoverable"
            return
        if problem is Problem.APP_DIED:  # takılma kurtarmasında sayaç sürer: ekran gerçekten boş olabilir
            self._blank.restarted()
        if resume is not None and self.sm.can(resume):
            self._go(resume)

    def _cool_down(self) -> None:
        """Kurtarmalar uygulamayı hiç geri getirmiyorsa giderek uzun beklenir. Ölçüldü: emülatörün sistemi
        donunca 15 kurtarma 10 saniyede tükendi ve koşu erken bitti. Uygulama geri gelip yine çöküyorsa
        beklenmez."""
        self._futile_recoveries += 1
        extra = self._futile_recoveries - COOL_DOWN_AFTER
        if extra > 0:
            self.ctx.clock.sleep(min(extra, COOL_DOWN_MAX_S, self.budget.remaining_s))

    def _emit_device(self, event: DeviceEvent, context: str | None = None) -> None:
        dumped = event.model_dump(mode="json")
        if self._device_redactor is not None:
            dumped = self._device_redactor.redact_obj(dumped)  # ör. logda görünen giriş parolası
        data: dict[str, Any] = {"event": dumped}
        is_crash = event.type.value.startswith("crash")
        if context is None and (is_crash or event.type is DeviceEventType.LEFT_TARGET_APP):
            component = self._component_at(event.timestamp)
            if component is not None:
                context = "component"
                data["component"] = component
                repeated = component["kind"] == "service" and component["action_id"] in self._crashed_cases
                if is_crash and background_start_refused(dumped):
                    data["ignored"] = "background_start"  # uygulamayı arka planda tutan araçtır
                    if self.components is not None:
                        self.components.stats.system_refusals += 1
                elif is_crash and repeated:
                    data["ignored"] = (
                        "service_restart"  # çöken servisi sistem yeniden başlattı: yeni deneme değil
                    )
                elif is_crash:
                    self._crashed_cases.add(component["action_id"])
                if is_crash and "ignored" not in data and self.components is not None:
                    key = crash_key(dumped, self.app.app_id if self.app else None)
                    self.components.on_crash(component["name"], component["group"], key)
        if is_crash and "component" not in data:
            self._blame_chaos(data, event.timestamp)
            if context == "launch" and "chaos" in data:
                self.chaos.launch_crashed()
        if context:
            data["context"] = context
        self._emit("device_event", data)

    def _blame_chaos(self, data: dict[str, Any], at: float) -> None:
        """(A14) Çökmeden az önce bozulan yanıtları olaya yazar. Aynı çökme bozuk yanıt olmadan da
        görüldüyse nedeni ağ değildir."""
        dumped = data["event"]
        key = crash_key(dumped, self.app.app_id if self.app else None)
        meta = dumped.get("metadata") or {}
        text = "\n".join(str(v) for v in (dumped.get("raw"), dumped.get("summary"), *meta.values()) if v)
        culprits = self.chaos.before(min(at, self.ctx.clock.now()), text, self._started_at)
        if not culprits:
            # Bozuk yanıtı eski süreç almışsa neden belirsizdir: "ağ değil" denirse sonrakiler de bağlanmaz.
            if not self.chaos.before(at, text):
                self._plain_crashes.add(key)
        elif key not in self._plain_crashes:
            data["chaos"] = culprits

    def _drain(self, context: str | None, crash_keys: list[str] | None = None) -> bool:
        """Cihaz olaylarını yazar ve oracle'lara verir; çökme olduysa True. Çökme/ANR ile ilişkilenen
        aksiyon grafikte "hatalı" işaretlenir (stratejiler aynı hatayı tekrar tetiklemesin)."""
        crashed = False
        self._drain_network()
        for notice in self.driver.drain_notices():
            self._emit("technical", {**notice, "source": "driver"})
        if self.evidence is not None:
            self.evidence.on_log_lines(self.driver.drain_log_lines())
        for device_event in self.driver.drain_events():
            is_crash = device_event.type.value.startswith("crash")
            crashed = crashed or is_crash
            self._emit_device(device_event, context)
            if is_crash and crash_keys is not None:
                crash_keys.append(
                    crash_key(device_event.model_dump(mode="json"), self.app.app_id if self.app else None)
                )
            if device_event.type.value in _FAULT_TYPES:
                self._mark_faulty(device_event)
        return crashed

    def _mark_faulty(self, event: DeviceEvent) -> None:
        """Çökmede olaydan önceki son aksiyon; ANR'de girdi zaman aşımı kadar önceki son aksiyon."""
        limit = min(event.timestamp, self.ctx.clock.now())
        if event.type is DeviceEventType.ANR:
            limit -= ANR_INPUT_TIMEOUT_S
        for started, action in reversed(self.action_log):
            if started <= limit and action.origin not in {"recovery", "setup_flow"}:
                if action.screen_hash_before is not None and not _is_component(action):
                    self.graph.mark_faulty(action.screen_hash_before, action_signature(action))
                return

    # ------------------------------------------------------------ olay + oracle
    def _emit(self, kind: str, data: dict[str, Any]) -> int:
        event = self.writer.emit(kind, data)
        self.recent.append(event)
        if kind in _ORACLE_KINDS or (kind == "technical" and data.get("name") in _ORACLE_NOTICES):
            self._dispatch(event)
        return event.seq

    def _dispatch(self, event: RunEvent) -> None:
        for oracle in self.oracles:
            for candidate in oracle.on_event(self._oracle_ctx, event):
                self._submit(candidate, event)

    def _finalize_oracles(self, event: RunEvent) -> None:
        """Koşu sonunda trend kararları (ör. süreç ömrü boyunca tutulan Activity'ler, ADR 0039)."""
        for oracle in self.oracles:
            try:
                candidates = oracle.finalize(self._oracle_ctx)
            except Exception as exc:  # tek oracle'ın hatası raporu engellemesin
                self._emit(
                    "technical",
                    {"name": "oracle_finalize_failed", "oracle": type(oracle).__name__, "error": str(exc)},
                )
                continue
            for candidate in candidates:
                self._submit(candidate, event)

    def _submit(self, candidate: FindingCandidate, event: RunEvent) -> None:
        window = self.config.run.correlation_window_s + self._lookback(event)
        anchor = self._anchor(event)
        related = [a.action_id for t, a in self.action_log if anchor - window <= t <= anchor]
        # İsteği araç gönderdi ya da bulgu bütün koşunun özeti: aksiyon zinciri yok.
        direct = event.kind == "authz_check" or event.data.get("name") in (UNNAMED_TAPS, SMALL_TAPS)
        # Bileşen/deep link bulgusu tek başına tekrarlanır: zincir yalnızca o başlatmadır.
        component = event.data.get("component")
        chain = [component["action_id"]] if component else list(self._since_reset)
        finding = (
            self.findings.submit(candidate, event.seq, static=True)
            if direct
            else self.findings.submit(candidate, event.seq, related, chain)
        )
        if finding is not None and self.evidence is not None:
            flows = [
                e
                for seq in candidate.related_seqs
                for e in self.recent
                if e.seq == seq and e.kind == "network_flow" and e is not event
            ]
            self.evidence.on_finding(finding, candidate.evidence_requests, event, self._current, flows)

    @staticmethod
    def _lookback(event: RunEvent) -> float:
        """ANR, tetikleyen girdiden en az 5 sn (yayın/servis 10+ sn) sonra ilan edilir: pencere genişler."""
        if event.kind == "device_event" and (event.data.get("event") or {}).get("type") == "anr":
            return ANR_LOOKBACK_S
        return 0.0

    def _anchor(self, event: RunEvent) -> float:
        """Korelasyon penceresinin sonu: cihaz olayının kendi zamanı (çökme asenkron olabilir; drain
        sonra gelir), yoksa şimdi. Gelecekteki bir zaman kabul edilmez."""
        now = self.ctx.clock.now()
        if event.kind == "network_flow":
            return min(self.writer.started_at + float(event.data["flow"]["ts_request"]), now)
        if event.kind == "device_event":
            stamp = (event.data.get("event") or {}).get("timestamp")
            if isinstance(stamp, int | float):
                return min(float(stamp), now)
        return now

    # ------------------------------------------------------------ durum
    def _go(self, target: RunState, **extra: Any) -> None:
        previous = self.sm.go(target)
        if self.capture is not None:
            # Kaos yalnızca kendi fazında açıktır; kurtarma ve yeniden başlatma sırasında da kapalıdır.
            pinned = self.replay is not None and self.replay.script.chaos is not None
            self.capture.set_chaos(target is RunState.NET_CHAOS or (target is RunState.REPLAY and pinned))
        self._emit("phase_changed", {"from": previous.value, "to": target.value, **extra})

    def _drain_last_events(self) -> None:
        """Son eylemin çökmesi loga birkaç yüz ms sonra düşer; hemen kapatılan koşu onu kaçırır (API 30'da
        görüldü, 52019480934). Kullanıcı koşuyu durdurduysa beklenmez."""
        try:
            if self.action_log and not self._stop_requests:
                self.ctx.clock.sleep(LAST_EVENTS_WAIT_S)
            self._drain(context=None)
        except Exception as exc:  # son okuma teardown'u engellemesin
            self._emit("technical", {"name": "last_events_failed", "error": f"{type(exc).__name__}: {exc}"})

    def _teardown(self, reason: str) -> None:
        if self.sm.can(RunState.TEARDOWN):
            self._go(RunState.TEARDOWN, reason=reason)
            if self._stop_requests < 2:
                self._drain_last_events()
                self._finalize_oracles(self.recent[-1])
                for name, watch, shots in (
                    (UNNAMED_TAPS, self.unnamed, self._unnamed_shots),
                    (SMALL_TAPS, self.small, self._small_shots),
                ):
                    if (summary := watch.summary()) is not None:
                        self._emit("technical", {"name": name, **summary, "evidence": shots})
        if self._can_scan and self.app is not None and self._stop_requests < 2:
            try:
                self._drain(context=None)
                self._scan_storage("final")
            except Exception as exc:  # tarama hatası teardown'u engellemesin
                self._emit(
                    "technical", {"name": "storage_scan_failed", "error": f"{type(exc).__name__}: {exc}"}
                )
        if self.evidence is not None and self.app is not None and self._stop_requests < 2:
            try:
                self._drain(context=None)
                self.evidence.flush(force=True)
            except Exception as exc:  # kanıt hatası teardown'u engellemesin
                self._emit("technical", {"name": "evidence_failed", "error": f"{type(exc).__name__}: {exc}"})
        try:
            self.driver.teardown()
        except Exception as exc:  # teardown hatası raporu engellemesin
            self._emit("technical", {"name": "teardown_failed", "error": f"{type(exc).__name__}: {exc}"})
        self._stop_capture()

    def _finish(self, reason: str) -> None:
        self._emit(
            "run_finished",
            {
                "reason": reason,
                "actions": self.budget.actions_done,
                "findings": len(self.findings.findings),
                "findings_dropped": self.findings.dropped,
                "screens": len(self.graph.target_screens),
                "graph": self.graph.summary(),
                "refined_screens": len(self.abstraction.refined),
                "crash_loops": self.ladder.crash_loops,
                "fuzz": self.fuzzer.summary() if self.fuzzer is not None else None,
                "watched_values": len(self.registry),
                "storage_scans": self.storage_scans,
                "stress": self.stress.summary() if self.stress.stats.scenarios else None,
                "evidence": self.evidence.summary() if self.evidence is not None else None,
                "replay": self._replay_summary(),
                "components": self._component_summary(),
                "network": self._net_summary,
            },
        )


# İstek başlatması beklenmeyen aksiyonlar: hızlı dokunmanın sıradaki istekleri bunlardan sonra da gelebilir.
_PASSIVE = frozenset(
    {
        ActionType.BACK,
        ActionType.ROTATE,
        ActionType.WAIT,
        ActionType.SCROLL,
        ActionType.SWIPE,
        ActionType.SYSTEM,
    }
)


def _is_rapid(action: Action) -> bool:
    return action.type is ActionType.RAPID_TAP or bool(action.params.get("rapid_fallback"))


def _opens_screen(action: Action) -> bool:
    """Doğrudan başlatma bir ekran açar mı (activity, deep link; Windows'ta argüman ve dosyayla yeniden
    başlatma)? Servis, receiver ve provider açmaz."""
    return action.type is ActionType.OPEN_DEEP_LINK or (
        action.type is ActionType.START_COMPONENT
        and action.params.get("kind", "activity") in {"activity", *_WIN_SURFACE_KINDS}
    )


def _is_component(action: Action) -> bool:
    return action.type in _DIRECT_STARTS or bool(action.params.get("component_cleanup"))


def _compact_action(action: Action) -> Action:
    payload = action.payload
    if payload is None or len(payload) <= LOG_TEXT_MAX:
        return action
    return action.model_copy(
        update={
            "payload": f"{payload[:LOG_TEXT_HEAD]}…",
            "params": {**action.params, "payload_len": len(payload), "payload_truncated": True},
        }
    )


def _compact_result(result: ActionResult) -> ActionResult:
    text = result.text_after
    if text is None:
        return result
    # Sürücü metni özetlemiş olabilir (Android): onun verdiği gerçek uzunluk korunur.
    achieved = {"text_after_length": len(text), **result.achieved}
    if len(text) <= LOG_TEXT_MAX:
        return result.model_copy(update={"achieved": achieved})
    return result.model_copy(update={"text_after": f"{text[:LOG_TEXT_HEAD]}…", "achieved": achieved})


FLOW_SCREEN_RETRY_S = 20.0


class _FlowHost:
    """`SetupFlowRunner`'ın orkestratöre dar bakışı."""

    def __init__(self, orchestrator: Orchestrator) -> None:
        self._o = orchestrator

    @property
    def clock(self) -> Clock:
        return self._o.ctx.clock

    def flow_screen(self) -> ScreenState:
        """Yeni açılan uygulamanın ilk okuması yavaş olabilir (ARM64'te x64 Python: 4 sn'yi aştı); tek zaman
        aşımı koşuyu bitirmez. Kurtarma merdiveni kurulum akışında çalışmaz."""
        deadline = self.clock.now() + FLOW_SCREEN_RETRY_S
        while True:
            try:
                return self._o._screen()
            except DriverTimeout:
                if self.clock.now() >= deadline:
                    raise
                self.flow_event("flow_screen_retry")
                self.clock.sleep(1.0)

    def flow_perform(self, action: Action, secret: bool) -> ActionResult:
        o = self._o
        return o._perform(action, o._current or o._screen(), secret=secret)

    def flow_event(self, name: str, **data: Any) -> None:
        self._o._emit("technical", {"name": name, **data})


class _RecoveryHost:
    """`RecoveryLadder`'ın orkestratöre dar bakışı (platform adı geçmez)."""

    def __init__(self, orchestrator: Orchestrator) -> None:
        self._o = orchestrator

    def capabilities(self) -> frozenset[Capability]:
        return self._o.caps

    def rec_screen(self) -> ScreenState:
        return self._o._screen()

    def rec_act(self, action_type: ActionType) -> ActionResult:
        o = self._o
        return o._perform(
            Action(action_id="", type=action_type, origin="recovery"), o._current or o._screen()
        )

    def rec_launch(self) -> list[str]:
        return self._o._launch()

    def rec_reset(self, level: ResetLevel) -> list[str]:
        return self._o._reset(level)

    def rec_reconnect(self) -> bool:
        return self._o.driver.reconnect()

    def rec_alive(self) -> bool:
        return self._o.driver.collect_telemetry().process_alive

    def rec_event(self, reason: str, step: str, **data: Any) -> None:
        o = self._o
        o._emit(
            "recovery",
            {"reason": reason, "step": step, "consecutive": o.budget.consecutive_recoveries, **data},
        )
