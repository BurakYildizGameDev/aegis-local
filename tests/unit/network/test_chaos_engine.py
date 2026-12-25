"""A14: kaos kurallarının seçimi ve yanıtın bozulması (ADR 0033); mitmproxy gerekmez."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from aegis.core.errors import ConfigError
from aegis.network.chaos import (
    MAX_INFLATED_BYTES,
    ChaosEngine,
    ChaosRules,
    Disruption,
    Target,
    _Case,
    _content_first,
    field_paths,
    format_path,
    load_chaos_rules,
)

SHIPPED = Path(__file__).resolve().parents[3] / "payloads/chaos_rules.yaml"
NOTES = {"items": [{"id": 1, "title": "a"}, {"id": 2, "title": "b"}], "total": 2}


def target(body: Any = NOTES, path: str = "/notes", **kw: Any) -> Target:
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    fields: dict[str, Any] = {"method": "GET", "host": "api.test", "content_type": "application/json", **kw}
    return Target(path=path, template=path, body=raw, **fields)


def engine(*effects: dict[str, Any], seed: int = 1, **match: Any) -> ChaosEngine:
    rules = [
        {"id": f"t.r{i}", "match": {"probability": 1.0, **match}, "effect": effect}
        for i, effect in enumerate(effects)
    ]
    return ChaosEngine(ChaosRules.model_validate({"version": 1, "rules": rules}), seed)


def mutated(found: Disruption | None) -> Any:
    assert found is not None
    assert found.body is not None
    return json.loads(found.body)


def test_shipped_rules_are_valid() -> None:
    rules = load_chaos_rules(SHIPPED).rules
    assert sum(r.match.probability for r in rules) <= 1  # bazı istekler bozulmadan geçsin
    assert {r.effect.type for r in rules} == {
        "delay",
        "status",
        "json_mutation",
        "truncate_body",
        "replace_body",
        "kill_connection",
        "inflate_json_array",
    }


def test_every_top_level_field_is_dropped_before_nested_ones() -> None:
    chaos = engine({"type": "json_mutation", "op": "drop_random_field"})
    details = [d.detail for d in (chaos.decide(target()) for _ in range(4)) if d is not None]
    assert set(details[:2]) == {"`items` alanı silindi", "`total` alanı silindi"}
    assert set(details[2:]) == {"`items[].id` alanı silindi", "`items[].title` alanı silindi"}


def test_missing_items_is_tried_within_a_few_requests_for_any_seed() -> None:
    """T12'nin koşulu: kısa kaos fazında `items` alanı mutlaka silinmeli."""
    rules, worst = load_chaos_rules(SHIPPED), 0
    for seed in range(200):
        chaos = ChaosEngine(rules, seed)
        needed = next(
            n
            for n in range(1, 200)
            if (d := chaos.decide(target())) is not None and d.detail == "`items` alanı silindi"
        )
        worst = max(worst, needed)
    assert worst <= 15


def test_fields_with_content_are_broken_before_single_values() -> None:
    """T12, tohum 85 ve 92: 4–6 istekte yalnız `total` denenmişti."""
    body = {"page": 1, "next": "x", "total": 2, "data": [{"id": 1}], "meta": {"v": 1}, "empty": []}
    chaos = engine({"type": "json_mutation", "op": "null_field"})
    fields = [d.field for d in (chaos.decide(target(body)) for _ in range(6)) if d is not None]
    assert set(fields[:2]) == {"data", "meta"}
    assert set(fields[2:]) == {"page", "next", "total", "empty"}


def test_order_of_other_rules_does_not_change() -> None:
    """Yalnız alanların sırası değişir: gecikme, kesme gibi denemeler yerinde kalır."""
    rule = ChaosRules.model_validate(
        {
            "version": 1,
            "rules": [
                {
                    "id": "t.null",
                    "match": {"probability": 0.5},
                    "effect": {"type": "json_mutation", "op": "null_field"},
                },
                {"id": "t.kill", "match": {"probability": 0.5}, "effect": {"type": "kill_connection"}},
            ],
        }
    ).rules
    null, kill = rule
    cases = [_Case(null, ("total",)), _Case(kill), _Case(null, ("items",)), _Case(null, ("page",))]
    ordered = [case.path for case in _content_first(cases, {("items",)})]
    assert ordered == [("items",), None, ("total",), ("page",)]


@pytest.mark.parametrize("content_type", ["application/json", "text/html"])
def test_first_request_of_an_endpoint_always_fails(content_type: str) -> None:
    """X13'ün koşulu: kısa fazda uç noktaya 1–3 istek gider; başarısız istek şansa kalmamalı."""
    rules = load_chaos_rules(SHIPPED)
    seen = set()
    for seed in range(100):
        chaos = ChaosEngine(rules, seed)
        for path in ("/search", "/search/page"):
            found = chaos.decide(target(path=path, content_type=content_type))
            assert found is not None
            seen.add(found.rule_id)
    assert seen == {"chaos.http500"}  # kopan GET'i istemci sessizce yineler: hata uygulamaya ulaşmaz


def test_first_request_is_cut_when_there_is_no_server_error_rule() -> None:
    chaos = engine({"type": "truncate_body", "keep_ratio": 0.5}, {"type": "kill_connection"}, probability=0.2)
    found = chaos.decide(target())
    assert found is not None
    assert found.effect.type == "kill_connection"


def test_rules_without_a_failure_still_roll_the_dice() -> None:
    hits = [
        engine({"type": "truncate_body", "keep_ratio": 0.5}, seed=s, probability=0.2).decide(target())
        for s in range(200)
    ]
    assert 15 < sum(h is not None for h in hits) < 70


def test_decisions_do_not_depend_on_other_endpoints() -> None:
    rules = load_chaos_rules(SHIPPED)
    alone, mixed = ChaosEngine(rules, 7), ChaosEngine(rules, 7)
    expected = [alone.decide(target()) for _ in range(20)]
    seen = []
    for _ in range(20):
        mixed.decide(target(path="/search"))
        seen.append(mixed.decide(target()))
    assert seen == expected
    other = ChaosEngine(rules, 8)
    assert [other.decide(target()) for _ in range(20)] != expected


def test_rules_are_not_repeated_until_all_were_tried() -> None:
    chaos = engine(
        {"type": "delay", "ms": 10}, {"type": "kill_connection"}, {"type": "status", "code": 500, "body": "x"}
    )
    ids = [d.rule_id for d in (chaos.decide(target()) for _ in range(6)) if d is not None]
    assert len(set(ids[:3])) == 3
    assert len(set(ids[3:])) == 3


def test_flip_and_null() -> None:
    body = {"n": 1}
    assert mutated(engine({"type": "json_mutation", "op": "flip_type"}).decide(target(body))) == {
        "n": "sayı değil"
    }
    assert mutated(engine({"type": "json_mutation", "op": "null_field"}).decide(target(body))) == {"n": None}
    flips = engine({"type": "json_mutation", "op": "flip_type"})
    found = flips.decide(target({"list": [1]}))
    assert found is not None
    assert (mutated(found), found.detail) == ({"list": {}}, "`list` alanının tipi değişti (liste → nesne)")


def test_list_fields_change_in_every_item() -> None:
    chaos = engine({"type": "json_mutation", "op": "null_field"})
    assert mutated(chaos.decide(target([{"id": 1}, {"id": 2}]))) == [{"id": None}, {"id": None}]


def test_inflate_grows_the_longest_list_within_a_limit() -> None:
    found = engine({"type": "inflate_json_array", "factor": 1000}).decide(target())
    assert found is not None
    assert len(mutated(found)["items"]) == 2000
    assert found.detail == "`items` listesi 2 öğeden 2000 öğeye büyütüldü"
    big = {"items": ["x" * 1000] * 1000}
    limited = engine({"type": "inflate_json_array", "factor": 1000}).decide(target(big))
    assert limited is not None
    assert limited.body is not None
    assert len(limited.body) <= MAX_INFLATED_BYTES * 1.1


def test_rules_that_cannot_apply_are_skipped() -> None:
    mutation = {"type": "json_mutation", "op": "drop_random_field"}
    assert engine(mutation).decide(target(b"<html>")) is None
    assert engine(mutation).decide(target({})) is None
    assert engine({"type": "replace_body", "body": ""}).decide(target(b"")) is None
    assert engine({"type": "truncate_body", "keep_ratio": 0.5}).decide(target(b"")) is None
    fallback = engine(mutation, {"type": "delay", "ms": 5}).decide(target(b""))
    assert fallback is not None
    assert fallback.effect.type == "delay"


def test_match_patterns() -> None:
    chaos = engine({"type": "kill_connection"}, host="*.test", method="get", path="/notes*")
    assert chaos.decide(target()) is not None
    assert chaos.decide(target(path="/login")) is None
    assert chaos.decide(target(method="POST")) is None
    assert chaos.decide(target(host="other.example")) is None


def test_probability_leaves_some_requests_alone() -> None:
    rules = {
        "version": 1,
        "rules": [{"id": "t.k", "match": {"probability": 0.3}, "effect": {"type": "kill_connection"}}],
    }
    chaos = ChaosEngine(ChaosRules.model_validate(rules), 3)
    hits = sum(chaos.decide(target()) is not None for _ in range(1000))
    assert 250 < hits < 350


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("version: 1\nrules: []", "rules"),
        ("version: 1\nrules: [{id: a.b, match: {probability: 2}, effect: {type: kill_connection}}]", "prob"),
        ("version: 1\nrules: [{id: a.b, match: {probability: 1}, effect: {type: explode}}]", "effect"),
        ("version: 1\nrules: [{id: a.b, match: {probability: 1}, effect: {type: delay}}]", "ms"),
        (
            "version: 1\nrules:\n"
            + "  - {id: a.b, match: {probability: 1}, effect: {type: kill_connection}}\n" * 2,
            "yinelenen kural kimliği: a.b",
        ),
        ("rules: [", "okunamadı"),
    ],
)
def test_bad_rule_files_are_explained(tmp_path: Path, text: str, problem: str) -> None:
    path = tmp_path / "rules.yaml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ConfigError, match=problem):
        load_chaos_rules(path)


def test_field_paths_are_readable() -> None:
    assert [format_path(p) for p in field_paths({"a": {"b": [{"c": 1}]}, "d": 2})] == [
        "a",
        "a.b",
        "a.b[].c",
        "d",
    ]
