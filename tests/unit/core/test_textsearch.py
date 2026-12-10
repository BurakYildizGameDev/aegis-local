from __future__ import annotations

import random

from aegis.core.textsearch import AhoCorasick


def _naive(values: list[str], text: str) -> list[tuple[str, int, int]]:
    out = []
    for value in dict.fromkeys(v for v in values if v):
        start = text.find(value)
        while start != -1:
            out.append((value, start, start + len(value)))
            start = text.find(value, start + 1)
    return sorted(out, key=lambda m: (m[2], -len(m[0])))


def test_classic_example_overlapping_matches() -> None:
    ac = AhoCorasick(["he", "she", "his", "hers"])
    found = [(m.value, m.start, m.end) for m in ac.find_all("ushers")]
    assert sorted(found) == sorted([("she", 1, 4), ("he", 2, 4), ("hers", 2, 6)])


def test_multiple_canaries_in_one_line() -> None:
    a, b = "AGC-7f3a91-0001-k2", "Agc!7f3a91-0002-x9"
    ac = AhoCorasick([a, b])
    line = f"D/Login: login aegis+{a}@example.com {b}"
    assert ac.found_values(line) == [a, b]
    assert ac.contains_any(line)
    assert not ac.contains_any("D/Login: login demo@aegis.test")


def test_empty_and_duplicate_values_ignored() -> None:
    ac = AhoCorasick(["", "abc", "abc"])
    assert ac.values == ("abc",)
    assert not AhoCorasick([])
    assert AhoCorasick([]).find_all("abc") == []


def test_unicode_values() -> None:
    ac = AhoCorasick(["İstanbul", "ığ"])
    assert ac.found_values("şehir: İstanbul, dağ ığdır") == ["İstanbul", "ığ"]


def test_matches_naive_search_randomized() -> None:
    rng = random.Random(7)
    for _ in range(200):
        values = [
            "".join(rng.choice("abc") for _ in range(rng.randint(1, 4))) for _ in range(rng.randint(1, 6))
        ]
        text = "".join(rng.choice("abcd") for _ in range(rng.randint(0, 40)))
        got = sorted((m.value, m.start, m.end) for m in AhoCorasick(values).find_all(text))
        assert got == sorted(_naive(values, text))
