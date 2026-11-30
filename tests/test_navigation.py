import copy

import pytest
import yaml
from fastapi.testclient import TestClient
from pydantic import ValidationError

from data.synthetic import catalog_seed
from prism.api.app import create_app
from prism.core import catalog, navigation
from prism.core.spec import DomainSpec, ObjectSpec
from tests.conftest import REPO

D = "finance_accounting"
JDBC = REPO / "specs" / D / "jdbc_extract_system" / "gl_journal_line.yaml"


def _raw(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_seeded_specs_match_the_generator():
    assert catalog_seed.main(["--check"]) == 0


def test_each_connector_variant_validates_and_wrong_fields_are_rejected():
    jdbc = ObjectSpec.model_validate(_raw(JDBC))
    assert jdbc.source.connector == "jdbc" and jdbc.source.watermark_column == "updated_at" and jdbc.group == "gl"
    cdc = ObjectSpec.model_validate(_raw(REPO / "specs" / D / "cdc_feed" / "ledger_balance_changes.yaml"))
    assert cdc.source.op_values.delete == "D" and cdc.source.sequence_column == "change_seq"

    wrong = copy.deepcopy(_raw(JDBC))
    wrong["source"]["file_pattern"] = "*.csv"  # a file field on a jdbc source
    with pytest.raises(ValidationError, match="file_pattern"):
        ObjectSpec.model_validate(wrong)
    no_mark = copy.deepcopy(_raw(JDBC))
    no_mark["source"]["watermark_column"] = None
    with pytest.raises(ValidationError, match="watermark_column"):
        ObjectSpec.model_validate(no_mark)
    unknown = copy.deepcopy(_raw(JDBC))
    unknown["source"]["watermark_column"] = "nope"
    with pytest.raises(ValidationError, match="unknown column: nope"):
        ObjectSpec.model_validate(unknown)
    bad = copy.deepcopy(_raw(JDBC))
    bad["source"]["connector"] = "ftp"
    with pytest.raises(ValidationError):
        ObjectSpec.model_validate(bad)


def test_source_system_rules_by_connector():
    base = {"domain": D, "owner": "o"}
    with pytest.raises(ValidationError, match="connection_ref"):
        DomainSpec.model_validate({**base, "source_systems": [{"name": "db", "connector": "jdbc"}]})
    with pytest.raises(ValidationError, match="never a connection URL"):
        DomainSpec.model_validate({**base, "source_systems": [
            {"name": "db", "connector": "jdbc", "connection_ref": "jdbc:postgresql://user:pw@host/db"}]})
    with pytest.raises(ValidationError, match="landing_location"):
        DomainSpec.model_validate({**base, "source_systems": [{"name": "f", "connector": "cdc"}]})


def test_loader_reads_both_folder_layouts_and_refuses_duplicates(settings, tmp_path):
    paths = catalog.baseline_paths(settings, D)
    assert paths["adyen_settlement_detail"].parent.name == D
    assert paths["gl_journal_line"].parent.name == "jdbc_extract_system"
    dup = tmp_path / "specs" / D
    (dup / "x").mkdir(parents=True)
    (dup / "_domain.yaml").write_text((REPO / "specs" / D / "_domain.yaml").read_text(encoding="utf-8"))
    text = JDBC.read_text(encoding="utf-8")
    (dup / "gl_journal_line.yaml").write_text(text)
    (dup / "x" / "gl_journal_line.yaml").write_text(text)
    settings.specs = tmp_path / "specs"
    with pytest.raises(ValueError, match="defined twice"):
        catalog.baseline_paths(settings, D)


def test_domain_page_groups_by_source_system_without_creating_tables(settings):
    page = navigation.domain_page(settings, D)
    systems = {s["name"]: s for s in page["systems"]}
    assert list(systems) == ["adyen", "jdbc_extract_system", "eft_files", "cdc_feed"]
    assert systems["jdbc_extract_system"]["object_count"] == 25
    assert systems["jdbc_extract_system"]["groups"] == ["ap", "ar", "gl", "ref"]
    assert systems["eft_files"]["object_count"] == 8 and systems["cdc_feed"]["object_count"] == 1
    assert all(s["health"] == "never_run" for s in systems.values())
    assert page["kpis"]["objects"] == 35 and page["needs_attention"] == []
    side = navigation.sidebar(settings, D)
    assert side["systems"][1] == {"name": "jdbc_extract_system", "connector": "jdbc", "object_count": 25,
                                  "health": "never_run"}


def test_health_and_needs_attention_after_runs(settings):
    spec = catalog.load_object(settings, D, "adyen_settlement_detail")
    catalog.run_object(settings, spec, sample="clean")
    page = navigation.domain_page(settings, D)
    adyen = next(s for s in page["systems"] if s["name"] == "adyen")
    assert adyen["health"] == "healthy" and adyen["last_run"]["status"] == "succeeded"

    catalog.run_object(settings, spec, sample="extra_column")
    page = navigation.domain_page(settings, D)
    adyen = next(s for s in page["systems"] if s["name"] == "adyen")
    assert adyen["health"] == "schema_change" and adyen["schema_changes"] == 1
    assert page["needs_attention"][0]["kind"] == "schema_change"

    catalog.run_object(settings, spec, sample="bad_data")
    page = navigation.domain_page(settings, D)
    kinds = [i["kind"] for i in page["needs_attention"]]
    assert kinds[0] == "run_failed" and "schema_change" in kinds
    assert next(s for s in page["systems"] if s["name"] == "adyen")["health"] == "failed"

    draft = catalog.start_draft(settings, D, "gl_account")
    items = navigation.domain_page(settings, D)["needs_attention"]
    assert any(i["kind"] == "draft" and i["object"] == "gl_account" and i["draft_id"] == draft["id"] for i in items)
    system = navigation.source_system_page(settings, D, "jdbc_extract_system")
    assert system["system"]["open_drafts"] == 1 and len(system["drafts"]) == 1
    assert next(o for o in system["objects"] if o["object"] == "gl_account")["health"] == "draft"


def test_source_system_page_lists_its_objects_and_runs(settings):
    page = navigation.source_system_page(settings, D, "jdbc_extract_system")
    assert len(page["objects"]) == 25 and page["runs"] == []
    row = next(o for o in page["objects"] if o["object"] == "fx_rate")
    assert row["source"]["source_schema"] == "ref" and row["runnable"] is True and row["tags"] == ["reference"]
    with pytest.raises(catalog.NotFound):
        navigation.source_system_page(settings, D, "nope")
    spec = catalog.load_object(settings, D, "adyen_settlement_detail")
    catalog.run_object(settings, spec, sample="clean")
    runs = navigation.source_system_page(settings, D, "adyen")["runs"]
    assert runs[0]["object"] == "adyen_settlement_detail" and runs[0]["status"] == "succeeded"


def test_cdc_objects_do_not_run_yet(settings):
    spec = catalog.load_object(settings, D, "ledger_balance_changes")
    assert catalog.run_options(settings, spec) == []
    with pytest.raises(catalog.NotRunnable, match="not available yet for cdc"):
        catalog.run_object(settings, spec)


def test_onboarding_needs_a_file_system(settings):
    from prism.core import onboard
    from prism.core.lifecycle import LifecycleError

    sample = onboard.synthetic_sample(settings, next(iter(onboard.SYNTHETIC_SAMPLES)))
    with pytest.raises(LifecycleError, match="file_csv systems only"):
        catalog.onboard_draft(settings, D, "jdbc_extract_system", "new_table", sample["id"])


def test_search_ranks_names_and_finds_columns(settings):
    hits = navigation.search(settings, "gl_journal")
    assert [h["object"] for h in hits[:2]] == ["gl_journal_header", "gl_journal_line"]
    assert hits[0]["system"] == "jdbc_extract_system"
    assert navigation.search(settings, "eft_files")[0] == {
        "kind": "system", "domain": D, "system": "eft_files", "label": "eft_files", "detail": "file_csv"}
    cols = [h for h in navigation.search(settings, "psp_reference") if h["kind"] == "column"]
    assert cols and cols[0]["object"] == "adyen_settlement_detail"
    assert navigation.search(settings, "  ") == []
    assert len(navigation.search(settings, "a", limit=5)) == 5


def test_navigation_api(settings, tmp_path):
    client = TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))
    page = client.get(f"/api/domains/{D}/page").json()
    assert [s["name"] for s in page["systems"]][:2] == ["adyen", "jdbc_extract_system"]
    assert client.get(f"/api/domains/{D}/sidebar").status_code == 200
    assert len(client.get(f"/api/domains/{D}/systems/eft_files").json()["objects"]) == 8
    assert client.get(f"/api/domains/{D}/systems/nope").status_code == 404
    assert client.get("/api/search", params={"q": "fx_rate"}).json()[0]["object"] == "fx_rate"
    r = client.post(f"/api/objects/{D}/ledger_balance_changes/runs", json={})
    assert r.status_code == 422 and "not available yet" in r.json()["detail"]
    detail = client.get(f"/api/objects/{D}/gl_account").json()
    assert detail["summary"]["connector"] == "jdbc" and detail["summary"]["group"] == "gl"
