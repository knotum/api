"""`GET /billing/subjects` through its route (billing spec, SF5-5): it reads the configuration only, so it runs
without a database - the stubbed session answers ``418`` if it is asked for."""

from app.api.v1.billing.params import get_part_ids
from app.core.auth import Scope
from app.main import app
from tests.api.stubbed_app import application_headers, stubbed_client


async def test_the_subjects_are_exactly_the_configured_labels_alphabetically():
    async with stubbed_client() as client:
        app.dependency_overrides[get_part_ids] = lambda: {"Mathe": 1, "Informatik": 2, "Deutsch": 3}
        response = await client.get("/api/v1/billing/subjects", headers=application_headers(Scope.BILLING_READ))

    assert response.status_code == 200, response.text
    assert response.json() == {
        "items": [{"label": "Deutsch"}, {"label": "Informatik"}, {"label": "Mathe"}],
        "total": 3,
        "limit": 50,
        "offset": 0,
    }
