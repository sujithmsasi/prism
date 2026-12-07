"""A source system lists its ingestion methods, each with its own settings; objects name their method (D104)."""

import pytest
import yaml
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.core import catalog, domains, job_bundle, jdbc_source, navigation, onboard, source_types, system_methods
from prism.core import system_renames
from prism.core.spec import DomainSpec, SourceSystem, default_method

D = "finance_accounting"


@pytest.fixture
def client(settings, tmp_path):
    return TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))


def system(settings, name, domain=D):
    return next(s for s in catalog.load_domain(settings, domain).source_systems if s.name == name)


# The model ---------------------------------------------------------------------------------------------

def test_flat_form_of_earlier_specs_loads_as_one_method():
    s = SourceSystem.model_validate({"name": "fin", "connector": "cdc", "cdc_tool": "qlik",
                                     "landing_location": "landing/x/fin/", "description": "d"})
    assert s.connectors == ["cdc"] and s.method("cdc").cdc_tool == "qlik"
    assert s.model_dump(mode="json", exclude_none=True) == {
        "name": "fin", "methods": [{"connector": "cdc", "cdc_tool": "qlik", "landing_location": "landing/x/fin/"}],
        "description": "d"}
    assert SourceSystem.model_validate(s.model_dump(mode="json")) == s


def test_methods_list_validates_each_method_and_one_per_connector():
    s = SourceSystem(name="adyen", methods=[{"connector": "file_csv", "landing_location": "landing/x/adyen/"},
                                            {"connector": "jdbc", "connection_ref": "PRISM_ADYEN_URL"}])
    assert s.connectors == ["file_csv", "jdbc"] and s.connection_ref_for("jdbc") == "PRISM_ADYEN_URL"
    assert s.method("kafka") is None and s.connection_ref_for("file_csv") is None
    with pytest.raises(ValueError, match="listed twice"):
        SourceSystem(name="adyen", methods=[{"connector": "file_csv", "landing_location": "a/"},
                                            {"connector": "file_csv", "landing_location": "b/"}])
    with pytest.raises(ValueError, match="needs a connection_ref"):
        SourceSystem(name="adyen", methods=[{"connector": "kafka"}])
    with pytest.raises(ValueError, match="at least 1"):
        SourceSystem(name="adyen", methods=[])


def test_default_settings_of_a_new_method_do_not_clash_with_the_others():
    s = SourceSystem(name="adyen", methods=[{"connector": "file_csv", "landing_location": "landing/x/adyen/"},
                                            {"connector": "jdbc", "connection_ref": "PRISM_ADYEN_URL"}])
    assert default_method("x", s, "cdc", "aws_dms").model_dump(exclude_none=True) == {
        "connector": "cdc", "cdc_tool": "aws_dms", "landing_location": "landing/x/adyen/cdc/"}
    assert default_method("x", s, "kafka").connection_ref == "PRISM_ADYEN_KAFKA_URL"
    assert default_method("x", "erp_core", "file_csv").landing_location == "landing/x/erp_core/"
    assert default_method("x", "erp_core", "cdc").cdc_tool == "qlik"


def test_repo_domain_uses_the_methods_form(settings):
    raw = yaml.safe_load((settings.specs / D / "_domain.yaml").read_text(encoding="utf-8"))
    assert all("methods" in s and "connector" not in s for s in raw["source_systems"])
    fin = system(settings, "fin")
    assert fin.method("cdc").cdc_tool == "qlik" and fin.method("cdc").landing_location == f"landing/{D}/fin/"


def test_new_domain_wizard_fills_defaults_for_several_methods():
    spec = DomainSpec.model_validate(domains._clean({"domain": "ops", "owner": "o", "source_systems": [
        {"name": "erp_core", "methods": [{"connector": "file_csv"}, {"connector": "cdc", "cdc_tool": "aws_dms"},
                                         {"connector": "jdbc"}, {"connector": "kafka", "cdc_tool": "qlik"}]},
    ]}))
    m = {x.connector: x for x in spec.source_systems[0].methods}
    assert m["file_csv"].landing_location == "landing/ops/erp_core/"
    assert m["cdc"].landing_location == "landing/ops/erp_core/cdc/" and m["cdc"].cdc_tool == "aws_dms"
    assert m["jdbc"].connection_ref == "PRISM_ERP_CORE_URL"
    assert m["kafka"].connection_ref == "PRISM_ERP_CORE_KAFKA_URL" and m["kafka"].cdc_tool is None


# Adding a method ----------------------------------------------------------------------------------------

def test_add_cdc_to_a_seeded_file_system_in_this_workspace_only(settings):
    repo_file = settings.specs / D / "_domain.yaml"
    before = repo_file.read_text(encoding="utf-8")
    out = system_methods.add_method(settings, D, "adyen", "cdc", "qlik")
    assert [m["connector"] for m in out["methods"]] == ["file_csv", "cdc"]
    adyen = system(settings, "adyen")
    assert adyen.method("cdc").landing_location == f"landing/{D}/adyen/cdc/"
    assert repo_file.read_text(encoding="utf-8") == before
    # adding it again changes nothing; another CDC tool is refused
    assert system_methods.add_method(settings, D, "adyen", "cdc")["methods"] == out["methods"]
    with pytest.raises(system_methods.MethodError, match="one CDC tool"):
        system_methods.add_method(settings, D, "adyen", "cdc", "aws_dms")
    with pytest.raises(system_methods.MethodError, match="unknown"):
        system_methods.add_method(settings, D, "adyen", "ftp")
    with pytest.raises(catalog.NotFound):
        system_methods.add_method(settings, D, "nope", "cdc")


def test_cdc_object_on_a_file_system_lands_under_the_method_folder(settings):
    system_methods.add_method(settings, D, "adyen", "cdc", "qlik")
    draft = source_types.draft_object(settings, D, "adyen", "adyen_dispute", {"connector": "cdc"},
                                      columns=["dispute_id", "amount"])
    src = draft["spec"]["source"]
    assert src["connector"] == "cdc" and src["location"] == f"landing/{D}/adyen/cdc/adyen_dispute/"
    assert "header__change_oper" in [c["name"] for c in draft["spec"]["columns"]]
    with pytest.raises(source_types.SourceTypeError, match="no kafka method"):
        source_types.draft_object(settings, D, "adyen", "adyen_events", {"connector": "kafka", "topic": "t"},
                                  columns=["id"])


def test_file_object_on_a_cdc_system_after_adding_files(settings):
    sample = onboard.synthetic_sample(settings, next(iter(onboard.SYNTHETIC_SAMPLES)))
    with pytest.raises(catalog.lifecycle.LifecycleError, match="no File based method"):
        catalog.onboard_draft(settings, D, "fin", "fin_payout", sample["id"])
    system_methods.add_method(settings, D, "fin", "file_csv")
    assert system(settings, "fin").method("file_csv").landing_location == f"landing/{D}/fin/files/"
    draft = catalog.onboard_draft(settings, D, "fin", "fin_payout", sample["id"])
    assert draft["spec"]["source"]["location"] == f"landing/{D}/fin/files/payout/"


def test_add_jdbc_to_a_seeded_system_gives_it_a_connection(settings):
    system_methods.add_method(settings, D, "adyen", "jdbc")
    view = jdbc_source.use_sample(settings, D, "adyen")
    assert view["connection_ref"] == "PRISM_ADYEN_URL" and view["configured"] is True
    assert job_bundle.connection_refs(settings, D)["adyen"] == "PRISM_ADYEN_URL"


def test_add_a_method_to_a_ui_system_and_to_a_system_of_a_ui_domain(settings):
    source_types.add_system(settings, D, "erp_core", "kafka")
    system_methods.add_method(settings, D, "erp_core", "salesforce")
    erp = system(settings, "erp_core")
    assert erp.connectors == ["kafka", "salesforce"]
    assert erp.connection_ref_for("salesforce") == "PRISM_ERP_CORE_SALESFORCE_URL"

    domains.create(settings, {"domain": "treasury_ops", "owner": "o",
                              "source_systems": [{"name": "bank_portal", "connector": "file_csv"}]})
    system_methods.add_method(settings, "treasury_ops", "bank_portal", "cdc", "aws_dms")
    portal = system(settings, "bank_portal", "treasury_ops")
    assert portal.connectors == ["file_csv", "cdc"] and portal.method("cdc").cdc_tool == "aws_dms"


def test_rename_keeps_an_added_method_and_moves_its_landing(settings):
    system_methods.add_method(settings, D, "adyen", "cdc")
    system_renames.rename_system(settings, D, "adyen", "payments_gateway")
    renamed = system(settings, "payments_gateway")
    assert renamed.method("cdc").landing_location == f"landing/{D}/payments_gateway/cdc/"
    assert renamed.method("file_csv").landing_location == f"landing/{D}/payments_gateway/"


# Pages --------------------------------------------------------------------------------------------------

def test_system_page_lists_methods_with_object_counts_and_each_object_its_method(settings):
    system_methods.add_method(settings, D, "adyen", "cdc", "qlik")
    source_types.draft_object(settings, D, "adyen", "adyen_dispute", {"connector": "cdc"}, columns=["id"])
    page = navigation.source_system_page(settings, D, "adyen")
    methods = {m["method"]: m for m in page["system"]["methods"]}
    assert list(methods) == ["file_csv", "cdc_qlik"]
    assert methods["file_csv"]["object_count"] == 1 and methods["cdc_qlik"]["object_count"] == 0
    assert methods["cdc_qlik"]["landing_location"] == f"landing/{D}/adyen/cdc/"
    assert {o["method"] for o in page["objects"]} == {"file_csv"}
    treasury = navigation.source_system_page(settings, D, "treasury")
    assert [o["method"] for o in treasury["objects"]] == ["cdc_aws_dms"]


def test_method_used_by_a_spec_but_not_listed_on_the_system_is_shown():
    s = SourceSystem(name="adyen", methods=[{"connector": "file_csv", "landing_location": "a/"}])
    view = system_methods.methods_view(s, [{"connector": "file_csv"}, {"connector": "jdbc"}])
    assert [(m["method"], m["object_count"], m["configured"]) for m in view] == [
        ("file_csv", 1, True), ("jdbc", 1, False)]


def test_api_adds_a_method(client, settings):
    r = client.post(f"/api/domains/{D}/source-systems/adyen/methods", json={"connector": "cdc",
                                                                            "cdc_tool": "aws_dms"})
    assert r.status_code == 200, r.text
    assert [m["connector"] for m in r.json()["methods"]] == ["file_csv", "cdc"]
    r = client.post(f"/api/domains/{D}/source-systems/adyen/methods", json={"connector": "cdc", "cdc_tool": "qlik"})
    assert r.status_code == 422 and "one CDC tool" in r.json()["detail"]
    assert client.post(f"/api/domains/{D}/source-systems/nope/methods", json={"connector": "cdc"}).status_code == 404
    sys_page = client.get(f"/api/domains/{D}/systems/adyen").json()
    assert [m["method"] for m in sys_page["system"]["methods"]] == ["file_csv", "cdc_aws_dms"]
