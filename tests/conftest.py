from pathlib import Path

import pytest

from prism.core.config import Settings
from prism.core.spec_io import load_object_spec

REPO = Path(__file__).resolve().parents[1]
SPEC_PATH = REPO / "specs" / "finance_accounting" / "adyen_settlement_detail.yaml"


@pytest.fixture
def spec():
    return load_object_spec(SPEC_PATH)


@pytest.fixture
def settings(tmp_path):
    return Settings(root=tmp_path, landing=tmp_path / "landing", warehouse=tmp_path / "warehouse",
                    specs=REPO / "specs")
