from pathlib import Path

import pytest

from prism.core.config import Settings
from prism.core.spec_io import load_object_spec

REPO = Path(__file__).resolve().parents[1]
SPEC_PATH = REPO / "specs" / "finance_accounting" / "adyen_settlement_detail.yaml"


@pytest.fixture(autouse=True)
def _app_log_in_tmp(tmp_path, monkeypatch):
    """CLI commands set up the app log (D89): keep its files in the test's folder and its handlers per test."""
    from prism.core import app_log

    monkeypatch.setenv(app_log.DIR_ENV, str(tmp_path / "logs"))
    monkeypatch.delenv(app_log.LEVEL_ENV, raising=False)
    yield
    app_log.teardown()


@pytest.fixture(autouse=True)
def _secret_key_in_tmp(tmp_path, monkeypatch):
    """The secret store's key file (D111) goes in the test's folder, never the user's settings folder."""
    from prism.core import secret_store

    monkeypatch.delenv(secret_store.KEY_ENV, raising=False)
    monkeypatch.setenv(secret_store.KEY_FILE_ENV, str(tmp_path / "keys" / "secret.key"))


@pytest.fixture
def spec():
    return load_object_spec(SPEC_PATH)


@pytest.fixture
def settings(tmp_path):
    return Settings(root=tmp_path, landing=tmp_path / "landing", warehouse=tmp_path / "warehouse",
                    specs=REPO / "specs")


def payment_term_spec(system: str = "aps", **over):
    """A small jdbc object for engine tests: payment terms keyed by payment_term_id (synthetic)."""
    from prism.core.spec import ObjectSpec

    data = {
        "domain": "finance_accounting", "object": "payment_term", "owner": "domain owner",
        "source": {"system": system, "connector": "jdbc", "source_schema": "ref", "source_table": "payment_term",
                   "extract": "full"},
        "load_mode": "full_file",
        "columns": [{"name": "payment_term_id", "source": "payment_term_id", "type": "int", "required": True},
                    {"name": "term_code", "source": "term_code", "type": "string", "required": True},
                    {"name": "days_due", "source": "days_due", "type": "int", "required": True},
                    {"name": "updated_at", "source": "updated_at", "type": "timestamp"}],
        "key": ["payment_term_id"],
    }
    data.update(over)
    return ObjectSpec.model_validate(data)
