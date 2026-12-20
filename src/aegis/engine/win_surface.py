"""Windows saldırı yüzeyi planı (COMPONENTS fazının Windows karşılığı) — ADR 0046.

Üç giriş noktası bozuk girdilerle denenir; her vaka uygulamayı o girdiyle yeniden başlatır (sürücü):

- **uri**: protokol şemaları (statik ipucu ∪ kayıt defteri ∪ yapılandırma). Tabanlar koddaki aynı şemalı
  adreslerden (en çok 2) ve her zaman `<şema>://`; mutasyonlar Android deep link sözlüğüdür (`links`).
- **file**: dosya ilişkilendirmeleri; bozuk örnekler (`win_files`) ilk dosya vakasında tohumlu yazılır.
- **argv**: statikten çıkarılan bayraklar (+ yapılandırma) tek başına, `--x=değer` ve `--x değer` biçiminde;
  ayrıca yalnız konumsal değerler. `argv_deny` sözcüklerini içeren bayraklar hiç denenmez.

Bütçe küçüktür; sıra önemlidir. Önce **temel** vakalar gelir (her şemanın geçerli adresi ve ilk segment
mutasyonu, her dosya türünün boş ve kesik JSON örneği, her bayrağın tek başına hâli, konumsal `word`), sonra
kalanlar giriş noktaları arasında dönüşümlü, her birinin içi tohumla karıştırılmış olarak. Plan yalnızca
(ipuçları, giriş noktaları, yapılandırma, sözlük, ana tohum)'a bağlıdır (K3).
"""

from __future__ import annotations

import random
from collections import Counter
from dataclasses import dataclass
from itertools import zip_longest
from pathlib import Path
from typing import Any, Literal

from aegis.core.config import WindowsSurfaceConfig
from aegis.core.hints import DynamicHints
from aegis.core.models import Action, ActionResult, ActionType, EntryPoints
from aegis.core.seeds import derive_seed
from aegis.engine.component_fuzzer import ComponentStats, LinkDictionary
from aegis.engine.link_targets import expand_redirect
from aegis.engine.win_files import SAMPLE_IDS, sample_path, write_samples

MAX_BASES = 2  # şema başına koddan alınan taban adres
# Aynı gruptaki diğer vakaların da aynı nedenle sonuç vermeyeceğini gösteren sürücü hataları.
HOPELESS = frozenset({"NO_HANDLER", "COMPONENT_NOT_FOUND", "FILE_NOT_FOUND", "LAUNCH_FAILED", "UNSUPPORTED"})
BASIC_FILES = ("empty", "truncated_json")
LONG_RESERVE = 64  # uzun değer: max_arg_chars'tan bayrak adı için bırakılan pay

Kind = Literal["argv", "uri", "file"]

# (kimlik, değer) — "long" değeri yapılandırmaya göre kurulur.
ARG_VALUES: tuple[tuple[str, str], ...] = (
    ("empty", ""),
    ("word", "abc"),
    ("zero", "0"),
    ("negative", "-1"),
    ("overflow", "99999999999999999999"),
    ("format", "%s%s%s%n%x"),
    ("traversal", r"..\..\..\..\Windows\win.ini"),
    ("missing_path", r"C:\aegis-yok\x.txt"),
    ("unc", r"\\127.0.0.1\aegis\x"),
    ("device", "CON"),
    ("unicode", "‮👩‍👩‍👧‍👦İı"),
    ("quote", '"'),
    ("spaces", "a b c"),
    ("json", '{"'),
    ("url", "http://127.0.0.1:9/"),
)


@dataclass(frozen=True)
class WinSurfaceSetup:
    """Kompozisyonun (CLI) orkestratöre verdiği yapılandırma + sözlük."""

    config: WindowsSurfaceConfig
    links: LinkDictionary
    files_dir: Path  # koşu klasörü altında "surface_files"


@dataclass(frozen=True)
class SurfaceCase:
    kind: Kind
    component: str  # "argv" | şema | uzantı
    label: str
    group: str
    args: tuple[str, ...] = ()
    uri: str | None = None
    file: str | None = None
    pad: int = 0

    def to_action(self, settle_ms: int) -> Action:
        params: dict[str, Any] = {
            "component": self.component,
            "kind": self.kind,
            "case": self.label,
            "group": self.group,
            "settle_ms": settle_ms,
        }
        if self.kind == "uri":
            if self.pad:
                params["pad"] = self.pad
            # Dolgu sürücüde eklenir (Android'deki gibi); adres olayda kısa kalır.
            return Action(
                action_id="",
                type=ActionType.OPEN_DEEP_LINK,
                payload=self.uri or "",
                params=params,
                origin="static",
            )
        if self.kind == "argv":
            params["args"] = list(self.args)
        else:
            params["file"] = self.file or ""
        return Action(action_id="", type=ActionType.START_COMPONENT, params=params, origin="static")


def _schemes(hints: DynamicHints, entry: EntryPoints, config: WindowsSurfaceConfig) -> list[str]:
    raw = [p.split("://", 1)[0] for p in hints.deep_link_patterns if "://" in p]
    raw += [*entry.schemes, *config.schemes]
    return sorted({s.strip().lower() for s in raw if s.strip()})


def _file_types(hints: DynamicHints, entry: EntryPoints, config: WindowsSurfaceConfig) -> list[str]:
    raw = [*hints.file_types, *entry.file_types, *config.file_types]
    out = {t.strip().lower() for t in raw if t.strip()}
    return sorted(t if t.startswith(".") else f".{t}" for t in out)


def _denied(flag: str, deny: list[str]) -> bool:
    bare = flag.lower().lstrip("-/")
    return any(word and word in bare for word in deny)


def _uri_bases(scheme: str, urls: tuple[str, ...]) -> list[tuple[str, str]]:
    """(geçerli adres, segment kökü) çiftleri. Kök `/` ile biter; segment değeri doğrudan eklenir."""
    prefix = f"{scheme}://"
    found: list[tuple[str, str]] = []
    for url in sorted({u for u in urls if u.lower().startswith(prefix)}):
        rest = url[len(prefix) :].split("?", 1)[0].split("#", 1)[0]
        if not rest:
            continue  # `<şema>://` her durumda eklenir
        root = prefix + rest[: rest.rindex("/") + 1] if "/" in rest else prefix + rest + "/"
        found.append((url, root))
        if len(found) >= MAX_BASES:
            break
    found.append((prefix, prefix))
    return found


class WinSurfaceFuzzer:
    def __init__(
        self, setup: WinSurfaceSetup, hints: DynamicHints, entry: EntryPoints, master_seed: int
    ) -> None:
        self.setup = setup
        self.config = config = setup.config
        self.stats = ComponentStats()
        self.skipped: Counter[str] = Counter()  # neden → adet
        self._master_seed = master_seed
        self._rng = random.Random(derive_seed(master_seed, "win_surface"))
        self._crashes: Counter[tuple[str, str, str]] = Counter()
        self._exhausted: set[tuple[str, str]] = set()  # (giriş noktası, grup)
        self._written: dict[str, int] = {}

        schemes = _schemes(hints, entry, config)
        exts = _file_types(hints, entry, config)
        flags = list(dict.fromkeys(f for f in (*hints.cli_flags, *config.flags) if f))
        deny = [w.lower().lstrip("-/") for w in config.argv_deny]
        self.denied_flags = tuple(f for f in flags if _denied(f, deny))
        if self.denied_flags:
            self.skipped["argv_denied"] = len(self.denied_flags)
        allowed = [f for f in flags if f not in self.denied_flags]

        rows: list[tuple[list[SurfaceCase], list[SurfaceCase]]] = []  # giriş noktası başına (temel, kalan)
        if config.uris:
            rows += [self._uri_cases(s, hints.urls_in_code) for s in schemes]
        elif schemes:
            self.skipped["uris_disabled"] = len(schemes)
        if config.files:
            rows += [self._file_cases(ext) for ext in exts]
        elif exts:
            self.skipped["files_disabled"] = len(exts)
        if config.argv:
            rows.append(self._argv_cases(allowed))
        elif flags:
            self.skipped["argv_disabled"] = len(flags)

        basic = [case for first, _ in rows for case in first]
        rests: list[list[SurfaceCase]] = []
        for _, rest in rows:
            self._rng.shuffle(rest)
            rests.append(rest)
        interleaved = [case for row in zip_longest(*rests) for case in row if case is not None]
        self.cases: tuple[SurfaceCase, ...] = (*basic, *interleaved)
        self.targets: tuple[str, ...] = tuple(dict.fromkeys(c.component for c in self.cases))
        self._next = 0

    # ------------------------------------------------------------ plan
    def _uri_cases(self, scheme: str, urls: tuple[str, ...]) -> tuple[list[SurfaceCase], list[SurfaceCase]]:
        links = self.setup.links
        group = f"uri:{scheme}"
        basic: list[SurfaceCase] = []
        rest: list[SurfaceCase] = []
        for index, (valid, root) in enumerate(_uri_bases(scheme, urls)):
            first = basic if index == 0 else rest
            first.append(SurfaceCase("uri", scheme, "valid", group, uri=valid))
            for position, m in enumerate(links.segments):
                case = SurfaceCase("uri", scheme, m.id, group, uri=root + m.value, pad=m.pad)
                (first if position == 0 else rest).append(case)
            for q in links.queries:
                query, _ = expand_redirect(q.value)
                rest.append(SurfaceCase("uri", scheme, q.id, group, uri=f"{valid}?{query}", pad=q.pad))
        return basic, rest

    def _file_cases(self, ext: str) -> tuple[list[SurfaceCase], list[SurfaceCase]]:
        try:
            paths = {sid: str(sample_path(ext, self.setup.files_dir, sid)) for sid in SAMPLE_IDS}
        except ValueError:
            self.skipped["file_type_invalid"] += 1
            return [], []
        cases = {
            sid: SurfaceCase("file", ext, f"file:{sid}", f"file:{ext}", file=paths[sid]) for sid in SAMPLE_IDS
        }
        basic = [cases[sid] for sid in BASIC_FILES]
        return basic, [c for sid, c in cases.items() if sid not in BASIC_FILES]

    def _argv_cases(self, flags: list[str]) -> tuple[list[SurfaceCase], list[SurfaceCase]]:
        limit = self.config.max_arg_chars
        values = [*ARG_VALUES, ("long", "A" * max(0, limit - LONG_RESERVE))]
        basic: list[SurfaceCase] = []
        rest: list[SurfaceCase] = []

        def add(target: list[SurfaceCase], label: str, group: str, args: tuple[str, ...]) -> None:
            if sum(len(a) for a in args) + len(args) - 1 <= limit:
                target.append(SurfaceCase("argv", "argv", label, group, args=args))

        for flag in flags:
            group = f"argv:{flag}"
            add(basic, f"flag:{flag}", group, (flag,))
            for ident, value in values:
                add(rest, f"flag:{flag}={ident}", group, (f"{flag}={value}",))
                add(rest, f"flag:{flag} {ident}", group, (flag, value))
        for ident, value in values:
            if ident == "empty":
                continue  # boş konumsal argüman normal başlatmayla aynı
            add(basic if ident == "word" else rest, f"positional:{ident}", "argv:positional", (value,))
        return basic, rest

    # ------------------------------------------------------------ yürütme
    def next_case(self) -> SurfaceCase | None:
        while self._next < len(self.cases):
            case = self.cases[self._next]
            self._next += 1
            if (case.component, case.group) in self._exhausted:
                self.stats.skipped_repeat += 1
                continue
            if case.kind == "file" and case.component not in self._written:
                rng = random.Random(derive_seed(self._master_seed, f"win_surface_files:{case.component}"))
                files = write_samples(case.component, self.setup.files_dir, rng, self.config.max_file_bytes)
                self._written[case.component] = len(files)
            return case
        return None

    def on_result(self, action: Action, result: ActionResult) -> None:
        component, group = str(action.params.get("component")), str(action.params.get("group"))
        self.stats.cases[component] += 1
        if result.ok:
            self.stats.launched[component] += 1
            return
        self.stats.errors[result.error_code or "UNKNOWN"] += 1
        if result.error_code in HOPELESS:
            self._exhausted.add((component, group))

    def on_crash(self, component: str, group: str, crash_key: str) -> None:
        self.stats.crashed[component] += 1
        key = (component, group, crash_key)
        self._crashes[key] += 1
        if self._crashes[key] >= self.config.max_same_crash:
            self._exhausted.add((component, group))

    def summary(self) -> dict[str, Any]:
        """ComponentFuzzer.summary ile aynı anahtarlar (CLI ve rapor ikisini de okur) + Windows'a özgü alanlar."""
        stats = self.stats
        return {
            "targets": list(self.targets),
            "kinds": {c.component: c.kind for c in self.cases},
            "cases_by_component": dict(sorted(stats.cases.items())),
            "system_refusals": 0,
            "cases_planned": len(self.cases),
            "cases_run": sum(stats.cases.values()),
            "launched": dict(sorted(stats.launched.items())),
            "crashes": dict(sorted(stats.crashed.items())),
            "errors": dict(sorted(stats.errors.items())),
            "delivered_to_existing": 0,
            "skipped_repeat": stats.skipped_repeat,
            "skipped_components": dict(sorted(self.skipped.items())),
            "denied_flags": list(self.denied_flags),
            "files_written": dict(sorted(self._written.items())),
        }
