"""Splitting a large JSON file part by part (D178): reading, changed records only, and carrying on after a stop."""

from __future__ import annotations

import gzip
import io
import json
import zipfile
from hashlib import sha256

import pytest

from data.synthetic.mdm_json import write_mdm
from prism.connectors.file_json import JsonFileError, RecordIndex, RecordReader, split_file
from prism.connectors.file_json import reader as reader_module
from prism.core import json_path

RECORDS = [{"id": 1, "name": "Asha", "tags": ["a", "b"]}, {"id": 2, "name": "É \" } ] {", "tags": []},
           {"id": 3, "name": "x", "nested": {"deep": [{"k": 1}]}}]
TEXT = {
    "one record per line": "\n".join(json.dumps(r) for r in RECORDS) + "\n",
    "one per line, no last line break": "\n".join(json.dumps(r) for r in RECORDS),
    "one per line, blank lines and Windows line ends": "\r\n\r\n".join(json.dumps(r) for r in RECORDS) + "\r\n",
    "one list": json.dumps(RECORDS),
    "one list, laid out": json.dumps(RECORDS, indent=2, ensure_ascii=False),
    "one after another": " ".join(json.dumps(r, indent=1) for r in RECORDS),
}


def key(record):
    if record.get("id") is None:
        raise ValueError("no id")
    return sha256(str(record["id"]).encode()).digest()[:16]


def parts_of(result):
    return [[json.loads(line) for line in gzip.open(p.path, "rt", encoding="utf-8")] for p in result.parts]


def read_all(text, path="$", chunk=None, monkeypatch=None):
    if chunk:
        monkeypatch.setattr(reader_module, "CHUNK", chunk)
    reader = RecordReader(io.BytesIO(text if isinstance(text, bytes) else text.encode()), path)
    records = [value if value is not None else reader.parse(raw) for raw, value in reader]
    return [json.loads(json_path.dumps(r)) for r in records]  # numbers are kept as text until a column types them


@pytest.mark.parametrize("chunk", [1, 7, 64, None])
@pytest.mark.parametrize("layout", TEXT)
def test_every_layout_gives_the_same_records_at_any_buffer_size(layout, chunk, monkeypatch):
    assert read_all(TEXT[layout], chunk=chunk, monkeypatch=monkeypatch) == RECORDS


@pytest.mark.parametrize("chunk", [1, 9, None])
def test_records_under_a_path(chunk, monkeypatch):
    text = json.dumps({"exported": {"at": [1, "]"]}, "data": {"note": "[", "entities": RECORDS}, "end": True})
    assert read_all(text, "$.data.entities", chunk, monkeypatch) == RECORDS


def test_byte_order_mark_is_left_out():
    assert read_all(b"\xef\xbb\xbf" + TEXT["one list"].encode()) == RECORDS


@pytest.mark.parametrize("text, path, says", [
    ("", "$", "is empty"),
    ("id,name\n1,Asha\n", "$", "does not start with"),
    ('[{"id": 1}, {"id": 2', "$", "record 2 is not complete"),
    ('[{"id": 1}, {"id": 2}', "$", "cut off"),
    ('{"id": 1}\n{"id": 2, "na', "$", "record 2"),
    ('{"id": 1}\n{"id": }\n', "$", "record 2"),
    ('[{"id": 1}, 5]', "$", "record 2 is not an object"),
    ('[{"id": 1}] extra', "$", "more text after"),
    ('{"items": []}', "$.entities", "no field 'entities'"),
    ('{"entities": 4}', "$.entities", "not a list of records"),
    (b'[{"id": "\xff\xfe"}]', "$", "UTF-8"),
])
def test_a_bad_file_says_what_is_wrong_and_where(tmp_path, text, path, says):
    file = tmp_path / "bad.json"
    file.write_bytes(text if isinstance(text, bytes) else text.encode())
    with pytest.raises(JsonFileError, match=says):
        split_file(file, tmp_path / "parts", key_of=key, records_path=path)


def test_gzip_and_zip_files(tmp_path):
    plain = TEXT["one record per line"].encode()
    (tmp_path / "a.jsonl.gz").write_bytes(gzip.compress(plain))
    with zipfile.ZipFile(tmp_path / "a.zip", "w") as z:
        z.writestr("part_1.json", json.dumps(RECORDS[:2]))
        z.writestr("readme.txt", "not records")
        z.writestr("part_2.json", json.dumps(RECORDS[2:]))
    for name in ("a.jsonl.gz", "a.zip"):
        result = split_file(tmp_path / name, tmp_path / name.replace(".", "_"), key_of=key)
        assert [r for part in parts_of(result) for r in part] == RECORDS


def test_a_cut_off_gzip_file_is_refused(tmp_path):
    whole = gzip.compress("\n".join(json.dumps({"id": i, "x": str(i) * 50}) for i in range(5000)).encode())
    (tmp_path / "a.jsonl.gz").write_bytes(whole[: len(whole) // 2])
    with pytest.raises(JsonFileError, match="damaged or cut off"):
        split_file(tmp_path / "a.jsonl.gz", tmp_path / "parts", key_of=key)


def test_parts_close_at_a_number_of_records_or_a_size(tmp_path):
    file = tmp_path / "a.jsonl"
    file.write_text("\n".join(json.dumps({"id": i, "x": "y" * 90}) for i in range(100)))
    by_count = split_file(file, tmp_path / "count", key_of=key, part_records=30)
    assert [p.records for p in by_count.parts] == [30, 30, 30, 10]
    by_size = split_file(file, tmp_path / "size", key_of=key, part_bytes=1200)
    assert all(p.bytes <= 1200 for p in by_size.parts) and sum(p.records for p in by_size.parts) == 100


def _load(index, result):
    for part in result.parts:
        index.part_loaded(part.number)


def _index(tmp_path, digest="v1"):
    return RecordIndex(tmp_path / "index.db", digest)


@pytest.mark.parametrize("layout", ["lines", "array"])
def test_a_second_load_writes_only_new_and_changed_records(tmp_path, layout):
    def uri(record):
        return sha256(record["uri"].encode()).digest()[:16]

    index = _index(tmp_path)
    for day in (1, 2):
        file = write_mdm(tmp_path / f"day{day}.json", 300, day=day, layout=layout)
        result = split_file(file, tmp_path / f"parts{day}", key_of=uri, index=index)
        _load(index, result)
    assert result.records == 302
    assert 0 < result.changed < 20 and result.unchanged == 302 - result.changed


def test_records_of_a_part_that_did_not_load_are_read_again(tmp_path):
    file = tmp_path / "a.jsonl"
    file.write_text("\n".join(json.dumps({"id": i}) for i in range(10)))
    index = _index(tmp_path)
    split_file(file, tmp_path / "p1", key_of=key, index=index, part_records=4)
    index.part_loaded(1)  # the run stopped here
    again = split_file(file, tmp_path / "p2", key_of=key, index=index, part_records=4)
    assert (again.unchanged, [r["id"] for part in parts_of(again) for r in part]) == (4, [4, 5, 6, 7, 8, 9])


def test_another_spec_reads_every_record_again(tmp_path):
    file = tmp_path / "a.jsonl"
    file.write_text(TEXT["one record per line"])
    index = _index(tmp_path)
    _load(index, split_file(file, tmp_path / "p1", key_of=key, index=index))
    index.close()
    assert split_file(file, tmp_path / "p2", key_of=key, index=_index(tmp_path, "v2")).changed == 3


def test_the_later_of_two_copies_wins_even_when_it_is_the_old_text(tmp_path):
    old, new = {"id": 1, "v": "old"}, {"id": 1, "v": "new"}
    index = _index(tmp_path)
    for i, records in enumerate(([old], [new, old])):
        file = tmp_path / f"{i}.jsonl"
        file.write_text("\n".join(json.dumps(r) for r in records))
        result = split_file(file, tmp_path / f"p{i}", key_of=key, index=index)
        if i == 0:
            _load(index, result)
    assert parts_of(result)[0] == [new, old]


def test_a_damaged_index_file_is_started_again(tmp_path):
    (tmp_path / "index.db").write_bytes(b"not a database, but long enough to look like one" * 40)
    assert _index(tmp_path).unchanged([b"x" * 16]) == {}


@pytest.mark.parametrize("name", ["a.jsonl", "a.json", "a.jsonl.gz", "a.zip"])
def test_a_split_that_runs_out_of_time_carries_on_where_it_stopped(tmp_path, name):
    records = [{"id": i, "x": "é" * (i % 7)} for i in range(5000)]
    lines = "\n".join(json.dumps(r, ensure_ascii=False) for r in records).encode()
    if name.endswith(".zip"):
        with zipfile.ZipFile(tmp_path / name, "w") as z:
            z.writestr("1.json", json.dumps(records[:2500]))
            z.writestr("2.json", json.dumps(records[2500:]))
    else:
        data = {"a.jsonl": lines, "a.json": json.dumps(records, ensure_ascii=False).encode(),
                "a.jsonl.gz": gzip.compress(lines)}[name]
        (tmp_path / name).write_bytes(data)
    start, parts, runs, seen = None, [], 0, 0
    while True:
        result = split_file(tmp_path / name, tmp_path / "parts", key_of=key, part_records=700, start=start,
                            parts=parts, stop_after=0)
        runs, seen = runs + 1, seen + result.records
        start, parts = result.checkpoint, result.parts
        if start is None:
            break
    assert runs > 3 and seen == 5000
    assert [r for part in parts_of(result) for r in part] == records


def test_memory_stays_flat_however_large_the_file_is(tmp_path):
    import tracemalloc

    peaks = []
    for size in (6_000_000, 24_000_000):
        file = write_mdm(tmp_path / f"{size}.json", 10**9, layout="array", max_bytes=size)
        tracemalloc.start()
        split_file(file, tmp_path / f"p{size}", key_of=lambda r: r["uri"].encode())
        peaks.append(tracemalloc.get_traced_memory()[1])
        tracemalloc.stop()
    assert peaks[1] < peaks[0] * 1.5


def test_records_with_a_thousand_attributes_do_not_need_more_memory(tmp_path):
    import tracemalloc

    file = write_mdm(tmp_path / "wide.json.gz", 1500, layout="array", wide=True)  # over 100 MB of JSON
    tracemalloc.start()
    result = split_file(file, tmp_path / "parts", key_of=lambda r: r["uri"].encode())
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert result.records == 1500 and peak < 80_000_000


def test_a_number_before_the_list_may_sit_on_a_block_boundary(monkeypatch):
    import io

    from prism.connectors.file_json import reader as r

    text = b'{"total": 123456, "orders": [{"no": 1}, {"no": 2}]}'
    for size in range(4, len(text)):
        monkeypatch.setattr(r, "CHUNK", size)
        assert [int(v["no"]) for _, v in r.RecordReader(io.BytesIO(text), "$.orders", name="f")] == [1, 2], size
