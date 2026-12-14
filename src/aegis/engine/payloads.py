"""Payload kütüphanesi — TDD-1 §8.2.

`payloads/fuzz_payloads.yaml` (ve `prompt_injection.yaml`) yüklenir, şemayla doğrulanır ve alan
tipine göre seçilir. Sabit değerli payload'lar olduğu gibi, üreteçli olanlar deterministik üretilir:
aynı `payload_id` + aynı ana tohum → bayt bayt aynı değer (replay buna dayanır). `canary`
üreteci ve `{canary}` yer tutucusu canary kayıt defterinden yeni değer çeker; canary'ler de tohumdan
türediği için (ADR 0010) sonuç yine deterministiktir.

Kural: `ui_injectable: false` payload UI fuzz'unda ASLA seçilmez (`select` bunu süzer; olay günlüğü
denetimi testi bunu doğrular).
"""

from __future__ import annotations

import random
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from importlib import resources
from itertools import zip_longest
from pathlib import Path
from typing import Any, Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from aegis.core.canary import CanaryKind
from aegis.core.errors import ConfigError
from aegis.core.hints import InputConstant
from aegis.core.seeds import derive_seed

GeneratorName = Literal["repeat", "unicode_mix", "template", "canary"]
FIELD_TYPES: tuple[str, ...] = ("free_text", "email", "password", "number", "phone", "search", "url", "chat")
_ID_RE = re.compile(r"^[a-z0-9_]+(\.[a-z0-9_]+)+$")
_PLACEHOLDER = re.compile(r"\{(canary|[A-Za-z_]+\*\d+)\}")
MAX_GENERATED = 100_000  # üretilen payload'ın en fazla uzunluğu (karakter)

# Şablon yer tutucuları: {ad*N} → karakter N kez.
TEMPLATE_CHARS: dict[str, str] = {
    "combining": "́",  # birleşen akut vurgu
    "zwj": "‍",
    "rtl": "‮",
    "zero_width": "​",
    "emoji": "\U0001f600",
    "dotless_i": "ı",
    "dotted_I": "İ",
    "a": "a",
}
# unicode_mix'in çektiği karakter havuzu: Latin, Türkçe, Arapça (RTL), CJK, emoji, birleşen işaretler.
_MIX_POOL = "aAzZ09 çÇğĞıİöÖşŞüÜمرحبا日本語中文\U0001f600\U0001f680❤́̈‍​‮"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class PayloadSpec(_Strict):
    id: str
    category: str
    value: str | None = None
    generator: GeneratorName | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    ui_injectable: bool = True
    targets: tuple[str, ...] = ("*",)
    expect_oracles: tuple[str, ...] = ()
    description: str = ""

    @model_validator(mode="after")
    def _check(self) -> Self:
        if not _ID_RE.fullmatch(self.id):
            raise ValueError(f"geçersiz kimlik {self.id!r} (ör. len.256, unicode.emoji_zwj)")
        if (self.value is None) == (self.generator is None):
            raise ValueError(f"{self.id}: value veya generator'dan tam olarak biri verilmeli")
        for target in self.targets:
            if target != "*" and target not in FIELD_TYPES:
                raise ValueError(f"{self.id}: bilinmeyen hedef alan tipi {target!r}")
        match self.generator:
            case "repeat":
                char, count = self.params.get("char"), self.params.get("count")
                if not isinstance(char, str) or not char or not isinstance(count, int) or count < 0:
                    raise ValueError(f"{self.id}: repeat için params {{char: str, count: int ≥ 0}} gerekli")
                if len(char) * count > MAX_GENERATED:
                    raise ValueError(f"{self.id}: üretilen uzunluk {MAX_GENERATED} sınırını aşıyor")
            case "unicode_mix":
                length = self.params.get("length")
                if not isinstance(length, int) or not 0 < length <= MAX_GENERATED:
                    raise ValueError(
                        f"{self.id}: unicode_mix için params {{length: 1..{MAX_GENERATED}}} gerekli"
                    )
            case "template":
                template = self.params.get("template")
                if not isinstance(template, str):
                    raise ValueError(f"{self.id}: template için params {{template: str}} gerekli")
                for braced in re.findall(r"\{[^{}]*\}", template):
                    match = _PLACEHOLDER.fullmatch(braced)
                    token = match.group(1) if match else braced[1:-1]
                    if match is None or (token != "canary" and token.split("*")[0] not in TEMPLATE_CHARS):
                        raise ValueError(f"{self.id}: bilinmeyen şablon yer tutucusu {braced}")
            case "canary":
                kind = self.params.get("kind", "free_text")
                if kind not in (
                    "password",
                    "email",
                    "phone",
                    "number",
                    "free_text",
                    "search",
                    "url",
                    "other",
                ):
                    raise ValueError(f"{self.id}: canary için geçersiz kind {kind!r}")
        return self

    @property
    def uses_canary(self) -> bool:
        if self.generator == "canary":
            return True
        return self.generator == "template" and "{canary}" in str(self.params.get("template", ""))

    def accepts(self, field_type: str) -> bool:
        return "*" in self.targets or field_type in self.targets


class PayloadFile(_Strict):
    version: Literal[1] = 1
    payloads: tuple[PayloadSpec, ...]


# canary(kind) → yeni canary; motor `CanaryRegistry.issue`'yu bağlar.
CanarySource = Callable[[CanaryKind], str]


@dataclass(frozen=True)
class Generated:
    payload_id: str
    value: str
    canary: str | None = None  # içinde canary varsa


def generate(spec: PayloadSpec, master_seed: int, canary: CanarySource | None = None) -> Generated:
    """Payload değerini üretir. Canary'siz üreteçler yalnızca (tohum, kimlik)'e bağlıdır."""
    if spec.value is not None:
        return Generated(spec.id, spec.value)
    params = spec.params
    match spec.generator:
        case "repeat":
            return Generated(spec.id, str(params["char"]) * int(params["count"]))
        case "unicode_mix":
            rng = random.Random(derive_seed(master_seed, "payload", spec.id))
            return Generated(spec.id, "".join(rng.choice(_MIX_POOL) for _ in range(int(params["length"]))))
        case "canary":
            value = _need(canary, spec.id)(params.get("kind", "free_text"))
            return Generated(spec.id, value, value)
        case "template":
            issued: list[str] = []

            def fill(match: re.Match[str]) -> str:
                token = match.group(1)
                if token == "canary":
                    value = _need(canary, spec.id)(_template_kind(spec))
                    issued.append(value)
                    return value
                name, count = token.split("*")
                return TEMPLATE_CHARS[name] * int(count)

            text = _PLACEHOLDER.sub(fill, str(params["template"]))
            return Generated(spec.id, text[:MAX_GENERATED], issued[0] if issued else None)
    raise AssertionError(spec.generator)  # pragma: no cover


def _template_kind(spec: PayloadSpec) -> CanaryKind:
    return "email" if "email" in spec.targets else "free_text"


def _need(canary: CanarySource | None, payload_id: str) -> CanarySource:
    if canary is None:
        raise ConfigError(f"{payload_id}: canary üreteci verilmedi")
    return canary


class PayloadLibrary:
    def __init__(self, payloads: Iterable[PayloadSpec]) -> None:
        self.payloads: tuple[PayloadSpec, ...] = tuple(payloads)
        ids = [p.id for p in self.payloads]
        duplicates = sorted({i for i in ids if ids.count(i) > 1})
        if duplicates:
            raise ConfigError(f"yinelenen payload kimlikleri: {', '.join(duplicates)}")
        self._by_id = {p.id: p for p in self.payloads}

    def __len__(self) -> int:
        return len(self.payloads)

    def get(self, payload_id: str) -> PayloadSpec | None:
        return self._by_id.get(payload_id)

    def ui_candidates(self, field_type: str, categories: Sequence[str]) -> list[PayloadSpec]:
        """UI'a gönderilebilecek, bu alan tipini hedefleyen payload'lar (dosyadaki sırayla)."""
        allowed = set(categories)
        return [
            p for p in self.payloads if p.ui_injectable and p.category in allowed and p.accepts(field_type)
        ]

    def select(
        self, field_type: str, categories: Sequence[str], rng: random.Random, limit: int
    ) -> list[PayloadSpec]:
        """Alan için tohumlu seçim: önce bu tipi AÇIKÇA hedefleyenler (karışık), sonra genel ("*")
        olanlar (karışık); en fazla `limit`. Canary payload'u varsa her zaman listede kalır."""
        pool = self.ui_candidates(field_type, categories)
        specific = [p for p in pool if "*" not in p.targets]
        generic = [p for p in pool if "*" in p.targets]
        rng.shuffle(specific)
        rng.shuffle(generic)
        ordered = specific + generic
        chosen = ordered[:limit]
        canaries = [p for p in ordered if p.category == "canary"]
        if canaries and not any(p.category == "canary" for p in chosen) and chosen:
            chosen[-1] = canaries[0]
        return chosen


def dictionary(constants: Iterable[InputConstant]) -> list[PayloadSpec]:
    """Uygulamanın kodundaki sabitlerden payload'lar (ADR 0034). Kaynaklar dönüşümlüdür: birinin çok sabiti
    varsa öteki sıranın sonuna kalmasın."""
    groups: dict[str, list[InputConstant]] = {}
    for constant in constants:
        groups.setdefault(constant.source, []).append(constant)
    ordered = [c for row in zip_longest(*groups.values()) for c in row if c is not None]
    return [
        PayloadSpec(
            id=f"app.{c.source}_{index:03d}",
            category="dictionary",
            value=c.value,
            targets=_dictionary_targets(c.value),
            description=c.where,
        )
        for index, c in enumerate(ordered, 1)
    ]


def _dictionary_targets(value: str) -> tuple[str, ...]:
    targets = ["free_text", "password", "search", "chat"]
    if value.isdecimal():
        targets += ["number", "phone"]
    if "@" in value:
        targets.append("email")
    if "://" in value:
        targets.append("url")
    return tuple(targets)


def _read(path: Path) -> PayloadFile:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConfigError(f"payload dosyası bulunamadı: {path}") from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path}: YAML ayrıştırılamadı: {exc}") from exc
    try:
        return PayloadFile.model_validate(data)
    except ValidationError as exc:
        details = "; ".join(f"{'.'.join(map(str, e['loc'])) or '<kök>'}: {e['msg']}" for e in exc.errors())
        raise ConfigError(f"{path}: geçersiz payload dosyası: {details}") from exc


def default_payload_dir() -> Path:
    """Pakete gömülü kopya (`aegis/_data/payloads`) > depo kökü `payloads/`."""
    packaged = Path(str(resources.files("aegis"))) / "_data" / "payloads"
    if (packaged / "fuzz_payloads.yaml").is_file():
        return packaged
    return Path(__file__).resolve().parents[3] / "payloads"


def resolve_payload_path(name: str) -> Path:
    """Göreli yol önce çalışma dizinine, yoksa varsayılan payload dizinine göre çözülür."""
    path = Path(name)
    if path.is_absolute() or path.exists():
        return path
    return default_payload_dir() / path.name


def load_library(*paths: Path) -> PayloadLibrary:
    specs: list[PayloadSpec] = []
    for path in paths:
        specs.extend(_read(path).payloads)
    return PayloadLibrary(specs)
