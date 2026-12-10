"""`PageParams` and `Page`: the window every list takes and answers (API-4)."""

from typing import Annotated, Any

import httpx
import pytest
from fastapi import FastAPI, Query
from httpx import ASGITransport, AsyncClient
from pydantic import Field

from app.api.v1.common import ApiModel, Page, PageParams, PageQuery, register_exception_handlers

WIDGETS = ["red-0", "blue-1", "red-2", "blue-3", "red-4", "blue-5", "red-6"]


class WidgetResponse(ApiModel):
    name: str
    """Display name of the widget."""


class WidgetListParams(PageParams):
    kind: str | None = Field(None, description="Only widgets of this kind.")


type WidgetListQuery = Annotated[WidgetListParams, Query()]


async def test_page_parameters_default_to_the_first_fifty_items():
    body = (await _get("/widgets")).json()

    assert body == {"items": [{"name": name} for name in WIDGETS], "total": 7, "limit": 50, "offset": 0}


async def test_page_echoes_the_applied_window():
    body = (await _get("/widgets", params={"limit": 2, "offset": 3})).json()

    assert body == {"items": [{"name": "blue-3"}, {"name": "red-4"}], "total": 7, "limit": 2, "offset": 3}


@pytest.mark.parametrize(
    ("params", "offending"),
    [
        ({"limit": 0}, "limit"),
        ({"limit": 101}, "limit"),
        ({"offset": -1}, "offset"),
        ({"offset": 2**31}, "offset"),
        # Beyond int64 the database driver could not bind the value at all.
        ({"offset": 2**63}, "offset"),
        ({"limt": 7}, "limt"),
    ],
)
async def test_out_of_bounds_and_unknown_parameters_are_rejected_in_the_envelope(
    params: dict[str, int], offending: str
):
    response = await _get("/widgets", params=params)

    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "validation_error"
    assert [error["loc"] for error in body["errors"]] == [["query", offending]]


async def test_filter_subclass_parses_the_filter_and_the_page_parameters():
    body = (await _get("/filtered-widgets", params={"kind": "red", "limit": 2, "offset": 1})).json()

    assert body == {"items": [{"name": "red-2"}, {"name": "red-4"}], "total": 4, "limit": 2, "offset": 1}


async def _get(path: str, **kwargs: Any) -> httpx.Response:
    async with AsyncClient(transport=ASGITransport(app=_app()), base_url="http://testserver") as client:
        return await client.get(path, **kwargs)


def _app() -> FastAPI:
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/widgets")
    async def list_widgets(params: PageQuery) -> Page[WidgetResponse]:
        window = WIDGETS[params.offset : params.offset + params.limit]
        return Page.of([WidgetResponse(name=name) for name in window], total=len(WIDGETS), params=params)

    @app.get("/filtered-widgets")
    async def list_filtered_widgets(params: WidgetListQuery) -> Page[WidgetResponse]:
        matching = [name for name in WIDGETS if params.kind is None or name.startswith(params.kind)]
        window = matching[params.offset : params.offset + params.limit]
        return Page.of([WidgetResponse(name=name) for name in window], total=len(matching), params=params)

    return app
