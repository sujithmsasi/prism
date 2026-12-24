"""The guided tour (D200) names the steps of a request itself when a domain has none; they must stay PRISM's own."""

import json
import re
from pathlib import Path

from prism.core.change_requests import STAGE_TITLES

ROOT = Path(__file__).resolve().parents[1]


def test_the_tour_names_the_steps_of_a_request_as_prism_does():
    source = (ROOT / "web/src/tour/steps.ts").read_text(encoding="utf-8")
    listed = json.loads(re.search(r"REQUEST_STAGES = (\[.*?\]);", source).group(1))
    assert listed == list(STAGE_TITLES.values())


def test_every_part_the_tour_lights_is_marked_on_a_page():
    source = (ROOT / "web/src/tour/steps.ts").read_text(encoding="utf-8")
    spots = set(re.findall(r'spot: "([a-z-]+)"', source)) | {"stages"}
    pages = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "web/src").rglob("*.tsx") if ".test." not in p.name)
    missing = [s for s in sorted(spots) if f'data-tour="{s}"' not in pages]
    assert not missing
