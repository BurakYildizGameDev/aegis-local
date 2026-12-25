"""Ağ kaosu: kurallar, kural seçimi ve yanıtın bozulması — TDD-1 §14.3, ADR 0033.

mitmproxy'den bağımsızdır; `addon_chaos` yalnızca kararı akışa uygular.

Seçim uç nokta başınadır (yöntem + host + yol şablonu) ve tohumludur: kararlar başka uç noktaların
trafiğine, yani isteklerin geliş sırasına bağlı değildir. Bir uç noktanın denemeleri (kural, JSON kurallarında
kural + alan) ağırlıklı ve tohumlu bir sırayla birer kez yapılır; içerik taşıyan alanlar (liste, nesne) tek
değerlilerden önce, iç içe alanlar en sonda gelir. Bağımsız zar
atılsaydı kısa kaos fazında aynı kural yinelenir, zorunlu alanın silinmesi gibi asıl ilginç durumlar
denenmeden kalırdı.
"""

from __future__ import annotations

import copy
import json
import random
from collections.abc import Iterator
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Annotated, Any, Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from aegis.core.errors import ConfigError
from aegis.core.network import ChaosPin
from aegis.core.seeds import derive_seed

MAX_DEPTH = 3  # bozulacak alanın en fazla derinliği
MAX_INFLATED_BYTES = 10 * 1024 * 1024
# Akışın üst verisindeki anahtar. flows.mitm'e de yazılır: çevrimdışı oynatma özgün yanıtı buradan alır.
CHAOS_KEY = "aegis_chaos"
FieldPath = tuple[str, ...]  # ("items", "[]", "title"): listenin bütün öğelerindeki `title`


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class DelayEffect(_Strict):
    type: Literal["delay"]
    ms: int = Field(gt=0, le=120_000)


class StatusEffect(_Strict):
    type: Literal["status"]
    code: int = Field(ge=400, le=599)
    body: str = ""
    headers: dict[str, str] = Field(default_factory=dict)


class JsonMutationEffect(_Strict):
    type: Literal["json_mutation"]
    op: Literal["drop_random_field", "flip_type", "null_field"]


class TruncateEffect(_Strict):
    type: Literal["truncate_body"]
    keep_ratio: float = Field(gt=0, lt=1)


class ReplaceEffect(_Strict):
    type: Literal["replace_body"]
    body: str


class KillEffect(_Strict):
    type: Literal["kill_connection"]


class InflateEffect(_Strict):
    type: Literal["inflate_json_array"]
    factor: int = Field(gt=1, le=100_000)


Effect = Annotated[
    DelayEffect
    | StatusEffect
    | JsonMutationEffect
    | TruncateEffect
    | ReplaceEffect
    | KillEffect
    | InflateEffect,
    Field(discriminator="type"),
]


class ChaosMatch(_Strict):
    host: str = "*"
    method: str = "*"
    path: str = "*"
    content_type: str = "*"
    probability: float = Field(gt=0, le=1)

    def accepts(self, target: Target) -> bool:
        return (
            fnmatchcase(target.host, self.host.lower())
            and fnmatchcase(target.method, self.method.upper())
            and fnmatchcase(target.path, self.path)
            and fnmatchcase(target.content_type, self.content_type.lower())
        )


class ChaosRule(_Strict):
    id: str = Field(pattern=r"^[a-z0-9_]+(\.[a-z0-9_]+)+$")
    match: ChaosMatch
    effect: Effect


class ChaosRules(_Strict):
    version: Literal[1]
    rules: tuple[ChaosRule, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique(self) -> Self:
        ids = [rule.id for rule in self.rules]
        if repeated := sorted({i for i in ids if ids.count(i) > 1}):
            raise ValueError(f"yinelenen kural kimliği: {', '.join(repeated)}")
        return self


def load_chaos_rules(path: Path) -> ChaosRules:
    try:
        return ChaosRules.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"kaos kuralları okunamadı ({path}): {exc}") from exc
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(part) for part in e['loc']) or 'dosya'}: {e['msg']}" for e in exc.errors()[:5]
        )
        raise ConfigError(f"geçersiz kaos kuralları ({path}): {problems}") from exc


@dataclass(frozen=True)
class Target:
    """Bozulabilecek bir yanıt. `path` sorgusuz yol, `template` uç noktanın şablonu (`/notes/{id}`)."""

    method: str
    host: str
    path: str
    template: str
    content_type: str = ""  # parametresiz, küçük harf
    body: bytes = b""


@dataclass(frozen=True)
class Disruption:
    """Uygulanacak etki. `body` None ise gövde değişmez."""

    rule_id: str
    effect: Effect
    detail: str  # insan için: ne yapıldı
    body: bytes | None = None
    field: str | None = None  # bozulan JSON alanı


@dataclass(frozen=True)
class _Case:
    """Tek deneme. `path` yalnızca `json_mutation` kurallarında: bozulacak alan."""

    rule: ChaosRule
    path: FieldPath | None = None


@dataclass
class _Queue:
    rng: random.Random
    cases: list[_Case] = field(default_factory=list)
    started: bool = False


class ChaosEngine:
    def __init__(self, rules: ChaosRules, seed: int, pin: ChaosPin | None = None) -> None:
        self.pin = pin
        self.rules = rules.rules
        self.seed = seed
        self._queues: dict[tuple[str, str, str], _Queue] = {}

    def decide(self, target: Target) -> Disruption | None:
        """Bu yanıt bozulacak mı, nasıl? Uygulanamayan deneme (ör. listesi olmayan JSON'u büyütme) atlanır.

        Uç noktanın ilk isteği zar atılmadan başarısız olur: kısa fazda bir uç noktaya 1–3 istek gidiyor, en
        sık yaşanan durum çoğu koşuda hiç denenmiyordu (X13). Sunucu hatası, kopan bağlantıdan önce gelir:
        HTTP istemcileri kopan GET'i kendiliğinden yineler ve uygulama hatayı hiç görmez."""
        if self.pin is not None:
            return self._pinned(self.pin, target)
        matching = [rule for rule in self.rules if rule.match.accepts(target)]
        if not matching:
            return None
        key = (target.method, target.host, target.template)
        queue = self._queues.get(key)
        if queue is None:
            queue = _Queue(random.Random(derive_seed(self.seed, "chaos", *key)))
            self._queues[key] = queue
        document = _json(target.body)
        if not queue.started:
            queue.started = True
            queue.cases = _order(matching, document, queue.rng)
            failure = min(filter(_is_failure, queue.cases), key=_is_silent, default=None)
            if failure is not None and (disruption := _apply(failure, target, document)) is not None:
                queue.cases.remove(failure)
                return disruption
        if queue.rng.random() >= sum(rule.match.probability for rule in matching):
            return None
        allowed = {rule.id for rule in matching}
        for attempt in range(2):  # ikinci tur: denemeler tükendiyse baştan
            for case in [c for c in queue.cases if c.rule.id in allowed]:
                disruption = _apply(case, target, document)
                if disruption is not None:
                    queue.cases.remove(case)
                    return disruption
            if attempt == 0:
                queue.cases = _order(matching, document, queue.rng)
        return None

    def _pinned(self, pin: ChaosPin, target: Target) -> Disruption | None:
        if (target.method, target.host, target.template) != (pin.method, pin.host, pin.path_template):
            return None
        rule = next((r for r in self.rules if r.id == pin.rule_id), None)
        if rule is None:
            return None
        document = _json(target.body)
        path = next((p for p in field_paths(document) if format_path(p) == pin.field), None)
        return _apply(_Case(rule, path), target, document)


def _is_failure(case: _Case) -> bool:
    effect = case.rule.effect
    return isinstance(effect, KillEffect) or (isinstance(effect, StatusEffect) and effect.code >= 500)


def _is_silent(case: _Case) -> bool:
    """HTTP istemcisinin uygulamaya bildirmeden yineleyebileceği başarısızlık."""
    return isinstance(case.rule.effect, KillEffect)


def _order(rules: list[ChaosRule], document: Any, rng: random.Random) -> list[_Case]:
    """Ağırlıklı, yinelemesiz sıra (Efraimidis–Spirakis): olasılığı yüksek kural genellikle önce gelir."""
    first: list[_Case] = []
    nested: list[_Case] = []
    paths = list(dict.fromkeys(field_paths(document)))
    top = min((len(p) for p in paths), default=0)
    for rule in rules:
        if isinstance(rule.effect, JsonMutationEffect):
            for path in paths:
                (first if len(path) == top else nested).append(_Case(rule, path))
        else:
            first.append(_Case(rule))
    filled = {
        path for path in paths if any(_holds_content(p.get(path[-1])) for p in _parents(document, path[:-1]))
    }
    return _content_first(_weighted(first, rng), filled) + _weighted(nested, rng)


def _holds_content(value: Any) -> bool:
    return isinstance(value, dict | list) and bool(value)


def _content_first(cases: list[_Case], filled: set[FieldPath]) -> list[_Case]:
    """Alan bozan denemelerin yerleri değişmez, o yerlere önce liste ve nesne taşıyan alanlar konur.

    Uygulamanın asıl okuduğu içerik oradadır. Ölçüldü (T12, tohum 85 ve 92): kısa fazın 4–6 isteği
    `total` gibi tek değerli alanlara gidiyor, `items` 7. isteğe kalıyordu."""
    fields = iter(sorted((c for c in cases if c.path is not None), key=lambda c: c.path not in filled))
    return [case if case.path is None else next(fields) for case in cases]


def _weighted(cases: list[_Case], rng: random.Random) -> list[_Case]:
    scored = [(rng.random() ** (1 / case.rule.match.probability), i) for i, case in enumerate(cases)]
    return [cases[i] for _, i in sorted(scored, reverse=True)]


def _apply(case: _Case, target: Target, document: Any) -> Disruption | None:
    rule, effect, body = case.rule, case.rule.effect, target.body
    if isinstance(effect, DelayEffect):
        return Disruption(rule.id, effect, f"yanıt {effect.ms} ms geciktirildi")
    if isinstance(effect, KillEffect):
        return Disruption(rule.id, effect, "bağlantı yanıt gelmeden koparıldı")
    if isinstance(effect, StatusEffect):
        replaced = effect.body.encode("utf-8")
        return Disruption(rule.id, effect, f"yanıt {effect.code} ile değiştirildi", replaced)
    if isinstance(effect, ReplaceEffect):
        replaced = effect.body.encode("utf-8")
        if replaced == body:
            return None
        detail = "gövde bozuk içerikle değiştirildi" if replaced else "gövde boşaltıldı"
        return Disruption(rule.id, effect, detail, replaced)
    if isinstance(effect, TruncateEffect):
        kept = body[: int(len(body) * effect.keep_ratio)]
        if len(kept) == len(body):
            return None
        return Disruption(rule.id, effect, f"gövde {len(body)} bayttan {len(kept)} bayta kesildi", kept)
    if document is None:
        return None
    if isinstance(effect, InflateEffect):
        return _inflate(rule.id, effect, document, len(body))
    if case.path is None:
        return None
    changed = copy.deepcopy(document)
    change = _change(changed, case.path, effect.op)
    if change is None:
        return None
    return Disruption(rule.id, effect, change, _dump(changed), format_path(case.path))


# ---------------------------------------------------------------- JSON
def field_paths(document: Any, depth: int = MAX_DEPTH) -> Iterator[FieldPath]:
    """Nesne alanlarının yolları. Listede ilk öğenin yapısı esas alınır."""
    if depth <= 0:
        return
    if isinstance(document, list):
        if document:
            for path in field_paths(document[0], depth):
                yield ("[]", *path)
    elif isinstance(document, dict):
        for key, value in document.items():
            yield (str(key),)
            for path in field_paths(value, depth - 1):
                yield (str(key), *path)


def format_path(path: FieldPath) -> str:
    return ".".join(path).replace(".[]", "[]")


def _change(document: Any, path: FieldPath, op: str) -> str | None:
    """Alanı yerinde değiştirir; yapılanı anlatan metin ya da None (değişiklik yok)."""
    name = format_path(path)
    detail: str | None = None
    for parent in _parents(document, path[:-1]):
        key = path[-1]
        if key not in parent:
            continue
        value = parent[key]
        if op == "drop_random_field":
            del parent[key]
            detail = f"`{name}` alanı silindi"
        elif op == "null_field":
            if value is None:
                continue
            parent[key] = None
            detail = f"`{name}` alanı null yapıldı"
        else:
            flipped = _flip(value)
            if flipped is _SAME:
                continue
            parent[key] = flipped
            detail = detail or f"`{name}` alanının tipi değişti ({_kind(value)} → {_kind(flipped)})"
    return detail


def _parents(node: Any, path: FieldPath) -> Iterator[dict[str, Any]]:
    if not path:
        if isinstance(node, dict):
            yield node
    elif path[0] == "[]":
        for item in node if isinstance(node, list) else ():
            yield from _parents(item, path[1:])
    elif isinstance(node, dict) and path[0] in node:
        yield from _parents(node[path[0]], path[1:])


_SAME = object()


def _flip(value: Any) -> Any:
    if isinstance(value, bool):
        return "evet" if value else "hayır"
    if isinstance(value, int | float):
        return "sayı değil"
    if isinstance(value, str):
        return {}
    if isinstance(value, dict):
        return None
    if isinstance(value, list):
        return {}
    return _SAME


def _kind(value: Any) -> str:
    if value is None:
        return "null"
    names: tuple[tuple[type | tuple[type, ...], str], ...] = (
        (bool, "mantıksal"),
        ((int, float), "sayı"),
        (str, "metin"),
        (dict, "nesne"),
        (list, "liste"),
    )
    return next(name for kind, name in names if isinstance(value, kind))


def _inflate(rule_id: str, effect: InflateEffect, document: Any, size: int) -> Disruption | None:
    changed = copy.deepcopy(document)
    found = max(_lists(changed), key=lambda item: len(item[1]), default=None)
    if found is None:
        return None
    path, items = found
    before = len(items)
    factor = min(effect.factor, max(1, MAX_INFLATED_BYTES // max(size, 1)))
    if factor < 2:
        return None
    items *= factor
    name = f"`{format_path(path)}` listesi" if path else "liste"
    return Disruption(rule_id, effect, f"{name} {before} öğeden {len(items)} öğeye büyütüldü", _dump(changed))


def _lists(node: Any, path: FieldPath = (), depth: int = MAX_DEPTH) -> Iterator[tuple[FieldPath, list[Any]]]:
    if isinstance(node, list):
        if node:
            yield path, node
    elif isinstance(node, dict) and depth > 0:
        for key, value in node.items():
            yield from _lists(value, (*path, str(key)), depth - 1)


def _json(body: bytes) -> Any | None:
    try:
        document = json.loads(body)
    except ValueError:
        return None
    return document if isinstance(document, dict | list) else None


def _dump(document: Any) -> bytes:
    return json.dumps(document, ensure_ascii=False).encode("utf-8")
