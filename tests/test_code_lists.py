"""Code lists (D218): one meaning for each source code in the domain, joined to a model and never a CASE."""

from __future__ import annotations

import dataclasses
import io
import json
import re
import shutil
import zipfile

import pytest
import yaml
from fastapi.testclient import TestClient
from pydantic import ValidationError

from prism.api.app import create_app
from prism.core import access, asset_locks, catalog, changed_check, code_lists, job_bundle, lineage, live_model, modelling
from prism.core.code_lists import CodeListError
from prism.core.model_spec import ModelSpec
from prism.core.modelling import ModelError
from prism.core.repo_link import DomainRepo
from prism.core.xlsx import Sheet, workbook
from tests.test_asset_locks import ENG, LEAD, as_user
from tests.test_model_history import CARD, D, ENGINES, LATEST, SRC, World, source_model
from tests.test_model_inputs_engines import spark_ok  # noqa: F401 - a fixture

LIST = "transaction_type"
VALUES = [
    {"value": "refund", "meaning": "Money goes back to the customer", "codes": {"aps": ["R", "RF"], "fin": ["09"]}},
    {"value": "payment", "meaning": "The customer pays", "codes": {"aps": ["P"]}},
    {"value": "it's \\ odd", "meaning": "Signs that SQL reads in its own way", "codes": {"aps": ["O'N", "a\\b", ":x"]}},
]
USE = {"column": "kind", "list": LIST, "system": "aps", "from_column": "country"}


def put_list(settings, values=VALUES, name=LIST, publish=True):
    out = code_lists.save(settings, D, name, {"values": values})
    return code_lists.publish(settings, D, name) if publish else out


def coded(use=None, **over) -> dict:
    """A master over `card_source`, whose column country has the code of the source."""
    return {"domain": D, "model": CARD, "layer": "master", "key": ["card_id"], "codes": [{**USE, **(use or {})}],
            "inputs": [{"ref": SRC, "alias": "s", "kind": "model"}],
            "build": {"mode": "sql", "sql": "SELECT s.card_id, s.country, s.limit_amount FROM s"},
            "load": {"pattern": "merge", "delete_missing": True}, **over}


@pytest.fixture(params=ENGINES)
def world(request, settings):
    if request.param == "spark":
        request.getfixturevalue("spark_ok")
    return World(settings, request.param)


@pytest.fixture
def local(settings):
    return World(settings)


def warning(done, name="kind_codes") -> dict:
    return next(t for t in done["tests"] if t["name"] == name)


def kinds(world, column="kind") -> dict:
    return {r["card_id"]: r[column] for r in world.latest()}


# The list ----------------------------------------------------------------------------------------------------------

def test_a_list_is_a_file_that_reads_back(settings, tmp_path):
    specs = tmp_path / "specs"
    shutil.copytree(settings.specs, specs)
    settings = dataclasses.replace(settings, specs=specs)
    before = catalog.baseline_paths(settings, D)
    put_list(settings)
    path = settings.warehouse / "_prism" / "code_lists" / D / LIST / "published.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert data["list"] == LIST and data["values"][0]["codes"] == {"aps": ["R", "RF"], "fin": ["09"]}
    folder = settings.specs / D / "codes"
    folder.mkdir()
    path.rename(folder / "from_repo.yaml")
    text = (folder / "from_repo.yaml").read_text(encoding="utf-8")
    (folder / "from_repo.yaml").write_text(text.replace(f"list: {LIST}", "list: from_repo"), encoding="utf-8")
    assert code_lists.published(settings, D, "from_repo").systems == ["aps", "fin"]
    assert catalog.baseline_paths(settings, D) == before  # a list is no object of the domain
    with pytest.raises(CodeListError, match="a file in the repository"):
        code_lists.delete(settings, D, "from_repo")


@pytest.mark.parametrize("values, message", [
    ([], "at least 1"),
    ([{"value": "", "meaning": "x"}], "A value is blank"),
    ([{"value": "a", "meaning": ""}], "The standard value a has no meaning"),
    ([{"value": "a", "meaning": "x"}, {"value": "a ", "meaning": "y"}], "two times"),
    ([{"value": "a", "meaning": "x", "codes": {"aps": ["R"]}}, {"value": "b", "meaning": "y", "codes": {"aps": [" R"]}}],
     "only one meaning"),
    ([{"value": "a", "meaning": "x", "codes": {"aps": [False]}}], "Put it in quotes"),
    ([{"value": "a", "meaning": "x", "codes": {"aps": ["a\nb"]}}], "line break"),
    ([{"value": "a", "meaning": "x", "codes": {"aps": ["${env:HOME}"]}}], "variable"),
    ([{"value": "a", "meaning": "${env:HOME}"}], "variable"),
    ([{"value": "a", "meaning": "x", "codes": ["R"]}], "for each source system"),
    ([{"value": "a", "meaning": "x", "codes": {"aps": "RF"}}], "must be a list"),
    ([{"value": "a", "meaning": "x", "codes": {"aps": 9}}], "must be a list"),
    ([{"value": "a", "meaning": "x", "codes": {"Aps Two": ["R"]}}], "small letters"),
    ([{"value": "a", "meaning": "x", "codes": {"aps": [str(n) for n in range(2001)]}}], "2,001 codes"),
])
def test_a_list_that_cannot_work_is_refused(settings, values, message):
    with pytest.raises(ValidationError, match=message):
        code_lists.save(settings, D, LIST, {"values": values})
    assert code_lists.names(settings, D) == []


def test_one_code_can_be_of_two_systems(settings):
    values = [{"value": "a", "meaning": "x", "codes": {"aps": ["R"]}}, {"value": "b", "meaning": "y", "codes": {"fin": ["R"]}}]
    put_list(settings, values)
    assert code_lists.published(settings, D, LIST).pairs("fin") == [("R", "b")]


@pytest.mark.parametrize("text", ["values: [", "list: transaction_type\nvalues:\n- {value: a, meaning: x, codes: {aps: [NO]}}"])
def test_a_file_with_a_mistake_says_so(local, text):
    put_list(local.settings)
    local.put((1, "R", 5))
    local.run(coded())
    path = local.settings.warehouse / "_prism" / "code_lists" / D / LIST / "published.yaml"
    path.write_text(text, encoding="utf-8")
    assert code_lists.overview(local.settings, D)[0]["status"] == "unreadable"
    assert f"cannot read the code list {LIST}" in local.run(ok=False)["message"]
    assert "cannot read" in TestClient(create_app(local.settings)).get(f"/api/domains/{D}/code-lists/{LIST}").json()["detail"]


def test_the_page_shows_the_models_and_the_difference_before_the_publish(local):
    put_list(local.settings)
    local.put((1, "R", 5))
    local.run(coded())
    draft = [{**VALUES[0], "codes": {"aps": ["R"]}}, {**VALUES[1], "meaning": "Paid", "codes": {"aps": ["P", "PY"]}}]
    shown = put_list(local.settings, draft, publish=False)
    assert [(u["model"], u["columns"]) for u in shown["used_by"]] == [(CARD, [{"column": "kind", "system": "aps"}])]
    assert [(r["system"], r["code"]) for r in shown["difference"]["new"]] == [("aps", "PY")]
    assert [(r["system"], r["code"]) for r in shown["difference"]["gone"]] == [("aps", ":x"), ("aps", "O'N"), ("aps", "RF"),
                                                                              ("aps", "a\\b"), ("fin", "09")]
    assert [r["code"] for r in shown["difference"]["changed"]] == ["P"]
    assert code_lists.overview(local.settings, D)[0]["status"] == "draft"


def test_a_list_that_a_model_needs_stays(local):
    put_list(local.settings)
    local.put((1, "R", 5))
    local.run(coded())
    with pytest.raises(CodeListError, match=f"{CARD} still uses"):
        code_lists.delete(local.settings, D, LIST)
    shown = put_list(local.settings, [{**VALUES[0], "codes": {"fin": ["09"]}}], publish=False)
    assert shown["missing"] == [f"{CARD} uses the codes of aps"]
    with pytest.raises(CodeListError, match="no codes for a source system"):
        code_lists.publish(local.settings, D, LIST)
    assert code_lists.discard(local.settings, D, LIST)["status"] == "published"
    modelling.save_model(local.settings, D, {**coded(), "codes": []})
    modelling.publish_model(local.settings, D, CARD)
    assert code_lists.delete(local.settings, D, LIST)["deleted"] and code_lists.names(local.settings, D) == []


# In a model ---------------------------------------------------------------------------------------------------------

def test_a_model_gets_the_standard_value_and_a_warning_names_the_unknown_codes(world):
    """A18."""
    put_list(world.settings)
    world.put((1, "R", 5), (2, " P ", 5), (3, "X", 5), (4, "X", 5), (5, "Y", 5), (6, None, 5), (7, "", 5), (8, "O'N", 5),
              (9, "a\\b", 5), (10, ":x", 5), (11, "r", 5), (12, "R\u00a0", 5))
    done = world.run(coded(codes=[USE, {**USE, "column": "kind_text", "gives": "meaning"}]))
    odd = "it's \\ odd"
    assert kinds(world) == {1: "refund", 2: "payment", 3: None, 4: None, 5: None, 6: None, 7: None, 8: odd, 9: odd, 10: odd, 11: None, 12: "refund"}
    assert kinds(world, "kind_text")[1] == "Money goes back to the customer"
    said = warning(done)
    assert said["status"] == "warned"
    assert "X (2), Y (1), r (1)" in said["message"] and "4 rows have a code" in said["message"]
    assert "X (2), Y (1), r (1)" in done["message"]  # a person sees it without the log


def test_every_code_is_known(local):
    put_list(local.settings)
    local.put((1, "R", 5), (2, None, 5))
    said = warning(local.run(coded()))
    assert (said["status"], said["message"]) == ("passed", f"every code is in the list {LIST}")


def test_many_unknown_codes_are_counted(local):
    put_list(local.settings)
    local.put(*[(n, f"U{n:02}", 5) for n in range(1, 14)])
    message = warning(local.run(coded()))["message"]
    assert "U10 (1) and 3 more" in message and "U11" not in message


def test_numbers_can_be_codes(world):
    put_list(world.settings, [{"value": "small", "meaning": "x", "codes": {"aps": ["5"]}}])
    world.put((1, "R", 5), (2, "R", 7))
    done = world.run(coded({"from_column": "limit_amount"}))
    assert kinds(world) == {1: "small", 2: None} and "7 (1)" in warning(done)["message"]


def test_a_long_list_is_a_join(local):
    """A19: 300 codes."""
    put_list(local.settings, [{"value": f"v{n}", "meaning": "x", "codes": {"aps": [f"C{n}"]}} for n in range(300)])
    local.put((1, "C7", 5))
    local.run(coded())
    spec = modelling.load_model(local.settings, D, CARD)[0]
    for sql in (modelling.model_detail(local.settings, D, CARD)["sql"], modelling.spark_compiled(local.settings, spec)["sql"]):
        assert "CASE" not in sql.upper() and re.search(r"LEFT JOIN", sql) and sql.count("'C") == 300
    assert kinds(local) == {1: "v7"}


@pytest.mark.parametrize("use, message", [
    ({"list": "no_such"}, "has no code list no_such"),
    ({"system": "epc"}, "has no codes for epc. It has codes for aps, fin"),
    ({"from_column": "nothing"}, "no such column"),
    ({"column": "limit_amount"}, "already gives the column limit_amount"),
])
def test_what_does_not_fit_says_what_to_do(local, use, message):
    put_list(local.settings)
    local.put((1, "R", 5))
    try:
        said = local.run(coded(use), ok=False)["message"]
    except ModelError as exc:  # a save already sees some of them
        said = str(exc)
    assert message in said


@pytest.mark.parametrize("over, message", [
    ({"codes": [USE, USE]}, "two columns with the name kind"),
    ({"codes": [{**USE, "column": "updated_ts"}]}, "PRISM adds updated_ts"),
    ({"codes": [{**USE, "list": ""}]}, "choose a code list"),
    ({"codes": [USE], "surrogate_key": "kind"}, "two columns with the name kind"),
])
def test_a_model_that_cannot_work_is_refused(over, message):
    with pytest.raises(ValidationError, match=message):
        ModelSpec.model_validate({**coded(), **over})


def test_a_draft_of_a_list_changes_no_model(local):
    put_list(local.settings, publish=False)
    local.put((1, "R", 5))
    with pytest.raises(ModelError, match="is not published yet"):
        local.run(coded())
    code_lists.publish(local.settings, D, LIST)
    local.run(coded())
    put_list(local.settings, [{**VALUES[0], "value": "money_back"}], publish=False)
    local.run(coded())
    assert kinds(local) == {1: "refund"}


def test_the_key_and_a_link_can_use_the_column(local):
    """`kind` is a part of the key, and so of the surrogate key."""
    put_list(local.settings)
    local.put((1, "R", 5), (1, "P", 5))
    local.run(coded(key=["card_id", "kind"], surrogate_key="card_sk"))
    rows = local.latest()
    assert {r["kind"] for r in rows} == {"refund", "payment"} and len({r["card_sk"] for r in rows}) == 2


@pytest.mark.parametrize("build", [
    {"mode": "mapping", "mapping": {"primary": "s", "columns": [{"name": n, "expr": f"s.{n}"} for n in ("card_id", "country")]}},
    {"mode": "steps", "steps": [{"name": "all_rows", "type": "sql", "sql": "SELECT s.card_id, s.country FROM s"}]},
])
def test_every_way_to_build_can_use_a_list(local, build):
    put_list(local.settings)
    local.put((1, "R", 5), (2, "X", 5))
    done = local.run(coded(build=build))
    assert kinds(local) == {1: "refund", 2: None} and "X (1)" in warning(done)["message"]


def test_a_new_value_in_the_list_is_new_logic(local):
    """A table with history: the latest versions get the new value, or a new version, as the model says."""
    put_list(local.settings)
    local.put((1, "R", 5), (2, "P", 5))
    data = coded(master_type="component", history="scd2", versions={"new_logic": "new_version"}, load={"pattern": "merge"})
    local.run(data)
    put_list(local.settings, [{**VALUES[0], "value": "money_back"}, VALUES[1]])
    local.run()
    assert kinds(local) == {1: "money_back", 2: "payment"}
    assert sorted((r["card_id"], r["kind"], r[LATEST]) for r in local.all()) == [
        (1, "money_back", "Y"), (1, "refund", "N"), (2, "payment", "Y")]


def test_another_order_in_the_list_is_no_change(local):
    put_list(local.settings)
    local.put((1, "R", 5))
    modelling.save_model(local.settings, D, coded())
    spec = modelling.load_model(local.settings, D, CARD)[0]
    before = modelling.with_keys(local.settings, spec)
    put_list(local.settings, [{**v, "codes": {s: c[::-1] for s, c in v["codes"].items()}} for v in VALUES[::-1]])
    assert modelling.with_keys(local.settings, spec) == before


def test_a_model_that_builds_only_changed_rows(local):
    """The check covers the list, and a change in the list asks for a new check."""
    put_list(local.settings)
    modelling.save_model(local.settings, D, source_model("raw_card"))
    local.put((1, "R", 5), (2, "P", 5), name="raw_card")
    local.run({**source_model(SRC), "inputs": [{"ref": "raw_card", "alias": "r", "kind": "model"}],
               "build": {"mode": "sql", "sql": "SELECT r.card_id, r.country, r.limit_amount FROM r"},
               "load": {"pattern": "merge", "delete_missing": True, "rebuild": "changed"}})
    data, why = modelling.with_changed_rows(local.settings, D, coded())
    assert why is None
    modelling.save_model(local.settings, D, data)
    assert changed_check.check(local.settings, D, CARD)["passed"]
    local.run(data)
    spec = modelling.load_model(local.settings, D, CARD)[0]
    assert modelling.may_build_changed(local.settings, spec)
    assert code_lists.detail(local.settings, D, LIST)["used_by"][0]["checks_changed_rows"]
    put_list(local.settings, [{**VALUES[0], "value": "money_back"}, VALUES[1]])
    assert not modelling.may_build_changed(local.settings, spec)
    local.run(data)
    assert kinds(local) == {1: "money_back", 2: "payment"}


def test_a_list_that_is_published_during_a_run_makes_no_false_version(local, monkeypatch):
    """The run keeps the list that it began with, also in what the table says about its logic."""
    put_list(local.settings)
    local.put((1, "R", 5))
    data = coded(master_type="component", history="scd2", load={"pattern": "merge"})
    modelling.save_model(local.settings, D, data, keep_versions=True)
    real = modelling._build

    def build(*a, **kw):
        out = real(*a, **kw)
        put_list(local.settings, [{**VALUES[0], "value": "money_back"}])
        return out

    monkeypatch.setattr(modelling, "_build", build)
    local.run()
    assert kinds(local) == {1: "refund"}
    monkeypatch.setattr(modelling, "_build", real)
    local.run()
    assert [(r["kind"], r[LATEST]) for r in local.all()] == [("money_back", "Y")]


def test_a_key_from_a_list_builds_all_rows(local):
    """PRISM cannot tell from a changed row which such keys it touches."""
    put_list(local.settings)
    data = coded(key=["card_id", "kind"])
    found = modelling.changed_rows_options(local.settings, D, data)
    assert not found["possible"] and "comes from a code list" in found["reason"]
    assert "comes from a code list" in modelling.with_changed_rows(local.settings, D, data)[1]


def test_a_live_mart_uses_the_list(world):
    put_list(world.settings)
    world.put((1, "R", 5))
    world.run(coded())
    mart = {"domain": D, "model": "card_live", "layer": "mart", "key": ["card_id"], "inputs": [{"ref": CARD, "alias": "c", "kind": "model",
            "read": "live"}], "build": {"mode": "sql", "sql": "SELECT c.card_id, c.kind FROM c"}}
    modelling.save_model(world.settings, D, mart)
    assert "LEFT JOIN (VALUES" in live_model.expanded(world.settings, modelling.load_model(world.settings, D, "card_live")[0]).build.sql
    world.run(mart)  # the source of the card table gives no row, so this shows only that the SQL runs
    assert world.latest("card_live", "mart") == []


def test_the_lineage_goes_to_the_column_with_the_source_code(local):
    put_list(local.settings)
    local.put((1, "R", 5))
    local.run(coded())
    g = lineage.graph(local.settings, D)
    table = next(t for t in g.tables.values() if t["name"] == CARD)
    assert "kind" in [c["name"] for c in table["columns"]] and not table["problem"]
    assert [e.source[1] for e in g.edges if e.target == (table["id"], "kind")] == ["country"]


def test_the_job_config_has_the_join(local):
    put_list(local.settings)
    local.put((1, "R", 5))
    local.run(coded())
    modelling.publish_model(local.settings, D, CARD)
    spec = modelling.load_model(local.settings, D, CARD)[0]
    assert "spec_field:model_history" in job_bundle.model_requires(spec, "glue")
    repo = DomainRepo(repo="o/r")
    assert any("columns from a code list" in r for r in job_bundle.model_reasons(local.settings, spec, "0.13.0", repo, "glue"))
    assert "LEFT JOIN (VALUES" in json.dumps(modelling.planned_sql(local.settings, spec))


# The Excel file ----------------------------------------------------------------------------------------------------

def sheet(*rows, headings=code_lists.HEADINGS) -> bytes:
    return workbook([Sheet("codes", headings, rows)])


def test_a_list_goes_to_excel_and_back(settings):
    values = [*VALUES, {"value": "other", "meaning": "No system sends it yet", "codes": {}}]
    put_list(settings, values)
    assert code_lists.from_excel(code_lists.to_excel(settings, D, LIST)) == {"values": values}


def test_the_columns_can_have_another_order_and_numbers_stay_whole(settings):
    data = sheet((9, "aps", "refund", "Back"), ("09", "aps", "refund", ""), ("", "", "", ""), ("R", "FIN", "refund", "Back"),
                 headings=("source code", "Source System", "Standard value", "meaning"))
    assert code_lists.from_excel(data) == {"values": [{"value": "refund", "meaning": "Back", "codes": {"aps": ["9", "09"], "fin": ["R"]}}]}


def by_excel(cells: str, shared: str = "", head: str = "") -> bytes:
    """A file as Excel writes it: the texts are in a part of their own."""
    out, was = io.BytesIO(), zipfile.ZipFile(io.BytesIO(sheet()))
    main = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    with zipfile.ZipFile(out, "w") as z:
        for name in was.namelist():
            z.writestr(name, f"{head}<worksheet {main}><sheetData>{cells}</sheetData></worksheet>" if "sheet1" in name else was.read(name))
        z.writestr("xl/sharedStrings.xml", f"<sst {main}>{shared}</sst>")
    return out.getvalue()


def test_a_file_that_excel_wrote(settings):
    head = "".join(f'<c r="{c}1" t="inlineStr"><is><t>{h}</t></is></c>' for c, h in zip("ABDE", code_lists.HEADINGS))
    cells = (f'<row r="1">{head}</row><row r="2"/><row r="3"><c r="A3" t="s"><v>0</v></c><c r="B3" t="s"><v>1</v></c><c r="D3" t="str">'
             '<f>LOWER("APS")</f><v>aps</v></c><c r="E3"><v>1E2</v></c></row>')
    shared = '<si><t>refund</t></si><si><r><t>Money </t></r><r><t>back</t></r><rPh sb="0" eb="1"><t>no</t></rPh></si>'
    assert code_lists.from_excel(by_excel(cells, shared)) == {
        "values": [{"value": "refund", "meaning": "Money back", "codes": {"aps": ["100"]}}]}


def test_a_damaged_file_says_what_to_do():
    broken = bytearray(sheet(("refund", "Back", "aps", "R")))
    at = broken.index(b"xl/worksheets/sheet1.xml") + 40
    broken[at:at + 30] = b"\xff" * 30
    texts = [bytes(broken), by_excel('<row r="1"><c r="A1" t="s"><v>abc</v></c></row>'), by_excel("", head="\u0000")]
    for data in (*texts, sheet().replace(b"PK", b"XX")):
        with pytest.raises(CodeListError, match="cannot read this file"):
            code_lists.from_excel(data)


@pytest.mark.parametrize("data, message", [
    (b"a,b\n1,2", "Save it in Excel as an Excel workbook"),
    (sheet(("x",), headings=("Code",)), "It has no Standard value, Meaning, Source system, Source code"),
    (sheet(), "no rows below"),
    (sheet(("", "", "", ""), ("", "x", "aps", "R")), "Row 3 has no standard value"),
    (sheet(("a", "x", "aps", "")), "a source system without a code"),
    (sheet(("a", "x", "", "R")), "a source code without a source system"),
    (sheet(("a", "x", "aps", "R"), ("a", "y", "aps", "S")), "Row 3 gives a another meaning"),
    (by_excel('<row r="1"><c r="A1" t="e"><v>#REF!</v></c></row>'), "The cell A1 has the error #REF!"),
    (by_excel("", head='<!DOCTYPE x [<!ENTITY a "b">]>'), "Excel did not write it"),
])
def test_a_file_that_does_not_fit_says_what_to_do(data, message):
    with pytest.raises(CodeListError, match=re.escape(message)):
        code_lists.from_excel(data)


# The API -----------------------------------------------------------------------------------------------------------

def test_the_page_works_through_the_api(settings):
    client = TestClient(create_app(settings))
    url = f"/api/domains/{D}/code-lists"
    assert client.get(url).json() == []
    values = client.post(f"{url}/read-excel", content=sheet(("refund", "Back", "aps", "R"))).json()["values"]
    saved = client.put(f"{url}/{LIST}", json={"description": "Kinds", "values": values}).json()
    assert saved["status"] == "draft" and not saved["has_published"] and saved["spec"]["list"] == LIST
    refused = client.put(f"{url}/{LIST}", json={"values": [{"value": "a", "meaning": ""}]})
    assert refused.status_code == 422 and "a has no meaning" in refused.json()["detail"][0]["message"]
    assert client.post(f"{url}/{LIST}/publish").json()["versions"][0]["version"] == 1
    assert client.get(url).json()[0] | {"description": "Kinds"} == {
        "list": LIST, "description": "Kinds", "status": "published", "values": 1, "codes": 1, "systems": ["aps"], "published": ["aps"]}
    assert client.get(f"{url}/{LIST}/excel").content[:2] == b"PK"
    assert client.post(f"{url}/{LIST}/publish").status_code == 409
    assert client.get(f"{url}/no_such").status_code == 404 and client.get(f"{url}/No Such").status_code == 404
    assert client.delete(f"{url}/{LIST}").json()["deleted"] and client.get(url).json() == []


def test_a_published_list_is_locked(settings):
    """As every other spec when roles are on (D171)."""
    access.set_source(settings, "mock")
    with as_user(ENG):
        put_list(settings, publish=False)
    assert asset_locks.lock_of(settings, "code_list", D, LIST)["owner"] == ENG
    with as_user(ENG):
        code_lists.publish(settings, D, LIST)
        with pytest.raises(asset_locks.LockError, match=f"Code list {LIST} is published"):
            put_list(settings, publish=False)
    asset_locks.open_for_change(settings, "code_list", D, LIST, ENG, "Add the codes of a new source.", LEAD)
    with as_user(ENG):
        assert put_list(settings, publish=False)["status"] == "draft"
