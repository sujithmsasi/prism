"""The JSON path reader shared by the connectors that read JSON (D177)."""

from __future__ import annotations

import pytest

from prism.core import json_path as jp


@pytest.mark.parametrize("text, parts", [
    ("$", ()),
    ("$.id", ("id",)),
    ("$.site.code", ("site", "code")),
    ("$['a name'].x-y", ("a name", "x-y")),
    (r"$['it\'s']", ("it's",)),
])
def test_paths_round_trip(text, parts):
    assert jp.parse_path(text) == parts
    assert jp.parse_path(jp.format_path(parts)) == parts


@pytest.mark.parametrize("text", ["", "id", "$id", "$.", "$..id", "$.a[0]", "$.a[*]", "$['']", "$.a b"])
def test_other_text_is_refused_in_plain_words(text):
    with pytest.raises(jp.PathError, match="JSON path"):
        jp.parse_path(text)


def test_numbers_keep_every_digit():
    rec = jp.loads(b'{"amount": 10.50, "big": 12345678901234567890, "nested": [{"v": 0.10}]}')
    assert jp.to_text(jp.get(rec, "$.amount")) == "10.50"
    assert jp.to_text(jp.get(rec, "$.big")) == "12345678901234567890"
    assert jp.to_text(jp.get(rec, "$.nested")) == '[{"v":0.10}]'


def test_missing_null_and_plain_values():
    rec = jp.loads('{"a": null, "b": true, "c": "x", "d": {"e": 1}}')
    assert jp.get(rec, "$.z") is jp.MISSING
    assert jp.get(rec, "$.c.e") is jp.MISSING
    assert [jp.to_text(jp.get(rec, p)) for p in ("$.z", "$.a", "$.b", "$.c", "$.d")] == ["", "", "true", "x", '{"e":1}']


def test_text_does_not_depend_on_field_order():
    assert jp.dumps(jp.loads('{"b": 1, "a": [2]}')) == jp.dumps(jp.loads('{"a": [2], "b": 1}')) == '{"a":[2],"b":1}'


def test_text_that_is_not_json_is_refused():
    for bad in ("<html>", "NaN", ""):
        with pytest.raises(ValueError):
            jp.loads(bad)


def test_leaf_paths_open_objects_and_keep_lists_whole():
    rec = {"id": 1, "site": {"code": "A", "tags": []}, "slots": [{"x": 1}], "none": {}}
    assert [(jp.format_path(p), v) for p, v in jp.leaf_paths(rec)] == [
        ("$.id", 1), ("$.site.code", "A"), ("$.site.tags", []), ("$.slots", [{"x": 1}]), ("$.none", {})]
