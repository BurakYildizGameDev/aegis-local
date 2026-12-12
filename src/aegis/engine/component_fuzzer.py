"""Bileşen ve deep link fuzz planı (COMPONENTS fazı) — TDD-2 §9.1, §9.4; ADR 0026, ADR 0027.

Statik analizin ipuçlarından (`DynamicHints.exported_components`) dışa açık, izin korumasız ekran
bileşenlerini alır ve her biri için başlatma **vakaları** üretir:

1. boş başlatma (launcher bileşeni hariç: normal başlatmayla aynı),
2. intent-filter'a uyan başlatma (aksiyon + kategoriler; şemalı filtreler deep link vakasıdır),
3. deep link (`link_targets`): geçerli adres, tip uyumsuzluğu, yönlendirme parametreleri ve diğer
   segment/sorgu mutasyonları. Hedef, bileşen adıyla değil gerçek bir bağlantı gibi adresle açılır,
4. extra mutasyonları: her mutasyon bütün anahtarlara birlikte; uzun değerler tek anahtara. Anahtarlar
   koddan biliniyorsa (`extra_keys`) ayrıca "diğerleri geçerli, biri bozuk" vakaları.

Faz bütçesi küçüktür (toplamın %10'u; vaka başına ~2,5 sn), bu yüzden sıra önemlidir: önce bütün
bileşenlerin **temel** vakaları (1, 2 ve ilk deep link tabanının geçerli, tip uyumsuz ve yönlendirmeli
adresleri), sonra kalan mutasyonlar bileşenler arasında dönüşümlü ve tohumla karıştırılmış olarak gelir.
Uygulamanın kendi bileşenleri kütüphanelerinkinden önce denenir.

Vakalar gruplanır (`start`, `link:<adres>:segment`, `link:<adres>:query`). Bir grup aynı çökmeyi
`max_same_crash` kez verirse ya da hiç başlatılamazsa kalan vakaları atlanır: yeni bilgi getirmiyorlar.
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
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from aegis.core.config import AndroidComponentsConfig
from aegis.core.errors import ConfigError
from aegis.core.hints import ComponentHint, DynamicHints, IntentFilterHint
from aegis.core.intents import ExtraType, ExtraValue, IntentExtra, padded_uri
from aegis.core.models import Action, ActionResult, ActionType, AppInfo
from aegis.core.seeds import derive_seed
from aegis.engine.link_targets import BROWSABLE, LinkBase, expand_redirect, link_bases

SUPPORTED_KINDS = frozenset({"activity"})  # service/receiver/provider: A12.3
MAX_FILTER_CASES = 4  # bileşen başına
MAX_EXTRA_CASES = 60  # bileşen başına
MAX_LINK_BASES = 4  # bileşen başına deep link tabanı (şema × host × yol)
MAX_BUNDLE_CHARS = 8_000  # tek başlatmada bütün extra'ların toplam uzunluğu
BASE_VALUE = "1"  # "diğerleri geçerli" vakalarında kullanılan zararsız değer
_LAUNCHER_CATEGORY = "android.intent.category.LAUNCHER"
# Aynı gruptaki diğer vakaların da aynı nedenle açılamayacağını gösteren sonuçlar.
_HOPELESS = frozenset({"COMPONENT_DENIED", "COMPONENT_NOT_FOUND", "DEEP_LINK_UNRESOLVED", "NO_HANDLER"})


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


class LinkMutation(_Strict):
    id: str
    value: str = ""
    pad: int = 0  # sona eklenen dolgu karakteri (uzun adres)


class LinkDictionary(_Strict):
    segments: tuple[LinkMutation, ...] = Field(min_length=1)  # ilki temel vakadır (tip uyumsuzluğu)
    queries: tuple[LinkMutation, ...] = ()

    @field_validator("segments", "queries")
    @classmethod
    def _valid(cls, v: tuple[LinkMutation, ...]) -> tuple[LinkMutation, ...]:
        if len({m.id for m in v}) != len(v):
            raise ValueError("deep link mutasyon kimlikleri benzersiz olmalı")
        for mutation in v:
            padded_uri(expand_redirect(mutation.value)[0], mutation.pad)
        return v


class ExtraDictionary(_Strict):
    """`payloads/intent_extras.yaml`"""

    version: Literal[1] = 1
    keys: tuple[str, ...]
    mutations: tuple[ExtraMutation, ...]
    links: LinkDictionary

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
    group: str = "start"
    uri: str | None = None  # verilirse deep link vakası
    pad: int = 0
    redirect_host: str | None = None

    def to_action(self, settle_ms: int) -> Action:
        params: dict[str, Any] = {
            "component": self.component,
            "kind": self.kind,
            "case": self.label,
            "group": self.group,
            "settle_ms": settle_ms,
        }
        if self.pad:
            params["pad"] = self.pad
        if self.redirect_host:
            params["redirect_host"] = self.redirect_host
        if self.action:
            params["action"] = self.action
        if self.categories:
            params["categories"] = list(self.categories)
        if self.mime_type:
            params["mime_type"] = self.mime_type
        if self.extras:
            params["extras"] = [e.model_dump(mode="json", exclude_defaults=True) for e in self.extras]
        if self.uri is not None:
            return Action(
                action_id="",
                type=ActionType.OPEN_DEEP_LINK,
                payload=self.uri,
                params=params,
                origin="static",
            )
        return Action(action_id="", type=ActionType.START_COMPONENT, params=params, origin="static")


def component_context(action: Action) -> dict[str, Any]:
    """Olaylara yazılan bağlam: çökmeyi/yönlendirmeyi hangi vaka tetikledi."""
    params = action.params
    link = action.type is ActionType.OPEN_DEEP_LINK
    out: dict[str, Any] = {
        "name": str(params.get("component")),
        "kind": "deep_link" if link else str(params.get("kind")),
        "case": str(params.get("case")),
        "group": str(params.get("group")),
        "input": describe_input(action),
        "action_id": action.action_id,
    }
    if link:
        out["browsable"] = BROWSABLE in (params.get("categories") or ())
    if params.get("redirect_host"):
        out["redirect_host"] = params["redirect_host"]
    return out


def describe_input(action: Action, limit: int = 6) -> str:
    """Kayıtlı aksiyonun girdisi, insan için tek satır (bulgu açıklaması)."""
    params = action.params
    if action.type is ActionType.OPEN_DEEP_LINK:
        pad = int(params.get("pad") or 0)
        return f"`{action.payload}`" + (f" + {pad} karakter dolgu" if pad else "")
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
        self._crashes: Counter[tuple[str, str, str]] = Counter()
        self._exhausted: set[tuple[str, str]] = set()  # (bileşen, grup)
        self._rng = random.Random(derive_seed(master_seed, "components"))
        self._startable: set[str] = set()  # adıyla doğrudan başlatılacaklar (deep link ayrı seçenektir)
        self.targets = self._targets(hints.exported_components)
        self.cases = self._plan(app.launcher_entry)
        self._next = 0

    # ------------------------------------------------------------ plan
    def _targets(self, components: Sequence[ComponentHint]) -> tuple[ComponentHint, ...]:
        chosen = []
        for component in components:
            included = component.kind in self.config.include
            linked = component.kind == "activity" and bool(self._bases(component))
            if not included and not linked:
                self.skipped["disabled"] += 1
            elif component.kind not in SUPPORTED_KINDS:
                self.skipped[f"unsupported_{component.kind}"] += 1
            elif component.permission_protected:
                self.skipped["permission_protected"] += 1
            else:
                chosen.append(component)
                if included:
                    self._startable.add(component.name)
        return tuple(sorted(chosen, key=lambda c: (self._is_library(c), c.name)))

    def _is_library(self, component: ComponentHint) -> bool:
        return component.name.startswith(self.setup.library_prefixes)

    def _bases(self, component: ComponentHint) -> list[LinkBase]:
        if not self.config.deep_links:
            return []
        found: list[LinkBase] = []
        for flt in component.intent_filters:
            found += [b for b in link_bases(flt, MAX_LINK_BASES, _sample_mime(flt)) if b not in found]
        return found[:MAX_LINK_BASES]

    def _plan(self, launcher: str | None) -> tuple[ComponentCase, ...]:
        basic: list[ComponentCase] = []
        mutated: list[list[ComponentCase]] = []
        links = {t.name: self._link_cases(t) for t in self.targets}
        for library in (False, True):
            group = [t for t in self.targets if self._is_library(t) is library]
            startable = [t for t in group if t.name in self._startable]
            basic += [
                ComponentCase(component=t.name, kind=t.kind, label="empty")
                for t in startable
                if t.name != launcher
            ]
            basic += [case for t in startable for case in _filter_cases(t)]
            basic += [case for t in group for case in links[t.name][0]]
        for target in self.targets:
            rest = list(links[target.name][1])
            if target.name in self._startable:
                rest += self._extra_cases(target)
            self._rng.shuffle(rest)
            mutated.append(rest)
        interleaved = [case for row in zip_longest(*mutated) for case in row if case is not None]
        return (*basic, *interleaved)

    def _link_cases(self, target: ComponentHint) -> tuple[list[ComponentCase], list[ComponentCase]]:
        """(temel vakalar, kalanlar). Yalnızca ilk tabanın vakaları temeldir; diğerleri bütçe kalırsa."""
        links = self.setup.extras.links
        basic: list[ComponentCase] = []
        rest: list[ComponentCase] = []
        for index, base in enumerate(self._bases(target)):
            first = basic if index == 0 else rest
            group = f"link:{base.valid}"
            first.append(_link(target, base, "valid", base.valid, group))
            for position, mutation in enumerate(links.segments):
                uri = f"{base.parent}/{mutation.value}"
                case = _link(target, base, mutation.id, uri, f"{group}:segment", mutation.pad)
                (first if position == 0 else rest).append(case)
            for mutation in links.queries:
                query, host = expand_redirect(mutation.value)
                uri = f"{base.valid}?{query}"
                case = _link(target, base, mutation.id, uri, f"{group}:query", mutation.pad, host)
                (first if host else rest).append(case)
        return basic, rest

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
        self._rng.shuffle(cases)  # sınır aşılırsa kesilenler hep aynı mutasyonlar olmasın
        return cases[:MAX_EXTRA_CASES]

    # ------------------------------------------------------------ koşu
    def next_case(self) -> ComponentCase | None:
        while self._next < len(self.cases):
            case = self.cases[self._next]
            self._next += 1
            if not self._is_exhausted(case):
                return case
            self.stats.skipped_repeat += 1
        return None

    def _is_exhausted(self, case: ComponentCase) -> bool:
        """Grubun kendisi ya da üst grubu tükendi mi (geçerli adres açılmıyorsa türevleri de açılmaz)?"""
        parent = case.group.removesuffix(":segment").removesuffix(":query")
        return any((case.component, group) in self._exhausted for group in (case.group, parent))

    def on_result(self, action: Action, result: ActionResult) -> None:
        name = str(action.params["component"])
        if result.ok:
            self.stats.launched[name] += 1
            self.stats.delivered += bool(result.achieved.get("delivered_to_existing"))
            return
        self.stats.errors[result.error_code or "UNKNOWN"] += 1
        if result.error_code in _HOPELESS:
            self._exhausted.add((name, str(action.params["group"])))

    def on_crash(self, component: str, group: str, crash_key: str) -> None:
        self.stats.crashed[component] += 1
        self._crashes[(component, group, crash_key)] += 1
        if self._crashes[(component, group, crash_key)] >= self.config.max_same_crash:
            self._exhausted.add((component, group))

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


def _link(
    target: ComponentHint,
    base: LinkBase,
    mutation: str,
    uri: str,
    group: str,
    pad: int = 0,
    redirect_host: str | None = None,
) -> ComponentCase:
    return ComponentCase(
        component=target.name,
        kind=target.kind,
        label=f"link:{mutation}",
        categories=(BROWSABLE,) if base.browsable else (),
        mime_type=base.mime_type,
        group=group,
        uri=uri,
        pad=pad,
        redirect_host=redirect_host,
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
