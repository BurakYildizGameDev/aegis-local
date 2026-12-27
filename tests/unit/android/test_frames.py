"""Oyun yüzeyinin kareleri (ADR 0058). Katman adları cihaz çıktısından (koşu 51641409674)."""

from __future__ import annotations

from aegis.drivers.android.frames import FrameCounter, parse_latency, surface_layer

PKG = "org.andstatus.game2048"
ACT = f"{PKG}/{PKG}.MyMainActivity"
API34 = f"""d9931e4 ActivityRecordInputSink {PKG}/.MyMainActivity#149
ActivityRecord{{9fcb502 u0 {PKG}/.MyMainActivity#137
Background for SurfaceView[{ACT}]#147
SurfaceView[{ACT}]#145
SurfaceView[{ACT}](BLAST)#146
{ACT}#141
Bounds for - {ACT}#144
SurfaceView[com.android.other/.Main](BLAST)#200
"""
API30 = f"""Background for -SurfaceView - {ACT}#0
SurfaceView - {ACT}#0
{ACT}#0
"""


def latency(*seconds: float) -> str:
    rows = [f"{int(s * 1e9) - 5}\t{int(s * 1e9)}\t{int(s * 1e9) - 9}" for s in seconds]
    return "\n".join(["16666666", "0\t0\t0", *rows, f"1\t{2**63 - 1}\t2"])


class Device:
    def __init__(self) -> None:
        self.listing = API34
        self.frames = latency()

    def __call__(self, *argv: str) -> str:
        if argv[-1] == "--list":
            return self.listing
        assert argv[-2:] == ("--latency", surface_layer(self.listing, PKG))
        return self.frames


def test_layer_of_the_game_surface() -> None:
    assert surface_layer(API34, PKG) == f"SurfaceView[{ACT}](BLAST)#146"
    assert surface_layer(API30, PKG) == f"SurfaceView - {ACT}#0"
    wrapped = f"RequestedLayerState{{SurfaceView[{ACT}](BLAST)#146 parentId=145 z=0}}"
    assert surface_layer(wrapped, PKG) == f"SurfaceView[{ACT}](BLAST)#146"
    assert surface_layer(f"{ACT}#0\n", PKG) is None


def test_empty_and_pending_rows_are_not_frames() -> None:
    assert parse_latency(latency(1.0, 1.1)) == (1_000_000_000, 1_100_000_000)
    assert parse_latency("") == ()


def test_counts_only_frames_since_the_previous_sample() -> None:
    device = Device()
    counter = FrameCounter(device)
    device.frames = latency(1.0, 1.1)
    assert counter.sample(PKG) is None  # ilk bakış: karşılaştırma yok
    device.frames = latency(1.0, 1.1, 1.2, 1.3, 1.4)
    found = counter.sample(PKG)
    assert found is not None
    assert (found.new_frames, found.per_second) == (3, 10.0)
    again = counter.sample(PKG)
    assert again is not None
    assert again.new_frames == 0


def test_new_surface_or_unreadable_record_starts_over() -> None:
    device = Device()
    counter = FrameCounter(device)
    device.frames = latency(1.0, 1.1)
    counter.sample(PKG)
    device.frames = ""
    assert counter.sample(PKG) is None  # okunamadı: donma sayılmaz
    device.frames = latency(1.0, 1.1)
    assert counter.sample(PKG) is None
    device.listing = API34.replace("#146", "#246")  # arka plandan dönünce yüzey yenilenir
    assert counter.sample(PKG) is None


def test_surface_layer_on_api_36() -> None:
    """Ölçüldü (52071670434): ad pencere kimliğiyle başlar; kareler yine `(BLAST)` katmanındadır."""
    view = "SurfaceView[com.aegis.oyun/com.aegis.oyun.OyunActivity]"
    listing = "\n".join(
        [
            f"RequestedLayerState{{Background for 487a77 {view}#141 parentId=139 relativeParentId=134 z=-2147}}",
            f"RequestedLayerState{{487a77 {view}(BLAST)#140 parentId=139}}",
            f"RequestedLayerState{{487a77 {view}#139 parentId=138 relativeParentId=134 z=-2}}",
            "RequestedLayerState{5e63270 com.aegis.oyun/com.aegis.oyun.OyunActivity#133 parentId=125}",
        ]
    )
    assert surface_layer(listing, "com.aegis.oyun") == f"487a77 {view}(BLAST)#140"
