"""Örnek dosyalar gerçekten açılabilir olmalı (ADR 0071)."""

from __future__ import annotations

import io
import re
import wave

from PIL import Image

from aegis.drivers.android.sample_files import contents


def test_samples_are_valid_files() -> None:
    files = contents()
    with wave.open(io.BytesIO(files["aegis-ornek.wav"])) as sound:
        assert sound.getnframes() / sound.getframerate() == 2
    image = Image.open(io.BytesIO(files["aegis-ornek.png"]))
    image.load()
    assert image.size == (64, 64)
    pdf = files["aegis-ornek.pdf"]
    start = int(re.findall(rb"startxref\n(\d+)", pdf)[0])
    assert pdf[start:].startswith(b"xref")
    for number, offset in enumerate(re.findall(rb"(\d{10}) 00000 n", pdf), 1):
        assert pdf[int(offset) :].startswith(b"%d 0 obj" % number)
