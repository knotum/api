"""BIL-46: the golden scenarios of billing (SF5-1) load, validate against their schema and cover SF5-1's set."""

from pathlib import Path

import pytest

from tests.billing.scenarios.schema import CASES, Scenario

SCENARIOS = sorted(Path(__file__).resolve().parent.glob("*.json"))


@pytest.mark.parametrize("path", SCENARIOS, ids=[path.stem for path in SCENARIOS])
def test_a_golden_scenario_validates_against_its_schema(path: Path):
    scenario = Scenario.model_validate_json(path.read_bytes())

    assert scenario.id == path.stem


def test_the_golden_scenarios_cover_every_case_sf5_1_names():
    covered = {case for path in SCENARIOS for case in Scenario.model_validate_json(path.read_bytes()).covers}

    assert covered == CASES
