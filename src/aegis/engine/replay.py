"""Replay — TDD-1 §17.1, TDD-2 §6 (tekrarlanabilirlik sınırı), ADR 0024.

Bir koşunun `events.jsonl`'ından yeniden oynatılabilir bir betik çıkarır. Orkestratör betiği `REPLAY`
fazında, uygulamayı aynı başlangıç durumuna getirdikten (sıfırlama + setup flow'lar) sonra çalıştırır.

- Alınan aksiyonlar: `origin ∈ {explorer, fuzzer, stress, chaos, static, llm}`. Setup flow aksiyonları
  alınmaz: flow'lar sıfırlama/başlatma tetikleriyle kendiliğinden yeniden çalışır (sırlar maskelidir).
  Kurtarma aksiyonları da alınmaz; replay sırasında gerekirse kurtarma yeniden tetiklenir. Tek ayrık durum
  hedef uygulamanın içindeki geri tuşudur: replay takılmayı ölçmez, geri tuşu atlanırsa ekranda kalır. Bu
  adım yalnız kayıttaki ekran hâlâ açıksa oynatılır (ADR 0103).
- Zincir: `--until F-xxxx` verilirse bulgunun İLK görüldüğü andaki repro zinciri (son başlatmadan beri);
  `since_wipe=True` ile uygulama verisinin son silinmesinden beri olanlar (ADR 0103: hata, önceki bir
  başlatmada kaydedilen ayara ya da dosyaya bağlı olabilir); `full=True` ile koşu başından bulgu anına kadar
  her şey. `--until` yoksa koşunun tamamı.
- Aracın uygulamayı yeniden başlattığı yerler adımlarda durur (`relaunch`): sonraki aksiyonlar açılış
  ekranından kaydedildi.
- Olay günlüğünde kısaltılmış uzun payload'lar `payload_id` + ana tohumdan yeniden üretilir; içlerindeki
  canary kayıttaki değerle doldurulur. Canary'ler aynı değerleriyle izlemeye alınır (`adopt`), böylece
  gizlilik oracle'ları replay'de de aynı sızıntıyı tanır.
- Her adımda kayıttaki `screen_hash_before` ile şimdiki ekran karşılaştırılır: `strict` sapmada durur,
  `tolerant` locator ile devam eder ve sapmayı kaydeder.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import StrEnum
from itertools import pairwise
from pathlib import Path
from typing import Any, cast

from aegis.core.canary import CanaryKind, CanaryOrigin
from aegis.core.errors import ConfigError
from aegis.core.events import EventReader
from aegis.core.models import Action, ActionType, ResetLevel
from aegis.core.network import ChaosPin
from aegis.core.redaction import TOKEN_RE
from aegis.engine.payloads import PayloadLibrary, generate

REPLAY_ORIGINS = frozenset({"explorer", "fuzzer", "stress", "chaos", "static", "llm"})
_CANARY_KINDS = frozenset({"password", "email", "phone", "number", "free_text", "search", "url", "other"})
# `recovery` olayının adımı: uygulama yeniden başlatıldı / verisi silindi.
_RELAUNCH_STEPS = frozenset({"launch", ResetLevel.RESTART.value})
_WIPE_STEPS = frozenset({ResetLevel.CLEAR_DATA.value, ResetLevel.REINSTALL.value, ResetLevel.SNAPSHOT.value})
_COMPACT_KEYS = ("payload_len", "payload_truncated")


class ReplayMode(StrEnum):
    STRICT = "strict"  # ilk ekran sapmasında dur
    TOLERANT = "tolerant"  # locator ile devam et, sapmayı kaydet


@dataclass(frozen=True)
class ReplayStep:
    action: Action  # kayıttaki aksiyon (payload geri yüklenmiş); kimliği özgün koşudaki kimlik
    expect_target: bool = True  # özgün aksiyon hedef uygulama öndeyken mi yapıldı (süreç ölümü: hayır)
    # Özgün koşuda bu aksiyondan hemen sonra (araya kurtarma/flow girmeden) gelen aksiyonun öncesi ekranı:
    # aksiyonun kayıtlı etkisi. Minimizasyon adaylarının gezinme grafiği buradan kurulur.
    screen_after: str | None = None
    relaunch: bool = False  # özgün koşuda bu aksiyondan hemen önce uygulama yeniden başlatıldı
    same_screen_only: bool = False  # kurtarmanın geri tuşu: yalnız kayıttaki ekran açıksa oynatılır


@dataclass(frozen=True)
class ReplayTarget:
    finding_id: str
    fingerprint: str
    rule_id: str
    title: str


@dataclass(frozen=True)
class AdoptedCanary:
    value: str
    kind: CanaryKind
    origin: CanaryOrigin
    payload_id: str | None = None


@dataclass(frozen=True)
class ReplayScript:
    source: Path  # özgün koşu dizini
    master_seed: int
    steps: tuple[ReplayStep, ...]
    target: ReplayTarget | None = None
    canaries: tuple[AdoptedCanary, ...] = ()
    skipped: tuple[str, ...] = ()  # geri üretilemeyen (ör. maskeli) aksiyonların özgün kimlikleri
    app: dict[str, Any] = field(default_factory=dict)  # özgün koşunun `launch` fazındaki uygulama bilgisi
    chaos: ChaosPin | None = None  # bulguya bozuk bir yanıt yol açtıysa: aynı yanıt yine öyle bozulur
    relaunch_at_end: bool = False  # bulgu uygulama açılırken görüldü: adımlardan sonra yeniden başlatılır

    @property
    def action_ids(self) -> tuple[str, ...]:
        return tuple(s.action.action_id for s in self.steps)

    def subset(self, action_ids: tuple[str, ...] | list[str]) -> ReplayScript:
        """Yalnızca verilen özgün kimliklerdeki adımlar (sıra korunur) — minimizasyon için."""
        keep = set(action_ids)
        steps: list[ReplayStep] = []
        relaunch = False
        for step in self.steps:
            relaunch = relaunch or step.relaunch
            if step.action.action_id in keep:
                # Atılan adımın yeniden başlatması sonrakine geçer; ilk adımda uygulama zaten yeni açıktır.
                steps.append(replace(step, relaunch=relaunch and bool(steps)))
                relaunch = False
        return replace(self, steps=tuple(steps))


@dataclass(frozen=True)
class ReplayPlan:
    """Orkestratörün `REPLAY` fazı için betik + seçenekler."""

    script: ReplayScript
    mode: ReplayMode = ReplayMode.TOLERANT
    reset: ResetLevel | None = ResetLevel.CLEAR_DATA  # None → yalnızca başlat (mevcut veriyle)
    stop_on_reproduce: bool = True
    grace_s: float = 5.0  # son adımdan sonra gecikmeli çökme/ANR için bekleme
    run_id: str | None = None  # özgün koşunun kimliği (run_started.replay_of)


def load_script(
    run_dir: Path,
    until: str | None = None,
    *,
    full: bool = False,
    since_wipe: bool = False,
    payloads: PayloadLibrary | None = None,
) -> ReplayScript:
    """Koşu dizininden betiği çıkarır. `until` bilinmeyen bir bulguysa `ConfigError`."""
    events_path = run_dir / "events.jsonl"
    if not events_path.is_file():
        raise ConfigError(f"{run_dir}: events.jsonl yok (koşu dizini değil mi?)")
    master_seed: int | None = None
    app: dict[str, Any] = {}
    is_target: dict[str, bool] = {}
    actions: list[tuple[Action, bool]] = []  # (aksiyon, önce hedef uygulama mı)
    target: ReplayTarget | None = None
    chain: tuple[str, ...] | None = None
    last_screen: str | None = None
    disrupted: dict[int, dict[str, Any]] = {}  # olay sırası → o olaya yol açan bozuk yanıt
    pin: ChaosPin | None = None
    relaunched: set[int] = set()  # bu sıradaki aksiyondan önce uygulama yeniden başlatıldı
    wiped = 0  # uygulama verisinin son silinmesinden sonraki ilk aksiyonun sırası
    at_launch = False
    for event in EventReader(events_path).iter():
        data = event.data
        if data.get("chaos"):
            disrupted[event.seq] = data["chaos"][0]
        if event.kind == "run_started":
            master_seed = int(data["master_seed"])
        elif (
            event.kind == "phase_changed" and data.get("to") == "launch" and isinstance(data.get("app"), dict)
        ):
            app = dict(data["app"])
        elif event.kind == "screen_observed":
            last_screen = str(data["screen_hash"])
            is_target[last_screen] = bool(data.get("is_target_app", True))
        elif event.kind == "action_planned":
            action = Action.model_validate(data["action"])
            before = action.screen_hash_before or last_screen
            actions.append((action, is_target.get(before or "", True)))
        elif event.kind == "recovery" and data.get("step") in _RELAUNCH_STEPS:
            relaunched.add(len(actions))
        elif event.kind == "recovery" and data.get("step") in _WIPE_STEPS:
            wiped = len(actions)
        elif event.kind == "finding" and until is not None and target is None and data.get("new"):
            finding = data.get("finding") or {}
            if finding.get("finding_id") == until:
                target = ReplayTarget(
                    finding_id=until,
                    fingerprint=str(finding["fingerprint"]),
                    rule_id=str(finding["rule_id"]),
                    title=str(finding.get("title", "")),
                )
                cause = disrupted.get(int(finding.get("first_seen_seq") or 0))
                if cause is not None:
                    pin = ChaosPin(**{name: cause[name] for name in ChaosPin.model_fields})
                repro = finding.get("repro") or {}
                recorded = tuple(repro.get("action_ids") or ())
                if finding.get("repro") is None and not full:
                    raise ConfigError(
                        f"{until} ({target.rule_id}) adım adım yinelenemez: bulgu tek bir adıma bağlı değil. "
                        "Kanıtı raporda; koşunun tamamını oynatmak için --full verin"
                    )
                done = tuple(a.action_id for a, _ in actions)
                at_launch = finding.get("repro") is not None and not recorded
                if full:
                    chain = done
                elif since_wipe and finding.get("repro") is not None:
                    chain = done[wiped:]
                else:
                    chain = recorded
    if master_seed is None:
        raise ConfigError(f"{events_path}: run_started olayı yok")
    if until is not None and target is None:
        raise ConfigError(f"{run_dir}: {until} bulgusu olaylarda yok (statik bulgular replay edilemez)")
    wanted = set(chain) if chain is not None else None
    steps: list[ReplayStep] = []
    skipped: list[str] = []
    canaries: dict[str, AdoptedCanary] = {}
    after: dict[str, str] = {}
    for (prev, _), (nxt, _) in pairwise(actions):
        if nxt.screen_hash_before is not None:
            after[prev.action_id] = nxt.screen_hash_before
    relaunch = False
    for index, (action, before_target) in enumerate(actions):
        relaunch = bool(steps) and (relaunch or index in relaunched)
        back = action.origin == "recovery" and action.type is ActionType.BACK and before_target
        if not (back or action.origin in REPLAY_ORIGINS) or (
            wanted is not None and action.action_id not in wanted
        ):
            continue
        restored = _restore_payload(action, master_seed, payloads)
        if restored is None:
            skipped.append(action.action_id)
            continue
        steps.append(
            ReplayStep(
                action=restored,
                expect_target=before_target,
                screen_after=after.get(action.action_id),
                relaunch=relaunch,
                same_screen_only=back,
            )
        )
        relaunch = False
        adopted = _canary_of(restored)
        if adopted is not None:
            canaries.setdefault(adopted.value, adopted)
    return ReplayScript(
        source=run_dir,
        master_seed=master_seed,
        steps=tuple(steps),
        target=target,
        canaries=tuple(canaries.values()),
        skipped=tuple(skipped),
        app=app,
        chaos=pin,
        relaunch_at_end=at_launch,
    )


def _restore_payload(action: Action, master_seed: int, payloads: PayloadLibrary | None) -> Action | None:
    """Kısaltılmış payload'ı yeniden üretir; maskeli (sır) payload geri üretilemez → None."""
    params = {k: v for k, v in action.params.items() if k not in _COMPACT_KEYS}
    payload = action.payload
    if action.params.get("payload_truncated"):
        spec = payloads.get(action.payload_id) if payloads is not None and action.payload_id else None
        if spec is None:
            return None
        recorded = action.params.get("canary")

        def canary_source(kind: CanaryKind) -> str:
            if not isinstance(recorded, str):
                raise ConfigError(f"{action.action_id}: payload canary'si kayıtta yok")
            return recorded

        payload = generate(spec, master_seed, canary_source).value
        length = action.params.get("payload_len")
        if isinstance(length, int) and len(payload) != length:
            return None  # kütüphane değişmiş: aynı değer üretilemiyor
    elif payload is not None and TOKEN_RE.search(payload):
        return None
    return action.model_copy(update={"payload": payload, "params": params})


def _canary_of(action: Action) -> AdoptedCanary | None:
    value = action.params.get("canary")
    if not isinstance(value, str):
        return None
    field_type = action.params.get("field_type")
    if value.startswith("Agc!"):
        kind: CanaryKind = "password"
    elif isinstance(field_type, str) and field_type in _CANARY_KINDS:
        kind = cast(CanaryKind, field_type)
    else:
        kind = "free_text"
    if action.origin == "stress":
        origin: CanaryOrigin = "stress"
    elif action.params.get("fill"):
        origin = "valid_value"
    else:
        origin = "fuzzer"
    return AdoptedCanary(value=value, kind=kind, origin=origin, payload_id=action.payload_id)


def minimization_hints(script: ReplayScript, limit: int = 8) -> list[tuple[str, ...]]:
    """Minimizasyon adayları (ADR 0024): son 1, 2, 4… ekran girişinden sonrası + başlangıç ekranından o
    girişin ekranına kayıtlı geçişlerle en kısa yol. Hatayı tetikleyen son adımlar çoğunlukla bir ekranın
    içindedir; oraya ulaşmak için özgün zincirin başındaki gezinme gerekir (ör. "Yeni not" dokunuşu)."""
    steps = script.steps
    if len(steps) < 2:
        return []
    befores = [s.action.screen_hash_before for s in steps]
    start = befores[0]
    edges: dict[str, list[tuple[str, int]]] = {}
    for index, step in enumerate(steps):
        here, there = befores[index], step.screen_after
        if here and there and here != there:
            edges.setdefault(here, []).append((there, index))

    def path(goal: str | None) -> list[int] | None:
        if goal is None or goal == start:
            return []
        if start is None:
            return None
        seen = {start}
        frontier: list[tuple[str, list[int]]] = [(start, [])]
        while frontier:
            nxt: list[tuple[str, list[int]]] = []
            for node, trail in frontier:
                for target, index in edges.get(node, []):
                    if target in seen:
                        continue
                    if target == goal:
                        return [*trail, index]
                    seen.add(target)
                    nxt.append((target, [*trail, index]))
            frontier = nxt
        return None

    entries = [i for i in range(len(steps)) if i == 0 or befores[i] != befores[i - 1]]
    out: list[tuple[str, ...]] = []
    count = 1
    while count <= len(entries) and len(out) < limit:
        first = entries[-count]
        prefix = path(befores[first])
        if prefix is not None:
            chosen = sorted({*prefix, *range(first, len(steps))})
            candidate = tuple(steps[i].action.action_id for i in chosen)
            if len(candidate) < len(steps) and candidate not in out:
                out.append(candidate)
        count *= 2
    return out
