"""`app_state.py`: izin ayrıştırma, snapshot adı, kapsam paydası (TDD-2 §6.12, §10)."""

from __future__ import annotations

from pathlib import Path

from aegis.drivers.android.app_state import (
    apk_hash8,
    declared_screens,
    parse_granted_runtime_permissions,
    snapshot_name,
    stale_snapshots,
)
from aegis.drivers.android.emulator import parse_snapshot_list

DUMPSYS = """\
Packages:
  Package [com.aegis.target] (abc):
    install permissions:
      android.permission.INTERNET: granted=true
    User 0: ceDataInode=123 installed=true hidden=false
      gids=[3003]
      runtime permissions:
        android.permission.POST_NOTIFICATIONS: granted=true, flags=[ USER_SENSITIVE_WHEN_GRANTED]
        android.permission.CAMERA: granted=false, flags=[ USER_SET]
        android.permission.READ_MEDIA_IMAGES: granted=true
      enabledComponents:
    User 10: ceDataInode=0 installed=true
      runtime permissions:
        android.permission.ACCESS_FINE_LOCATION: granted=true
"""


def test_granted_runtime_permissions_first_user_only() -> None:
    assert parse_granted_runtime_permissions(DUMPSYS) == [
        "android.permission.POST_NOTIFICATIONS",
        "android.permission.READ_MEDIA_IMAGES",
    ]
    assert parse_granted_runtime_permissions("no section") == []


def test_snapshot_name_and_stale_cleanup(tmp_path: Path) -> None:
    apk = tmp_path / "a.apk"
    apk.write_bytes(b"apk-1")
    h = apk_hash8([apk])
    assert len(h) == 8
    name = snapshot_name("com.aegis.target", 8080, h)
    assert name == f"aegis_com.aegis.target_8080_{h}"
    apk.write_bytes(b"apk-2")
    assert apk_hash8([apk]) != h
    existing = [name, "aegis_com.aegis.target_0_deadbeef", "aegis_com.other_0_x", "default_boot"]
    assert stale_snapshots(existing, "com.aegis.target", keep=name) == ["aegis_com.aegis.target_0_deadbeef"]


def test_declared_screens_short_names_without_launcher_and_libraries() -> None:
    activities = (
        "com.aegis.target.LoginActivity",
        "com.aegis.target.MainActivity",
        ".SettingsActivity",
        "androidx.compose.ui.tooling.PreviewActivity",
        "com.google.android.gms.auth.api.signin.internal.SignInHubActivity",
        "com.aegis.target.MainActivity",
    )
    out = declared_screens(
        activities, "com.aegis.target", "com.aegis.target.LoginActivity", ["androidx.", "com.google."]
    )
    assert out == (".MainActivity", ".SettingsActivity")


def test_snapshot_list_parser_with_dash_rows() -> None:
    text = (
        "List of snapshots present on all disks:\nID        TAG               VM SIZE\n"
        "--        aegis_x_0_ab12cd34   2.1G\nOK\n"
    )
    assert parse_snapshot_list(text) == ["aegis_x_0_ab12cd34"]
