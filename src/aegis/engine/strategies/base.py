"""Keşif stratejisi arayüzü — TDD-2 §5 "Keşif Stratejisi Arayüzü".

`ScreenGraph` ve `Budget` motor tipleridir; strateji onların yalnızca okuduğu dar kısmını görür.
Somut sınıflar bu protokolleri yapısal olarak karşılar; ihtiyaç doğdukça protokollere ÜYE EKLENİR
(eklemeli değişiklik). A6: grafik görünümüne aksiyon imzası, hatalı (çökme/ANR'ye karışmış) aksiyon,
kenar hedefleri ve BFS yolu eklendi.
"""

from __future__ import annotations

import random
from abc import ABC, abstractmethod
from typing import ClassVar, Protocol

from aegis.core.models import Action, ActionResult, DeviceInfo, ScreenState

TRAP_BACKS = 2  # BACK'in ekrandan çıkarmadığına karar vermek için gözlem
MAX_EXITS = 2  # uygulamadan bu kadar kez çıkaran aksiyon, başka seçenek varken bir daha seçilmez


class ScreenGraphView(Protocol):
    def visit_count(self, screen_hash: str) -> int: ...

    def tried_count(self, screen_hash: str, signature: str) -> int:
        """`signature` = `screen_graph.action_signature(action)`."""
        ...

    def faulty_count(self, screen_hash: str, signature: str) -> int: ...

    def changed_count(self, screen_hash: str, signature: str) -> int:
        """Bu aksiyon ekranın içeriğini kaç kez değiştirdi (ekran kimliği aynı kalsa da)."""
        ...

    def targets(self, screen_hash: str, signature: str) -> dict[str, int]:
        """Bu aksiyonun daha önce götürdüğü ekranlar → gözlem sayısı."""
        ...

    def is_target(self, screen_hash: str) -> bool: ...

    def path_to(self, target: str, start: str) -> list[Action] | None: ...

    def siblings(self, screen_hash: str) -> list[str]:
        """Aynı pencerenin bilinen öteki hâlleri, en çok ziyaret edilenden başlayarak."""
        ...

    def reachable(self, start: str) -> dict[str, int]: ...

    def leads_elsewhere(self, start: str) -> bool: ...


def leaves_app(graph: ScreenGraphView, screen_hash: str, signature: str) -> bool:
    """(W9b) Bu ekranda bu aksiyon daha önce uygulamadan çıkardı mı (hedef dışı bir ekrana geçiş)?

    Tek pencereli masaüstü uygulamasında ya da Android'in kök ekranında BACK uygulamayı kapatır; keşif onu
    yeniden başlatıp aynı ekrana döner. W9b turunda bir uygulama 600 sn'de 137 kez böyle kapatıldı."""
    return any(not graph.is_target(target) for target in graph.targets(screen_hash, signature))


def keeps_leaving(graph: ScreenGraphView, screen_hash: str, signature: str) -> bool:
    """(ADR 0070) Aksiyon bu ekranda en az `MAX_EXITS` kez ve çoğunlukla uygulamadan mı çıkardı?

    BACK dışındaki aksiyonlar için: "Kaynağı aç" düğmesi bir turda tarayıcıyı 94 kez açtı."""
    targets = graph.targets(screen_hash, signature)
    exits = sum(n for target, n in targets.items() if not graph.is_target(target))
    return exits >= MAX_EXITS and 2 * exits > sum(targets.values())


def traps_back(graph: ScreenGraphView, screen_hash: str, signature: str) -> bool:
    """BACK bu ekranda en az `TRAP_BACKS` kez denendi ve ekrandan hiç çıkarmadı mı?"""
    targets = graph.targets(screen_hash, signature)
    return set(targets) == {screen_hash} and targets[screen_hash] >= TRAP_BACKS


class BudgetView(Protocol):
    @property
    def remaining_s(self) -> float: ...

    @property
    def actions_done(self) -> int: ...


class ExplorationStrategy(ABC):
    name: ClassVar[str]

    @abstractmethod
    def next_action(
        self, screen: ScreenState, graph: ScreenGraphView, rng: random.Random, budget: BudgetView
    ) -> Action | None:
        """None → strateji bu ekranda yapacak bir şey bulamadı (orkestratör BACK/RESET dener)."""

    def on_result(self, action: Action, result: ActionResult, new_screen: ScreenState) -> None:
        """Strateji kendi iç modelini (ör. ödül/ziyaret sayıları) günceller. Varsayılan: no-op."""
        return None

    def on_device(self, device: DeviceInfo) -> None:
        """(A6) Kurulumdan sonra cihaz bilgisi (ör. ızgara için ekran boyutu). Varsayılan: no-op."""
        return None

    def reset_plan(self) -> None:
        """(A6) Kurtarma/sıfırlama sonrası yarım kalmış gezinme planını bırak. Varsayılan: no-op."""
        return None
