import random

import pytest

from aegis.engine.win_files import sample_path, write_samples


def test_samples_are_ordered_bounded_and_repeatable(tmp_path):
    first = write_samples(".aegisnote", tmp_path / "a", random.Random(7), 128)
    second = write_samples(".aegisnote", tmp_path / "b", random.Random(7), 128)
    assert [item.id for item in first] == [item.id for item in second]
    assert all(item.size <= 128 for item in first)
    assert [item.path.read_bytes() for item in first] == [item.path.read_bytes() for item in second]


def test_extension_path_is_sanitized(tmp_path):
    with pytest.raises(ValueError, match="Uzantı"):
        sample_path("../x", tmp_path, "empty")
    assert sample_path(".aegisnote", tmp_path, "empty").parent == tmp_path / "aegisnote"


def test_huge_file_is_written_in_bounded_chunks(tmp_path, monkeypatch):
    calls = []
    original = __import__("pathlib").Path.open

    class Writer:
        def __init__(self, stream):
            self.stream = stream

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.stream.close()

        def write(self, data):
            calls.append(len(data))
            return self.stream.write(data)

    def tracked(path, mode="r", *args, **kwargs):
        stream = original(path, mode, *args, **kwargs)
        return Writer(stream) if path.name == "huge.aegisnote" else stream

    monkeypatch.setattr(__import__("pathlib").Path, "open", tracked)
    items = write_samples(".aegisnote", tmp_path, random.Random(1), 150000)
    assert items[-1].size == 150000
    assert max(calls) <= 65536
