"""``parse_reply``: pure JSON as before, plus the last JSON list inside a reply wrapped in prose."""

from __future__ import annotations

import json

import pytest

from pensieve_traces.builders.convomem._common import parse_reply

ITEM = {"subject": "home city", "value": "Lisbon"}
ITEMS = [ITEM]
JSON_ITEMS = json.dumps(ITEMS)


@pytest.mark.parametrize(
    "raw",
    [
        JSON_ITEMS,
        f"  {JSON_ITEMS}\n",
        json.dumps({"facts": ITEMS}),
        f"```json\n{JSON_ITEMS}\n```",
        f"<think>maybe [1] or {{2}}</think>\n{JSON_ITEMS}",
    ],
)
def test_pure_json_parses_as_before(raw: str) -> None:
    assert parse_reply(raw) == ITEMS


def test_empty_list_stays_empty() -> None:
    assert parse_reply("[]") == []


@pytest.mark.parametrize(
    "raw",
    [
        f"Here is what I found:\n{JSON_ITEMS}\nLet me know if you need anything else.",
        f"Here you go: {JSON_ITEMS}",
        f"{JSON_ITEMS}\nHope that helps!",
        f"Here is the JSON:\n```json\n{JSON_ITEMS}\n```\nAnything else?",
        f"Here is what I found: {json.dumps({'facts': ITEMS})} Done.",
        f"<think>draft {{x}}</think>Sure!\n{JSON_ITEMS}",
    ],
)
def test_prose_around_the_list_is_ignored(raw: str) -> None:
    assert parse_reply(raw) == ITEMS


def test_last_list_wins_when_the_example_is_repeated() -> None:
    example = '[{"subject": "example", "value": "x"}]'
    raw = f"For example, {example}.\nMy answer:\n{JSON_ITEMS}"
    assert parse_reply(raw) == ITEMS


def test_last_single_list_object_wins_over_an_earlier_list() -> None:
    raw = f"First {JSON_ITEMS} then {json.dumps({'facts': [{'a': 1}]})}"
    assert parse_reply(raw) == [{"a": 1}]


def test_nested_list_is_not_taken_on_its_own() -> None:
    nested = [{"subject": "s", "indices": [0, 1]}]
    assert parse_reply(f"Answer: {json.dumps(nested)} bye") == nested


def test_object_with_several_keys_is_skipped_whole() -> None:
    raw = f'{JSON_ITEMS} and then {{"a": [1], "b": [2]}} and braces {{like this}}'
    assert parse_reply(raw) == ITEMS


def test_braces_and_brackets_in_prose_do_not_confuse_it() -> None:
    raw = f"Note [see below] and {{curly}}: {JSON_ITEMS}"
    assert parse_reply(raw) == ITEMS


@pytest.mark.parametrize(
    "raw",
    [
        '[{"indices": [0, 3]}, {"indices": [5]}, {"indi',  # cut off at max_tokens
        '[{"indices": [0, 3]}, {"indices": [5]},]',  # trailing comma
        "see [1] for details",
        'Items: ["a", "b"] done',
    ],
)
def test_fragments_and_non_object_lists_are_not_taken_from_prose(raw: str) -> None:
    with pytest.raises(ValueError):
        parse_reply(raw)


def test_an_empty_list_in_prose_is_accepted() -> None:
    assert parse_reply("Nothing found: []") == []


def test_long_prose_full_of_brackets_stays_fast() -> None:
    import time

    start = time.monotonic()
    with pytest.raises(ValueError):
        parse_reply("[a] " * 80000)
    assert time.monotonic() - start < 2


@pytest.mark.parametrize(
    "raw,exc",
    [
        ("", ValueError),
        ("Sorry, I found nothing.", ValueError),
        ("Sorry [no list] {here}", ValueError),
        ('{"a": [1], "b": [2]}', TypeError),
        ('{"facts": "no"}', TypeError),
        ('"just text"', TypeError),
        ("42", TypeError),
        ('Answer: {"a": [1], "b": [2]}', ValueError),
    ],
)
def test_no_usable_list_raises_the_same_types_as_before(raw: str, exc: type) -> None:
    with pytest.raises(exc):
        parse_reply(raw)


@pytest.mark.parametrize("raw", ["[" * 100_000, "Here: " + "[" * 100_000, '{"a":' * 100_000])
def test_deeply_nested_replies_raise_value_error(raw: str) -> None:
    with pytest.raises(ValueError):
        parse_reply(raw)
