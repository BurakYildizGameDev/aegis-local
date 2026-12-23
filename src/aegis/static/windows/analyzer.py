"""Windows statik analizcisi: girdi türü yönlendirmesi, kendi ikilisi/çalışma zamanı ayrımı, iç içe paketler,
sır taraması ve dinamik ipuçları — ADR 0045 §2, §3, §5, §6.

Biçim modülleri bayt alır; dosya sistemi yalnız buradadır. Hiçbir şey çalıştırılmaz ya da diske açılmaz.
"""

from __future__ import annotations

import datetime as dt
import fnmatch
import io
import os
import time
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, ClassVar
from urllib.parse import urlsplit

from aegis.core.errors import ConfigError
from aegis.core.hints import DynamicHints, InputConstant, StaticFinding, StaticLocation, StaticResult
from aegis.core.models import AppInfo, Platform
from aegis.static.base import StaticAnalyzer, StaticContext, UnsafeArchive, check_zip_infos
from aegis.static.dictionary import dictionary
from aegis.static.secrets import SecretScanner, SecretSource, load_patterns
from aegis.static.windows import dotnet, electron, il, msi, msix, pe
from aegis.static.windows.frameworks import detect_frameworks
from aegis.static.windows.model import (
    MAX_NESTED_DEPTH,
    MAX_OWN_BINARIES,
    MAX_PE_BYTES,
    PACKAGE_SUFFIXES,
    PE_SUFFIXES,
    SUPPORTED_SUFFIXES,
    ExtractedFile,
)
from aegis.static.windows.strings import extract_strings, find_cli_flags, find_schemes, find_urls

# ADR 0045 §3: ada göre çalışma zamanı (küçük harf, fnmatch)
RUNTIME_NAMES = (
    "api-ms-win-*.dll",
    "system.*.dll",  # .NET çalışma zamanı derlemeleri (sürüm bilgisi olmayan kaynak DLL'leri dahil)
    "microsoft.*.dll",
    "ucrtbase.dll",
    "vcruntime*.dll",
    "msvcp*.dll",
    "concrt*.dll",
    "coreclr.dll",
    "clrjit.dll",
    "hostfxr.dll",
    "hostpolicy.dll",
    "libegl.dll",
    "libglesv2.dll",
    "ffmpeg.dll",
    "d3dcompiler_*.dll",
    "vk_swiftshader.dll",
    "vulkan-1.dll",
    "qt5*.dll",
    "qt6*.dll",
    "qwindows*.dll",
    "flutter_windows.dll",
    "jvm.dll",
    "java.dll",
    "jli.dll",
    "awt.dll",
    "libcef.dll",
    "chrome_elf.dll",
    "icudtl.dll",
    "icuuc*.dll",
    "icuin*.dll",
    "libcrypto*.dll",
    "libssl*.dll",
    "zlib*.dll",
    "sqlite3.dll",
    "skiasharp.dll",
    "libskiasharp.dll",
    "libharfbuzzsharp.dll",
    "av_libglesv2.dll",
    "e_sqlite3.dll",
    "createdump.exe",  # .NET çalışma zamanının döküm aracı (kendi bayrakları uygulamanınki sanılıyordu)
)
RUNTIME_COMPANIES = frozenset(
    {
        "microsoft corporation",
        "oracle corporation",
        "eclipse adoptium",
        "azul systems, inc",
        "bellsoft",
        "amazon.com inc",
        "eclipse foundation",
        "the qt company ltd",
        "the qt company oy",
        "google llc",
        "the chromium authors",
    }
)
RUNTIME_DIRS = frozenset({"runtime", "jre"})
QT_PLUGIN_DIRS = frozenset(
    {
        "platforms",
        "imageformats",
        "styles",
        "iconengines",
        "tls",
        "sqldrivers",
        "generic",
        "networkinformation",
    }
)
MAX_JIMAGE_SCAN_BYTES = 256 * 1024 * 1024
JIMAGE_MAGIC = 0xCAFEDADA
HARDENING_RULES = frozenset(
    {
        "STATIC-WIN-001",
        "STATIC-WIN-002",
        "STATIC-WIN-003",
        "STATIC-WIN-004",
        "STATIC-WIN-005",
        "STATIC-WIN-009",
    }
)
GROUPED_RULES = HARDENING_RULES | {"STATIC-WIN-006", "STATIC-WIN-009"}
MAX_TEXT_FILE_BYTES = 4 * 1024 * 1024  # paket içi .json/.config/.ini gibi metinler (sır taraması)
TEXT_SUFFIXES = frozenset(
    {".json", ".config", ".ini", ".xml", ".txt", ".yaml", ".yml", ".env", ".properties"}
)
MAX_LIMITATION_LINES = 20
# Hemen her ikilide geçen, uygulamaya ait olmayan hostlar (ipucu gürültüsü)
_NOISE_HOSTS = (
    "schemas.microsoft.com",
    "www.w3.org",
    "go.microsoft.com",
    "aka.ms",
    "www.microsoft.com",
    "microsoft.com",
    "digicert.com",
    "verisign.com",
    "symantec.com",
    "sectigo.com",
    "globalsign.com",
    "globalsign.net",
    "usertrust.com",
    "comodoca.com",
    "openssl.org",
    "chromium.org",
    "electronjs.org",
    "github.com",
)


# (W9) İmzalı MSIX/APPX paketinde imza ikililerde değil pakettedir: AppxSignature.p7x, AppxBlockMap.xml'deki
# her dosyanın özetini imzalar. Paket içindeki imzasız ikili bu yüzden STATIC-WIN-006 değildir.
PACKAGE_SIGNATURE = "appxsignature.p7x"


@dataclass
class _State:
    today: dt.date
    findings: list[StaticFinding] = field(default_factory=list)
    sources: list[SecretSource] = field(default_factory=list)
    urls: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    protocols: set[str] = field(default_factory=set)
    flags: list[str] = field(default_factory=list)
    schemes: set[str] = field(default_factory=set)
    file_types: set[str] = field(default_factory=set)
    own: list[str] = field(default_factory=list)
    runtime: int = 0
    identity: str | None = None
    version: str | None = None
    main_exe: str | None = None
    file_names: list[str] = field(default_factory=list)
    dotnet_refs: list[str] = field(default_factory=list)
    constants: list[InputConstant] = field(default_factory=list)  # (W9) IL'de karşılaştırılan sabitler
    deadline: float = float("inf")  # (W9) static.timeout_s; aşılınca kalan dosyalar incelenmez
    timed_out: int = 0
    signed_packages: list[str] = field(default_factory=list)  # imzalı paket kökleri (küçük harf önek)
    package_signed: int = 0


class WindowsStaticAnalyzer(StaticAnalyzer):
    platform: ClassVar[Platform] = Platform.WINDOWS

    def __init__(self, today: dt.date | None = None) -> None:
        self.today = today or dt.date.today()

    def analyze(self, artifact: Path, ctx: StaticContext) -> StaticResult:
        started = time.monotonic()
        timeout_s = ctx.config.timeout_s
        st = _State(today=self.today, deadline=started + timeout_s)
        if artifact.is_dir():
            self._folder(artifact, st)
        elif artifact.is_file():
            suffix = artifact.suffix.lower()
            if suffix not in SUPPORTED_SUFFIXES:
                raise ConfigError(
                    f"{artifact.name}: Windows statik analizi .exe, .dll, .msi, .msix/.appx bekler"
                )
            self._file(ExtractedFile(artifact.name, _read(artifact, st)), st, depth=0, siblings=frozenset())
        else:
            raise ConfigError(f"uygulama bulunamadı: {artifact}")
        if st.timed_out:
            st.skipped.append(
                f"statik analiz {timeout_s:g} sn zaman sınırını aştı; {st.timed_out} dosya incelenmedi"
            )

        scanner = SecretScanner(load_patterns(ctx.secret_patterns))
        st.findings += scanner.scan(st.sources)
        urls = list(dict.fromkeys(st.urls))
        hints = DynamicHints(
            deep_link_patterns=tuple(sorted(f"{p}://*" for p in st.protocols | st.schemes)),
            file_types=tuple(sorted(st.file_types)),
            candidate_hosts=tuple(_hosts(urls)),
            urls_in_code=tuple(sorted(urls))[:500],
            cli_flags=tuple(st.flags[:200]),
            ui_frameworks=detect_frameworks(st.file_names, st.dotnet_refs),
            input_constants=dictionary(st.constants, scanner),
        )
        limitations = _limitations(st)
        app = AppInfo(
            app_id=st.identity or (Path(st.main_exe).stem if st.main_exe else artifact.stem or artifact.name),
            version_name=st.version,
            launcher_entry=st.main_exe,
        )
        return StaticResult(
            app=app,
            findings=tuple(_dedup_sorted(_group_hardening(st.findings, st.main_exe))),
            hints=hints,
            depth="full",
            complete=not st.skipped,
            limitations=tuple(limitations),
            stats={
                "binaries_own": len(st.own),
                "binaries_runtime": st.runtime,
                "binaries_package_signed": st.package_signed,
                "secret_sources": len(st.sources),
                "secrets_skipped": dict(scanner.skipped),
                "skipped": len(st.skipped),
                "total_s": round(time.monotonic() - started, 2),
            },
        )

    # ------------------------------------------------------------------ girdi türleri
    def _folder(self, root: Path, st: _State) -> None:
        files = sorted(_walk(root, st), key=lambda p: p.relative_to(root).as_posix().casefold())
        rels = {p.relative_to(root).as_posix().casefold() for p in files}
        st.file_names.extend(rels)
        has_jvm = any(PurePosixPath(n).name == "jvm.dll" for n in rels)
        has_qt = any(PurePosixPath(n).name in {"qt5core.dll", "qt6core.dll"} for n in rels)
        runtime_rels: set[str] = set()
        for path in files:
            rel = path.relative_to(root).as_posix()
            parts = {part.casefold() for part in PurePosixPath(rel).parts[:-1]}
            if (has_jvm and parts & RUNTIME_DIRS) or (has_qt and parts & QT_PLUGIN_DIRS):
                # jpackage/jlink Java çalışma zamanı ya da Qt eklentisi: uygulamanın kendi ikilisi değil.
                runtime_rels.add(rel)
            if rel.casefold() == "lib/modules" or rel.casefold().endswith("/lib/modules"):
                _scan_jimage(path, st)
        if PACKAGE_SIGNATURE in rels:
            st.signed_packages.append("")
        manifest = root / "AppxManifest.xml"
        if manifest.is_file():
            self._manifest(ExtractedFile("AppxManifest.xml", _read(manifest, st)), st)
        for path in files:
            rel = path.relative_to(root).as_posix()
            suffix = path.suffix.lower()
            if rel in runtime_rels:
                if suffix in PE_SUFFIXES:
                    st.runtime += 1
                continue
            if suffix in SUPPORTED_SUFFIXES or suffix == ".asar" or _is_text(rel):
                if time.monotonic() > st.deadline:
                    st.timed_out += 1
                    continue
                self._file(ExtractedFile(rel, _read(path, st)), st, depth=0, siblings=frozenset(rels))

    def _file(self, item: ExtractedFile, st: _State, *, depth: int, siblings: frozenset[str]) -> None:
        st.file_names.append(item.rel_path)
        if time.monotonic() > st.deadline:
            st.timed_out += 1
            return
        suffix = PurePosixPath(item.rel_path.rsplit("!/", 1)[-1]).suffix.lower()
        if not item.data:
            return
        if suffix in PE_SUFFIXES:
            self._pe(item, st, depth=depth, siblings=siblings)
        elif suffix == ".msi":
            self._msi(item, st, depth=depth)
        elif suffix in PACKAGE_SUFFIXES:
            self._package(item, st, depth=depth)
        elif suffix == ".asar":
            report = electron.analyze_asar(item.data, item.rel_path)
            st.findings += report.findings
            st.skipped += report.skipped
            for path, text in report.scripts:
                st.sources.append(SecretSource(f"{item.rel_path}!/{path}", "script", text))
                st.urls += find_urls([text])
        elif _is_text(item.rel_path):
            text = item.data[:MAX_TEXT_FILE_BYTES].decode("utf-8", errors="replace")
            st.sources.append(SecretSource(item.rel_path, "text", text))
            st.urls += find_urls([text])

    def _pe(self, item: ExtractedFile, st: _State, *, depth: int, siblings: frozenset[str]) -> None:
        name = PurePosixPath(item.rel_path.rsplit("!/", 1)[-1]).name.casefold()
        if any(fnmatch.fnmatch(name, pat) for pat in RUNTIME_NAMES):
            st.runtime += 1  # (W9b) adı çalışma zamanı: ayrıştırılmaz
            return
        # (W9b) Dizgeler çalışma zamanı denetiminden sonra çıkarılır: yüzlerce çerçeve DLL'i taranmaz.
        report = pe.analyze_pe(item.data, item.rel_path, today=st.today, strings=False)
        st.skipped += report.skipped
        if report.skipped and not report.machine:
            return  # PE değil ya da bozuk
        if (report.company or "").strip().rstrip(".").casefold() in RUNTIME_COMPANIES:
            st.runtime += 1
            return
        if len(st.own) >= MAX_OWN_BINARIES:
            st.skipped.append(f"{item.rel_path}: kendi ikilisi sınırı aşıldı ({MAX_OWN_BINARIES})")
            return
        st.own.append(item.rel_path)
        findings = report.findings
        if any(item.rel_path.casefold().startswith(prefix) for prefix in st.signed_packages):
            kept = [f for f in findings if f.candidate.rule_id != "STATIC-WIN-006"]
            st.package_signed += int(len(kept) < len(findings))
            findings = kept
        if (
            report.is_apphost
            and f"{PurePosixPath(item.rel_path).with_suffix('.dll').as_posix().casefold()}" in (siblings)
        ):
            findings = [f for f in findings if f.candidate.rule_id not in HARDENING_RULES]
        st.findings += findings
        strings = extract_strings(item.data)
        if strings:
            st.flags.extend(f for f in find_cli_flags(strings) if f not in st.flags)
            st.schemes.update(find_schemes(strings))
            st.sources.append(SecretSource(item.rel_path, "strings", "\n".join(strings)))
            st.urls += find_urls(strings)
        if name.endswith(".exe") and not report.is_dll and st.main_exe is None and depth == 0:
            st.main_exe = item.rel_path
        if report.is_dotnet or report.has_bundle:
            loaded = dotnet.load(item.data)
            net = dotnet.analyze_dotnet(item.data, item.rel_path, loaded)
            st.dotnet_refs.extend(dotnet.assembly_refs(item.data, loaded))
            st.constants += il.extract(item.data, item.rel_path, loaded)
            st.findings += net.findings
            st.skipped += net.skipped
            if net.user_strings:
                st.flags.extend(f for f in find_cli_flags(net.user_strings) if f not in st.flags)
                st.schemes.update(find_schemes(net.user_strings))
                st.sources.append(SecretSource(item.rel_path, "#US", "\n".join(net.user_strings)))
                st.urls += find_urls(net.user_strings)
            if net.bundle_entries:
                if depth >= MAX_NESTED_DEPTH:
                    st.skipped.append(f"{item.rel_path}: iç içe paket derinliği sınırı ({MAX_NESTED_DEPTH})")
                else:
                    inner = frozenset(e.rel_path.casefold() for e in net.bundle_entries)
                    for entry in net.bundle_entries:
                        self._file(entry, st, depth=depth + 1, siblings=inner)

    def _msi(self, item: ExtractedFile, st: _State, *, depth: int) -> None:
        report = msi.analyze_msi(item.data, item.rel_path, st.deadline)
        st.findings += report.findings
        st.skipped += report.skipped
        if report.strings:
            st.schemes.update(find_schemes(report.strings))
            st.sources.append(SecretSource(item.rel_path, "tables", "\n".join(report.strings)))
            st.urls += find_urls(report.strings)
        if depth == 0:
            st.identity = st.identity or report.product_name
            st.version = st.version or report.product_version
        if report.files:
            if depth >= MAX_NESTED_DEPTH:
                st.skipped.append(f"{item.rel_path}: iç içe paket derinliği sınırı ({MAX_NESTED_DEPTH})")
                return
            inner = frozenset(f.rel_path.casefold() for f in report.files)
            for entry in report.files:
                self._file(entry, st, depth=depth + 1, siblings=inner)

    def _package(self, item: ExtractedFile, st: _State, *, depth: int) -> None:
        try:
            archive = zipfile.ZipFile(io.BytesIO(item.data))
            infos = archive.infolist()
            check_zip_infos(infos, item.rel_path)
        except (zipfile.BadZipFile, UnsafeArchive, OSError) as exc:
            st.skipped.append(f"{item.rel_path}: paket açılamadı ({exc})")
            return
        with archive:
            members = [i for i in infos if not i.is_dir()]
            if any(i.filename.casefold() == PACKAGE_SIGNATURE for i in members):
                st.signed_packages.append(f"{item.rel_path}!/".casefold())
            names = frozenset(f"{item.rel_path}!/{i.filename}".casefold() for i in members)
            for info in sorted(members, key=lambda i: i.filename.casefold()):
                inner_name = info.filename
                suffix = PurePosixPath(inner_name).suffix.lower()
                rel = f"{item.rel_path}!/{inner_name}"
                wanted = (
                    inner_name.casefold() == "appxmanifest.xml"
                    or suffix in PE_SUFFIXES | PACKAGE_SUFFIXES
                    or suffix == ".asar"
                    or _is_text(inner_name)
                )
                if not wanted:
                    continue
                if info.file_size > MAX_PE_BYTES:
                    st.skipped.append(f"{rel}: boyut sınırı aşıldı")
                    continue
                try:
                    data = archive.read(info)
                except (zipfile.BadZipFile, OSError, RuntimeError, ValueError) as exc:
                    st.skipped.append(f"{rel}: okunamadı ({type(exc).__name__})")
                    continue
                if inner_name.casefold() == "appxmanifest.xml":
                    self._manifest(ExtractedFile(rel, data), st)
                elif suffix in PACKAGE_SUFFIXES:
                    if depth >= MAX_NESTED_DEPTH:
                        st.skipped.append(f"{rel}: iç içe paket derinliği sınırı ({MAX_NESTED_DEPTH})")
                    else:
                        self._package(ExtractedFile(rel, data), st, depth=depth + 1)
                else:
                    self._file(ExtractedFile(rel, data), st, depth=depth + 1, siblings=names)

    def _manifest(self, item: ExtractedFile, st: _State) -> None:
        report = msix.analyze_manifest(item.data, item.rel_path)
        st.findings += report.findings
        st.skipped += report.skipped
        st.protocols.update(report.protocols)
        st.file_types.update(report.file_types)
        st.identity = st.identity or report.identity
        if report.strings:
            st.schemes.update(find_schemes(report.strings))
            st.sources.append(SecretSource(item.rel_path, "manifest", "\n".join(report.strings)))
            st.urls += find_urls(report.strings)


# ---------------------------------------------------------------------- yardımcılar
def _walk(root: Path, st: _State) -> Iterator[Path]:
    """Sembolik bağlantı ve junction izlenmez (W4 kopya kuralı)."""
    is_junction: Any = getattr(os.path, "isjunction", None)
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        current = Path(dirpath)
        kept = []
        for d in sorted(dirnames):
            full = current / d
            if os.path.islink(full) or (is_junction is not None and is_junction(full)):
                st.skipped.append(f"{full.relative_to(root).as_posix()}: bağlantı izlenmedi")
                continue
            kept.append(d)
        dirnames[:] = kept
        for f in sorted(filenames):
            full = current / f
            if not os.path.islink(full):
                yield full


def _read(path: Path, st: _State) -> bytes:
    try:
        size = path.stat().st_size
        if size > MAX_PE_BYTES:
            st.skipped.append(f"{path.name}: {size // 1024**2} MB, boyut sınırı aşıldı")
            return b""
        return path.read_bytes()
    except OSError as exc:
        st.skipped.append(f"{path.name}: okunamadı ({type(exc).__name__})")
        return b""


def _is_text(rel: str) -> bool:
    return PurePosixPath(rel.rsplit("!/", 1)[-1]).suffix.lower() in TEXT_SUFFIXES


def _hosts(urls: list[str]) -> list[str]:
    out = set()
    for url in urls:
        try:
            host = (urlsplit(url).hostname or "").lower()
        except ValueError:
            continue
        if host and "." in host and not any(host == n or host.endswith("." + n) for n in _NOISE_HOSTS):
            out.add(host)
    return sorted(out)


def _dedup_sorted(findings: list[StaticFinding]) -> list[StaticFinding]:
    seen: dict[tuple[str, str], StaticFinding] = {}
    for f in findings:
        seen.setdefault((f.candidate.rule_id, f.candidate.fingerprint_key), f)
    return sorted(seen.values(), key=lambda f: (f.candidate.rule_id, f.location.file, f.location.element))


def _scan_jimage(path: Path, st: _State) -> None:
    """(W9) jlink imajı (`lib/modules`, sihirli sayı 0xCAFEDADA küçük sonlu) JavaFX modülü içeriyor mu?
    JabRef gibi jpackage uygulamalarında JavaFX ayrı dosya olarak gelmez."""
    try:
        with path.open("rb") as stream:
            data = stream.read(MAX_JIMAGE_SCAN_BYTES)
    except OSError:
        return
    if len(data) >= 4 and int.from_bytes(data[:4], "little") == JIMAGE_MAGIC and b"javafx.graphics" in data:
        st.file_names.append("<jimage>/javafx.graphics")


def _group_hardening(findings: list[StaticFinding], main_exe: str | None) -> list[StaticFinding]:
    """(W9) Ana exe dışındaki ikililerin sertleştirme/imza/içe aktarma bulguları kural başına tek bulgu olur
    (ShareX'te 184 ayrı imzasız DLL bulgusu vardı). Parmak izi dosya sırasından bağımsızdır."""
    grouped: dict[str, list[StaticFinding]] = {}
    kept: list[StaticFinding] = []
    for finding in findings:
        rid = finding.candidate.rule_id
        if rid not in GROUPED_RULES or finding.location.file == main_exe:
            kept.append(finding)
        else:
            grouped.setdefault(rid, []).append(finding)
    for rid, items in grouped.items():
        first = items[0]
        names = sorted({f.location.file for f in items})
        count = len(names)
        extra = f", … ve {count - 20} daha" if count > 20 else ""
        candidate = first.candidate.model_copy(
            update={
                "title": f"{first.candidate.title} ({count} ikili)",
                "description": (
                    f"{first.candidate.description}\n\nEtkilenen ikililer: {', '.join(names[:20])}{extra}"
                ),
                "fingerprint_key": f"group|{rid}",
            }
        )
        kept.append(
            StaticFinding(candidate=candidate, location=StaticLocation(file=names[0], element=f"+{count}"))
        )
    return kept


def _limitations(st: _State) -> list[str]:
    out = []
    if st.runtime:
        out.append(
            f"{st.runtime} çalışma zamanı ikilisi "
            "(Microsoft, VC++/.NET, Java, Qt, Flutter, Chromium bileşenleri) incelenmedi."
        )
    for line in st.skipped[:MAX_LIMITATION_LINES]:
        out.append(f"Atlandı: {line}")
    if len(st.skipped) > MAX_LIMITATION_LINES:
        out.append(f"… ve {len(st.skipped) - MAX_LIMITATION_LINES} atlama daha.")
    return out
