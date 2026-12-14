"""Ön koşul akışları (setup flows) — TDD-1 §11.2.

Login gerektiren uygulamalarda keşif giriş ekranında takılır. Yapılandırmadaki deklaratif akışlar
(`setup_flows:`) keşiften önce ve sıfırlamalardan sonra çalışır:

    setup_flows:
      login:
        when: [after_launch, after_clear_data]
        only_if: {element: {resource_id: "com.x:id/email"}}
        steps:
          - {action: input_text, locator: {resource_id: "com.x:id/email"}, value: "${env:AEGIS_EMAIL}"}
          - {action: input_text, locator: {resource_id: "com.x:id/password"},
             value: "${env:AEGIS_PASS}", secret: true}
          - {action: tap, locator: {text: "Giriş"}}
          - {expect: {window_name_contains: "Main", timeout_s: 15}}

- Adım öğeyi `timeout_s` boyunca bekler (ekran yeniden okunarak); bulunamazsa akış başarısızdır.
- `secret: true` değerler olaylara maskelenerek yazılır (sürücüye gerçek değer gider).
- `only_if` verilirse akış yalnızca koşul doğruysa çalışır (ör. oturum zaten açıksa giriş atlanır). Uygulama
  henüz çizilmediyse (ağaçta hiç öğe yok) koşula bakmadan önce kısa süre beklenir.
- Başarısız akış koşuyu durdurmaz: `technical` olayı yazılır, keşif bulunduğu ekrandan sürer.

Zaman yalnızca `Clock` ile ölçülür (K3).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from aegis.core.clock import Clock
from aegis.core.config import FlowCondition, FlowLocator, FlowStep, SetupFlow
from aegis.core.models import Action, ActionResult, ActionType, ScreenState, UIElement

POLL_S = 0.5
DRAW_WAIT_S = 5.0  # açılan uygulamanın ilk öğelerini çizmesi için
_ACTION_TYPES = {
    "tap": ActionType.TAP,
    "long_press": ActionType.LONG_PRESS,
    "input_text": ActionType.INPUT_TEXT,
    "clear_text": ActionType.CLEAR_TEXT,
    "back": ActionType.BACK,
}


class FlowHost(Protocol):
    @property
    def clock(self) -> Clock: ...

    def flow_screen(self) -> ScreenState: ...

    def flow_perform(self, action: Action, secret: bool) -> ActionResult: ...

    def flow_event(self, name: str, **data: Any) -> None: ...


@dataclass(frozen=True)
class FlowOutcome:
    name: str
    status: str  # ok | skipped | failed
    step: int | None = None
    error: str | None = None


def match_locator(element: UIElement, loc: FlowLocator) -> bool:
    rid = element.locator.resource_id or ""
    checks = [
        loc.resource_id is None or rid == loc.resource_id or rid.endswith(f":id/{loc.resource_id}"),
        loc.text is None or element.text == loc.text,
        loc.text_contains is None or loc.text_contains.lower() in element.text.lower(),
        loc.content_desc is None or element.content_desc == loc.content_desc,
        loc.class_name is None or element.locator.class_name == loc.class_name,
    ]
    return all(checks)


def find_element(screen: ScreenState, loc: FlowLocator) -> UIElement | None:
    return next((e for e in screen.elements if match_locator(e, loc)), None)


def condition_holds(screen: ScreenState, cond: FlowCondition) -> bool:
    if cond.window_name_contains is not None and cond.window_name_contains not in screen.window_name:
        return False
    if cond.element is not None and find_element(screen, cond.element) is None:
        return False
    return not (cond.element_gone is not None and find_element(screen, cond.element_gone) is not None)


class FlowFailed(Exception):
    pass


class SetupFlowRunner:
    def __init__(self, flows: Mapping[str, SetupFlow], host: FlowHost) -> None:
        self.flows = dict(flows)
        self.host = host

    def has(self, triggers: Iterable[str]) -> bool:
        wanted = set(triggers)
        return any(wanted & set(flow.when) for flow in self.flows.values())

    def run(self, triggers: Iterable[str]) -> list[FlowOutcome]:
        """`when` listesi `triggers` ile kesişen her akışı (tanım sırasıyla) bir kez çalıştırır."""
        wanted = set(triggers)
        outcomes = []
        for name, flow in self.flows.items():
            if wanted & set(flow.when):
                outcomes.append(self._run_one(name, flow, sorted(wanted & set(flow.when))))
        return outcomes

    def _run_one(self, name: str, flow: SetupFlow, triggers: list[str]) -> FlowOutcome:
        if flow.only_if is not None and not condition_holds(self._drawn_screen(), flow.only_if):
            self.host.flow_event("setup_flow_skipped", flow=name, triggers=triggers)
            return FlowOutcome(name, "skipped")
        for index, step in enumerate(flow.steps):
            try:
                self._step(step)
            except FlowFailed as exc:
                self.host.flow_event(
                    "setup_flow_failed", flow=name, triggers=triggers, step=index, error=str(exc)
                )
                return FlowOutcome(name, "failed", index, str(exc))
        self.host.flow_event("setup_flow_done", flow=name, triggers=triggers, steps=len(flow.steps))
        return FlowOutcome(name, "ok")

    def _drawn_screen(self) -> ScreenState:
        """Ölçüldü: yavaş emülatörde açılıştan 0,4 sn sonra giriş ekranının ağacı boştu; "giriş düğmesi yok"
        sanılıp giriş atlandı ve koşu girişsiz sürdü."""
        deadline = self.host.clock.now() + DRAW_WAIT_S
        while True:
            screen = self.host.flow_screen()
            drawn = bool(screen.elements) or not screen.tree_available
            if drawn or self.host.clock.now() >= deadline:
                return screen
            self.host.clock.sleep(POLL_S)

    # ------------------------------------------------------------ adımlar
    def _step(self, step: FlowStep) -> None:
        if step.expect is not None:
            self._wait_for(step.expect, step.expect.timeout_s, "beklenen ekran gelmedi")
            return
        assert step.action is not None
        if step.action == "wait":
            self.host.clock.sleep((step.ms or 0) / 1000)
            return
        target = None
        if step.locator is not None:
            element = self._wait_element(step.locator, step.timeout_s)
            target = element.locator
        action = Action(
            action_id="",
            type=_ACTION_TYPES[step.action],
            target=target,
            payload=step.value if step.action == "input_text" else None,
            origin="setup_flow",
        )
        result = self.host.flow_perform(action, step.secret)
        if not result.ok:
            raise FlowFailed(
                f"{step.action} başarısız: {result.error_code} {result.error_detail or ''}".strip()
            )

    def _wait_element(self, loc: FlowLocator, timeout_s: float) -> UIElement:
        deadline = self.host.clock.now() + timeout_s
        while True:
            element = find_element(self.host.flow_screen(), loc)
            if element is not None:
                return element
            if self.host.clock.now() >= deadline:
                raise FlowFailed(f"öğe bulunamadı: {loc.model_dump(exclude_none=True)}")
            self.host.clock.sleep(POLL_S)

    def _wait_for(self, cond: FlowCondition, timeout_s: float, message: str) -> None:
        deadline = self.host.clock.now() + timeout_s
        while True:
            screen = self.host.flow_screen()
            if condition_holds(screen, cond):
                return
            if self.host.clock.now() >= deadline:
                raise FlowFailed(
                    f"{message}: {cond.model_dump(exclude_none=True)} (ekran {screen.window_name})"
                )
            self.host.clock.sleep(POLL_S)
