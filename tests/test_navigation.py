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
JDBC = REPO / "specs" / D / "aps" / "onetimetransaction.yaml"


def _raw(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_seeded_specs_match_the_generator():
    assert catalog_seed.main(["--check"]) == 0


def test_each_connector_variant_validates_and_wrong_fields_are_rejected():
    jdbc = ObjectSpec.model_validate(_raw(JDBC))
    assert jdbc.source.connector == "jdbc" and jdbc.source.extract == "full" and jdbc.group == "aps"
    cdc = ObjectSpec.model_validate(_raw(REPO / "specs" / D / "fin" / "payment_in_transit.yaml"))
    assert cdc.source.op_values.delete == "DELETE" and cdc.source.sequence_column == "header__change_seq"

    wrong = copy.deepcopy(_raw(JDBC))
    wrong["source"]["file_pattern"] = "*.csv"  # a file field on a jdbc source
    with pytest.raises(ValidationError, match="file_pattern"):
        ObjectSpec.model_validate(wrong)
    no_mark = copy.deepcopy(_raw(JDBC))
    no_mark["source"]["extract"] = "incremental"
    with pytest.raises(ValidationError, match="watermark_column"):
        ObjectSpec.model_validate(no_mark)
    unknown = copy.deepcopy(_raw(JDBC))
    unknown["source"].update(extract="incremental", watermark_column="nope")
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
    assert paths["onetimetransaction"].parent.name == "aps"
    dup = tmp_path / "specs" / D
    (dup / "x").mkdir(parents=True)
    (dup / "_domain.yaml").write_text((REPO / "specs" / D / "_domain.yaml").read_text(encoding="utf-8"))
    text = JDBC.read_text(encoding="utf-8")
    (dup / "onetimetransaction.yaml").write_text(text)
    (dup / "x" / "onetimetransaction.yaml").write_text(text)
    settings.specs = tmp_path / "specs"
    with pytest.raises(ValueError, match="defined twice"):
        catalog.baseline_paths(settings, D, strict=True)
    # The app keeps the first copy and logs a warning, so a stray copy does not fail every page (D72)
    assert catalog.baseline_paths(settings, D)["onetimetransaction"] == dup / "onetimetransaction.yaml"


def test_domain_page_groups_by_source_system_without_creating_tables(settings):
    page = navigation.domain_page(settings, D)
    systems = {s["name"]: s for s in page["systems"]}
    assert list(systems) == ["adyen", "aps", "bank_gateway", "customer_mdm", "fin", "treasury"]
    assert systems["aps"]["object_count"] == 2
    assert systems["aps"]["groups"] == ["aps"]
    assert systems["bank_gateway"]["object_count"] == 8 and systems["fin"]["object_count"] == 1
    assert systems["treasury"]["object_count"] == 1
    assert all(s["health"] == "never_run" for s in systems.values())
    assert page["kpis"]["objects"] == 14 and page["needs_attention"] == []
    side = navigation.sidebar(settings, D)
    aps = side["systems"][1]
    assert {k: v for k, v in aps.items() if k != "objects"} == {"name": "aps", "object_count": 2, "health": "never_run",
                                                                "methods": [
        {"connector": "jdbc", "cdc_tool": None, "landing_location": None, "connection_ref": "PRISM_APS_URL",
         "requests_per_minute": None, "method": "jdbc", "object_count": 2, "configured": True}]}


def test_sidebar_lists_each_systems_objects_by_name_with_health(settings):
    """The side menu opens a source system to show its objects (D157)."""
    side = {s["name"]: s for s in navigation.sidebar(settings, D)["systems"]}
    names = [o["name"] for o in side["bank_gateway"]["objects"]]
    assert len(names) == side["bank_gateway"]["object_count"] == 8 and names == sorted(names)
    assert set(side["aps"]["objects"][0]) == {"name", "health"}
    assert all(o["health"] == "never_run" for s in side.values() for o in s["objects"])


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

    draft = catalog.start_draft(settings, D, "paninfo")
    items = navigation.domain_page(settings, D)["needs_attention"]
    assert any(i["kind"] == "draft" and i["object"] == "paninfo" and i["draft_id"] == draft["id"] for i in items)
    system = navigation.source_system_page(settings, D, "aps")
    assert system["system"]["open_drafts"] == 1 and len(system["drafts"]) == 1
    assert next(o for o in system["objects"] if o["object"] == "paninfo")["health"] == "draft"


def test_source_system_page_lists_its_objects_and_runs(settings):
    page = navigation.source_system_page(settings, D, "aps")
    assert len(page["objects"]) == 2 and page["runs"] == []
    row = next(o for o in page["objects"] if o["object"] == "paninfo")
    assert row["source"]["source_schema"] == "aps" and row["runnable"] is True and row["tags"] == ["full_load"]
    with pytest.raises(catalog.NotFound):
        navigation.source_system_page(settings, D, "nope")
    spec = catalog.load_object(settings, D, "adyen_settlement_detail")
    catalog.run_object(settings, spec, sample="clean")
    runs = navigation.source_system_page(settings, D, "adyen")["runs"]
    assert runs[0]["object"] == "adyen_settlement_detail" and runs[0]["status"] == "succeeded"


def test_kafka_objects_do_not_run_yet(settings):
    data = _raw(JDBC)
    data["source"] = {"system": "aps", "connector": "kafka", "topic": "payments"}
    spec = ObjectSpec.model_validate(data)
    assert catalog.run_options(settings, spec) == []
    with pytest.raises(catalog.NotRunnable, match="not available yet for kafka"):
        catalog.run_object(settings, spec)


def test_onboarding_needs_a_file_system(settings):
    from prism.core import onboard
    from prism.core.lifecycle import LifecycleError

    sample = onboard.synthetic_sample(settings, next(iter(onboard.SYNTHETIC_SAMPLES)))
    with pytest.raises(LifecycleError, match="no File based method"):
        catalog.onboard_draft(settings, D, "aps", "new_table", sample["id"])


def test_search_ranks_names_and_finds_columns(settings):
    hits = navigation.search(settings, "eft_payment")
    assert [h["object"] for h in hits[:2]] == ["eft_payment_instruction", "eft_payment_status"]
    assert hits[0]["system"] == "bank_gateway"
    assert navigation.search(settings, "bank_gateway")[0] == {
        "kind": "system", "domain": D, "system": "bank_gateway", "label": "bank_gateway", "detail": "file_csv"}
    cols = [h for h in navigation.search(settings, "psp_reference") if h["kind"] == "column"]
    assert cols and cols[0]["object"] == "adyen_settlement_detail"
    assert navigation.search(settings, "  ") == []
    assert len(navigation.search(settings, "a", limit=5)) == 5


def test_navigation_api(settings, tmp_path):
    client = TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))
    page = client.get(f"/api/domains/{D}/page").json()
    assert [s["name"] for s in page["systems"]][:2] == ["adyen", "aps"]
    assert client.get(f"/api/domains/{D}/sidebar").status_code == 200
    assert len(client.get(f"/api/domains/{D}/systems/bank_gateway").json()["objects"]) == 8
    assert client.get(f"/api/domains/{D}/systems/nope").status_code == 404
    assert client.get("/api/search", params={"q": "paninfo"}).json()[0]["object"] == "paninfo"
    detail = client.get(f"/api/objects/{D}/paninfo").json()
    assert detail["summary"]["connector"] == "jdbc" and detail["summary"]["group"] == "aps"
