"""Faz planı ve bütçe — TDD-1 §6.2.

Toplam süre (`run.duration_s`) faz oranlarına (`run.phase_ratios`) göre dağıtılır. Ağ kaosu
yalnızca ağ yakalama açıksa plana girer; kalan oranlar yeniden normalize edilir. Zaman yalnızca
`Clock`'tan okunur (ADR 0004, K3).

(A12) COMPONENTS fazı plana sonradan girer: hedefleri ancak STATIC'ten sonra bilinir. Toplam sürenin
`budget_ratio` kadarını aşamaz (`component_fits`); bitince kalan fazlar kalan süreye oranları korunarak
yeniden dağıtılır (`rebase`), böylece kullanılmayan bileşen süresi de keşif/fuzz/strese kalır.
Deneyecek şeyi kalmayan keşif ve fuzz fazının süresi de sonraki fazlara geçer (`hand_over`, ADR 0082).
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from aegis.core.clock import Clock
from aegis.core.config import RunConfig
from aegis.engine.state_machine import RunState

MIN_HANDED_S = 10.0  # bundan az süre için faz erken bitirilmez
TRAP_CAPS = 3  # çıkışsız ekranda ekran sınırının bu katı kadar art arda aksiyon: uygulama yeniden başlar
PHASE_ORDER: tuple[RunState, ...] = (RunState.EXPLORE, RunState.FUZZ, RunState.STRESS, RunState.NET_CHAOS)


@dataclass(frozen=True)
class PhaseSlot:
    phase: RunState
    duration_s: float


MAX_CHAOS_FLOOR = 0.2  # alt sınır kaos fazını koşunun en çok bu kadarına çıkarır


def build_phase_plan(config: RunConfig) -> tuple[PhaseSlot, ...]:
    run = config.run
    if run.phases == "auto":
        ratios = {RunState(p): r for p, r in run.phase_ratios.items() if r > 0}
    else:
        ratios = {RunState(p): run.phase_ratios.get(p, 0.0) for p in run.phases}
        if not any(ratios.values()):
            ratios = dict.fromkeys(ratios, 1.0)
    if not (config.network.enabled and config.network.chaos.enabled):
        ratios.pop(RunState.NET_CHAOS, None)
    total = sum(ratios.values())
    if total <= 0:
        return (PhaseSlot(RunState.EXPLORE, float(run.duration_s)),)
    shares = {phase: ratio / total for phase, ratio in ratios.items()}
    if run.phases == "auto" and RunState.NET_CHAOS in shares:
        shares = _with_chaos_floor(shares, config.network.chaos.min_duration_s / run.duration_s)
    return tuple(PhaseSlot(phase, run.duration_s * shares[phase]) for phase in PHASE_ORDER if phase in shares)


def _with_chaos_floor(shares: dict[RunState, float], wanted: float) -> dict[RunState, float]:
    """Kaos fazının alt sınırı; öteki fazlar oranlarını koruyarak kısalır (ADR 0033)."""
    current = shares[RunState.NET_CHAOS]
    share = max(current, min(wanted, MAX_CHAOS_FLOOR))
    rest = 1 - current
    if share == current or rest <= 0:
        return shares
    return {p: share if p is RunState.NET_CHAOS else s * (1 - share) / rest for p, s in shares.items()}


class Budget:
    """Süre, aksiyon, ekran başına aksiyon ve ardışık kurtarma sınırları."""

    def __init__(self, config: RunConfig, clock: Clock) -> None:
        self._clock = clock
        self._config = config
        self.plan = build_phase_plan(config)
        self.total_s = float(config.run.duration_s)
        self._start = clock.now()
        self._phase_index = 0
        self._phase_start = self._start
        self._streak_screen: str | None = None
        self._streak = 0
        self._consecutive_recoveries = 0
        self._components_until: float | None = None
        self.actions_done = 0

    # ---- BudgetView (strateji arayüzü)
    @property
    def remaining_s(self) -> float:
        return max(0.0, self.total_s - self.elapsed_s)

    @property
    def elapsed_s(self) -> float:
        return self._clock.now() - self._start

    # ---- faz
    @property
    def current_phase(self) -> RunState | None:
        return self.plan[self._phase_index].phase if self._phase_index < len(self.plan) else None

    def phase_remaining(self) -> float:
        if self.current_phase is None:
            return 0.0
        used = self._clock.now() - self._phase_start
        return max(0.0, min(self.plan[self._phase_index].duration_s - used, self.remaining_s))

    def phase_length(self) -> float:
        return self.plan[self._phase_index].duration_s if self.current_phase is not None else 0.0

    def advance_phase(self) -> RunState | None:
        """Faz süresi bittiyse sonraki faza geçer; yeni fazı (veya None = plan bitti) döndürür."""
        while self.current_phase is not None and self.phase_remaining() <= 0:
            self._phase_index += 1
            self._phase_start = self._clock.now()
            if self.remaining_s <= 0:
                self._phase_index = len(self.plan)
        return self.current_phase

    def hand_over(self) -> float:
        """Fazı şimdi bitirir; kalan süre sonraki fazlara oranları korunarak dağıtılır (ADR 0082). Devredilen
        süreyi döndürür; sonra faz yoksa ya da devredilecek süre kalmadıysa 0 döner, plan değişmez."""
        left = self.phase_remaining()
        later = self.plan[self._phase_index + 1 :]
        planned = sum(slot.duration_s for slot in later)
        if left < MIN_HANDED_S or planned <= 0:
            return 0.0
        current = self.plan[self._phase_index]
        used = self._clock.now() - self._phase_start
        self.plan = (
            *self.plan[: self._phase_index],
            replace(current, duration_s=used),
            *(replace(slot, duration_s=slot.duration_s * self.remaining_s / planned) for slot in later),
        )
        return left

    def begin_components(self, ratio: float) -> float:
        """COMPONENTS fazını başlatır; fazın süre bütçesini (sn) döndürür."""
        seconds = min(self.total_s * ratio, self.remaining_s)
        self._components_until = self._clock.now() + seconds
        return seconds

    def component_fits(self, cost_s: float) -> bool:
        """Tahmini maliyeti `cost_s` olan bir vaka bütçe dolmadan biter mi?"""
        return self._components_until is not None and self._clock.now() + cost_s <= self._components_until

    def rebase(self) -> None:
        """Planı kalan süreye ölçekler ve ilk fazı şimdi başlatır."""
        planned = sum(slot.duration_s for slot in self.plan)
        factor = self.remaining_s / planned if planned > 0 else 0.0
        self.plan = tuple(replace(slot, duration_s=slot.duration_s * factor) for slot in self.plan)
        self._phase_index = 0
        self._phase_start = self._clock.now()

    @property
    def exhausted(self) -> bool:
        return self.remaining_s <= 0 or self.current_phase is None

    # ---- aksiyon / ekran
    def allow_action(self, screen_hash: str) -> bool:
        """Aynı ekranda ART ARDA en fazla `max_actions_per_screen` aksiyon (tek ekranda takılmayı önler).
        A6: toplam değil ardışık sayılır; çok ziyaret edilen merkez ekran (ana liste) gezinmede
        kullanılmaya devam edebilsin."""
        if screen_hash != self._streak_screen:
            return True
        return self._streak < self._config.explore.max_actions_per_screen

    def trapped(self, screen_hash: str) -> bool:
        """Ekran sınırının `TRAP_CAPS` katı kadar aksiyon art arda bu ekranda mı geçti (ADR 0065)?"""
        limit = TRAP_CAPS * self._config.explore.max_actions_per_screen
        return screen_hash == self._streak_screen and self._streak >= limit

    def forget_streak(self) -> None:
        self._streak_screen, self._streak = None, 0

    def record_action(self, screen_hash: str) -> None:
        self.actions_done += 1
        if screen_hash == self._streak_screen:
            self._streak += 1
        else:
            self._streak_screen = screen_hash
            self._streak = 1

    # ---- kurtarma
    def record_recovery(self) -> bool:
        """Kurtarmayı sayar; ardışık sayı `max_recoveries`'i aştıysa False (koşu bitmeli)."""
        self._consecutive_recoveries += 1
        return self._consecutive_recoveries <= self._config.run.max_recoveries

    def reset_recoveries(self) -> None:
        self._consecutive_recoveries = 0

    @property
    def consecutive_recoveries(self) -> int:
        return self._consecutive_recoveries
