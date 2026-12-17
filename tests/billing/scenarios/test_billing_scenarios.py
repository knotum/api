"""BIL-46: the golden scenarios of billing (SF5-1) load, validate against their schema and cover SF5-1's set; the
builders plan each scenario's invoice exactly (SF5-2). The golden credit statements (SFP-1c) load, validate against
theirs and cover SFP-1c's set; the statement equals each on Postgres (``tests/db/billing``). The golden top-up
invoices (SFP-2a) load, validate against theirs and cover SFP-2a's set."""

import uuid
from pathlib import Path

import pytest

from app.services.billing.builder import BillableLesson, Part, PlannedInvoice, StudentRate, build_invoice
from tests.billing.scenarios.schema import CASES, Scenario
from tests.billing.scenarios.statement_schema import STATEMENT_CASES, StatementScenario
from tests.billing.scenarios.topup_schema import TOPUP_CASES, TopupScenario

SCENARIOS = sorted(Path(__file__).resolve().parent.glob("*.json"))
STATEMENTS = sorted((Path(__file__).resolve().parent / "statements").glob("*.json"))
TOPUPS = sorted((Path(__file__).resolve().parent / "topups").glob("*.json"))


@pytest.mark.parametrize("path", SCENARIOS, ids=[path.stem for path in SCENARIOS])
def test_a_golden_scenario_validates_against_its_schema(path: Path):
    scenario = Scenario.model_validate_json(path.read_bytes())

    assert scenario.id == path.stem


def test_the_golden_scenarios_cover_every_case_sf5_1_names():
    covered = {case for path in SCENARIOS for case in Scenario.model_validate_json(path.read_bytes()).covers}

    assert covered == CASES


@pytest.mark.parametrize("path", STATEMENTS, ids=[path.stem for path in STATEMENTS])
def test_a_golden_statement_validates_against_its_schema(path: Path):
    scenario = StatementScenario.model_validate_json(path.read_bytes())

    assert scenario.id == path.stem


def test_the_golden_statements_cover_every_case_sfp_1c_names():
    covered = {case for path in STATEMENTS for case in StatementScenario.model_validate_json(path.read_bytes()).covers}

    assert covered == STATEMENT_CASES


@pytest.mark.parametrize("path", TOPUPS, ids=[path.stem for path in TOPUPS])
def test_a_golden_topup_validates_against_its_schema(path: Path):
    scenario = TopupScenario.model_validate_json(path.read_bytes())

    assert scenario.id == path.stem


def test_the_golden_topups_cover_every_case_sfp_2a_names():
    covered = {case for path in TOPUPS for case in TopupScenario.model_validate_json(path.read_bytes()).covers}

    assert covered == TOPUP_CASES


@pytest.mark.parametrize("path", SCENARIOS, ids=[path.stem for path in SCENARIOS])
def test_the_builders_plan_a_golden_scenario_exactly(path: Path):
    """Every field of ``expected`` but the notes and the request (SF6-1's). A ``pending`` field holds its question's
    proposal, so this checks the builders against the proposals too."""
    scenario = Scenario.model_validate_json(path.read_bytes())
    given = scenario.input
    students = {student.key: uuid.uuid4() for student in given.students}
    lessons = {lesson.key: uuid.uuid4() for lesson in given.lessons}

    planned = build_invoice(
        [
            BillableLesson(
                lessons[lesson.key],
                students[lesson.student],
                lesson.subject,
                lesson.starts_at,
                lesson.minutes,
                lesson.rate_cents_per_hour,
            )
            for lesson in given.lessons
        ],
        rates=[StudentRate(students[rate.student], rate.valid_from, rate.cents_per_hour) for rate in given.rates],
        default_cents_per_hour=given.default_rate_cents_per_hour,
        first_names={students[student.key]: student.firstname for student in given.students},
        parts={subject: Part(part.id, part.name) for subject, part in given.sevdesk.parts.items()},
        as_of=given.now,
    )

    expected = scenario.expected.model_dump(exclude={"total_notes", "save_invoice", "positions"})
    expected["positions"] = [position.model_dump(exclude={"notes"}) for position in scenario.expected.positions]
    keys = {value: key for key, value in [*students.items(), *lessons.items()]}
    assert _as_expected(planned, keys) == expected


def _as_expected(planned: PlannedInvoice, keys: dict[uuid.UUID, str]) -> dict[str, object]:
    """The planned invoice in the scenario's terms: its keys instead of ids, and nothing the scenario does not name."""
    return {
        "invoice_date": planned.invoice_date,
        "delivery_from": planned.delivery_from,
        "delivery_until": planned.delivery_until,
        "header": planned.header,
        "head_text": planned.head_text,
        "foot_text": planned.foot_text,
        "tax_text": planned.tax_text,
        "time_to_pay_days": planned.time_to_pay_days,
        "total_cents": planned.total_cents,
        "positions": [
            {
                "lesson": keys[position.lesson_id],
                "student": keys[position.student_id],
                "part_name": position.part_name,
                "description": position.description,
                "minutes": position.minutes,
                "quantity": position.quantity,
                "rate_cents_per_hour": position.rate_cents_per_hour,
                "rate_source": position.rate_source,
                "amount_cents": position.amount_cents,
            }
            for position in planned.positions
        ],
    }
