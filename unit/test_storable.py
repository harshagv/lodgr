"""What no text or number of ours can be: the check itself, and that every route has it (ISS-0067, ISS-0070).
The rule, on every route and on both databases, is in tests/canaries/test_malformed_text.py."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Annotated, Any

import pytest
from fastapi import Body, FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app import storable
from app.api import create_app
from app.config import Settings
from app.models import AuditEvent, Document

A = {"X-Lodgr-Tenant": "firm-a"}
JSON = {"Content-Type": "application/json"}
PROFILE = "/api/clients/a-client/profile"
HALF = "\ud83d"  # the first half of an emoji
NOBODY = {"Authorization": "Bearer lodgr_made-up"}


def _nested(depth: int) -> Any:
    value: Any = "x"
    for _ in range(depth):
        value = [value]
    return value


@pytest.mark.parametrize(
    "value",
    [
        "",
        "ಕನ್ನಡ हिन्दी தமிழ் العربية 中文 e\u0301",
        "👩‍👩‍👧‍👦 🇮🇳 👍🏽 \U0010ffff",
        "\x01\t\n\x7f\x85\ufeff\ufffd\uffff",  # odd, but text: both databases store it
        r"\u0000 \ud83d NaN",  # only the words for it
        [0, -1, 10**4000, 1.5, 1e308, True, False, None, {}, []],
        {"a": {"b": ["c", {"d": "e"}]}},
        _nested(storable.MAX_DEPTH),
    ],
)
def test_ordinary_values_are_fit(value: Any) -> None:
    assert storable.unfit(value) is None


@pytest.mark.parametrize(
    ("value", "kind", "where"),
    [
        ("\x00", "text_with_nul", ()),
        ("a" + HALF, "text_not_unicode", ()),
        ("\ude00\ud83d", "text_not_unicode", ()),  # both halves, the wrong way round
        (float("nan"), "number_not_in_json", ()),
        ({"a": [1, {"b": float("-inf")}]}, "number_not_in_json", ("a", 1, "b")),
        ({"a": {"b": ["c", "d\x00"]}}, "text_with_nul", ("a", "b", 1)),
        ({"a": {"b\x00": 1}}, "text_with_nul", ("a",)),
        ({"a": [{HALF: 1}]}, "text_not_unicode", ("a", 0)),
        (_nested(storable.MAX_DEPTH + 1), "nested_too_deep", (0,)),
        ({"a": {"b": _nested(5000)}}, "nested_too_deep", ("a",)),
    ],
)
def test_what_cannot_be_is_found_where_it_is(value: Any, kind: str, where: tuple[str | int, ...]) -> None:
    found = storable.unfit(value)
    assert found is not None
    assert (found.kind, found.where) == (kind, where)


def test_every_route_of_the_api_is_one_that_checks(api: TestClient) -> None:
    assert isinstance(api.app, FastAPI)
    routes = [route for route in api.app.routes if isinstance(route, APIRoute)]
    assert len(routes) > 20
    assert [route.path for route in routes if not isinstance(route, storable.Route)] == []


BAD_BODIES = {
    "NUL": rb'{"a": ["b\u0000"]}',
    "half of a character": rb'{"a": ["\ud83d"]}',
    "NaN": b'{"a": NaN}',
    "too large": b'{"a": 1e999}',
    "too many digits": b'{"a": ' + b"9" * 5000 + b"}",
    "half of a character in UTF-8": b'{"a": "\xf0\x9f"}',
    "deep": b'{"a": ' + b"[" * 5000 + b"]" * 5000 + b"}",
    "too deep to read": b"[" * 400_000 + b"]" * 400_000,
    "no JSON": b'{"a": ',
}


@pytest.mark.parametrize("body", BAD_BODIES.values(), ids=BAD_BODIES)
def test_a_route_that_is_added_checks_too(settings: Settings, body: bytes) -> None:
    """Whatever its body may be: such a route takes any JSON, and does nothing else. Its address is checked as well."""
    app, got = create_app(settings), []

    @app.post("/api/added/{thing_id}")
    def added(thing_id: str, body: Annotated[Any, Body()] = None, name: str = "") -> None:
        got.append((thing_id, name, body))

    @app.post("/api/added-too")
    def added_too(a: Annotated[Any, Body()] = None, b: Annotated[Any, Body()] = None) -> None:
        got.append((a, b))

    client = TestClient(app, raise_server_exceptions=False)
    for url in ("/api/added/1", "/api/added-too"):
        r = client.post(url, content=body, headers=JSON)
        assert (r.status_code, got) == (422, [])
        assert r.json()["detail"][0]["msg"]
    r = client.post("/api/added/x%00y?name=%00z", json={"a": "😀"})
    assert (r.status_code, got) == (200, [("x\ufffdy", "\ufffdz", {"a": "😀"})])


@pytest.mark.parametrize("body", BAD_BODIES.values(), ids=BAD_BODIES)
def test_who_asks_is_answered_first(api: TestClient, body: bytes) -> None:
    """Also when the body cannot be read at all."""
    assert api.put(PROFILE, content=body, headers=NOBODY | JSON).status_code == 401
    assert api.put(PROFILE, content=body, headers={"X-Lodgr-Tenant": "nobody"} | JSON).status_code == 404
    assert api.put(PROFILE, content=body, headers=A | JSON).status_code == 422


def _count(factory: sessionmaker[Session], table: type[AuditEvent] | type[Document]) -> int:
    with factory() as session:
        return session.scalar(select(func.count()).select_from(table)) or 0


def test_what_was_refused_is_neither_answered_nor_logged(
    api: TestClient, factory: sessionmaker[Session], caplog: pytest.LogCaptureFixture
) -> None:
    """Nor what an ordinary invalid body holds, or one that is not even sent as JSON."""
    caplog.set_level(logging.DEBUG)
    said = "Asha Rao asked for it"  # synthetic
    before = _count(factory, AuditEvent)
    deep: Any = said
    for _ in range(200):
        deep = {said: deep}
    bodies = [
        json.dumps({"profile": {"trade": f"{said}\x00"}}),
        json.dumps({"profile": {"trade": f"{said}{HALF}"}}),
        json.dumps({"profile": {"trade": 1, f"{said}\x00": 1}}),
        json.dumps({"profile": {"trade": deep}}),
        json.dumps({"profile": {"trade": f"{said}" * 100}}),  # too long: refused by the route's own rule
        f'{{"profile": "{said}"',
    ]
    answers = [api.put(PROFILE, content=body, headers=A | JSON) for body in bodies]
    answers.append(
        api.put(PROFILE, content=said.encode() + b"\xff", headers=A | {"Content-Type": "text/plain"})
    )
    assert [r.status_code for r in answers] == [422] * len(answers)
    assert [r.text for r in answers if said in r.text] == []
    assert said not in caplog.text
    assert _count(factory, AuditEvent) == before


@pytest.mark.parametrize(
    ("part", "charset", "field"),
    [
        (b'filename="a\x00b.csv"\r\nContent-Type: text/csv', "utf-8", "filename"),
        (b'filename="a.csv"\r\nContent-Type: text/\x00csv', "utf-8", "content_type"),
        (b'filename="+2D0-.csv"\r\nContent-Type: text/csv', "utf-7", "filename"),  # half of an emoji in UTF-7
        (b'filename="a.csv"\r\nContent-Type: text/csv', "undefined", "charset"),
    ],
)
def test_an_upload_with_a_name_that_cannot_be_is_refused(
    settings: Settings, factory: sessionmaker[Session], part: bytes, charset: str, field: str
) -> None:
    client = TestClient(create_app(settings), raise_server_exceptions=False)
    body = b'--X\r\nContent-Disposition: form-data; name="file"; ' + part + b"\r\n\r\na,b\r\n--X--\r\n"
    kind = {"Content-Type": f"multipart/form-data; boundary=X; charset={charset}"}
    r = client.post("/api/clients/a-client/documents", content=body, headers=A | kind)
    assert r.status_code == 422
    assert field in json.dumps(r.json()["detail"])
    assert _count(factory, Document) == 0
    assert list(Path(settings.documents_dir).rglob("*.*")) == []


def test_an_id_with_a_nul_is_one_that_nothing_has(api: TestClient) -> None:
    unknown = api.get("/api/clients/nobody/documents", headers=A)
    assert unknown.status_code == 404
    for value in ("%00", "a-client%00", "a%00client"):
        r = api.get(f"/api/clients/{value}/documents", headers=A)
        assert (r.status_code, r.text) == (404, unknown.text)
