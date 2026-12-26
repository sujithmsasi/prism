"""The shared test cases (D221): files with known answers that both engines give, and any other runtime can check."""

import json
import shutil
from pathlib import Path

import pytest

from data.synthetic import shared_cases as inputs
from data.synthetic.change_stories import STORIES
from prism import cli
from prism.core import case_rules, shared_cases
from prism.core.spec_io import parse_object_spec
from prism.engine.spark_iceberg import spark_status

PACK = Path(__file__).resolve().parents[1] / "shared_cases"
NAMES = [c.name for c in shared_cases.read_pack(PACK).cases] if (PACK / shared_cases.INDEX).exists() else []


def _case(name):
    return next(c for c in shared_cases.read_pack(PACK).cases if c.name == name)


def _rows(name, step, table):
    return shared_cases.expected_rows(PACK, _case(name), step, table)


@pytest.mark.parametrize("engine", ["local", pytest.param("spark", marks=pytest.mark.spark)])
@pytest.mark.parametrize("name", NAMES)
def test_a_case_gives_the_expected_rows(name, engine, tmp_path):
    if engine == "spark" and not spark_status()["available"]:
        pytest.skip(f"Spark engine not available: {spark_status()['reason']}")
    pack = shared_cases.read_pack(PACK)
    assert shared_cases.check_case(pack, _case(name), engine, tmp_path) == []


def test_the_pack_has_cases():
    assert len(NAMES) >= 15


def test_the_pack_is_the_one_the_inputs_give(tmp_path):
    shared_cases.write_pack(tmp_path / "pack", inputs.cases(), tmp_path / "work")
    made = {p.relative_to(tmp_path / "pack").as_posix(): p.read_bytes() for p in (tmp_path / "pack").rglob("*") if p.is_file()}
    kept = {p.relative_to(PACK).as_posix(): p.read_bytes() for p in PACK.rglob("*") if p.is_file() and p.name != "README.md"}
    assert sorted(made) == sorted(kept)
    assert [name for name in made if made[name] != kept[name]] == []


def test_the_change_stories_end_with_the_value_each_story_names():
    for name in ("qlik_change_stories", "qlik_change_stories_base_history", "qlik_change_stories_datalake_only"):
        case = _case(name)
        last = len(case.steps)
        lake = {r["payment_id"]: r["transit_status"] for r in _rows(name, last, "datalake") if r["latest_row_indicator"] == "Y"}
        assert [lake.get(i) for i in range(len(STORIES))] == [value for _, value in STORIES.values()], name
        if "base" in case.compare:
            base = {r["payment_id"]: r["transit_status"] for r in _rows(name, last, "base")
                    if r.get("latest_row_indicator", "Y") == "Y"}
            assert base == lake, name


def test_an_update_and_its_delete_leave_no_row():
    name = "qlik_update_and_delete_in_one_file"
    assert [r["payment_id"] for r in _rows(name, 1, "base")] == [0, 1, 2]
    assert [r["payment_id"] for r in _rows(name, 2, "base")] == [0, 2]
    assert [r["payment_id"] for r in _rows(name, 2, "datalake") if r["latest_row_indicator"] == "Y"] == [0, 2]


def test_a_full_file_closes_the_missing_key_in_base_history():
    for table in ("datalake", "base"):
        flags = sorted((r["batch_ref"], r["latest_row_indicator"]) for r in _rows("full_file_base_history", 2, table))
        assert flags == [("A", "Y"), ("B", "N"), ("C", "Y")], table


def test_a_time_with_a_zone_code_is_stored_in_utc():
    rows = {r["event_id"]: r["event_time"] for r in _rows("file_time_zone_codes", 1, "datalake")}
    assert rows[1] == "2026-07-01T10:00:00.000000Z"  # 12:00 CEST
    assert rows[2] == "2026-07-01T11:00:00.000000Z"  # 12:00 BST
    assert len(set(rows.values())) > 5


def test_a_changed_row_is_named(tmp_path):
    name = "qlik_update_and_delete_in_one_file"
    shutil.copytree(PACK, tmp_path / "pack")
    path = tmp_path / "pack" / "cases" / name / _case(name).steps[1].tables["base"]
    path.write_text(path.read_text(encoding="utf-8").replace('"transit_status":"a"', '"transit_status":"settled"'),
                    encoding="utf-8")
    pack = shared_cases.read_pack(tmp_path / "pack")
    found = shared_cases.check_case(pack, pack.cases[NAMES.index(name)], "local", tmp_path / "work")
    assert len(found) == 1
    assert "Step 2" in found[0] and "base" in found[0] and '"transit_status":"settled"' in found[0]


def test_the_index_has_the_rules_and_digest_of_each_case():
    index = json.loads((PACK / shared_cases.INDEX).read_text(encoding="utf-8"))
    assert index["contract"] == shared_cases.CONTRACT
    for entry in index["cases"]:
        case, folder = _case(entry["name"]), PACK / "cases" / entry["name"]
        spec = parse_object_spec((folder / case.spec).read_text(encoding="utf-8"))
        assert entry["rules"] == case.rules == case_rules.rules_of(spec)
        assert entry["digest"] == shared_cases.digest_of(folder)


def test_every_rule_of_the_seeded_file_and_change_objects_has_a_case(settings):
    from prism.core import catalog

    tested = {rule for name in NAMES for rule in _case(name).rules}
    for name in ("adyen_settlement_detail", "eft_batch_summary", "payment_in_transit", "bank_transfer"):
        assert set(case_rules.rules_of(catalog.load_object(settings, "finance_accounting", name))) <= tested, name


def test_the_rules_of_a_spec(spec):
    assert case_rules.rules_of(spec) == ["base:scd1", "datalake:scd2", "effective_date:arrival", "load:incremental_file",
                                         "source:file_csv", "time_zone:column"]
    with_base = spec.model_copy(update={"base": spec.base.model_copy(update={"enabled": True, "history": "scd2"}),
                                        "load_mode": "full_file"})
    assert case_rules.rules_of(with_base) == ["base:scd2", "datalake:scd2", "effective_date:arrival", "load:full_file",
                                              "source:file_csv", "time_zone:column"]


def test_the_command_checks_the_pack(capsys):
    assert cli.main(["cases", "check", "--case", "file_changed_rows_keep_history"]) == 0
    assert "PASS  file_changed_rows_keep_history" in capsys.readouterr().out


def test_the_command_says_what_differs(tmp_path, capsys):
    shutil.copytree(PACK, tmp_path / "pack")
    name = "full_file_closes_missing_keys"
    path = tmp_path / "pack" / "cases" / name / "expected" / "02_datalake.jsonl"
    path.write_text(path.read_text(encoding="utf-8").replace('"latest_row_indicator":"N"', '"latest_row_indicator":"Y"'),
                    encoding="utf-8")
    assert cli.main(["cases", "check", "--case", name, "--folder", str(tmp_path / "pack")]) == 1
    out = capsys.readouterr().out
    assert f"FAIL  {name}" in out and "Step 2" in out


def test_the_command_writes_the_pack(tmp_path, capsys):
    assert cli.main(["cases", "write", "--folder", str(tmp_path / "pack")]) == 0
    assert (tmp_path / "pack" / shared_cases.INDEX).read_bytes() == (PACK / shared_cases.INDEX).read_bytes()


def test_the_pack_uses_the_column_names_of_a_job_config(settings):
    from prism.core import job_bundle

    assert shared_cases.read_pack(PACK).settings == shared_cases.column_settings() == job_bundle.column_settings(settings)


def test_a_pack_of_another_contract_is_refused(tmp_path):
    index = json.loads((PACK / shared_cases.INDEX).read_text(encoding="utf-8"))
    (tmp_path / shared_cases.INDEX).write_text(json.dumps({**index, "contract": "prism-shared-cases/v2", "cases": []}),
                                               encoding="utf-8")
    with pytest.raises(shared_cases.PackError, match="contract is 'prism-shared-cases/v2'"):
        shared_cases.read_pack(tmp_path)


def test_a_missing_pack_says_how_to_write_it(tmp_path, capsys):
    assert cli.main(["cases", "check", "--folder", str(tmp_path)]) == 2
    assert "python -m prism cases write" in capsys.readouterr().err


def test_an_unknown_field_in_a_case_is_named(tmp_path):
    shutil.copytree(PACK, tmp_path / "pack")
    path = tmp_path / "pack" / "cases" / NAMES[0] / "case.json"
    path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), "engine": "spark"}), encoding="utf-8")
    with pytest.raises(shared_cases.PackError, match="case.json: engine"):
        shared_cases.read_pack(tmp_path / "pack")


def test_a_row_that_must_be_there_twice_is_counted(tmp_path):
    name = "file_every_row_kept"  # the second file has seven rows of the first one again, and every row is kept
    shutil.copytree(PACK, tmp_path / "pack")
    path = tmp_path / "pack" / "cases" / name / "expected" / "02_datalake.jsonl"
    lines = path.read_text(encoding="utf-8").split("\n")
    twice = next(line for line in lines if lines.count(line) == 2)
    once = next(line for line in lines if line and lines.count(line) == 1)
    lines[lines.index(once)] = twice  # as many rows as before: one row three times, and one row gone
    path.write_text("\n".join(lines), encoding="utf-8")
    pack = shared_cases.read_pack(tmp_path / "pack")
    found = shared_cases.check_case(pack, pack.cases[NAMES.index(name)], "local", tmp_path / "work")
    assert len(found) == 1 and "1 expected rows are missing, and 1 rows are not expected" in found[0]


def test_a_case_name_that_is_not_there_is_refused(capsys):
    assert cli.main(["cases", "check", "--case", "qlik_two_dayz"]) == 2
    assert "There is no shared test case named qlik_two_dayz" in capsys.readouterr().err


def test_a_seeded_spec_can_change_without_changing_a_case():
    assert inputs.SPECS.is_dir() and "specs" not in inputs.SPECS.relative_to(PACK.parent).parts


def test_no_file_of_the_pack_has_windows_line_ends():
    assert [p.relative_to(PACK).as_posix() for p in PACK.rglob("*") if p.is_file() and b"\r" in p.read_bytes()] == []
