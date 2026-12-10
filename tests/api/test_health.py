"""The health endpoints the deploy gates on (OPS-3)."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.db.dependencies import get_database
from app.core.db.models import WorkerCycleStatus, WorkerHeartbeat
from app.main import app
from app.services.system import HealthStatus, WorkerHealthCheckResponse, WorkerName
from app.services.system.health_service import _aggregate_health_status, _worker_status_from_heartbeat

# --- liveness ---------------------------------------------------------------


async def test_liveness_is_always_ok():
    async with _client(_FakeDatabase()) as client:
        response = await client.get("/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


# --- dependencies -----------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "database", "status", "body"),
    [
        ("/health/dependencies/database", {"healthy": True}, 200, {"status": "ok", "dependency_name": "database"}),
        (
            "/health/dependencies/database",
            {"healthy": False},
            503,
            {"status": "unhealthy", "dependency_name": "database"},
        ),
        ("/health/dependencies/database", {"error": True}, 500, {"status": "error", "dependency_name": "database"}),
        ("/health/dependencies", {"healthy": True}, 200, {"status": "ok", "checks": {"database": "ok"}}),
        ("/health/dependencies", {"healthy": False}, 503, {"status": "unhealthy", "checks": {"database": "unhealthy"}}),
    ],
)
async def test_a_dependency_check_answers_its_status_and_never_disposes_the_shared_engine(
    path: str, database: dict[str, bool], status: int, body: dict[str, object]
):
    fake = _FakeDatabase(**database)

    async with _client(fake) as client:
        response = await client.get(path)

    assert (response.status_code, response.json()) == (status, body)
    # Health shares the app-lifespan engine and must never dispose it (#57).
    assert fake.disposed is False


# --- workers ----------------------------------------------------------------


@pytest.mark.parametrize("worker", list(WorkerName))
async def test_worker_endpoint_reports_known_worker(monkeypatch, worker: WorkerName):
    # The check itself reads the heartbeat from the DB (covered by DB tests); here we only
    # assert the endpoint wiring + status mapping, so stub the check out.
    async def _healthy(worker_name, database):
        return WorkerHealthCheckResponse(worker_name=worker_name, status=HealthStatus.HEALTHY)

    monkeypatch.setattr("app.api.system.health.check_worker_health", _healthy)

    async with _client(_FakeDatabase()) as client:
        response = await client.get(f"/health/workers/{worker}")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "worker_name": worker.value}


# --- system -----------------------------------------------------------------


async def test_system_health_ok_when_all_checks_pass(monkeypatch):
    _force_workers_healthy(monkeypatch)

    async with _client(_FakeDatabase(healthy=True)) as client:
        response = await client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["version"] == app.version
    assert body["dependencies"]["checks"]["database"] == "ok"
    assert body["workers"]["checks"] == {"housekeeping": "ok", "jobs": "ok"}


async def test_system_health_503_when_one_worker_is_unhealthy(monkeypatch):
    # The jobs worker counts like housekeeping: /health gates the deploy on both.
    async def _jobs_unhealthy(worker_name, database):
        status = HealthStatus.UNHEALTHY if worker_name is WorkerName.JOBS else HealthStatus.HEALTHY
        return WorkerHealthCheckResponse(worker_name=worker_name, status=status)

    monkeypatch.setattr("app.services.system.health_service.check_worker_health", _jobs_unhealthy)

    async with _client(_FakeDatabase(healthy=True)) as client:
        response = await client.get("/health")

    assert response.status_code == 503
    assert response.json()["workers"]["checks"] == {"housekeeping": "ok", "jobs": "unhealthy"}


async def test_system_health_is_503_when_the_database_is_down_and_still_reports_the_version(monkeypatch):
    _force_workers_healthy(monkeypatch)

    async with _client(_FakeDatabase(healthy=False)) as client:
        response = await client.get("/health")

    # The deploy job compares the version against the released one; it must not depend on the status.
    assert response.status_code == 503
    assert (response.json()["status"], response.json()["version"]) == ("unhealthy", app.version)


# --- service units ----------------------------------------------------------


def test_aggregate_health_status_picks_worst():
    assert _aggregate_health_status() is HealthStatus.HEALTHY
    assert _aggregate_health_status(HealthStatus.HEALTHY, HealthStatus.HEALTHY) is HealthStatus.HEALTHY
    assert _aggregate_health_status(HealthStatus.HEALTHY, HealthStatus.UNHEALTHY) is HealthStatus.UNHEALTHY
    assert _aggregate_health_status(HealthStatus.UNHEALTHY, HealthStatus.ERROR) is HealthStatus.ERROR


NOW = datetime(2026, 6, 7, 12, 0, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("expires_at", "last_status", "expected"),
    [
        (None, None, HealthStatus.UNHEALTHY),
        (NOW + timedelta(seconds=10), WorkerCycleStatus.OK, HealthStatus.HEALTHY),
        (NOW + timedelta(seconds=10), WorkerCycleStatus.DEGRADED, HealthStatus.UNHEALTHY),
        (NOW - timedelta(seconds=1), WorkerCycleStatus.OK, HealthStatus.UNHEALTHY),
    ],
    ids=["no-heartbeat", "fresh-and-ok", "fresh-but-degraded", "expired"],
)
def test_a_worker_is_healthy_only_with_a_fresh_ok_heartbeat(
    expires_at: datetime | None, last_status: WorkerCycleStatus | None, expected: HealthStatus
):
    heartbeat = None if expires_at is None or last_status is None else _heartbeat(expires_at, last_status)

    assert _worker_status_from_heartbeat(heartbeat, NOW) is expected


# --- helpers ----------------------------------------------------------------


def _force_workers_healthy(monkeypatch) -> None:
    async def _healthy(worker_name, database):
        return WorkerHealthCheckResponse(worker_name=worker_name, status=HealthStatus.HEALTHY)

    monkeypatch.setattr("app.services.system.health_service.check_worker_health", _healthy)


def _heartbeat(expires_at: datetime, last_status: WorkerCycleStatus) -> WorkerHeartbeat:
    return WorkerHeartbeat(worker_name="housekeeping", expires_at=expires_at, last_status=last_status)


@asynccontextmanager
async def _client(database: _FakeDatabase) -> AsyncGenerator[AsyncClient]:
    # Stand in for the shared app-lifespan engine so the real health wiring runs
    # against our fake and we can assert it is never disposed per request (#57).
    app.dependency_overrides[get_database] = lambda: database
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
            yield client
    finally:
        app.dependency_overrides.clear()


class _FakeDatabase:
    def __init__(self, *, healthy: bool = True, error: bool = False):
        self._healthy = healthy
        self._error = error
        self.disposed = False

    async def health(self) -> bool:
        if self._error:
            raise RuntimeError("database probe failed")
        return self._healthy

    async def dispose(self) -> None:
        self.disposed = True
