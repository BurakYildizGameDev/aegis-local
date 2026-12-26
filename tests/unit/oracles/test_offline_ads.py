"""İnternet izni olmayan uygulamada reklam teklifi (UX-ADS-001, ADR 0063)."""

from __future__ import annotations

import pytest

from aegis.oracles.offline_ads import OfflineAdsOracle, is_ad_offer

from .test_a6_oracles import RecentCtx, ev

MENU = "Get coins (Rewarded Video)"


def _run(access: bool | None, *texts: str, target: bool = True) -> list[str]:
    oracle, ctx = OfflineAdsOracle(), RecentCtx([])
    oracle.on_event(ctx, ev("phase_changed", app={"network_access": access}))
    found = []
    for text in texts:
        event = ev("screen_observed", window_name=".Main", is_target_app=target, texts=["Menu", text])
        found += oracle.on_event(ctx, event)
    return [f.title for f in found]


def test_offer_without_internet_is_reported_once() -> None:
    [title] = _run(False, MENU, MENU)
    assert MENU in title


@pytest.mark.parametrize("access", [True, None])
def test_app_that_may_use_the_network_is_not_judged(access: bool | None) -> None:
    assert _run(access, MENU) == []


def test_other_apps_screen_is_ignored() -> None:
    assert _run(False, MENU, target=False) == []


@pytest.mark.parametrize(
    "text", ["Watch an ad", "Watch a short video ad", "Watch ads for coins", "Ödüllü video", "Reklam izle"]
)
def test_offers(text: str) -> None:
    assert is_ad_offer(text)


@pytest.mark.parametrize(
    "text",
    [
        "Ad-free",
        "No ads, no tracking",
        "Play without rewarded ads",
        "Never watch an ad again",
        "Reklamsız sürüm",
        "Reklam izlemeden kullanın",
        "Watch address",
        "Watch video",
        "Rewarded Video " + "x" * 80,
    ],
)
def test_other_texts_are_not_offers(text: str) -> None:
    assert not is_ad_offer(text)
