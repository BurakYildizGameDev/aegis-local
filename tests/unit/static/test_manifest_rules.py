"""Manifest kuralları — sentetik manifest metinleriyle (ayrıştırılmış ağaç düzeyinde), kural başına
pozitif + negatif; exported mantığı tablo testi (targetSdk × intent-filter × exported özniteliği)."""

from __future__ import annotations

import xml.etree.ElementTree as ET

import pytest

from aegis.static.android_rules.manifest import (
    Manifest,
    component_hints,
    declared_activities,
    deep_link_patterns,
    evaluate,
    intent_filters,
    is_exported,
    protection_level,
)

NS = 'xmlns:android="http://schemas.android.com/apk/res/android"'


def manifest(
    app_body: str = "", app_attrs: str = "", extra: str = "", target: int = 34, min_sdk: int = 26
) -> Manifest:
    text = (
        f'<manifest {NS} package="com.x"><uses-sdk android:minSdkVersion="{min_sdk}" '
        f'android:targetSdkVersion="{target}"/>{extra}<application {app_attrs}>{app_body}</application></manifest>'
    )
    return Manifest(root=ET.fromstring(text))


def rules(m: Manifest, *, debug_signed: bool | None = True, required: int = 36) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for f in evaluate(m, debug_signed=debug_signed, required_target_sdk=required):
        out.setdefault(f.candidate.rule_id, []).append(f.location.element)
    return out


def comp(tag: str = "activity", attrs: str = "", body: str = "") -> ET.Element:
    return ET.fromstring(f'<{tag} {NS} android:name=".A" {attrs}>{body}</{tag}>')


FILTER = '<intent-filter><action android:name="x.ACTION"/></intent-filter>'


@pytest.mark.parametrize(
    ("kind", "exported_attr", "has_filter", "target", "expected"),
    [
        ("activity", 'android:exported="true"', False, 34, True),
        ("activity", 'android:exported="false"', True, 30, False),
        ("activity", "", False, 30, False),
        ("activity", "", True, 30, True),  # < 31: intent-filter → exported
        ("activity", "", True, 31, None),  # ≥ 31: öznitelik zorunlu → belirsiz
        ("activity", "", False, 34, False),
        ("service", "", True, 25, True),
        ("receiver", "", True, 33, None),
        ("activity", 'android:exported="@7F050001"', True, 34, None),  # kaynak referansı
        ("provider", "", False, 16, True),  # ≤ 16 provider varsayılanı TRUE
        ("provider", "", False, 17, False),
        ("provider", "", True, 30, False),  # provider intent-filter'a bakılmaz
        ("provider", 'android:exported="true"', False, 34, True),
        ("activity", "", True, None, True),  # targetSdk bilinmiyor → eski davranış
    ],
)
def test_exported_table(
    kind: str, exported_attr: str, has_filter: bool, target: int | None, expected: bool | None
) -> None:
    el = comp(kind, exported_attr, FILTER if has_filter else "")
    assert is_exported(el, kind, target) is expected


def test_protection_level_decoding() -> None:
    assert protection_level("0x00000002") == "signature"
    assert protection_level("0x12") == "signature"  # signature|privileged bayrakları
    assert protection_level("0x00000000") == "normal"
    assert protection_level("signature|privileged") == "signature"
    assert protection_level(None) == "normal"


def test_debuggable_only_when_release_signed() -> None:
    m = manifest(app_attrs='android:debuggable="true"')
    assert "STATIC-AND-001" in rules(m, debug_signed=False)
    assert "STATIC-AND-001" not in rules(m, debug_signed=True)
    assert "STATIC-AND-001" not in rules(manifest(), debug_signed=False)


@pytest.mark.parametrize(
    ("attrs", "target", "hit"),
    [
        ('android:allowBackup="true"', 34, True),
        ('android:allowBackup="false"', 25, False),
        ("", 30, True),  # belirtilmemiş + < 31 + kural yok
        ("", 31, False),
        ('android:fullBackupContent="@xml/backup"', 30, False),
    ],
)
def test_allow_backup(attrs: str, target: int, hit: bool) -> None:
    assert ("STATIC-AND-002" in rules(manifest(app_attrs=attrs, target=target))) is hit


def test_cleartext_traffic() -> None:
    assert "STATIC-AND-003" in rules(manifest(app_attrs='android:usesCleartextTraffic="true"'))
    assert "STATIC-AND-003" not in rules(manifest(app_attrs='android:usesCleartextTraffic="false"'))


LAUNCHER = (
    '<intent-filter><action android:name="android.intent.action.MAIN"/>'
    '<category android:name="android.intent.category.LAUNCHER"/></intent-filter>'
)


def test_exported_activities_launcher_and_sensitive() -> None:
    body = (
        f'<activity android:name=".Main" android:exported="true">{LAUNCHER}</activity>'
        '<activity android:name=".ExportedDebugActivity" android:exported="true"/>'
        '<activity android:name=".Share" android:exported="true"/>'
        '<activity android:name=".Hidden" android:exported="false"/>'
        '<activity android:name=".AdminPanel" android:exported="true" android:permission="com.x.SIG"/>'
    )
    found = rules(
        manifest(body, extra='<permission android:name="com.x.SIG" android:protectionLevel="signature"/>')
    )
    assert found["STATIC-AND-004-SENSITIVE"] == ["activity com.x.ExportedDebugActivity"]
    assert found["STATIC-AND-004"] == ["activities"]  # tek özet bulgu: .Share
    assert "STATIC-AND-010" not in found


def test_settings_opened_by_the_system_is_not_sensitive() -> None:
    """A17: "uygulama ayarları" ve veri kullanımı bağlantıları için dışa açık Settings ekranı tasarım gereğidir."""
    prefs = '<intent-filter><action android:name="android.intent.action.APPLICATION_PREFERENCES"/></intent-filter>'
    custom = '<intent-filter><action android:name="com.x.OPEN"/></intent-filter>'
    body = (
        f'<activity android:name=".SettingsActivity" android:exported="true">{prefs}</activity>'
        f'<activity android:name=".DebugSettings" android:exported="true">{prefs}{custom}</activity>'
    )
    found = rules(manifest(body))
    assert found["STATIC-AND-004-SENSITIVE"] == ["activity com.x.DebugSettings"]
    assert found["STATIC-AND-004"] == ["activities"]


def test_widget_configuration_screen_is_not_sensitive() -> None:
    """A17 geniş tur: widget eklenirken başlatıcı açar, dışa açık olması zorunlu."""
    widget = (
        '<intent-filter><action android:name="android.appwidget.action.APPWIDGET_CONFIGURE"/></intent-filter>'
    )
    body = f'<activity android:name=".WidgetSettingsActivity" android:exported="true">{widget}</activity>'
    found = rules(manifest(body))
    assert "STATIC-AND-004-SENSITIVE" not in found
    assert found["STATIC-AND-004"] == ["activities"]  # dışa açık olduğu yine özetlenir (bileşen fazı dener)


def test_media_browser_service_is_exported_by_design() -> None:
    """A17 geniş tur: sistem arayüzü ve Android Auto medya servisine bağlanır; erişimi servis denetler."""
    media = (
        '<intent-filter><action android:name="android.media.browse.MediaBrowserService"/>'
        '<action android:name="androidx.media3.session.MediaLibraryService"/></intent-filter>'
    )
    plugin = '<intent-filter><action android:name="com.twofortyfouram.locale.intent.action.FIRE_SETTING"/></intent-filter>'
    body = (
        f'<service android:name=".Playback" android:exported="true">{media}</service>'
        f'<service android:name=".MixedPlayback" android:exported="true">{media}{plugin}</service>'
        f'<service android:name=".Plugin" android:exported="true">{plugin}</service>'
    )
    found = rules(manifest(body))
    assert sorted(found["STATIC-AND-005"]) == ["service com.x.MixedPlayback", "service com.x.Plugin"]


def test_account_and_sync_services_are_bound_by_the_system() -> None:
    """A17 körlemesine tur: AccountManager ve SyncManager bu servislere bağlanır; dışa açık olmaları şart."""
    body = (
        '<service android:name=".Auth" android:exported="true"><intent-filter>'
        '<action android:name="android.accounts.AccountAuthenticator"/></intent-filter></service>'
        '<service android:name=".Sync" android:exported="true"><intent-filter>'
        '<action android:name="android.content.SyncAdapter"/></intent-filter></service>'
        '<service android:name=".Other" android:exported="true"><intent-filter>'
        '<action android:name="com.x.DO"/></intent-filter></service>'
    )
    assert rules(manifest(body))["STATIC-AND-005"] == ["service com.x.Other"]


def test_wallpaper_settings_activity_is_opened_by_the_system() -> None:
    """A17 körlemesine tur: canlı duvar kâğıdının ayar ekranını duvar kâğıdı seçici açar (XML'deki
    `settingsActivity`); adı "Settings" olsa da hassas sayılmaz. XML'de adı geçmeyen ayar ekranı sayılır."""
    body = (
        '<service android:name=".Wallpaper" android:permission="android.permission.BIND_WALLPAPER" '
        'android:exported="true"><meta-data android:name="android.service.wallpaper" '
        'android:resource="@7F110000"/></service>'
        '<activity android:name=".WallpaperSettings" android:exported="true"/>'
        '<activity android:name=".AdminSettings" android:exported="true"/>'
    )
    xml = f'<wallpaper {NS} android:settingsActivity="com.x.WallpaperSettings"/>'

    def resolver(ref: str) -> tuple[str, ET.Element] | None:
        return ("res/qs.xml", ET.fromstring(xml)) if ref == "@7F110000" else None

    m = manifest(body)
    m.resolve_xml = resolver
    assert rules(m)["STATIC-AND-004-SENSITIVE"] == ["activity com.x.AdminSettings"]
    assert len(rules(manifest(body))["STATIC-AND-004-SENSITIVE"]) == 2  # XML çözülemezse eski davranış


def test_service_receiver_provider() -> None:
    body = (
        '<service android:name=".Sync" android:exported="true"/>'
        '<service android:name=".Job" android:exported="true" android:permission="android.permission.BIND_JOB_SERVICE"/>'
        '<receiver android:name=".Boot" android:exported="true"/>'
        '<receiver android:name=".Private" android:exported="false"/>'
        '<provider android:name=".Notes" android:authorities="com.x.notes" android:exported="true"/>'
        '<provider android:name=".Safe" android:authorities="com.x.safe" android:exported="true" '
        'android:readPermission="com.x.SIG" android:writePermission="com.x.SIG"/>'
        '<provider android:name=".Half" android:authorities="com.x.half" android:exported="true" '
        'android:readPermission="com.x.SIG"/>'
    )
    found = rules(
        manifest(body, extra='<permission android:name="com.x.SIG" android:protectionLevel="0x2"/>')
    )
    assert found["STATIC-AND-005"] == ["service com.x.Sync"]
    assert found["STATIC-AND-006"] == ["receiver com.x.Boot"]
    assert sorted(found["STATIC-AND-007"]) == ["provider com.x.Half", "provider com.x.Notes"]


def test_normal_permission_does_not_protect() -> None:
    body = '<service android:name=".Sync" android:exported="true" android:permission="com.x.WEAK"/>'
    extra = '<permission android:name="com.x.WEAK" android:protectionLevel="normal"/>'
    found = rules(manifest(body, extra=extra))
    assert found["STATIC-AND-005"] == ["service com.x.Sync"]
    assert found["STATIC-AND-010"] == ["service com.x.Sync"]
    assert "STATIC-AND-010" not in rules(
        manifest(body, extra='<permission android:name="com.x.WEAK" android:protectionLevel="signature"/>')
    )


def test_application_permission_applies_to_components() -> None:
    body = '<service android:name=".Sync" android:exported="true"/>'
    extra = '<permission android:name="com.x.SIG" android:protectionLevel="signature"/>'
    assert "STATIC-AND-005" not in rules(
        manifest(body, app_attrs='android:permission="com.x.SIG"', extra=extra)
    )


def test_grant_uri_permissions() -> None:
    broad = '<provider android:name=".P" android:authorities="a" android:grantUriPermissions="true"/>'
    narrow = (
        '<provider android:name=".P" android:authorities="a" android:grantUriPermissions="true">'
        '<grant-uri-permission android:pathPrefix="/shared/"/></provider>'
    )
    assert "STATIC-AND-008" in rules(manifest(broad))
    assert "STATIC-AND-008" not in rules(manifest(narrow))
    file_provider = (
        '<provider android:name="com.x.MyFileProvider" android:authorities="a" android:grantUriPermissions="true">'
        '<meta-data android:name="android.support.FILE_PROVIDER_PATHS" android:resource="@xml/paths"/></provider>'
    )
    assert "STATIC-AND-008" not in rules(manifest(file_provider))  # yolları paths XML'i sınırlar (009)
    documents = (
        '<provider android:name=".Docs" android:authorities="a" android:grantUriPermissions="true" '
        'android:exported="true" android:permission="android.permission.MANAGE_DOCUMENTS"/>'
    )
    assert "STATIC-AND-008" not in rules(manifest(documents))  # DocumentsProvider: platformun şartı


def test_file_provider_paths() -> None:
    body = (
        '<provider android:name="androidx.core.content.FileProvider" android:authorities="a">'
        '<meta-data android:name="android.support.FILE_PROVIDER_PATHS" android:resource="@xml/paths"/></provider>'
    )
    paths = {
        "@xml/paths": '<paths><root-path name="r" path=""/><files-path name="f" path="docs/"/></paths>',
        "@xml/ok": '<paths><external-path name="e" path="Pictures/"/></paths>',
    }

    def resolver(ref: str) -> tuple[str, ET.Element] | None:
        text = paths.get(ref)
        return (f"res/xml/{ref.split('/')[1]}.xml", ET.fromstring(text)) if text else None

    m = manifest(body)
    m.resolve_xml = resolver
    assert rules(m)["STATIC-AND-009"] == ["root-path r"]
    m2 = manifest(body.replace("@xml/paths", "@xml/ok"))
    m2.resolve_xml = resolver
    assert "STATIC-AND-009" not in rules(m2)


def test_target_and_min_sdk() -> None:
    assert "STATIC-AND-011" in rules(manifest(target=34), required=36)
    assert "STATIC-AND-011" not in rules(manifest(target=35), required=36)
    assert "STATIC-AND-012" in rules(manifest(min_sdk=21))
    assert "STATIC-AND-012" not in rules(manifest(min_sdk=24))


def test_task_hijacking() -> None:
    hit = '<activity android:name=".T" android:taskAffinity="com.evil" android:launchMode="2"/>'
    miss = '<activity android:name=".T" android:launchMode="singleTask"/>'
    assert "STATIC-AND-013" in rules(manifest(hit))
    assert "STATIC-AND-013" not in rules(manifest(miss))


def test_dangerous_permissions() -> None:
    extra = (
        '<uses-permission android:name="android.permission.READ_SMS"/>'
        '<uses-permission android:name="android.permission.INTERNET"/>'
    )
    assert "STATIC-AND-014" in rules(manifest(extra=extra))
    assert "STATIC-AND-014" not in rules(
        manifest(extra='<uses-permission android:name="android.permission.INTERNET"/>')
    )


def _link(scheme: str, verify: bool = False, exported: str = "true") -> str:
    auto = ' android:autoVerify="true"' if verify else ""
    return (
        f'<activity android:name=".Link" android:exported="{exported}"><intent-filter{auto}>'
        '<action android:name="android.intent.action.VIEW"/>'
        '<category android:name="android.intent.category.DEFAULT"/>'
        '<category android:name="android.intent.category.BROWSABLE"/>'
        f'<data android:scheme="{scheme}" android:host="example.org" android:pathPrefix="/n"/>'
        "</intent-filter></activity>"
    )


def test_app_links_and_custom_schemes() -> None:
    assert "STATIC-AND-015" in rules(manifest(_link("https")))
    assert "STATIC-AND-015" not in rules(manifest(_link("https", verify=True)))
    assert "STATIC-AND-016" in rules(manifest(_link("notes")))
    assert "STATIC-AND-016" not in rules(manifest(_link("https")))
    assert "STATIC-AND-016" not in rules(manifest(_link("notes", exported="false")))


def test_hints() -> None:
    m = manifest(
        _link("notes") + '<activity android:name=".Hidden" android:exported="false"/>'
        '<provider android:name=".P" android:authorities="a;b" android:exported="true"/>'
    )
    hints = {h.name: h for h in component_hints(m)}
    assert set(hints) == {"com.x.Link", "com.x.P"}
    assert hints["com.x.P"].authorities == ("a", "b")
    flt = hints["com.x.Link"].intent_filters[0]
    assert flt.schemes == ("notes",)
    assert flt.paths == ("/n",)
    assert deep_link_patterns(flt) == ["notes://example.org/n"]
    assert declared_activities(m) == ["com.x.Link", "com.x.Hidden"]
    bare = intent_filters(
        comp(
            body='<intent-filter><action android:name="android.intent.action.VIEW"/>'
            '<data android:scheme="x"/></intent-filter>'
        )
    )[0]
    assert deep_link_patterns(bare) == ["x://*/*"]


def test_disabled_components_are_neither_reported_nor_started() -> None:
    """Gerçek uygulama turu: 24 uygulamada kapalı bileşen 173 kez açılmaya çalışıldı ve dışa açık sayıldı."""
    m = manifest(
        '<service android:name=".Old" android:exported="true" android:enabled="false"/>'
        '<activity android:name=".Icon" android:exported="true" android:enabled="false"/>'
        '<service android:name=".New" android:exported="true" android:enabled="true"/>'
        '<service android:name=".Varies" android:exported="true" android:enabled="@7F050001"/>'
    )
    found = rules(m)
    assert found["STATIC-AND-005"] == ["service com.x.New", "service com.x.Varies"]
    assert "STATIC-AND-004" not in found
    assert [h.name for h in component_hints(m)] == ["com.x.New", "com.x.Varies"]
    assert declared_activities(m) == []
    assert m.disabled_exported() == ["com.x.Icon", "com.x.Old"]


def test_component_values_from_resources_are_resolved() -> None:
    """Gerçek uygulama turu (Auxio): `authorities` kaynak numarası kaldı, sağlayıcı hiç sorgulanamadı."""
    values = {"@7F1301B8": "com.x.image", "@7F050002": "false"}
    root = manifest(
        '<provider android:name=".Cover" android:exported="true" android:authorities="@7F1301B8"/>'
        '<activity android:name=".Off" android:exported="true" android:enabled="@7F050002"/>'
        '<provider android:name=".Other" android:exported="true" android:authorities="@7F139999"/>'
    ).root
    hints = component_hints(Manifest(root=root, resolve_value=values.get))
    assert [(h.name, h.authorities) for h in hints] == [
        ("com.x.Cover", ("com.x.image",)),
        ("com.x.Other", ("@7F139999",)),
    ]
