"""The Excel sheet for the data catalogue (D195, A9)."""

import io
import zipfile
from xml.etree import ElementTree

import pytest
from fastapi.testclient import TestClient
from test_glossary import ACTIVITY, D, TXN, save, term

from prism.api.app import create_app
from prism.cli import main
from prism.core import glossary, glossary_sheet, xlsx
from prism.core.glossary import TO_CONFIRM, GlossaryError

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def read(data: bytes) -> list[list[list]]:
    """Each tab as rows of cells, read back from the file."""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        assert z.testzip() is None
        for name in z.namelist():
            ElementTree.fromstring(z.read(name))
        tabs = []
        for i in range(1, sum("worksheets/" in n for n in z.namelist()) + 1):
            root = ElementTree.fromstring(z.read(f"xl/worksheets/sheet{i}.xml"))
            rows = []
            for row in root.iterfind(".//m:row", NS):
                cells = []
                for c in row:
                    v, text = c.find("m:v", NS), c.find(".//m:t", NS)
                    cells.append(text.text if text is not None else None if v is None else bool(int(v.text)) if c.get("t") == "b" else int(v.text))
                rows.append(cells)
            tabs.append(rows)
    return tabs


def test_the_sheet_has_the_16_headings_and_a_row_for_each_column(settings):
    sheet, _ = read(glossary_sheet.export(settings, D, [ACTIVITY]))
    assert sheet[0] == ["S.No", "Source", "Master Layer", "Schema Name", "Table Name", "Column Name", "Column Description",
                        "Business Term", "Business Term Description", "CDE (Critical Data Element)", "Criticality Level",
                        "Column Calculation (if applicable)", "Data Owner", "Technical Stewards (Data Engineering)",
                        "Business Stewards", "Assigned Data Science Lead"]
    columns = [c["name"] for c in glossary.table_view(settings, D, ACTIVITY)["columns"]]
    assert [r[5] for r in sheet[1:]] == columns and [r[0] for r in sheet[1:]] == list(range(1, len(columns) + 1))
    assert all(len(r) == 16 for r in sheet)


def test_known_values_are_filled_and_the_rest_says_to_be_confirmed(settings):
    settings.glossary = {"source": "Data platform", "schema": "{domain}_{layer}", "headings": {"level": "Criticality"}}
    tid = term(settings)["id"]
    glossary.save_column(settings, D, TXN, "merchant_account", {"cde": True, "term": tid, "description": "The shop."})
    glossary.save_table(settings, D, ACTIVITY, {"master_layer": "Component master", "data_owner": "Payments lead"})
    sheet, to_check = read(glossary_sheet.export(settings, D, [ACTIVITY]))
    row = dict(zip(glossary_sheet.HEADINGS, next(r for r in sheet if r[5] == "merchant_account")))
    assert row == {**row, "source": "Data platform", "master_layer": "Component master", "schema": f"{D}_master",
                   "column_description": "The shop.", "term": "Merchant Account Number", "cde": True, "level": TO_CONFIRM,
                   "term_description": "The number of a merchant's account.", "data_owner": "Payments lead",
                   "business_stewards": TO_CONFIRM}
    plain = dict(zip(glossary_sheet.HEADINGS, next(r for r in sheet if r[5] == "last_transaction_ts")))
    assert (plain["cde"], plain["level"], plain["term"]) == (False, "None", None)
    assert sheet[0][10] == "Criticality"
    assert ["merchant_activity", "merchant_account", "Choose the criticality level."] in to_check
    assert ["merchant_activity", None, "Fill Business Stewards."] in to_check


def test_all_masters_and_marts_are_in_the_sheet_when_none_is_chosen(settings):
    save(settings, "shops", "SELECT merchant_account AS shop, transaction_id FROM src", "transaction_id", layer="mart")
    sheet, _ = read(glossary_sheet.export(settings, D))
    assert {r[4] for r in sheet[1:]} == {"merchant_activity", "shops"}


def test_a_datalake_table_has_no_place_in_the_sheet(settings):
    with pytest.raises(GlossaryError, match="masters and marts"):
        glossary_sheet.export(settings, D, [TXN])
    settings.glossary = {"headings": {"colour": "x"}}
    with pytest.raises(GlossaryError, match="colour"):
        glossary_sheet.export(settings, D)


def test_text_that_looks_like_a_formula_stays_text():
    tab = read(xlsx.workbook([xlsx.Sheet("A & B", ["x"], [["=1+1"], ["<b>\x07"], [None], [7]])]))[0]
    assert tab == [["x"], ["=1+1"], ["<b>"], [None], [7]]
    assert [xlsx.column_letter(n) for n in (1, 26, 27, 703)] == ["A", "Z", "AA", "AAA"]


# API and CLI ----------------------------------------------------------------------------------------------------

def test_the_api_saves_drafts_and_exports(settings):
    client = TestClient(create_app(settings))
    base = f"/api/domains/{D}/glossary"
    made = client.put(f"{base}/term", json={"values": {"name": "Merchant Account Number", "definition": "Its number."}}).json()
    saved = client.put(f"{base}/column", json={"table": TXN, "column": "merchant_account", "changes": {"cde": True, "term": made["id"]}})
    assert saved.status_code == 200
    seen = client.get(f"{base}/table", params={"table": ACTIVITY}).json()
    assert next(c for c in seen["columns"] if c["name"] == "merchant_account")["rules"]["term"]["value"] == made["id"]
    assert client.get(base).json()["terms"][0]["used_by"]
    assert client.post(f"{base}/check-name", json={"name": "Refund Flag"}).json()["better"] == "Refund Indicator"
    assert client.put(f"{base}/table", json={"table": ACTIVITY, "values": {"master_layer": "Component master"}}).status_code == 200
    assert client.post(f"{base}/accept", json={"table": ACTIVITY}).status_code == 200
    out = client.get(f"{base}/export", params={"table": ACTIVITY})
    assert "attachment" in out.headers["content-disposition"] and read(out.content)[0][1][5] == "merchant_account"
    assert client.put(f"{base}/column", json={"table": TXN, "column": "amount", "changes": {"level": "Gold"}}).status_code == 422
    assert client.get(f"{base}/table", params={"table": "nothing"}).status_code == 404
    assert client.delete(f"{base}/term", params={"term": made["id"]}).status_code == 422


def test_the_cli_writes_the_sheet(tmp_path, capsys):
    out = tmp_path / "sheet.xlsx"
    assert main(["glossary", D, "--table", ACTIVITY, "--out", str(out)]) == 0
    assert len(read(out.read_bytes())) == 2
    assert main(["glossary", D, "--table", TXN, "--out", str(out)]) == 1 and "masters and marts" in capsys.readouterr().err


def test_a_retired_term_is_not_in_the_sheet(settings):
    tid = term(settings)["id"]
    glossary.save_column(settings, D, ACTIVITY, "merchant_account", {"term": tid, "cde": True})
    glossary.save_term(settings, D, {"status": "retired"}, tid)
    found, open_ = glossary_sheet.rows(glossary.Glossary(settings, D), [ACTIVITY])
    row = next(r for r in found if r["column"] == "merchant_account")
    assert row["term"] == row["term_description"] == glossary.TO_CONFIRM
    assert any("is retired" in x[2] for x in open_)
