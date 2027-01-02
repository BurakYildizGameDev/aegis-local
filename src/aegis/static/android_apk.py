"""APK statik analizörü — TDD-2 §8.1.

Akış: güvenli ZIP denetimi → androguard `APK` (manifest, kaynaklar, imza, dosyalar) → manifest/NSC/imza
kuralları → sır tarayıcı (kaynak dizeleri, assets, res/raw; `full`'da DEX sabit dizeleri de) →
(`full`) kod kuralları → `DynamicHints`.

`full` derinlikte DEX ayrı bir süreçte okunur: her DEX dosyası bitince sonuçları gönderilir; zaman sınırı
(`static.timeout_s`) dolunca süreç sonlandırılır ve o ana kadarki DEX'lerin sonuçlarıyla devam edilir
(`complete=False` + sınırlama). Python iş parçacıkları durdurulamadığı için süreç kullanılır.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import multiprocessing
import time
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from multiprocessing.connection import Connection
from pathlib import Path
from typing import Any, ClassVar
from urllib.parse import urlsplit

from aegis.core.apk_package import BUNDLE, split_apks, unpack
from aegis.core.errors import ConfigError
from aegis.core.hints import DynamicHints, InputConstant, StaticFinding
from aegis.core.models import AppInfo, Platform
from aegis.static.android_rules import code as code_rules
from aegis.static.android_rules import constants, page_size
from aegis.static.android_rules import manifest as manifest_rules
from aegis.static.android_rules import nsc as nsc_rules
from aegis.static.android_rules import signature as sig_rules
from aegis.static.base import StaticAnalyzer, StaticContext, StaticResult, check_archive
from aegis.static.dictionary import dictionary
from aegis.static.secrets import SecretScanner, SecretSource, load_patterns

TEXT_MAX_BYTES = 1024 * 1024  # assets/raw: bundan büyük dosyalar sır taramasına alınmaz
TEXT_TOTAL_BYTES = 32 * 1024 * 1024
_NOISE_HOSTS = (
    "schemas.android.com",
    "www.w3.org",
    "ns.adobe.com",
    "xmlpull.org",
    "xml.org",
    "apache.org",
    "www.apache.org",
    "json-schema.org",
    "example.com",
    "localhost",
)


def _quiet() -> None:
    from loguru import logger

    logger.disable("androguard")  # androguard DEBUG gürültüsü


def _int(value: object) -> int | None:
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return None


class AndroidApkAnalyzer(StaticAnalyzer):
    platform: ClassVar[Platform] = Platform.ANDROID

    def __init__(self, today: dt.date | None = None) -> None:
        self.today = today or dt.date.today()

    def analyze(self, artifact: Path, ctx: StaticContext) -> StaticResult:
        from androguard.core.apk import APK

        _quiet()
        started = time.monotonic()
        bundle = artifact.suffix.lower() == BUNDLE  # araç kendi hata ayıklama anahtarıyla imzaladı
        parts = [artifact]
        artifact = unpack(artifact)
        if artifact.is_dir():
            parts = split_apks(artifact)
            artifact = parts[0]
        unpacked = check_archive(artifact)
        try:
            apk = APK(str(artifact))
        except Exception as exc:  # androguard kendi istisna türlerini kullanır
            raise ConfigError(f"{artifact}: APK okunamadı: {type(exc).__name__}: {exc}") from exc
        if not apk.is_valid_APK():
            raise ConfigError(f"{artifact}: geçerli bir APK değil")
        cfg = ctx.config
        limitations: list[str] = []
        if len(parts) > 1:
            limitations.append(
                f"Parçalı uygulama: yalnızca temel APK incelendi, diğer {len(parts) - 1} parça (işlemci, "
                "dil, özellik modülü) 16 KB sayfa denetimi dışında incelenmedi."
            )
        if bundle:
            limitations.append("App Bundle (.aab) mağaza imzası taşımaz: imza kuralları çalışmadı.")
        files = list(apk.get_files())
        resources = _Resources(apk)

        manifest = manifest_rules.Manifest(
            root=apk.get_android_manifest_xml(),
            target_sdk=_int(apk.get_target_sdk_version()),
            min_sdk=_int(apk.get_min_sdk_version()),
            resolve_xml=resources.xml,
            resolve_value=resources.value,
            package=apk.get_package() or "",
        )
        sig = sig_rules.SignatureInfo(
            v1=bool(apk.is_signed_v1()),
            v2=bool(apk.is_signed_v2()),
            v3=bool(apk.is_signed_v3()),
            subjects=tuple(_subjects(apk)),
        )
        debuggable = bool(manifest_rules.flag(manifest.application, "debuggable"))
        findings: list[StaticFinding] = manifest_rules.evaluate(
            manifest,
            debug_signed=sig.debug_signed and not bundle,
            required_target_sdk=cfg.required_target_sdk,
        )
        if not bundle:
            findings += sig_rules.evaluate(sig, debuggable, manifest.min_sdk)
        native = sig_rules.native_libraries(files)
        if native is not None:
            findings.append(native)
        page = page_size.evaluate(parts, manifest.target_sdk, zip_offsets=not bundle)
        if page is not None:
            findings.append(page)

        network: dict[str, Any] = {
            "uses_cleartext_traffic": manifest_rules.flag(manifest.application, "usesCleartextTraffic")
        }
        nsc_ref = manifest_rules.attr(manifest.application, "networkSecurityConfig")
        if nsc_ref:
            resolved = resources.xml(nsc_ref)
            if resolved is None:
                limitations.append(
                    f"Ağ güvenlik yapılandırması ({nsc_ref}) çözülemedi; NSC kuralları atlandı."
                )
            else:
                nsc_findings, summary = nsc_rules.evaluate(resolved[1], resolved[0], self.today)
                findings += nsc_findings
                network.update(summary)

        disabled = manifest.disabled_exported()
        if disabled:
            limitations.append(
                "Manifest'te kapalı olduğu için incelenmeyen dışa açık bileşenler (uygulama çalışırken "
                "açabilir): " + ", ".join(disabled[:10]) + (" …" if len(disabled) > 10 else "")
            )
        ambiguous = [
            manifest.full_name(manifest_rules.attr(el, "name") or "?")
            for kind, el in manifest.components()
            if manifest_rules.is_exported(el, kind, manifest.target_sdk) is None
        ]
        if ambiguous:
            limitations.append(
                "Exported durumu belirlenemeyen bileşenler (özniteliği yok ya da kaynak referansı): "
                + ", ".join(ambiguous[:10])
                + (" …" if len(ambiguous) > 10 else "")
            )

        sources = list(resources.secret_sources(files))
        unreadable: list[str] = []

        def read_library(name: str) -> bytes:
            try:
                return bytes(apk.get_file(name))
            except Exception as exc:  # bozuk ZIP girdisi: kalan analiz sürer
                unreadable.append(f"{name} ({type(exc).__name__})")
                return b""

        native_constants = constants.native(files, read_library)
        if unreadable:
            limitations.append("Okunamayan native kütüphaneler: " + ", ".join(unreadable[:5]))
        compared: dict[str, InputConstant] = {}
        manifest_s = time.monotonic() - started
        stats: dict[str, Any] = {"files": len(files), "unpacked_bytes": unpacked, "dex": 0, "methods": 0}
        urls: set[str] = set()
        extras: dict[str, set[str]] = {}
        paths: dict[str, set[str]] = {}
        complete = True
        if cfg.depth == "full":
            remaining = max(1.0, cfg.timeout_s - (time.monotonic() - started))
            code = _run_code_pass(artifact, tuple(cfg.ignore_packages), remaining)
            findings += code.findings
            sources += code.sources
            urls |= code.urls
            for cls, keys in code.extras.items():
                extras.setdefault(cls, set()).update(keys)
            paths = code.paths
            compared = code.constants
            stats["dex"] = len(code.done)
            stats["methods"] = code.methods
            if not code.complete:
                complete = False
                left = [d for d in code.names if d not in code.done]
                rest = ", ".join(left[:5]) + (" …" if len(left) > 5 else "")
                cause = (
                    f"hatayla durdu ({code.error})"
                    if code.error
                    else f"{cfg.timeout_s:g} sn zaman sınırını aştı"
                )
                limitations.append(
                    f"Kod analizi {cause}; "
                    f"{len(code.done)}/{len(code.names)} DEX dosyası incelendi (kalan: {rest}). "
                    "Kod kuralları ve DEX sır taraması kısmi."
                )
        else:
            limitations.append(
                "Derinlik `manifest`: kod kuralları (STATIC-AND-CODE-*) ve DEX dizelerinde sır taraması "
                "çalışmadı (`--depth full`)."
            )

        scanner = SecretScanner(load_patterns(ctx.secret_patterns))
        findings += scanner.scan(sources)
        urls |= {
            u
            for s in sources
            if s.file.startswith(("res/", "assets/"))
            for u in code_rules.URL.findall(s.text)
        }

        hints = DynamicHints(
            exported_components=tuple(
                h.model_copy(
                    update={
                        "extra_keys": tuple(sorted(extras.get(h.name, ()))),
                        "provider_paths": tuple(
                            sorted({p for k in (h.name, *h.authorities) for p in paths.get(k, ())})
                        )
                        if h.kind == "provider"
                        else (),
                    }
                )
                for h in manifest_rules.component_hints(manifest)
            ),
            deep_link_patterns=tuple(
                sorted(
                    {
                        p
                        for h in manifest_rules.component_hints(manifest)
                        for f in h.intent_filters
                        for p in manifest_rules.deep_link_patterns(f)
                    }
                )
            ),
            declared_screens=tuple(manifest_rules.declared_activities(manifest)),
            network_security=network,
            candidate_hosts=tuple(_hosts(urls)),
            urls_in_code=tuple(sorted(urls))[:500],
            input_constants=dictionary(
                [*(compared[v] for v in sorted(compared)), *native_constants], scanner
            ),
        )
        stats.update(
            {
                "secret_sources": len(sources),
                "secrets_skipped": dict(scanner.skipped),
                "manifest_s": round(manifest_s, 2),
                "total_s": round(time.monotonic() - started, 2),
            }
        )
        app = AppInfo(
            app_id=manifest.package,
            version_name=apk.get_androidversion_name(),
            version_code=apk.get_androidversion_code(),
            launcher_entry=apk.get_main_activity(),
            declared_screens=hints.declared_screens,
            debuggable=debuggable,
        )
        return StaticResult(
            app=app,
            findings=tuple(_sorted(findings)),
            hints=hints,
            depth=cfg.depth,
            complete=complete,
            limitations=tuple(limitations),
            stats=stats,
        )


def _sorted(findings: list[StaticFinding]) -> list[StaticFinding]:
    return sorted(findings, key=lambda f: (f.candidate.rule_id, f.location.file, f.location.element))


def _subjects(apk: Any) -> Iterator[str]:
    try:
        certs = apk.get_certificates()
    except Exception:  # bozuk imza bloğu: imza kuralları sessizce atlanır
        return
    for cert in certs:
        try:
            yield str(cert.subject.human_friendly)
        except Exception:
            continue


def _hosts(urls: set[str]) -> list[str]:
    out = set()
    for url in urls:
        try:
            host = (urlsplit(url).hostname or "").lower()
        except ValueError:
            continue
        if host and "." in host and not any(host == n or host.endswith("." + n) for n in _NOISE_HOSTS):
            out.add(host)
    return sorted(out)


# ---------------------------------------------------------------- kaynaklar
# Uygulamaya özgü ama gizli olmayan anahtarlar: Android Yedekleme Hizmeti anahtarı manifest meta-data'sıyla
# (`com.google.android.backup.api_key`) herkese açık dağıtılır ve yalnızca paket adıyla birlikte geçerlidir
# (A17 geniş tur).
PUBLIC_STRING_KEYS = frozenset({"backup_api_key"})


class _Resources:
    def __init__(self, apk: Any) -> None:
        self.apk = apk
        self._arsc: Any = None
        self._arsc_failed = False

    @property
    def arsc(self) -> Any:
        if self._arsc is None and not self._arsc_failed:
            try:
                self._arsc = self.apk.get_android_resources()
            except Exception:
                self._arsc_failed = True
        return self._arsc

    def value(self, ref: str) -> str | None:
        """`@7F1301B8` → metin/mantıksal değer. Dile ya da Android sürümüne göre değişiyorsa None."""
        if self.arsc is None:
            return None
        try:
            values = {str(v) for _, v in self.arsc.get_resolved_res_configs(int(ref[1:], 16))}
        except Exception:
            return None
        return values.pop() if len(values) == 1 else None

    def xml(self, ref: str) -> tuple[str, ET.Element] | None:
        """`@7F140000` ya da `@xml/ad` → (APK içi yol, ayrıştırılmış kök)."""
        from androguard.core.axml import AXMLPrinter

        path: str | None = None
        if ref.startswith("@") and "/" in ref:
            name = ref.split("/", 1)[1]
            path = next(
                (f for f in self.apk.get_files() if f.startswith("res/xml") and f.endswith(f"/{name}.xml")),
                None,
            )
        elif ref.startswith("@") and self.arsc is not None:
            try:
                configs = self.arsc.get_resolved_res_configs(int(ref[1:], 16))
            except (ValueError, Exception):
                configs = []
            path = next((str(v) for _, v in configs if str(v).endswith(".xml")), None)
        if not path:
            return None
        try:
            data = self.apk.get_file(path)
            printed = AXMLPrinter(data).get_xml()
            return path, ET.fromstring(printed)
        except Exception:
            return None

    def secret_sources(self, files: list[str]) -> Iterator[SecretSource]:
        arsc = self.arsc
        if arsc is not None:
            for package in arsc.get_packages_names():
                try:
                    root = ET.fromstring(arsc.get_string_resources(package))
                except Exception:
                    continue
                for el in root.iter("string"):
                    name = el.get("name") or ""
                    value = "".join(el.itertext())
                    if value and name not in PUBLIC_STRING_KEYS:
                        yield SecretSource("res/values/strings.xml", f"string {name}", f"{name} = {value}")
        total = 0
        for name in files:
            if not name.startswith(("assets/", "res/raw/")):
                continue
            try:
                data = self.apk.get_file(name)
            except Exception:
                continue
            if len(data) > TEXT_MAX_BYTES or b"\x00" in data[:4096]:
                continue
            total += len(data)
            if total > TEXT_TOTAL_BYTES:
                break
            yield SecretSource(name, "", data.decode("utf-8", errors="replace"))


# ---------------------------------------------------------------- kod geçişi (ayrı süreç)
class _CodeResult:
    def __init__(self) -> None:
        self.names: list[str] = []
        self.done: list[str] = []
        self.findings: list[StaticFinding] = []
        self.sources: list[SecretSource] = []
        self.urls: set[str] = set()
        self.extras: dict[str, set[str]] = {}
        self.paths: dict[str, set[str]] = {}
        self.constants: dict[str, InputConstant] = {}
        self.methods = 0
        self.complete = False
        self.error: str | None = None


def _run_code_pass(artifact: Path, ignore: tuple[str, ...], timeout_s: float) -> _CodeResult:
    result = _CodeResult()
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe(duplex=False)
    proc = ctx.Process(target=_code_worker, args=(str(artifact), ignore, child), daemon=True)
    deadline = time.monotonic() + timeout_s
    proc.start()
    child.close()
    try:
        while True:
            left = deadline - time.monotonic()
            if left <= 0 or not parent.poll(left):
                break
            try:
                message = parent.recv()
            except EOFError:
                result.error = result.error or "analiz süreci beklenmedik biçimde sonlandı"
                break
            kind = message[0]
            if kind == "names":
                result.names = list(message[1])
            elif kind == "dex":
                _merge(result, message[1], message[2])
            elif kind == "error":
                result.error = str(message[1])
            elif kind == "done":
                result.complete = result.error is None
                break
    finally:
        if proc.is_alive():
            proc.terminate()
        proc.join(timeout=10)
        parent.close()
    return result


def _merge(result: _CodeResult, name: str, payload: dict[str, Any]) -> None:
    result.done.append(name)
    result.methods += int(payload["methods"])
    result.findings += [StaticFinding.model_validate(f) for f in payload["findings"]]
    result.sources += [SecretSource(*s) for s in payload["sources"]]
    result.urls |= set(payload["urls"])
    for cls, keys in payload["extras"].items():
        result.extras.setdefault(cls, set()).update(keys)
    for owner, found in payload["paths"].items():
        result.paths.setdefault(owner, set()).update(found)
    for raw in payload["constants"]:
        constant = InputConstant.model_validate(raw)
        result.constants.setdefault(constant.value, constant)


def _code_worker(artifact: str, ignore: tuple[str, ...], conn: Connection) -> None:
    """Ayrı süreç: her DEX dosyası için IR → kurallar; sonuçları DEX başına gönderir."""
    try:
        from androguard.core.apk import APK

        _quiet()
        apk = APK(artifact)
        names = list(apk.get_dex_names())
        conn.send(("names", names))
        for name in names:
            methods = list(dex_methods(apk.get_file(name), name, ignore))
            conn.send(("dex", name, code_payload(methods)))
        conn.send(("done",))
    except Exception as exc:  # süreç sınırı: hatayı metin olarak ilet
        with contextlib.suppress(OSError):
            conn.send(("error", f"{type(exc).__name__}: {exc}"))
    finally:
        conn.close()


def code_payload(methods: list[code_rules.MethodIR]) -> dict[str, Any]:
    sources = [(m.dex, m.where, s) for m in methods for s in code_rules.const_strings(m) if len(s) >= 8]
    return {
        "methods": len(methods),
        "findings": [f.model_dump(mode="json") for f in code_rules.evaluate(methods)],
        "sources": sources,
        "urls": code_rules.urls(methods),
        "extras": {k: sorted(v) for k, v in code_rules.extra_keys(methods).items()},
        "paths": {k: sorted(v) for k, v in code_rules.provider_paths(methods).items()},
        "constants": [c.model_dump(mode="json") for c in constants.compared(methods)],
    }


def dex_methods(data: bytes, dex_name: str, ignore: tuple[str, ...]) -> Iterator[code_rules.MethodIR]:
    from androguard.core.dex import DEX

    dex = DEX(data)
    for cls in dex.get_classes():
        name = cls.get_name()
        if code_rules.ignored(name, ignore):
            continue
        interfaces = tuple(str(i) for i in (cls.get_interfaces() or ()))
        superclass = str(cls.get_superclassname() or "")
        for method in cls.get_methods():
            try:
                instrs = tuple(
                    code_rules.Instr(i.get_name(), i.get_output()) for i in method.get_instructions()
                )
            except Exception:
                continue
            yield code_rules.MethodIR(
                cls=name,
                name=method.get_name(),
                descriptor=method.get_descriptor(),
                instrs=instrs,
                dex=dex_name,
                interfaces=interfaces,
                superclass=superclass,
            )
