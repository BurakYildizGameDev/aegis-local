"""Manifest kuralları — TDD-2 §8.2 (`STATIC-AND-001` … `016`) ve `DynamicHints` bileşen/deep link kısmı.

Kurallar ayrıştırılmış ağaç üzerinde çalışır (`xml.etree.ElementTree` arayüzü; androguard'ın lxml ağacı
da aynı arayüzü sunar). Böylece birim testleri küçük sentetik manifest metinleriyle yazılır.

Exported mantığı (TDD-2 §8.2 sözde kod, `is_exported`):
- `android:exported` varsa onun değeri;
- yoksa provider için `targetSdk <= 16` → TRUE, sonrası FALSE;
- diğerleri: intent-filter yoksa FALSE; varsa `targetSdk >= 31` → belirsiz (None; Android 12+ kurulum
  zaten reddederdi), `< 31` → TRUE.
Kapalı bileşen (`android:enabled="false"`) hiçbir kurala girmez: başka uygulama onu başlatamaz. Uygulama
çalışırken açabilir, bu yüzden adları raporun sınırlamalarına yazılır.
İzin koruması: bileşenin (yoksa uygulamanın) izni tanımlı ve o iznin düzeyi normal değil.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

from aegis.core.findings import Confidence, component_link
from aegis.core.hints import ComponentHint, IntentFilterHint, StaticFinding, StaticLocation
from aegis.static.base import finding

ANDROID_NS = "http://schemas.android.com/apk/res/android"
_A = f"{{{ANDROID_NS}}}"
MANIFEST = "AndroidManifest.xml"

KINDS = {"activity": "activity", "activity-alias": "activity", "service": "service", "receiver": "receiver"}
SENSITIVE_NAME = re.compile(r"(?i)admin|debug|settings|payment")
# protectionLevel taban değerleri (android.content.pm.PermissionInfo)
_LEVELS = {0: "normal", 1: "dangerous", 2: "signature", 3: "signatureOrSystem", 4: "internal"}
DANGEROUS_PERMISSIONS = frozenset(
    {
        "android.permission.READ_SMS",
        "android.permission.RECEIVE_SMS",
        "android.permission.SEND_SMS",
        "android.permission.SYSTEM_ALERT_WINDOW",
        "android.permission.REQUEST_INSTALL_PACKAGES",
        "android.permission.QUERY_ALL_PACKAGES",
        "android.permission.MANAGE_EXTERNAL_STORAGE",
        "android.permission.READ_CONTACTS",
        "android.permission.WRITE_CONTACTS",
        "android.permission.ACCESS_BACKGROUND_LOCATION",
        "android.permission.READ_CALL_LOG",
        "android.permission.PROCESS_OUTGOING_CALLS",
        "android.permission.BIND_ACCESSIBILITY_SERVICE",
        "android.permission.BIND_DEVICE_ADMIN",
        "android.permission.READ_PHONE_NUMBERS",
        "android.permission.RECORD_AUDIO",
        "android.permission.CAMERA",
        "android.permission.READ_MEDIA_IMAGES",
        "android.permission.READ_EXTERNAL_STORAGE",
        "android.permission.WRITE_EXTERNAL_STORAGE",
    }
)
_FILE_PROVIDERS = {"androidx.core.content.FileProvider", "android.support.v4.content.FileProvider"}
_FILE_PROVIDER_META = "android.support.FILE_PROVIDER_PATHS"

# "@7F120001" ya da "@xml/paths" → (dosya, kök öğe). Çözülemezse None.
XmlResolver = Callable[[str], tuple[str, ET.Element] | None]
# "@7F1301B8" → metin değeri. Çözülemezse ya da cihaza göre değişiyorsa None.
ValueResolver = Callable[[str], str | None]
_RESOLVED_ATTRS = (
    "enabled",
    "exported",
    "permission",
    "authorities",
    "autoVerify",
    "scheme",
    "host",
    "path",
    "pathPrefix",
    "pathPattern",
)


def attr(el: ET.Element, name: str) -> str | None:
    value = el.get(_A + name)
    return value if value is not None else el.get(name)


def flag(el: ET.Element, name: str) -> bool | None:
    """'true'/'false' → bool; kaynak referansı (`@7F05…`) ya da yok → None."""
    value = attr(el, name)
    if value is None:
        return None
    lowered = value.strip().lower()
    if lowered in {"true", "1", "0xffffffff", "-1"}:
        return True
    if lowered in {"false", "0", "0x0"}:
        return False
    return None


def protection_level(value: str | None) -> str:
    """`0x00000002` (AXML) ya da `signature|privileged` (metin) → taban düzey adı."""
    if value is None or not value.strip():
        return "normal"
    text = value.strip()
    try:
        return _LEVELS.get(int(text, 0) & 0xF, "normal")
    except ValueError:
        return text.split("|")[0].strip()


@dataclass
class Manifest:
    root: ET.Element
    target_sdk: int | None = None
    min_sdk: int | None = None
    resolve_xml: XmlResolver | None = None
    resolve_value: ValueResolver | None = None
    package: str = ""
    permissions: dict[str, str] = field(default_factory=dict)  # bu APK'nın tanımladığı izin → düzey

    def __post_init__(self) -> None:
        self._resolve_references()
        self.package = self.package or (self.root.get("package") or "")
        sdk = self.root.find("uses-sdk")
        if sdk is not None:
            self.target_sdk = (
                self.target_sdk if self.target_sdk is not None else _int(attr(sdk, "targetSdkVersion"))
            )
            self.min_sdk = self.min_sdk if self.min_sdk is not None else _int(attr(sdk, "minSdkVersion"))
        if self.target_sdk is None:
            self.target_sdk = self.min_sdk
        for perm in self.root.findall("permission"):
            name = attr(perm, "name")
            if name:
                self.permissions[name] = protection_level(attr(perm, "protectionLevel"))

    def _resolve_references(self) -> None:
        """Bileşenlerin kaynaktan gelen değerleri (`authorities="@string/…"`) metne çevrilir."""
        if self.resolve_value is None:
            return
        for component in self.application:
            for el in component.iter():
                for name in _RESOLVED_ATTRS:
                    value = attr(el, name)
                    if value and value.startswith("@") and (found := self.resolve_value(value)) is not None:
                        el.set(_A + name if el.get(_A + name) is not None else name, found)

    @property
    def application(self) -> ET.Element:
        app = self.root.find("application")
        return app if app is not None else ET.Element("application")

    def full_name(self, name: str) -> str:
        if name.startswith("."):
            return self.package + name
        if "." not in name and self.package:
            return f"{self.package}.{name}"
        return name

    def components(self) -> Iterator[tuple[str, ET.Element]]:
        """Açık bileşenler."""
        return ((kind, el) for kind, el in self._declared() if flag(el, "enabled") is not False)

    def disabled_exported(self) -> list[str]:
        """Dışa açık ama kapalı bileşenler."""
        return sorted(
            self.full_name(attr(el, "name") or "?")
            for kind, el in self._declared()
            if flag(el, "enabled") is False and is_exported(el, kind, self.target_sdk)
        )

    def _declared(self) -> Iterator[tuple[str, ET.Element]]:
        for el in self.application:
            tag = el.tag if isinstance(el.tag, str) else ""
            if tag in KINDS:
                yield KINDS[tag], el
            elif tag == "provider":
                yield "provider", el


def _int(value: str | None) -> int | None:
    if value is None:
        return None
    try:
        return int(value, 0)
    except ValueError:
        return None


# ---------------------------------------------------------------- exported ve izin mantığı
def is_exported(el: ET.Element, kind: str, target_sdk: int | None) -> bool | None:
    explicit = flag(el, "exported")
    if explicit is not None:
        return explicit
    if attr(el, "exported") is not None:
        return None  # kaynak referansı: derleme varyantına bağlı
    if kind == "provider":
        return target_sdk is not None and target_sdk <= 16
    if el.find("intent-filter") is None:
        return False
    if target_sdk is not None and target_sdk >= 31:
        return None  # Android 12+: exported zorunlu; olmadan kurulum başarısız olurdu
    return True


def _permissions_of(el: ET.Element, kind: str, app: ET.Element) -> list[str]:
    names = [attr(el, "permission")]
    if kind == "provider":
        names += [attr(el, "readPermission"), attr(el, "writePermission")]
    found = [n for n in names if n]
    if not found and attr(app, "permission"):
        found.append(str(attr(app, "permission")))
    return found


def permission_protected(el: ET.Element, kind: str, manifest: Manifest) -> bool:
    """İzin tanımlı ve düzeyi `normal` değil. Bu APK'nın tanımlamadığı izinler (sistem `BIND_*` izinleri,
    başka bir uygulamanın izni) koruyucu sayılır: düzeylerini statik olarak bilemeyiz."""
    names = _permissions_of(el, kind, manifest.application)
    if not names:
        return False
    one_way = (attr(el, "readPermission") is None) != (attr(el, "writePermission") is None)
    if kind == "provider" and one_way and attr(el, "permission") is None:
        return False  # yalnızca okuma ya da yalnızca yazma korunuyor: diğer yön açık
    return all(manifest.permissions.get(n, "signature") != "normal" for n in names)


def is_launcher(el: ET.Element) -> bool:
    for flt in el.findall("intent-filter"):
        actions = {attr(a, "name") for a in flt.findall("action")}
        categories = {attr(c, "name") for c in flt.findall("category")}
        if "android.intent.action.MAIN" in actions and categories & {
            "android.intent.category.LAUNCHER",
            "android.intent.category.LEANBACK_LAUNCHER",
        }:
            return True
    return False


# Sistemin uygulamaya giriş noktaları: Ayarlar'daki "uygulama ayarları" bağlantısı, veri kullanımı,
# bildirim ayarları, hızlı ayar kutucuğu, klavye/hesap ayarları (MAIN, LAUNCHER'sız). Bu yollarla dışa açılan
# bir "Settings" ekranı tasarım gereğidir; adı yüzünden "hassas" sayılmaz (A17: Feeder, Fossify Notes, Markor,
# KeePassDX).
SYSTEM_ENTRY_ACTIONS = frozenset(
    {
        "android.intent.action.APPLICATION_PREFERENCES",
        "android.intent.action.MANAGE_NETWORK_USAGE",
        "android.intent.action.MAIN",
        "android.service.quicksettings.action.QS_TILE_PREFERENCES",
        "android.settings.NOTIFICATION_POLICY_ACCESS_SETTINGS",
        # Ana ekrana widget eklenirken başlatıcı açar: dışa açık olması zorunlu (A17 geniş tur).
        "android.appwidget.action.APPWIDGET_CONFIGURE",
    }
)

# Sistemin bağlandığı servisler: dışa açık olmak zorundadır ve erişimi kendileri ya da çerçeve denetler.
# Yalnızca bu eylemlerle açılan servis STATIC-AND-005 sayılmaz.
# - Medya oynatıcıları: sistem arayüzü, Android Auto, saat ve kulaklıklar bağlanır; erişimi servis
#   `onGetRoot`/`onConnect`'te denetler (A17 geniş tur: müzik ve sesli kitap uygulamaları).
# - Hesap doğrulayıcı ve senkronizasyon bağdaştırıcısı: AccountManager ve SyncManager bağlanır;
#   AbstractAccountAuthenticator çağıranın ACCOUNT_MANAGER (imza) iznini denetler (A17 körlemesine tur).
SYSTEM_BOUND_SERVICE_ACTIONS = frozenset(
    {
        "android.media.browse.MediaBrowserService",
        "androidx.media3.session.MediaSessionService",
        "androidx.media3.session.MediaLibraryService",
        "android.accounts.AccountAuthenticator",
        "android.content.SyncAdapter",
    }
)

# Sistem bileşenlerinin ayar ekranı: servisin meta-data XML'indeki `settingsActivity`'yi sistem (duvar kâğıdı
# seçici, ekran koruyucu ayarları, klavye ve erişilebilirlik ayarları) başlatır, bu yüzden dışa açıktır
# (A17 körlemesine tur: canlı duvar kâğıtlarının "WallpaperSettings" ekranı).
_SETTINGS_META = frozenset(
    {"android.service.wallpaper", "android.service.dream", "android.view.im", "android.accessibilityservice"}
)


def system_settings_activities(manifest: Manifest) -> frozenset[str]:
    """Sistemin ayar ekranı olarak açtığı etkinlikler (tam adlarıyla)."""
    if manifest.resolve_xml is None:
        return frozenset()
    found: set[str] = set()
    for kind, el in manifest.components():
        if kind != "service":
            continue
        for meta in el.findall("meta-data"):
            ref = attr(meta, "resource")
            if attr(meta, "name") not in _SETTINGS_META or not ref:
                continue
            resolved = manifest.resolve_xml(ref)
            activity = attr(resolved[1], "settingsActivity") if resolved is not None else None
            if activity:
                found.add(manifest.full_name(activity))
    return frozenset(found)


def system_entry_only(el: ET.Element, allowed: frozenset[str] = SYSTEM_ENTRY_ACTIONS) -> bool:
    """Bileşenin bütün intent filtreleri yalnızca sistemin giriş eylemlerinden oluşuyor."""
    filters = el.findall("intent-filter")
    if not filters:
        return False
    return all({attr(a, "name") for a in flt.findall("action")} <= allowed for flt in filters)


def intent_filters(el: ET.Element) -> tuple[IntentFilterHint, ...]:
    out = []
    for flt in el.findall("intent-filter"):
        data = flt.findall("data")
        paths = [
            p
            for d in data
            for key, prefix in (
                ("path", ""),
                ("pathPrefix", ""),
                ("pathPattern", "~"),
                ("pathAdvancedPattern", "~"),
            )
            if (p := (prefix + v) if (v := attr(d, key)) else None)
        ]
        out.append(
            IntentFilterHint(
                actions=tuple(sorted({a for x in flt.findall("action") if (a := attr(x, "name"))})),
                categories=tuple(sorted({c for x in flt.findall("category") if (c := attr(x, "name"))})),
                schemes=tuple(sorted({s for d in data if (s := attr(d, "scheme"))})),
                hosts=tuple(sorted({h for d in data if (h := attr(d, "host"))})),
                paths=tuple(sorted(set(paths))),
                mime_types=tuple(sorted({m for d in data if (m := attr(d, "mimeType"))})),
            )
        )
    return tuple(out)


def deep_link_patterns(flt: IntentFilterHint) -> list[str]:
    if "android.intent.action.VIEW" not in flt.actions or not flt.schemes:
        return []
    hosts = flt.hosts or ("*",)
    paths = [p.lstrip("~") for p in flt.paths] or ["*"]
    out = []
    for scheme in flt.schemes:
        for host in hosts:
            for path in paths:
                tail = path if path.startswith("/") or path == "*" else "/" + path
                out.append(f"{scheme}://{host}{'' if tail == '*' else tail}{'/*' if tail == '*' else ''}")
    return out


# ---------------------------------------------------------------- konum yardımcıları
def excerpt(el: ET.Element, limit: int = 300) -> str:
    """Öğenin açılış etiketi, `android:` önekiyle (alt öğeler yok)."""
    parts = []
    for key, value in el.attrib.items():
        name = key.replace(_A, "android:") if key.startswith(_A) else key
        parts.append(f'{name}="{value}"')
    text = f"<{el.tag}{' ' if parts else ''}{' '.join(parts)}>"
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _loc(manifest: Manifest, kind: str, el: ET.Element) -> StaticLocation:
    name = manifest.full_name(attr(el, "name") or "?")
    return StaticLocation(file=MANIFEST, element=f"{kind} {name}", excerpt=excerpt(el))


# ---------------------------------------------------------------- kurallar
def evaluate(
    manifest: Manifest, *, debug_signed: bool | None, required_target_sdk: int
) -> list[StaticFinding]:
    out: list[StaticFinding] = []
    app = manifest.application
    app_loc = StaticLocation(file=MANIFEST, element="application", excerpt=excerpt(app))

    if flag(app, "debuggable") and debug_signed is False:
        out.append(
            finding(
                "STATIC-AND-001",
                "Release imzalı paket debuggable",
                '`android:debuggable="true"` ve paket debug sertifikasıyla imzalı değil: herkes `run-as` ile '
                "uygulamanın verisine erişebilir ve hata ayıklayıcı bağlayabilir.",
                app_loc,
                cwe="CWE-489",
                masvs="MASVS-RESILIENCE-2",
            )
        )

    backup = flag(app, "allowBackup")
    rules = attr(app, "fullBackupContent") or attr(app, "dataExtractionRules")
    if backup or (attr(app, "allowBackup") is None and not rules and (manifest.target_sdk or 0) < 31):
        why = "açıkça `true`" if backup else "belirtilmemiş (varsayılan açık) ve yedekleme kuralı yok"
        out.append(
            finding(
                "STATIC-AND-002",
                "Uygulama verisi yedeklemeye açık (allowBackup)",
                f"`android:allowBackup` {why}: uygulama verisi `adb backup`/bulut yedeğiyle cihaz dışına "
                "çıkabilir. Gerekmiyorsa `false` yapın ya da `dataExtractionRules` ile hassas dosyaları "
                "dışlayın.",
                app_loc,
                cwe="CWE-530",
                masvs="MASVS-STORAGE-2",
            )
        )

    if flag(app, "usesCleartextTraffic"):
        out.append(
            finding(
                "STATIC-AND-003",
                "Şifresiz HTTP trafiğine izin veriliyor (usesCleartextTraffic)",
                '`android:usesCleartextTraffic="true"`: uygulama HTTP ile konuşabilir; trafik ağdaki herkes '
                "tarafından okunabilir ve değiştirilebilir.",
                app_loc,
                cwe="CWE-319",
                masvs="MASVS-NETWORK-1",
            )
        )

    out += _component_rules(manifest)
    out += _sdk_rules(manifest, required_target_sdk)
    out += _permission_rules(manifest)
    return out


def _component_rules(manifest: Manifest) -> list[StaticFinding]:
    out: list[StaticFinding] = []
    plain_activities: list[str] = []
    settings = system_settings_activities(manifest)
    for kind, el in manifest.components():
        first = len(out)
        exported = is_exported(el, kind, manifest.target_sdk)
        protected = permission_protected(el, kind, manifest)
        name = manifest.full_name(attr(el, "name") or "?")
        loc = _loc(manifest, kind, el)
        if exported and not protected:
            if kind == "activity" and not is_launcher(el):
                simple = name.rsplit(".", 1)[-1]
                if SENSITIVE_NAME.search(simple) and not system_entry_only(el) and name not in settings:
                    out.append(
                        finding(
                            "STATIC-AND-004-SENSITIVE",
                            f"Hassas adlı Activity dışa açık: {simple}",
                            f"`{name}` izin korumasız exported: cihazdaki herhangi bir uygulama onu (ve "
                            "verdiği extra'larla) doğrudan başlatabilir. Adı yönetim/hata ayıklama/ödeme "
                            "işlevine işaret ediyor; giriş ekranını atlatma riski.",
                            loc,
                            cwe="CWE-926",
                            masvs="MASVS-PLATFORM-1",
                        )
                    )
                else:
                    plain_activities.append(name)
            elif kind == "service":
                if not system_entry_only(el, SYSTEM_BOUND_SERVICE_ACTIONS):
                    out.append(_exported("STATIC-AND-005", "Service", name, loc))
            elif kind == "receiver":
                out.append(_exported("STATIC-AND-006", "BroadcastReceiver", name, loc))
            elif kind == "provider":
                out.append(
                    finding(
                        "STATIC-AND-007",
                        f"ContentProvider izin korumasız dışa açık: {name.rsplit('.', 1)[-1]}",
                        f"`{name}` (authorities: {attr(el, 'authorities') or '?'}) exported ve `permission`/"
                        "`readPermission`/`writePermission` yok (ya da yalnızca bir yön korunuyor): "
                        "cihazdaki her uygulama verisini sorgulayabilir.",
                        loc,
                        cwe="CWE-926",
                        masvs="MASVS-PLATFORM-1",
                    )
                )
        if kind == "provider":
            out += _provider_rules(manifest, el, name, loc)
        if kind == "activity":
            out += _activity_rules(el, name, loc)
        if exported is not False:
            out += _deep_link_rules(el, name, loc)
        # Dinamik fazın aynı bileşendeki bulgusu bu bulgulara bağlanır (ADR 0028).
        link = {"link_key": component_link(name)}
        out[first:] = [
            f.model_copy(update={"candidate": f.candidate.model_copy(update=link)}) for f in out[first:]
        ]
    if plain_activities:
        out.append(
            finding(
                "STATIC-AND-004",
                f"{len(plain_activities)} Activity izin korumasız dışa açık",
                "Başlatıcı dışında exported ve izin korumasız Activity'ler (dinamik fazda doğrudan "
                "başlatılır): " + ", ".join(sorted(plain_activities)),
                StaticLocation(
                    file=MANIFEST, element="activities", excerpt=", ".join(sorted(plain_activities))[:300]
                ),
                key="exported-activities",
                cwe="CWE-926",
                masvs="MASVS-PLATFORM-1",
            )
        )
    return out


def _exported(rule: str, what: str, name: str, loc: StaticLocation) -> StaticFinding:
    return finding(
        rule,
        f"{what} izin korumasız dışa açık: {name.rsplit('.', 1)[-1]}",
        f"`{name}` exported ve izinle korunmuyor: cihazdaki herhangi bir uygulama ona intent gönderebilir. "
        'Gerekmiyorsa `android:exported="false"`, gerekiyorsa `signature` düzeyli bir izin ekleyin.',
        loc,
        cwe="CWE-926",
        masvs="MASVS-PLATFORM-1",
    )


def _provider_rules(
    manifest: Manifest, el: ET.Element, name: str, loc: StaticLocation
) -> list[StaticFinding]:
    out: list[StaticFinding] = []
    # FileProvider (ve alt sınıfları): grantUriPermissions zorunlu; paylaşılan yolları paths XML'i
    # belirler → 008 değil 009 değerlendirir.
    file_provider = (
        name in _FILE_PROVIDERS
        or (attr(el, "name") or "") in _FILE_PROVIDERS
        or any(attr(m, "name") == _FILE_PROVIDER_META for m in el.findall("meta-data"))
    )
    # DocumentsProvider: sistem belge seçicisi kullanıcının seçtiği belgeye izin verir; grantUriPermissions ve
    # MANAGE_DOCUMENTS izni platformun şartıdır (A17 geniş tur).
    documents = attr(el, "permission") == "android.permission.MANAGE_DOCUMENTS"
    if flag(el, "grantUriPermissions") and not file_provider and not documents:
        grants = el.findall("grant-uri-permission")
        broad = not grants or any(
            attr(g, "path") == "/"
            or attr(g, "pathPrefix") in {"/", ""}
            or attr(g, "pathPattern") in {".*", "/.*"}
            for g in grants
        )
        if broad:
            out.append(
                finding(
                    "STATIC-AND-008",
                    f"Provider geniş URI izni veriyor: {name.rsplit('.', 1)[-1]}",
                    f'`{name}` `grantUriPermissions="true"` ve izin tüm yolları kapsıyor: bir intent\'le '
                    "verilen geçici izin beklenenden fazla veriye erişim sağlayabilir.",
                    loc,
                    confidence=Confidence.LIKELY,
                    cwe="CWE-276",
                    masvs="MASVS-PLATFORM-1",
                )
            )
    if file_provider:
        for meta in el.findall("meta-data"):
            if attr(meta, "name") != _FILE_PROVIDER_META or manifest.resolve_xml is None:
                continue
            ref = attr(meta, "resource")
            resolved = manifest.resolve_xml(ref) if ref else None
            if resolved is None:
                continue
            path_file, root = resolved
            for entry in root:
                tag = entry.tag if isinstance(entry.tag, str) else ""
                path = attr(entry, "path")
                if tag == "root-path" or (tag == "external-path" and path in {".", "", "/"}):
                    out.append(
                        finding(
                            "STATIC-AND-009",
                            f"FileProvider çok geniş dizin paylaşıyor: <{tag}>",
                            f'`{path_file}` içindeki `<{tag} path="{path or ""}">` FileProvider ile cihazın '
                            "tüm dosya sistemini/harici depolamasını paylaşılabilir kılıyor.",
                            StaticLocation(
                                file=path_file,
                                element=f"{tag} {attr(entry, 'name') or ''}".strip(),
                                excerpt=excerpt(entry),
                            ),
                            cwe="CWE-22",
                            masvs="MASVS-PLATFORM-1",
                        )
                    )
    return out


def _activity_rules(el: ET.Element, name: str, loc: StaticLocation) -> list[StaticFinding]:
    affinity = attr(el, "taskAffinity")
    mode = (attr(el, "launchMode") or "").strip()
    if affinity and mode in {"singleTask", "2"}:
        return [
            finding(
                "STATIC-AND-013",
                f"Task hijacking ipucu: {name.rsplit('.', 1)[-1]}",
                f'`{name}` `launchMode=singleTask` ve `taskAffinity="{affinity}"`: kötü niyetli bir uygulama '
                "aynı affinity ile görev yığınına yerleşebilir (StrandHogg sınıfı).",
                loc,
                confidence=Confidence.POSSIBLE,
                cwe="CWE-1021",
                masvs="MASVS-PLATFORM-3",
            )
        ]
    return []


def _deep_link_rules(el: ET.Element, name: str, loc: StaticLocation) -> list[StaticFinding]:
    out: list[StaticFinding] = []
    custom: set[str] = set()
    for flt_el, flt in zip(el.findall("intent-filter"), intent_filters(el), strict=True):
        if "android.intent.action.VIEW" not in flt.actions:
            continue
        web = {s for s in flt.schemes if s in {"http", "https"}}
        if web and "android.intent.category.BROWSABLE" in flt.categories and not flag(flt_el, "autoVerify"):
            out.append(
                finding(
                    "STATIC-AND-015",
                    f"Doğrulanmamış App Link: {', '.join(flt.hosts) or '*'}",
                    f'`{name}` http/https bağlantılarını `android:autoVerify="true"` olmadan karşılıyor: '
                    "başka bir uygulama aynı bağlantıları sahiplenebilir (kullanıcıya seçim sorulur).",
                    StaticLocation(
                        file=MANIFEST,
                        element=f"{loc.element} {'/'.join(sorted(web))}://{','.join(flt.hosts)}",
                        excerpt=loc.excerpt,
                    ),
                    cwe="CWE-939",
                    masvs="MASVS-PLATFORM-1",
                )
            )
        custom |= {s for s in flt.schemes if s not in {"http", "https", "content", "file"}}
    if custom:
        out.append(
            finding(
                "STATIC-AND-016",
                f"Özel şemalı deep link: {', '.join(sorted(custom))}://",
                f"`{name}` özel şemalı bağlantıları karşılıyor ({', '.join(sorted(custom))}). Her "
                "uygulama bu şemaları kaydedebilir; parametreler güvenilmez girdi olarak ele alınmalı. "
                "Dinamik fazda fuzz edilir.",
                loc,
                masvs="MASVS-PLATFORM-1",
            )
        )
    return out


def _sdk_rules(manifest: Manifest, required: int) -> list[StaticFinding]:
    out: list[StaticFinding] = []
    sdk = manifest.root.find("uses-sdk")
    loc = StaticLocation(file=MANIFEST, element="uses-sdk", excerpt=excerpt(sdk) if sdk is not None else "")
    target = manifest.target_sdk
    if target is not None and target <= required - 2:
        out.append(
            finding(
                "STATIC-AND-011",
                f"Düşük targetSdkVersion: {target}",
                f"targetSdkVersion {target}, Play'in zorunlu seviyesinin ({required}) 2+ altında: yeni "
                "platform güvenlik davranışları (ör. örtük intent, arka plan kısıtları) uygulanmıyor.",
                loc,
                key="target-sdk",
                masvs="MASVS-CODE-3",
            )
        )
    if manifest.min_sdk is not None and manifest.min_sdk < 24:
        out.append(
            finding(
                "STATIC-AND-012",
                f"minSdkVersion {manifest.min_sdk} (< 24)",
                "Android 7 öncesi cihazlarda kullanıcı CA'larına varsayılan olarak güvenilir; ağ güvenliği "
                "yapılandırması bu cihazlarda uygulanmaz.",
                loc,
                key="min-sdk",
                masvs="MASVS-NETWORK-1",
            )
        )
    return out


def _permission_rules(manifest: Manifest) -> list[StaticFinding]:
    out: list[StaticFinding] = []
    used = sorted(
        {
            n
            for el in manifest.root.findall("uses-permission")
            if (n := attr(el, "name")) in DANGEROUS_PERMISSIONS
        }
    )
    if used:
        out.append(
            finding(
                "STATIC-AND-014",
                f"Hassas izinler: {len(used)}",
                "Uygulama şu hassas izinleri istiyor; her birinin işlevsel gerekçesini kontrol edin: "
                + ", ".join(p.rsplit(".", 1)[-1] for p in used),
                StaticLocation(file=MANIFEST, element="uses-permission", excerpt=", ".join(used)[:300]),
                key="dangerous-permissions",
                masvs="MASVS-PRIVACY-1",
            )
        )
    weak = {name for name, level in manifest.permissions.items() if level == "normal"}
    for kind, el in manifest.components():
        guarded = [n for n in _permissions_of(el, kind, manifest.application) if n in weak]
        if guarded and is_exported(el, kind, manifest.target_sdk) is not False:
            name = manifest.full_name(attr(el, "name") or "?")
            out.append(
                finding(
                    "STATIC-AND-010",
                    f"Bileşeni koruyan özel izin 'normal' düzeyde: {guarded[0]}",
                    f'`{name}` `{guarded[0]}` iznine bağlı, ama bu izin `protectionLevel="normal"`: herhangi '
                    "bir uygulama izni isteyip kurulumda otomatik alır; koruma yok sayılır.",
                    _loc(manifest, kind, el),
                    confidence=Confidence.LIKELY,
                    cwe="CWE-276",
                    masvs="MASVS-PLATFORM-1",
                )
            )
    return out


# ---------------------------------------------------------------- ipuçları
def component_hints(manifest: Manifest) -> list[ComponentHint]:
    """Dışa açık (ya da belirsiz) bileşenler — COMPONENTS fazının (A12) hedefleri."""
    out = []
    for kind, el in manifest.components():
        exported = is_exported(el, kind, manifest.target_sdk)
        if exported is False:
            continue
        authorities = tuple(a.strip() for a in (attr(el, "authorities") or "").split(";") if a.strip())
        out.append(
            ComponentHint(
                kind=kind,
                name=manifest.full_name(attr(el, "name") or "?"),
                exported=exported,
                permission_protected=permission_protected(el, kind, manifest),
                intent_filters=intent_filters(el),
                authorities=authorities,
            )
        )
    return out


def declared_activities(manifest: Manifest) -> list[str]:
    return [
        manifest.full_name(attr(el, "name") or "?")
        for kind, el in manifest.components()
        if kind == "activity"
    ]
