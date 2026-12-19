"""MSIX / APPX manifest (`AppxManifest.xml`) birim testleri — ADR 0045."""

from __future__ import annotations

from pathlib import Path

from aegis.static.windows.msix import analyze_manifest

ROOT = Path(__file__).resolve().parents[4]
TARGET_MANIFEST = ROOT / "test-targets" / "windows" / "AegisTargetWin" / "AppxManifest.xml"


def test_repo_target_appx_manifest() -> None:
    xml = TARGET_MANIFEST.read_bytes()
    report = analyze_manifest(xml, "AegisTargetWin.msix!/AppxManifest.xml")

    assert report.skipped == []
    assert report.identity == "AegisLocal.AegisTargetWin"
    assert report.executables == ["AegisTargetWin.exe"]
    assert report.protocols == []
    assert report.file_types == []
    assert [f.candidate.rule_id for f in report.findings] == ["STATIC-WIN-011"]
    assert report.findings[0].location.file == "AegisTargetWin.msix!/AppxManifest.xml"
    assert report.findings[0].location.element == "Capability runFullTrust"
    assert "AegisLocal.AegisTargetWin" in report.strings
    assert "AegisTargetWin" in report.strings


def test_inline_manifest_capabilities_protocols_and_file_types() -> None:
    xml = b"""<?xml version="1.0" encoding="utf-8"?>
<Package
  xmlns="http://schemas.microsoft.com/appx/manifest/foundation/windows10"
  xmlns:uap="http://schemas.microsoft.com/appx/manifest/uap/windows10"
  xmlns:uap3="http://schemas.microsoft.com/appx/manifest/uap/windows10/3"
  xmlns:rescap="http://schemas.microsoft.com/appx/manifest/foundation/windows10/restrictedcapabilities">
  <Identity Name="Example.NotesApp" Publisher="CN=Test" Version="1.0.0.0" />
  <Applications>
    <Application Id="Main" Executable="bin\\NotesApp.exe">
      <Extensions>
        <uap:Extension Category="windows.protocol">
          <uap:Protocol Name="AegisNotes" />
        </uap:Extension>
        <uap3:Extension Category="windows.fileTypeAssociation">
          <uap3:FileTypeAssociation Name="notes">
            <uap3:SupportedFileTypes>
              <uap3:FileType>.AegisNote</uap3:FileType>
              <uap3:FileType>MD</uap3:FileType>
            </uap3:SupportedFileTypes>
          </uap3:FileTypeAssociation>
        </uap3:Extension>
      </Extensions>
    </Application>
  </Applications>
  <Capabilities>
    <rescap:Capability Name="runFullTrust" />
    <rescap:Capability Name="broadFileSystemAccess" />
    <rescap:Capability Name="allowElevation" />
    <Capability Name="internetClient" />
  </Capabilities>
</Package>
"""
    report = analyze_manifest(xml, "app.msix!/AppxManifest.xml")

    assert report.skipped == []
    assert report.identity == "Example.NotesApp"
    assert report.executables == ["bin/NotesApp.exe"]
    assert report.protocols == ["aegisnotes"]
    assert report.file_types == [".aegisnote", ".md"]

    by_rule = [(f.candidate.rule_id, f.location.element) for f in report.findings]
    assert by_rule == [
        ("STATIC-WIN-011", "Capability runFullTrust"),
        ("STATIC-WIN-012", "Capability broadFileSystemAccess"),
        ("STATIC-WIN-012", "Capability allowElevation"),
    ]
    assert "Example.NotesApp" in report.strings
    assert "AegisNotes" in report.strings


def test_doctype_and_entity_refused() -> None:
    xml_bomb = b"""<?xml version="1.0"?>
<!DOCTYPE lolz [
  <!ENTITY lol "lol">
]>
<Package><Identity Name="Evil" /></Package>
"""
    report = analyze_manifest(xml_bomb, "bomb.msix!/AppxManifest.xml")

    assert report.identity is None
    assert report.findings == []
    assert report.skipped


def test_malformed_xml_skipped_without_raising() -> None:
    report = analyze_manifest(b"<Package><broken", "bad.msix!/AppxManifest.xml")

    assert report.identity is None
    assert report.findings == []
    assert report.skipped
