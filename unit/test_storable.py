"""What no text or number of ours can be: the check itself, and that every route has it (ISS-0067, ISS-0070).
The rule, on every route and on both databases, is in tests/canaries/test_malformed_text.py."""

from __future__ import annotations

import json
import logging
from io import BytesIO
from pathlib import Path
from typing import Annotated, Any

import httpx
import pytest
from fastapi import Body, FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker
from starlette.datastructures import FormData, UploadFile
from starlette.formparsers import MultiPartParser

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
        {"n" * 97 + f"{i:03}": i for i in range(100)},  # as many keys, and as long, as an object may have
        [[0] * 999] * 100,  # with the list around them, as many items as a body may have
        [{"a": 1, "b": 2}] * 1250,  # and as many keys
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
        ({"a": {f"k{i}": i for i in range(101)}}, "too_many_keys", ("a",)),
        ({"a": [{"n" * 101: 1}]}, "key_too_long", ("a", 0, "n" * 101)),
        ({"a": [{"a": 1, "b": 2}] * 1250}, "too_many_keys", ("a", 1249)),
        ([[0] * 999] * 101, "too_many_items", (99,)),
        ([0] * 100_001, "too_many_items", ()),
    ],
)
def test_what_cannot_be_is_found_where_it_is(value: Any, kind: str, where: tuple[str | int, ...]) -> None:
    found = storable.unfit(value)
    assert found is not None
    assert (found.kind, found.where) == (kind, where)


@pytest.mark.parametrize(
    ("result", "said"),
    [
        ({"a": [1, ("b", "c" + HALF)]}, "a.1.1: the text holds half of a character"),
        ({"a": [{"b": {HALF: 1}}]}, "a.0.b: the name of a key holds half of a character"),
        ({5: {"a\0b": {"n" * 101: HALF}}}, f"5.a\ufffdb.{'n' * 100}…: the text holds half of a character"),
        ({"a": {"b": _nested(storable.MAX_DEPTH)}}, "a: lists and objects are nested more than 100 deep"),
    ],
)
def test_what_no_answer_can_carry_is_said_with_its_place(result: Any, said: str) -> None:
    found = storable.unsendable(result)
    assert found is not None and str(found).startswith(said)


@pytest.mark.parametrize(
    "value",
    [
        "a\0b",
        {"a\0b": float("nan"), "n" * 101: 10**5000, 5: None},
        {f"{i}": i for i in range(20_001)},
        [[0] * 999] * 101,
        _nested(storable.MAX_DEPTH),
    ],
    ids=["a NUL", "names and numbers", "many keys", "many items", "nested"],
)
def test_a_result_may_be_what_a_request_may_not(value: Any) -> None:
    """All but the last: ``unfit`` refuses them."""
    assert storable.unsendable(value) is None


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


def _send(
    settings: Settings, name: bytes, kind: bytes = b"text/csv", charset: str = "utf-8"
) -> httpx.Response:
    client = TestClient(create_app(settings), raise_server_exceptions=False)
    part = b'Content-Disposition: form-data; name="file"; filename="' + name + b'"\r\nContent-Type: ' + kind
    headers = A | {"Content-Type": f"multipart/form-data; boundary=X; charset={charset}"}
    body = b"--X\r\n" + part + b"\r\n\r\na,b\r\n--X--\r\n"
    return client.post("/api/clients/a-client/documents", content=body, headers=headers)


def _refused(r: httpx.Response, field: str, settings: Settings, factory: sessionmaker[Session]) -> bool:
    """Refused in words that say what is wrong, and nothing kept: no record and no file."""
    assert r.status_code == 422
    assert field in json.dumps(r.json()["detail"])
    return _count(factory, Document) == 0 and list(Path(settings.documents_dir).rglob("*.*")) == []


@pytest.mark.parametrize(
    ("name", "kind", "field"),
    [(b"a\x00b.csv", b"text/csv", "filename"), (b"a.csv", b"text/\x00csv", "content_type")],
)
def test_an_upload_with_a_name_that_cannot_be_is_refused(
    settings: Settings, factory: sessionmaker[Session], name: bytes, kind: bytes, field: str
) -> None:
    assert _refused(_send(settings, name, kind), field, settings, factory)


@pytest.mark.parametrize(
    ("read", "field"),
    [(f"a{HALF}.csv", "filename"), (UnicodeError("undefined encoding"), "charset")],
    ids=["half-of-a-character", "no-name-at-all"],
)
def test_a_name_that_was_read_wrongly_is_refused(
    settings: Settings,
    factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    read: str | UnicodeError,
    field: str,
) -> None:
    """Whatever the library makes of a name: which version of Starlette is installed is not pinned."""

    async def parse(_parser: MultiPartParser) -> FormData:
        if isinstance(read, UnicodeError):
            raise read
        return FormData([("file", UploadFile(BytesIO(b"a,b"), filename=read))])

    monkeypatch.setattr(MultiPartParser, "parse", parse)
    assert _refused(_send(settings, b"a.csv"), field, settings, factory)


@pytest.mark.parametrize(
    ("name", "charset", "field"),
    [
        ("+2D0-.csv", "utf-7", "filename"),  # half of an emoji in UTF-7
        ("a.csv", "undefined", "charset"),
    ],
)
def test_a_charset_in_the_request_makes_no_name_that_cannot_be(
    settings: Settings, factory: sessionmaker[Session], name: str, charset: str, field: str
) -> None:
    """Starlette up to 1.10 reads the name in the charset that the request names, and Lodgr refuses what comes of it.
    From 1.11 on it reads every name as UTF-8, and these two are ordinary names."""
    r = _send(settings, name.encode(), charset=charset)
    if r.status_code == 201:
        with factory() as session:
            assert session.scalars(select(Document.filename)).all() == [name]
    else:
        assert _refused(r, field, settings, factory)


def test_an_id_with_a_nul_is_one_that_nothing_has(api: TestClient) -> None:
    unknown = api.get("/api/clients/nobody/documents", headers=A)
    assert unknown.status_code == 404
    for value in ("%00", "a-client%00", "a%00client"):
        r = api.get(f"/api/clients/{value}/documents", headers=A)
        assert (r.status_code, r.text) == (404, unknown.text)
