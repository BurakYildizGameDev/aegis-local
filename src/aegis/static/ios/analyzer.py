"""iOS statik analizcisi: `.ipa` ve `.app` — ADR 0051. Hiçbir şey çalıştırılmaz ya da diske açılmaz;
macOS gerekmez."""

from __future__ import annotations

import fnmatch
import os
import time
import zipfile
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, ClassVar
from urllib.parse import urlsplit

from aegis.core.errors import ConfigError
from aegis.core.findings import Confidence
from aegis.core.hints import DynamicHints, StaticFinding, StaticLocation, StaticResult
from aegis.core.models import AppInfo, Platform
from aegis.static.base import StaticAnalyzer, StaticContext, UnsafeArchive, check_zip_infos, finding
from aegis.static.ios import macho, plists, store
from aegis.static.secrets import SecretScanner, SecretSource, load_patterns
from aegis.static.windows.strings import extract_strings, find_urls

MAX_FILE_BYTES = 512 * 1024 * 1024
MAX_TEXT_BYTES = 16 * 1024 * 1024
MAX_STRING_BYTES = 256 * 1024 * 1024
MAX_LIMITATION_LINES = 20
MAX_FILES = 100_000
TEXT_SUFFIXES = frozenset(
    {".json", ".js", ".html", ".xml", ".txt", ".yaml", ".yml", ".env", ".config", ".ini", ".properties"}
)
PLIST_SUFFIXES = frozenset({".plist", ".strings", ".stringsdict"})
HERMES_MAGIC = bytes.fromhex("c61fbc03c103191f")  # React Native'in derlenmiş JS paketi
# Uygulamanın kendi kodu olmayan çalışma zamanı ikilileri
RUNTIME_NAMES = ("libswift*.dylib", "Flutter", "hermes", "hermesvm")
RISKY_APIS = (
    "_strcpy",
    "_strcat",
    "_sprintf",
    "_vsprintf",
    "_gets",
    "_mktemp",
    "_tmpnam",
    "_rand",
    "_CC_MD5",
    "_CC_SHA1",
)
_ARC_PREFIXES = ("_objc_release", "_objc_storeStrong", "_objc_autoreleaseReturnValue")
_KEYCHAIN_ALWAYS = frozenset({"_kSecAttrAccessibleAlways", "_kSecAttrAccessibleAlwaysThisDeviceOnly"})
_NOISE_HOSTS = ("apple.com", "www.w3.org", "schemas.android.com", "swift.org", "github.com", "digicert.com")
_FRAMEWORKS = {
    "flutter": ("Frameworks/Flutter.framework/",),
    "react-native": ("main.jsbundle", "Frameworks/hermes.framework/", "Frameworks/React.framework/"),
    "unity": ("Frameworks/UnityFramework.framework/",),
}


@dataclass
class Bundle:
    """Bir `.app` paketinin dosyaları; yollar pakete göredir (`.ipa` ve `.app` aynı sonucu verir)."""

    name: str
    sizes: dict[str, int]
    reader: Callable[[str, int], bytes]  # (yol, en çok bayt)


@dataclass
class _State:
    deadline: float
    findings: list[StaticFinding] = field(default_factory=list)
    sources: list[SecretSource] = field(default_factory=list)
    urls: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    timed_out: int = 0
    runtime: int = 0
    binaries: list[tuple[str, list[macho.MachOSlice]]] = field(default_factory=list)


class IosStaticAnalyzer(StaticAnalyzer):
    platform: ClassVar[Platform] = Platform.IOS

    def analyze(self, artifact: Path, ctx: StaticContext) -> StaticResult:
        if artifact.is_dir():
            return self._analyze(_folder(artifact), ctx)
        if not artifact.is_file():
            raise ConfigError(f"uygulama bulunamadı: {artifact}")
        if artifact.suffix.lower() != ".ipa":
            raise ConfigError(f"{artifact.name}: iOS statik analizi .ipa ya da .app klasörü bekler")
        try:
            archive = zipfile.ZipFile(artifact)
        except (zipfile.BadZipFile, OSError) as exc:
            raise UnsafeArchive(f"{artifact.name}: ZIP okunamadı: {exc}") from exc
        with archive:
            return self._analyze(_ipa(archive, artifact.name), ctx)

    def _analyze(self, bundle: Bundle, ctx: StaticContext) -> StaticResult:
        started = time.monotonic()
        st = _State(deadline=started + ctx.config.timeout_s)
        info = plists.as_dict(plists.load_plist(_read(bundle, "Info.plist", st)))
        if not info:
            raise ConfigError(f"{bundle.name}: Info.plist okunamadı")
        main = str(info.get("CFBundleExecutable") or PurePosixPath(bundle.name).stem)
        for rel in sorted(bundle.sizes, key=lambda r: (r != main, r)):  # ana ikili zaman sınırına takılmasın
            if time.monotonic() > st.deadline:
                st.timed_out += 1
                continue
            self._file(bundle, rel, st)
        if st.timed_out:
            st.skipped.append(
                f"statik analiz {ctx.config.timeout_s:g} sn zaman sınırını aştı; "
                f"{st.timed_out} dosya incelenmedi"
            )

        slices = next((s for rel, s in st.binaries if rel == main), [])
        if not slices:
            st.skipped.append(f"{main}: ana ikili bulunamadı ya da okunamadı")
        simulator = any(s.platform == "ios-simulator" for s in slices)
        minimum = plists.version_tuple(
            info.get("MinimumOSVersion") or next((s.min_os for s in slices if s.min_os), "") or "10"
        )
        st.findings += plists.ats_rules(info, "Info.plist", minimum)
        st.findings += plists.info_rules(info, "Info.plist")
        imports = frozenset(name for s in slices for name in s.imports)
        st.findings += plists.missing_usage(info, imports, "Info.plist")
        self._extensions(bundle, st, minimum)
        entitlements, profile = self._entitlements(bundle, main, slices, simulator, st)
        self._binary_rules(st)
        if simulator:
            st.notes.append(
                "Simülatör için derlenmiş: aygıt sürümünün imzası, yetkileri ve ayarları farklı olabilir."
            )
        else:
            store_findings, store_skipped = store.store_rules(
                info,
                st.binaries,
                bundle.sizes,
                lambda rel: _read(bundle, rel, st, MAX_TEXT_BYTES),
                required_sdk=ctx.config.required_ios_sdk,
                required_min=ctx.config.required_ios_min,
            )
            st.findings += store_findings
            st.skipped += store_skipped

        scanner = SecretScanner(load_patterns(ctx.secret_patterns))
        st.findings += scanner.scan(st.sources)
        urls = sorted(set(st.urls))
        links = [f"{scheme}://*" for scheme in plists.url_schemes(info)]
        links += [f"https://{host}/*" for host in plists.associated_domains(entitlements)]
        hints = DynamicHints(
            deep_link_patterns=tuple(links),
            candidate_hosts=tuple(_hosts(urls)),
            urls_in_code=tuple(urls[:500]),
            ui_frameworks=_frameworks(bundle.sizes),
        )
        return StaticResult(
            app=AppInfo(
                app_id=str(info.get("CFBundleIdentifier") or PurePosixPath(bundle.name).stem),
                version_name=_optional(info.get("CFBundleShortVersionString")),
                version_code=_optional(info.get("CFBundleVersion")),
                launcher_entry=main,
                debuggable=entitlements.get("get-task-allow") is True if entitlements else None,
            ),
            findings=tuple(_dedup_sorted(st.findings)),
            hints=hints,
            depth="full",
            complete=not st.skipped,
            limitations=tuple(_limitations(st)),
            stats={
                "binaries_own": len(st.binaries),
                "binaries_runtime": st.runtime,
                "architectures": sorted({s.arch for s in slices}),
                "min_os": ".".join(map(str, minimum)),
                "profile": profile,
                "secret_sources": len(st.sources),
                "secrets_skipped": dict(scanner.skipped),
                "skipped": len(st.skipped),
                "total_s": round(time.monotonic() - started, 2),
            },
        )

    # ------------------------------------------------------------------ dosyalar
    def _file(self, bundle: Bundle, rel: str, st: _State) -> None:
        path = PurePosixPath(rel)
        suffix = path.suffix.lower()
        if "_CodeSignature" in path.parts or path.name == "embedded.mobileprovision":
            return  # imza özetleri; profildeki aygıt kimlikleri ve sertifikalar rapora girmez
        if suffix in PLIST_SUFFIXES:
            data = _read(bundle, rel, st, MAX_TEXT_BYTES)
            parsed = plists.load_plist(data)
            _add_text(rel, "plist", plists.flatten(parsed) if parsed is not None else _decode(data), st)
        elif suffix in TEXT_SUFFIXES:
            _add_text(rel, "text", _decode(_read(bundle, rel, st, MAX_TEXT_BYTES)), st)
        elif suffix == ".jsbundle":
            data = _read(bundle, rel, st, MAX_STRING_BYTES)
            if data.startswith(HERMES_MAGIC):
                _add_text(rel, "strings", _strings(rel, data, st), st)
            else:
                _add_text(rel, "script", _decode(data), st)
        elif (
            suffix in {"", ".dylib"} or path.parent.suffix.lower() in {".framework", ".appex", ".app"}
        ) and macho.is_macho(_read(bundle, rel, st, 8)):
            self._binary(bundle, rel, st)

    def _binary(self, bundle: Bundle, rel: str, st: _State) -> None:
        if any(fnmatch.fnmatchcase(PurePosixPath(rel).name, pattern) for pattern in RUNTIME_NAMES):
            st.runtime += 1
            return
        slices = macho.parse(_read(bundle, rel, st))
        if not slices:
            st.skipped.append(f"{rel}: Mach-O başlığı okunamadı")
            return
        st.skipped += [f"{rel} ({s.arch}): {error}" for s in slices for error in s.errors]
        best = next((s for s in slices if s.arch == "arm64"), slices[0])
        if best.encrypted:
            st.skipped.append(f"{rel}: App Store şifrelemesi var; kodundaki dizgeler okunamadı")
        else:
            _add_text(rel, "strings", _strings(rel, best.data, st), st)
        for item in slices:
            item.data = b""  # büyük ikililer bellekte tutulmaz
        st.binaries.append((rel, slices))

    def _extensions(self, bundle: Bundle, st: _State, minimum: tuple[int, ...]) -> None:
        """Uzantıların (.appex) ağ ayarları ana uygulamadan ayrıdır."""
        for rel in sorted(bundle.sizes):
            path = PurePosixPath(rel)
            if path.name == "Info.plist" and path.parent.suffix.lower() == ".appex":
                info = plists.as_dict(plists.load_plist(_read(bundle, rel, st, MAX_TEXT_BYTES)))
                st.findings += plists.ats_rules(info, rel, minimum)

    def _entitlements(
        self, bundle: Bundle, main: str, slices: list[macho.MachOSlice], simulator: bool, st: _State
    ) -> tuple[dict[str, Any], str | None]:
        """İkilinin imzasındaki yetkiler; imza yoksa profildeki. Simülatör derlemesinde get-task-allow
        her zaman vardır, bu yüzden kurallar uygulanmaz."""
        profile: dict[str, Any] = {}
        if "embedded.mobileprovision" in bundle.sizes:
            data = _read(bundle, "embedded.mobileprovision", st, MAX_TEXT_BYTES)
            profile = plists.profile_plist(data) or {}
            if not profile:
                st.skipped.append("embedded.mobileprovision: profil okunamadı")
        raw = next((s.entitlements for s in slices if s.entitlements), None)
        signed = plists.as_dict(plists.load_plist(raw)) if raw else {}
        entitlements, source = signed, main
        if not signed and profile:
            entitlements = plists.as_dict(profile.get("Entitlements"))
            source = "embedded.mobileprovision"
        if not simulator:
            st.findings += plists.entitlement_rules(entitlements, source)
            if not entitlements:
                st.notes.append("İmza ya da profil yok: yetkiler (entitlement) denetlenemedi.")
        return entitlements, plists.profile_kind(profile) if profile else None

    # ------------------------------------------------------------------ ikili kuralları
    def _binary_rules(self, st: _State) -> None:
        """Kural başına tek bulgu; etkilenen ikililer açıklamada. Parmak izi dosya sayısından bağımsızdır."""
        hits: dict[str, dict[str, set[str]]] = {}

        def hit(rule: str, rel: str, detail: Iterable[str] = ()) -> None:
            hits.setdefault(rule, {}).setdefault(rel, set()).update(detail)

        for rel, slices in st.binaries:
            for item in slices:
                if item.executable and not item.pie:
                    hit("STATIC-IOS-006", rel, [item.arch])
                if not item.imports:
                    continue
                names = item.imports
                # Swift derleyicisi yığın kanaryası üretmez ve bellek sayımı dilin kendisindedir.
                if not item.swift:
                    if not any(n.startswith("___stack_chk_") for n in names):
                        hit("STATIC-IOS-007", rel)
                    if any(n.startswith("_objc_msgSend") for n in names) and not any(
                        n.startswith(_ARC_PREFIXES) for n in names
                    ):
                        hit("STATIC-IOS-011", rel)
                if risky := names.intersection(RISKY_APIS):
                    hit("STATIC-IOS-012", rel, (n[1:] for n in risky))
                if "_NSFileProtectionNone" in names:
                    hit("STATIC-IOS-008", rel)
                if always := names & _KEYCHAIN_ALWAYS:
                    hit("STATIC-IOS-014", rel, (n[1:] for n in always))
        for rule, files in sorted(hits.items()):
            title, text, confidence, cwe, masvs = _BINARY_RULES[rule]
            lines = [f"- {rel}" + (f": {', '.join(sorted(d))}" if d else "") for rel, d in files.items()]
            where = f"+{len(files)}" if len(files) > 1 else ""
            extra = f"\n… ve {len(lines) - 20} ikili daha" if len(lines) > 20 else ""
            st.findings.append(
                finding(
                    rule,
                    title,
                    f"{text}\n\nEtkilenen ikililer:\n" + "\n".join(lines[:20]) + extra,
                    StaticLocation(file=next(iter(files)), element=where),
                    confidence=confidence,
                    key=f"binary|{rule}",
                    cwe=cwe,
                    masvs=masvs,
                )
            )


_BINARY_RULES: Mapping[str, tuple[str, str, Confidence, str, str]] = {
    "STATIC-IOS-006": (
        "Bellek adresi rastgeleleştirmesi kapalı (PIE yok)",
        "İkili sabit adrese yüklenir; bellek hatalarından yararlanmak kolaylaşır.",
        Confidence.CONFIRMED,
        "CWE-119",
        "MASVS-CODE-4",
    ),
    "STATIC-IOS-007": (
        "Yığın taşması koruması görünmüyor",
        "İkili __stack_chk_* sembollerini kullanmıyor. Derleyici korumayı yalnız gereken işlevlere ekler; "
        "küçük bir ikilide bu olağan olabilir. -fstack-protector-strong ile derlendiğini denetleyin.",
        Confidence.POSSIBLE,
        "CWE-121",
        "MASVS-CODE-4",
    ),
    "STATIC-IOS-008": (
        "Kod, kilitliyken de okunabilen dosya yazıyor olabilir",
        "Kod NSFileProtectionNone sabitini kullanıyor. Bu korumayla yazılan dosyalar ekran "
        "kilidiyle korunmaz.",
        Confidence.POSSIBLE,
        "CWE-311",
        "MASVS-STORAGE-1",
    ),
    "STATIC-IOS-011": (
        "Otomatik bellek sayımı (ARC) kullanılmıyor",
        "Objective-C kodu ARC olmadan derlenmiş görünüyor; elle bellek yönetimi çökme ve bellek "
        "hatası riskini artırır.",
        Confidence.POSSIBLE,
        "CWE-416",
        "MASVS-CODE-4",
    ),
    "STATIC-IOS-012": (
        "Riskli ya da eski işlevler kullanılıyor",
        "Sınır denetimi yapmayan ya da zayıf kabul edilen C işlevleri içe aktarılıyor. Kullanım yerine göre "
        "zararsız olabilir.",
        Confidence.POSSIBLE,
        "CWE-676",
        "MASVS-CODE-4",
    ),
    "STATIC-IOS-014": (
        "Anahtar zinciri kaydı kilitliyken de okunabilir olabilir",
        "Kod, Apple'ın kaldırdığı kSecAttrAccessibleAlways erişim düzeyini kullanıyor. "
        "kSecAttrAccessibleWhenUnlockedThisDeviceOnly gibi bir düzey seçin.",
        Confidence.POSSIBLE,
        "CWE-522",
        "MASVS-STORAGE-1",
    ),
}


# ---------------------------------------------------------------------- paket okuma
def _ipa(archive: zipfile.ZipFile, name: str) -> Bundle:
    infos = archive.infolist()
    check_zip_infos(infos, name)
    members: dict[str, dict[str, zipfile.ZipInfo]] = {}
    for info in infos:
        parts = PurePosixPath(info.filename.replace("\\", "/")).parts
        if len(parts) > 2 and parts[0] == "Payload" and parts[1].endswith(".app") and not info.is_dir():
            members.setdefault(parts[1], {})["/".join(parts[2:])] = info
    apps = [app for app, files in members.items() if "Info.plist" in files]
    if len(apps) != 1:
        raise ConfigError(f"{name}: Payload içinde bir .app bekleniyordu, {len(apps)} bulundu")
    files = members[apps[0]]

    def read(rel: str, limit: int) -> bytes:
        with archive.open(files[rel]) as stream:
            return stream.read(limit)

    return Bundle(apps[0], {rel: info.file_size for rel, info in files.items()}, read)


def _folder(root: Path) -> Bundle:
    if not (root / "Info.plist").is_file():
        raise ConfigError(f"{root}: iOS .app klasörü değil (Info.plist yok)")
    sizes: dict[str, int] = {}
    for current, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if not os.path.islink(os.path.join(current, d)))
        for entry in names:
            path = Path(current, entry)
            if not path.is_symlink() and path.is_file():
                sizes[path.relative_to(root).as_posix()] = path.stat().st_size
        if len(sizes) > MAX_FILES:
            raise UnsafeArchive(f"{root.name}: {MAX_FILES} dosyadan fazla")

    def read(rel: str, limit: int) -> bytes:
        with (root / rel).open("rb") as stream:
            return stream.read(limit)

    return Bundle(root.name, sizes, read)


def _read(bundle: Bundle, rel: str, st: _State, limit: int = MAX_FILE_BYTES) -> bytes:
    """Sınırı aşan dosyanın başı okunur ve bu sınırlamaya yazılır (8 baytlık tür denetimi hariç)."""
    try:
        data = bundle.reader(rel, limit)
    except (zipfile.BadZipFile, OSError, RuntimeError, ValueError, EOFError, NotImplementedError) as exc:
        st.skipped.append(f"{rel}: okunamadı ({type(exc).__name__})")
        return b""
    if limit > 8 and bundle.sizes.get(rel, 0) > limit:
        st.skipped.append(f"{rel}: yalnız ilk {limit // 1024**2} MB incelendi")
    return data


# ---------------------------------------------------------------------- yardımcılar
def _add_text(rel: str, element: str, text: str, st: _State) -> None:
    if text:
        st.sources.append(SecretSource(rel, element, text))
        st.urls += find_urls([text])


def _strings(rel: str, data: bytes, st: _State) -> str:
    if len(data) > MAX_STRING_BYTES:
        st.skipped.append(f"{rel}: dizgeler yalnız ilk {MAX_STRING_BYTES // 1024**2} MB'ta arandı")
    return "\n".join(extract_strings(data, max_bytes=MAX_STRING_BYTES))


def _decode(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    return data.decode("utf-8-sig", errors="replace")


def _optional(value: Any) -> str | None:
    return str(value) if value else None


def _frameworks(names: Iterable[str]) -> tuple[str, ...]:
    found = tuple(names)
    return tuple(kind for kind, marks in _FRAMEWORKS.items() if any(n.startswith(marks) for n in found))


def _hosts(urls: Iterable[str]) -> list[str]:
    out = set()
    for url in urls:
        try:
            host = (urlsplit(url).hostname or "").lower()
        except ValueError:
            continue
        if "." in host and not any(host == n or host.endswith("." + n) for n in _NOISE_HOSTS):
            out.add(host)
    return sorted(out)


def _dedup_sorted(findings: Iterable[StaticFinding]) -> list[StaticFinding]:
    seen: dict[tuple[str, str], StaticFinding] = {}
    for item in findings:
        seen.setdefault((item.candidate.rule_id, item.candidate.fingerprint_key), item)
    return sorted(seen.values(), key=lambda f: (f.candidate.rule_id, f.location.file, f.location.element))


def _limitations(st: _State) -> list[str]:
    out = list(st.notes)
    if st.runtime:
        out.append(f"{st.runtime} çalışma zamanı ikilisi (Swift, Flutter, Hermes) incelenmedi.")
    out += [f"Atlandı: {line}" for line in st.skipped[:MAX_LIMITATION_LINES]]
    if len(st.skipped) > MAX_LIMITATION_LINES:
        out.append(f"… ve {len(st.skipped) - MAX_LIMITATION_LINES} atlama daha.")
    return out
