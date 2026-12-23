"""(W11) LZX açıcı: Windows'un kendi `makecab` aracının ürettiği CAB'lerle karşılaştırma ve bozuk girdi."""

from __future__ import annotations

import contextlib
import random
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from aegis.static.windows.lzx import LzxError, decompress
from aegis.static.windows.msi import extract_cab

MAKECAB = shutil.which("makecab") if sys.platform == "win32" else None


def _makecab(folder: Path, files: dict[str, bytes], window_bits: int) -> bytes:
    lines = [
        ".Set CabinetNameTemplate=a.cab",
        ".Set DiskDirectoryTemplate=.",
        ".Set MaxDiskSize=0",
        ".Set Cabinet=on",
        ".Set Compress=on",
        ".Set CompressionType=LZX",
        f".Set CompressionMemory={window_bits}",
    ]
    for name, content in files.items():
        (folder / name).write_bytes(content)
        lines.append(name)
    (folder / "a.ddf").write_text("\n".join(lines), encoding="ascii")
    assert MAKECAB is not None
    subprocess.run([MAKECAB, "/F", "a.ddf"], cwd=folder, check=True, capture_output=True, timeout=120)
    return (folder / "a.cab").read_bytes()


@pytest.mark.skipif(MAKECAB is None, reason="makecab yalnız Windows'ta")
@pytest.mark.parametrize("window_bits", [15, 18, 21])
def test_makecab_output_is_restored(tmp_path: Path, window_bits: int) -> None:
    rng = random.Random(7)
    binaries = sorted((Path(sys.base_prefix) / "DLLs").glob("*.pyd"), key=lambda p: p.stat().st_size)[-4:]
    files = {
        "metin.txt": "".join(f"satir {rng.randrange(50)} aegis\r\n" for _ in range(20_000)).encode(),
        "rastgele.bin": rng.randbytes(100_001),  # sıkıştırılmamış blok, tek uzunluk
        "bos.bin": bytes(200_000),
        **{p.name: p.read_bytes()[:900_000] for p in binaries},  # x86 CALL (E8) çevirisi
        "son.txt": b"son",
    }
    assert binaries
    extracted, skipped = extract_cab(_makecab(tmp_path, files, window_bits), "a.cab")
    assert skipped == []
    restored = {f.rel_path.removeprefix("a.cab!/"): f.data for f in extracted}
    assert restored.keys() == files.keys()
    assert [name for name, content in files.items() if restored[name] != content] == []


def test_uncompressed_block_and_bad_streams() -> None:
    # E8 biti 0, tür 3, uzunluk 5; sonra 16 bite dolgu, R0–R2 ve ham baytlar
    head = (3 << 28 | 5 << 4).to_bytes(4, "big")
    stream = head[1::-1] + head[:1:-1] + bytes([1, 0, 0, 0] * 3) + b"aegis\0"
    assert decompress(stream, 5, 15) == b"aegis"
    for data, size, window in ((stream[:12], 5, 15), (b"", 5, 15), (bytes(64), 5, 15), (stream, 5, 14)):
        with pytest.raises(LzxError):
            decompress(data, size, window)
    rng = random.Random(1)
    for _ in range(300):  # rastgele bayt: ya hata ya da istenen boyut
        with contextlib.suppress(LzxError):
            assert len(decompress(rng.randbytes(400), 3000, 16)) == 3000
