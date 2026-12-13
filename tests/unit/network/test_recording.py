"""A14: çevrimdışı oynatmanın eşleştirmesi (ADR 0033); mitmproxy gerekmez."""

from __future__ import annotations

from aegis.core.config import MockMatch
from aegis.network.recording import RecordedAnswer, RecordedRequest, Recording


def ask(target: str, body: bytes = b"", method: str = "GET", host: str = "api.test") -> RecordedRequest:
    return RecordedRequest(method, host, 443, target, body)


def recorded(loosest: MockMatch, *items: tuple[RecordedRequest, str]) -> Recording:
    recording = Recording(loosest)
    for request, text in items:
        recording.add(request, RecordedAnswer(200, (), text.encode()))
    return recording


def body(recording: Recording, request: RecordedRequest) -> str | None:
    found = recording.find(request)
    return found.body.decode() if found is not None else None


def test_answers_follow_the_recorded_order() -> None:
    recording = recorded("body", (ask("/notes"), "boş"), (ask("/notes"), "dolu"))
    assert [body(recording, ask("/notes")) for _ in range(3)] == ["boş", "dolu", "dolu"]


def test_most_specific_answer_wins() -> None:
    recording = recorded(
        "template",
        (ask("/search?q=a&p=1"), "a"),
        (ask("/search?q=b"), "b"),
        (ask("/notes/1"), "bir"),
        (ask("/notes/2"), "iki"),
        (ask("/login", b"x", "POST"), "x"),
    )
    assert body(recording, ask("/search?p=1&q=a")) == "a"  # parametre sırası önemsiz
    assert body(recording, ask("/search?q=b")) == "b"
    assert body(recording, ask("/search?q=yeni")) == "a"  # yalnızca yol tutuyor
    assert body(recording, ask("/notes/2")) == "iki"
    assert body(recording, ask("/notes/77")) == "bir"  # yalnızca şablon tutuyor
    assert body(recording, ask("/login", b"y", "POST")) == "x"
    assert body(recording, ask("/login")) is None  # yöntem hiç gevşetilmez
    assert body(recording, ask("/notes/1", host="other.test")) is None


def test_loosest_level_is_configurable() -> None:
    def misses(loosest: MockMatch) -> list[bool]:
        recording = recorded(loosest, (ask("/notes/1?x=1", b"a"), "bir"))
        tries = [ask("/notes/1?x=1", b"b"), ask("/notes/1?x=2"), ask("/notes/2")]
        return [body(recording, t) is None for t in tries]

    assert misses("body") == [True, True, True]
    assert misses("query") == [False, True, True]
    assert misses("path") == [False, False, True]
    assert misses("template") == [False, False, False]


def test_headers_about_the_encoding_are_dropped() -> None:
    headers = (("Content-Encoding", "gzip"), ("Content-Length", "9"), ("Set-Cookie", "a=b"))
    assert RecordedAnswer(200, headers, b"x").clean_headers() == (("Set-Cookie", "a=b"),)
