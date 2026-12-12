"""Bileşen fuzz planı (COMPONENTS fazı) — TDD-2 §9.1, ADR 0026.

Statik analizin ipuçlarından (`DynamicHints.exported_components`) dışa açık, izin korumasız ekran
bileşenlerini alır ve her biri için başlatma **vakaları** üretir:

1. boş başlatma (launcher bileşeni hariç: normal başlatmayla aynı),
2. intent-filter'a uyan başlatma (aksiyon + kategoriler; şemalı filtreler deep link işidir, A12.2),
3. extra mutasyonları: her mutasyon bütün anahtarlara birlikte; uzun değerler tek anahtara. Anahtarlar
   koddan biliniyorsa (`extra_keys`) ayrıca "diğerleri geçerli, biri bozuk" vakaları.

Faz bütçesi küçüktür (toplamın %10'u; vaka başına ~2,5 sn), bu yüzden sıra önemlidir: önce bütün
bileşenlerin 1. ve 2. tür vakaları, sonra extra vakaları bileşenler arasında dönüşümlü ve tohumla
karıştırılmış olarak gelir. Uygulamanın kendi bileşenleri kütüphanelerinkinden önce denenir.

Bir bileşen aynı çökmeyi `max_same_crash` kez verirse kalan vakaları atlanır: yeni bilgi getirmiyorlar.
Plan yalnızca (ipuçları, yapılandırma, sözlük, ana tohum)'a bağlıdır (K3).
"""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from itertools import zip_longest
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

from aegis.core.config import AndroidComponentsConfig
from aegis.core.errors import ConfigError
from aegis.core.hints import ComponentHint, DynamicHints, IntentFilterHint
from aegis.core.intents import ExtraType, ExtraValue, IntentExtra
from aegis.core.models import Action, ActionResult, ActionType, AppInfo
from aegis.core.seeds import derive_seed

SUPPORTED_KINDS = frozenset({"activity"})  # service/receiver/provider: A12.3
MAX_FILTER_CASES = 4  # bileşen başına
MAX_EXTRA_CASES = 60  # bileşen başına
MAX_BUNDLE_CHARS = 8_000  # tek başlatmada bütün extra'ların toplam uzunluğu
BASE_VALUE = "1"  # "diğerleri geçerli" vakalarında kullanılan zararsız değer
_LAUNCHER_CATEGORY = "android.intent.category.LAUNCHER"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ExtraMutation(_Strict):
    id: str
    type: ExtraType
    value: ExtraValue = None
    repeat: int = 1

    def extra(self, key: str) -> IntentExtra:
        return IntentExtra(key=key, type=self.type, value=self.value, repeat=self.repeat)

    @property
    def size(self) -> int:
        return len(self.value) * self.repeat if isinstance(self.value, str) else 8


class ExtraDictionary(_Strict):
    """`payloads/intent_extras.yaml`"""

    version: Literal[1] = 1
    keys: tuple[str, ...]
    mutations: tuple[ExtraMutation, ...]

    @field_validator("keys")
    @classmethod
    def _keys(cls, v: tuple[str, ...]) -> tuple[str, ...]:
        if not v or len(set(v)) != len(v) or not all(v):
            raise ValueError("keys boş olamaz ve benzersiz olmalı")
        return v

    @field_validator("mutations")
    @classmethod
    def _mutations(cls, v: tuple[ExtraMutation, ...]) -> tuple[ExtraMutation, ...]:
        ids = [m.id for m in v]
        if not v or len(set(ids)) != len(ids):
            raise ValueError("mutations boş olamaz ve kimlikler benzersiz olmalı")
        for mutation in v:
            mutation.extra("k")  # değer/tip uyumu yüklemede denetlenir, koşunun ortasında değil
        return v


def load_extra_dictionary(path: Path) -> ExtraDictionary:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConfigError(f"extra sözlüğü bulunamadı: {path}") from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path}: YAML ayrıştırılamadı: {exc}") from exc
    try:
        return ExtraDictionary.model_validate(data)
    except ValidationError as exc:
        details = "; ".join(f"{'.'.join(map(str, e['loc'])) or '<kök>'}: {e['msg']}" for e in exc.errors())
        raise ConfigError(f"{path}: geçersiz extra sözlüğü: {details}") from exc


@dataclass(frozen=True)
class ComponentSetup:
    """Kompozisyonun (CLI) orkestratöre verdiği yapılandırma + sözlük."""

    config: AndroidComponentsConfig
    extras: ExtraDictionary
    library_prefixes: tuple[str, ...] = ()  # bu öneklerdeki bileşenler en sona kalır


@dataclass(frozen=True)
class ComponentCase:
    component: str
    kind: str
    label: str  # ör. "empty", "filter:com.x.VIEW", "extras:string.empty:*"
    action: str | None = None
    categories: tuple[str, ...] = ()
    mime_type: str | None = None
    extras: tuple[IntentExtra, ...] = ()

    def to_action(self, settle_ms: int) -> Action:
        params: dict[str, Any] = {
            "component": self.component,
            "kind": self.kind,
            "case": self.label,
            "settle_ms": settle_ms,
        }
        if self.action:
            params["action"] = self.action
        if self.categories:
            params["categories"] = list(self.categories)
        if self.mime_type:
            params["mime_type"] = self.mime_type
        if self.extras:
            params["extras"] = [e.model_dump(mode="json", exclude_defaults=True) for e in self.extras]
        return Action(action_id="", type=ActionType.START_COMPONENT, params=params, origin="static")


def describe_input(params: dict[str, Any], limit: int = 6) -> str:
    """Kayıtlı aksiyonun girdisi, insan için tek satır (bulgu açıklaması)."""
    extras = [IntentExtra.model_validate(e) for e in params.get("extras") or ()]
    parts = []
    if params.get("action"):
        parts.append(f"aksiyon {params['action']}")
    if extras:
        shown = ", ".join(e.preview() for e in extras[:limit])
        more = f" ve {len(extras) - limit} extra daha" if len(extras) > limit else ""
        parts.append(f"extra'lar: {shown}{more}")
    return "; ".join(parts) or "extra'sız başlatma"


@dataclass
class ComponentStats:
    launched: Counter[str] = field(default_factory=Counter)  # bileşen → gerçekten başlatılan vaka
    crashed: Counter[str] = field(default_factory=Counter)
    errors: Counter[str] = field(default_factory=Counter)  # hata kodu → adet
    delivered: int = 0  # çalışan örneğe iletildi: yeni örnek açılmadı
    skipped_repeat: int = 0


class ComponentFuzzer:
    def __init__(self, setup: ComponentSetup, hints: DynamicHints, app: AppInfo, master_seed: int) -> None:
        self.setup = setup
        self.config = setup.config
        self.stats = ComponentStats()
        self.skipped: Counter[str] = Counter()  # neden → bileşen sayısı
        self._crashes: Counter[tuple[str, str]] = Counter()
        self._exhausted: set[str] = set()
        self._rng = random.Random(derive_seed(master_seed, "components"))
        self.targets = self._targets(hints.exported_components)
        self.cases = self._plan(app.launcher_entry)
        self._next = 0

    # ------------------------------------------------------------ plan
    def _targets(self, components: Sequence[ComponentHint]) -> tuple[ComponentHint, ...]:
        chosen = []
        for component in components:
            if component.kind not in self.config.include:
                self.skipped["disabled"] += 1
            elif component.kind not in SUPPORTED_KINDS:
                self.skipped[f"unsupported_{component.kind}"] += 1
            elif component.permission_protected:
                self.skipped["permission_protected"] += 1
            else:
                chosen.append(component)
        prefixes = self.setup.library_prefixes
        return tuple(sorted(chosen, key=lambda c: (c.name.startswith(prefixes), c.name)))

    def _plan(self, launcher: str | None) -> tuple[ComponentCase, ...]:
        plain = [
            ComponentCase(component=t.name, kind=t.kind, label="empty")
            for t in self.targets
            if t.name != launcher
        ]
        filtered = [case for t in self.targets for case in _filter_cases(t)]
        mutated = [self._extra_cases(t) for t in self.targets]
        interleaved = [case for group in zip_longest(*mutated) for case in group if case is not None]
        return (*plain, *filtered, *interleaved)

    def _extra_cases(self, target: ComponentHint) -> list[ComponentCase]:
        known = target.extra_keys
        keys = known or self.setup.extras.keys
        cases = []
        for mutation in self.setup.extras.mutations:
            if mutation.size * len(keys) <= MAX_BUNDLE_CHARS:
                cases.append(_case(target, mutation, "*", tuple(mutation.extra(k) for k in keys)))
            else:  # uzun değer: tek anahtara (biliniyorsa her birine, değilse tohumla seçilen birine)
                for key in known or (self._rng.choice(keys),):
                    cases.append(_case(target, mutation, key, (mutation.extra(key),)))
            if len(known) > 1:
                key = self._rng.choice(known)
                others = tuple(IntentExtra(key=k, type="string", value=BASE_VALUE) for k in known if k != key)
                cases.append(_case(target, mutation, f"{key}+valid", (mutation.extra(key), *others)))
        self._rng.shuffle(cases)
        return cases[:MAX_EXTRA_CASES]

    # ------------------------------------------------------------ koşu
    def next_case(self) -> ComponentCase | None:
        while self._next < len(self.cases):
            case = self.cases[self._next]
            self._next += 1
            if case.component not in self._exhausted:
                return case
            self.stats.skipped_repeat += 1
        return None

    def on_result(self, action: Action, result: ActionResult) -> None:
        name = str(action.params["component"])
        if result.ok:
            self.stats.launched[name] += 1
            self.stats.delivered += bool(result.achieved.get("delivered_to_existing"))
            return
        self.stats.errors[result.error_code or "UNKNOWN"] += 1
        if result.error_code in {"COMPONENT_DENIED", "COMPONENT_NOT_FOUND"}:
            self._exhausted.add(name)  # diğer vakalar da aynı nedenle başlatılamaz

    def on_crash(self, component: str, crash_key: str) -> None:
        self.stats.crashed[component] += 1
        self._crashes[(component, crash_key)] += 1
        if self._crashes[(component, crash_key)] >= self.config.max_same_crash:
            self._exhausted.add(component)

    def summary(self) -> dict[str, Any]:
        stats = self.stats
        return {
            "targets": [t.name for t in self.targets],
            "cases_planned": len(self.cases),
            "cases_run": sum(stats.launched.values()) + sum(stats.errors.values()),
            "launched": dict(sorted(stats.launched.items())),
            "crashes": dict(sorted(stats.crashed.items())),
            "errors": dict(sorted(stats.errors.items())),
            "delivered_to_existing": stats.delivered,
            "skipped_repeat": stats.skipped_repeat,
            "skipped_components": dict(sorted(self.skipped.items())),
        }


def _case(
    target: ComponentHint, mutation: ExtraMutation, where: str, extras: tuple[IntentExtra, ...]
) -> ComponentCase:
    return ComponentCase(
        component=target.name, kind=target.kind, label=f"extras:{mutation.id}:{where}", extras=extras
    )


def _filter_cases(target: ComponentHint) -> list[ComponentCase]:
    cases: list[ComponentCase] = []
    for flt in target.intent_filters:
        if flt.schemes or _LAUNCHER_CATEGORY in flt.categories:
            continue
        for action in flt.actions:
            case = ComponentCase(
                component=target.name,
                kind=target.kind,
                label=f"filter:{action}",
                action=action,
                categories=flt.categories,
                mime_type=_sample_mime(flt),
            )
            if case not in cases:
                cases.append(case)
    return cases[:MAX_FILTER_CASES]


def _sample_mime(flt: IntentFilterHint) -> str | None:
    """`image/*` → `image/png` gibi somut bir örnek; `*/*` → `text/plain`."""
    if not flt.mime_types:
        return None
    main, _, sub = flt.mime_types[0].partition("/")
    if sub not in {"", "*"}:
        return f"{main}/{sub}"
    return {
        "image": "image/png",
        "video": "video/mp4",
        "audio": "audio/mpeg",
        "application": "application/pdf",
    }.get(main, "text/plain")
