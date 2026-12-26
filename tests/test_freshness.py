"""Speed, expected refresh and allowed delay on object and model specs (D183)."""

import logging

import pytest
from pydantic import ValidationError

from prism.core import catalog, freshness, modelling
from prism.core.model_spec import ModelSpec
from prism.core.spec import ObjectSpec
from prism.core.spec_io import dump_object_spec, load_object_spec, parse_object_spec, safe_load

D = "finance_accounting"


def object_data(settings, **over):
    return {**catalog.load_object(settings, D, "payment_in_transit").model_dump(mode="json"), **over}


def model_data(settings, **over):
    spec, _ = modelling.load_model(settings, D, "merchant_activity")
    return {**spec.model_dump(mode="json"), **over}


@pytest.mark.parametrize("text, clean, minutes, iso", [
    ("30 minutes", "30 minutes", 30, "PT30M"),
    (" 1  Hours ", "1 hour", 60, "PT1H"),
    ("1 day", "1 day", 1440, "P1D"),
    ("2 week", "2 weeks", 20160, "P2W"),
    ("1 month", "1 month", 44640, "P1M"),
])
def test_an_interval_is_read_and_written_one_way(text, clean, minutes, iso):
    assert freshness.interval(text) == clean
    assert freshness.minutes(text) == minutes
    assert freshness.iso(text) == iso


@pytest.mark.parametrize("text", ["", "30", "minutes", "-5 minutes", "1.5 hours", "PT30M", "30 seconds", "0 minutes"])
def test_a_refresh_that_cannot_be_read_is_refused(text):
    with pytest.raises(ValueError):
        freshness.interval(text)


def test_seeded_specs_are_written_back_unchanged(settings):
    """A1: a blank refresh stays out of the YAML, so published specs keep their digest."""
    for name, path in catalog.baseline_paths(settings, D).items():
        assert dump_object_spec(load_object_spec(path)) == path.read_text(encoding="utf-8"), name
    assert "refresh" not in modelling.dump_model(ModelSpec.model_validate(model_data(settings)))
    unset = modelling.dump_model(ModelSpec.model_validate(model_data(settings, freshness_tier=None)))
    assert "freshness_tier" not in unset


def test_refresh_round_trips_through_the_writer(settings):
    refresh = {"every": "20 minutes", "allowed_delay": "0 minutes"}
    spec = ObjectSpec.model_validate(object_data(settings, refresh=refresh))
    text = dump_object_spec(spec)
    assert "freshness_tier: intraday\nrefresh:\n  every: \"20 minutes\"\n  allowed_delay: \"0 minutes\"\n" in text
    assert parse_object_spec(text) == spec
    model = ModelSpec.model_validate(model_data(settings, freshness_tier="intraday", refresh=refresh))
    assert model.refresh.model_dump() == refresh
    assert ModelSpec.model_validate(safe_load(modelling.dump_model(model))) == model


def test_an_empty_refresh_is_left_out(settings):
    assert ObjectSpec.model_validate(object_data(settings, refresh={})).refresh is None


@pytest.mark.parametrize("tier, every, message", [
    ("intraday", "1 day", "more than once a day"),
    ("near_real_time", "2 days", "more than once a day"),
    ("end_of_day", "30 minutes", "once a day or slower"),
    ("intraday", "soon", "number and a unit"),
])
def test_a_refresh_must_fit_its_speed(settings, tier, every, message):
    """A2: the error is on the refresh field, for objects and for models."""
    change = {"freshness_tier": tier, "refresh": {"every": every}}
    for spec, data in ((ObjectSpec, object_data(settings, **change)), (ModelSpec, model_data(settings, **change))):
        with pytest.raises(ValidationError, match=message) as err:
            spec.model_validate(data)
        assert err.value.errors()[0]["loc"][0] == "refresh"


def test_a_model_needs_a_speed_before_a_refresh(settings):
    for refresh in ({"every": "1 day"}, {"allowed_delay": "1 hour"}):
        with pytest.raises(ValidationError, match="choose a latency"):
            ModelSpec.model_validate(model_data(settings, freshness_tier=None, refresh=refresh))


def test_a_monthly_table_is_end_of_day_with_its_own_refresh(settings):
    spec = ObjectSpec.model_validate(object_data(settings, freshness_tier="end_of_day", refresh={"every": "1 month"}))
    got = freshness.effective(settings, spec.freshness_tier, spec.refresh)
    assert (got["every"], got["every_iso"], got["every_from"]) == ("1 month", "P1M", "spec")
    assert (got["allowed_delay"], got["allowed_delay_from"]) == ("4 hours", "standard")


def test_config_changes_a_standard_and_a_bad_value_is_logged(settings, caplog):
    settings.freshness = {"intraday": {"every": "15 minutes", "allowed_delay": "often"},
                          "end_of_day": {"every": "2 hours"}, "near_real_time": "fast"}
    with caplog.at_level(logging.WARNING, logger="prism"):
        got = freshness.standards(settings)
    assert got["intraday"] == {"every": "15 minutes", "allowed_delay": "15 minutes", "slowest": "1 hour"}
    assert got["end_of_day"]["every"] == "1 day"
    assert got["near_real_time"]["every"] == "5 minutes"
    assert "intraday.allowed_delay" in caplog.text and "end_of_day.every" in caplog.text


def test_a_standard_longer_than_its_own_limit_is_logged(settings, caplog):
    settings.freshness = {"intraday": {"every": "2 hours"}}
    with caplog.at_level("WARNING", logger="prism"):
        assert freshness.standards(settings)["intraday"]["every"] == "2 hours"
    assert "every table on the standard is flagged" in caplog.text


def test_the_example_config_has_the_built_in_standards():
    from prism.core.config import REPO_ROOT, load_settings

    settings = load_settings(REPO_ROOT, REPO_ROOT / "config.example.yaml")
    assert {t: {k: v for k, v in row.items() if v} for t, row in freshness.standards(settings).items()} == freshness.STANDARDS
    assert set(settings.freshness) == set(freshness.TIERS)


def test_changing_the_refresh_is_a_compatible_change(settings):
    old = catalog.load_object(settings, D, "payment_in_transit")
    new = ObjectSpec.model_validate(object_data(settings, refresh={"every": "20 minutes"}))
    assert catalog.classify_change(old, new)["kind"] == "compatible"


def test_publish_says_when_a_spec_uses_the_new_fields(settings):
    """An older LUMEN release can refuse a field it does not know, so the publish preview names it."""
    from prism.core import job_bundle
    from prism.core.repo_link import DomainRepository

    repo = DomainRepository(name="main", repo="a/b")
    plain = ObjectSpec.model_validate(object_data(settings))
    own = ObjectSpec.model_validate(object_data(settings, refresh={"every": "20 minutes"}))
    assert not [w for w in job_bundle.render(settings, plain, repo).warnings if "Older LUMEN" in w]
    assert [w for w in job_bundle.render(settings, own, repo).warnings if "`refresh`" in w]
    model = ModelSpec.model_validate(model_data(settings, freshness_tier="intraday"))
    assert "`freshness_tier`" in job_bundle.speed_notes(model, ("freshness_tier", "refresh"))[0]
    unset = ModelSpec.model_validate(model_data(settings, freshness_tier=None))
    assert job_bundle.speed_notes(unset, ("freshness_tier", "refresh")) == []
