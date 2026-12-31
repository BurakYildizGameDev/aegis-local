"""Android ekran yoğunluğu ayrıştırma sınamaları."""

from aegis.drivers.android.device_info import parse_wm_density


def test_override_density_has_precedence() -> None:
    assert parse_wm_density("Physical density: 320\nOverride density: 420\n") == 420


def test_physical_density_and_missing_value() -> None:
    assert parse_wm_density("Physical density: 320\n") == 320
    assert parse_wm_density("density unavailable") is None
