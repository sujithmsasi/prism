"""Which engine a Salesforce object's job routes to. A Bulk API object must not fall through to the default Glue
job, which has no Salesforce extract, and an AppFlow object keeps the AppFlow adapter when config.yaml's own
routing rules leave it out."""

import pytest
import yaml

from prism.core import catalog, domain_publish, job_bundle, salesforce_source
from tests.test_salesforce_appflow import D, _clean, crm, link  # noqa: F401 - fixtures


def _bulk(settings):
    salesforce_source.import_objects(settings, D, "crm", [{"name": "Contact", "api": "bulk_api"}], publish=True)
    return catalog.load_object(settings, D, "contact")


def test_bulk_api_objects_route_to_the_bulk_adapter_not_glue(crm):
    adapter, reason = job_bundle.route(crm, _bulk(crm))
    assert adapter == "salesforce_bulk", reason
    assert "api bulk_api" in reason


def test_bulk_api_objects_are_not_published_as_a_glue_job(crm):
    _bulk(crm)
    link(crm)
    bundle = domain_publish._bundle(crm, D, "contact", None)[2]
    assert bundle.adapter == "salesforce_bulk" and not bundle.publishable
    assert not any(f.kind == "infra" for f in bundle.files)
    assert any("has no cloudformation template yet" in w for w in bundle.warnings)


def test_appflow_keeps_its_adapter_when_config_routing_leaves_it_out(crm):
    config = crm.root / "config.yaml"
    config.write_text(yaml.safe_dump({"runtime": {"routing": [
        {"match": {"connector": "cdc"}, "adapter": "lambda_glue_split"},
        {"match": {"connector": "jdbc"}, "adapter": "glue_spark"}], "default": "glue_spark"}}), encoding="utf-8")
    salesforce_source.import_objects(crm, D, "crm", [{"name": "Account", "api": "appflow"}], publish=True)
    adapter, reason = job_bundle.route(crm, catalog.load_object(crm, D, "account"))
    assert adapter == "appflow" and "only" in reason
    bulk, why = job_bundle.route(crm, _bulk(crm))
    assert bulk == "salesforce_bulk" and "only" in why


@pytest.mark.parametrize("api", ["appflow", "bulk_api"])
def test_a_rule_that_names_another_engine_still_wins(crm, api):
    config = crm.root / "config.yaml"
    config.write_text(yaml.safe_dump({"runtime": {"routing": [
        {"match": {"connector": "salesforce"}, "adapter": "glue_spark"}]}}), encoding="utf-8")
    name = "Account" if api == "appflow" else "Contact"
    salesforce_source.import_objects(crm, D, "crm", [{"name": name, "api": api}], publish=True)
    adapter, _ = job_bundle.route(crm, catalog.load_object(crm, D, name.lower()))
    assert adapter == "glue_spark"
