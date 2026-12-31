"""What an invalid body may cost and what its answer says (ISS-0117): a few of them from one signed-in user must not
hold up every firm. The limits are in app/storable.py, the lists that stop at their first wrong item in app/schemas.py.

Counted, not timed: ``made`` has how many errors pydantic made for each answer, which is what takes the time and the
memory. That another firm is answered meanwhile is in unit/test_capacity_postgres.py."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from typing import Annotated, Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from payloads import VALID_PAYLOADS
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app import identity, storable
from app.api import create_app
from app.config import Settings
from app.identity import MembershipBody, Role
from app.models import AuditEvent, ClientProfile, Task

A = {"X-Lodgr-Tenant": "firm-a"}
JSON = {"Content-Type": "application/json"}
PROFILE = "/api/clients/a-client/profile"
ROOM = 1_000_000  # bytes, a little less than a body may have (LODGR_API_MAX_BODY_BYTES)
# The most errors that one body can make: one for each of 2,500 keys that a route does not know, and nine in each of
# 100 facts. They take less time than a valid profile of the largest size.
MOST_MADE = 3_500
MOST_SAID = 25_000  # bytes: 100 errors under names of the usual length have about 12,000

ONE_LIST = "of a list only the first wrong item is named, so there may be more"


@pytest.fixture
def made(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """How many errors were made for each answer, in the order of the answers."""
    counts: list[int] = []
    named = storable.named

    def counted(errors: Sequence[Any], **how: Any) -> list[dict[str, Any]]:
        counts.append(len(errors))
        return named(errors, **how)

    monkeypatch.setattr(storable, "named", counted)
    return counts


@pytest.fixture
def partner(factory: sessionmaker[Session]) -> dict[str, str]:
    with factory.begin() as s:
        user = identity.create_user(
            s,
            tenant_id="firm-a",
            name="Partner (synthetic)",
            role=Role.PARTNER,
            membership_body=MembershipBody.ICAI,
            membership_number="990001",
            client_id=None,
            actor="test",
        )
        return {"Authorization": f"Bearer {identity.issue_token(s, user, label=None, actor='test').token}"}


def _put(api: TestClient, profile: Any) -> httpx.Response:
    return api.put(PROFILE, headers=A, json={"profile": profile})


def _said(r: httpx.Response) -> list[dict[str, Any]]:
    """The errors that a 422 names, and last, where there is one, the entry that says there are more."""
    assert r.status_code == 422, r.text[:300]
    said: list[dict[str, Any]] = r.json()["detail"]
    assert all(set(e) == {"type", "loc", "msg"} for e in said)
    return said


def _more(said: list[dict[str, Any]]) -> str | None:
    """What the answer says of errors that it does not name."""
    last = said[-1]
    assert [e for e in said[:-1] if e["type"] == "more_errors"] == []
    if last["type"] != "more_errors":
        return None
    assert last["loc"] == ["body"]
    return str(last["msg"])


# -- the cost, on every route ------------------------------------------------------------------------


def _object(keys: int, value: str = "1") -> str:
    return "{" + ",".join(f'"k{i}":{value}' for i in range(keys)) + "}"


WRONG = {
    "a number with a fraction": "1.5",
    "an empty object": "{}",
    "an object of 20 unknown keys": _object(20),
    "an object of 100 unknown keys": _object(100),
    "an object of 20,000 keys": _object(20_000),
}


def _wrong(schema: dict[str, Any], parts: dict[str, Any], wrong: str, room: int) -> Iterator[str]:
    """Texts for what ``schema`` describes, with ``wrong`` at each place in turn. A list around it has one item or as many
    as it may have, an object of facts as many as it may have or far too many, if ``room``, in bytes, allows that."""
    schema = parts.get(schema.get("$ref", "").rpartition("/")[2], schema)
    yield wrong
    for option in schema.get("anyOf", []):
        yield from _wrong(option, parts, wrong, room)
    if "items" in schema:
        most = schema.get("maxItems", room)
        for item in _wrong(schema["items"], parts, wrong, room // min(most, 100)):
            yield f"[{item}]"
            yield "[" + ",".join([item] * min(most, room // (len(item) + 1))) + "]"
    for fact in (schema.get("additionalProperties"), *schema.get("patternProperties", {}).values()):
        for value in _wrong(fact, parts, wrong, room // 100) if isinstance(fact, dict) else ():
            for facts in (100, 2_400):
                yield _object(max(1, min(facts, room // (len(value) + 8))), value)
    for name, part in schema.get("properties", {}).items():
        for value in _wrong(part, parts, wrong, room):
            yield f'{{"{name}":{value}}}'


def _bodies(api: TestClient) -> Iterator[tuple[str, str, str]]:
    """The method and address of each route that takes JSON, with bodies that are wrong. Read from the API's own
    description, so a route or a type of task that is added is one of them."""
    assert isinstance(api.app, FastAPI)
    description = api.app.openapi()
    parts = description["components"]["schemas"]
    for path, methods in description["paths"].items():
        for method, route in methods.items():
            for kind, content in route.get("requestBody", {}).get("content", {}).items():
                assert kind == "application/json", path
                url = path.replace("{client_id}", "a-client")
                for wrong in WRONG.values():
                    for body in dict.fromkeys(_wrong(content["schema"], parts, wrong, ROOM)):
                        yield method.upper(), url, body
    for name, spec in api.get("/api/task-types").json().items():
        schema = spec["payload_schema"]
        for wrong in WRONG.values():
            for payload in dict.fromkeys(_wrong(schema, schema.get("$defs", {}), wrong, ROOM - 100)):
                yield "POST", "/api/tasks", f'{{"task_type":"{name}","payload":{payload}}}'


def test_no_body_makes_errors_without_end_on_any_route(
    api: TestClient, partner: dict[str, str], made: list[int]
) -> None:
    """A route that fails here needs a list that stops at its first wrong item (``fail_fast``), or a shorter one."""
    most: dict[str, tuple[int, int]] = {}
    for method, url, body in _bodies(api):
        assert len(body) <= ROOM + 200
        before = len(made)
        r = api.request(method, url, content=body, headers=partner | JSON)
        assert r.status_code in (200, 404, 422), (method, url, r.status_code, body[:100])
        if r.status_code != 422:
            continue  # nothing wrong with the form of it: ``{"profile": {}}``
        now = sum(made[before:]), len(r.content)
        route = f"{method} {url}"
        most[route] = max(most.get(route, (0, 0)), now)
        assert now[0] <= MOST_MADE and now[1] <= MOST_SAID, (route, now, body[:200])
    assert len(most) == 12
    assert most["PUT /api/clients/a-client/profile"][0] > 2_500  # the search does find a large one


# -- the reported bodies -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("profile", "kind", "where"),
    [
        # 600,300 errors, and an answer of 80 MB
        ({f"k{i}": [{"a": 1}] * 1000 for i in range(100)}, "too_many_keys", ["k2", 399]),
        ({f"K{i}": {} for i in range(80_000)}, "too_many_keys", []),  # 480,000 errors, 55 MB
        ({"places": [{f"x{i}": 1 for i in range(80_000)}]}, "too_many_keys", ["places", 0]),
        ({"places": [0] * 500_000}, "too_many_items", ["places"]),  # few errors, but five times a valid one
    ],
    ids=["wrong items", "wrong facts", "unknown keys", "too many items"],
)
def test_a_body_that_holds_more_than_any_route_accepts_has_one_error(
    api: TestClient, made: list[int], profile: dict[str, Any], kind: str, where: list[str | int]
) -> None:
    """Eight of the first at once, from a user who may not even set a profile, and every firm waited 15 seconds."""
    r = _put(api, profile)
    [said] = _said(r)
    assert (said["type"], said["loc"]) == (kind, ["body", "profile", *where])
    assert said["msg"].endswith("; the rest of the body was not checked")
    assert made == [1] and len(r.content) < 500


def test_a_list_of_wrong_items_makes_the_errors_of_one(api: TestClient, made: list[int]) -> None:
    r = _put(api, {f"k{i}": [{"a": 1}] * 20 for i in range(100)})
    assert made == [900] and len(r.content) < MOST_SAID
    assert _more(_said(r)) == f"only the first 100 of 900 errors are named; {ONE_LIST}"


LONG = "n" * 20_000  # not more: without the limits a test with 1 MB would take all the memory of the machine


@pytest.mark.parametrize(
    ("body", "where"),
    [
        ({"profile": {LONG: [{"a": 1}] * 1000}}, ["body", "profile"]),
        ({"profile": {"places": [{LONG: 1}]}}, ["body", "profile", "places", 0]),
        ({"profile": {}, LONG: 1}, ["body"]),
        ({"profile": {"trade": "x", "n" * 101: 1}}, ["body", "profile"]),
    ],
)
def test_the_name_of_a_key_is_not_repeated_without_end(
    api: TestClient, made: list[int], body: dict[str, Any], where: list[str | int]
) -> None:
    """Every error under a key has its name in it: 28 KB under one of 20,000 characters got 121 MB back. The answer has
    the beginning of the name, so that one sees which is meant."""
    r = api.put(PROFILE, headers=A, json=body)
    [said] = _said(r)
    assert said["loc"] == [*where, "n" * 100 + "…"]
    assert said["type"] == "key_too_long" and "more than 100 characters" in said["msg"]
    assert "the rest of the body was not checked" in said["msg"]
    assert made == [1] and len(r.content) < 500


def test_the_payload_and_the_type_of_a_task_are_limited_too(api: TestClient, made: list[int]) -> None:
    """What the queue says of a payload is no error of the body: the route answers it in a form of its own."""

    def errors(task_type: str, payload: Any) -> Any:
        r = api.post("/api/tasks", headers=A, json={"task_type": task_type, "payload": payload})
        assert r.status_code == 422 and len(r.content) < MOST_SAID
        return r.json()["detail"]

    identifiers = {"jurisdiction": "in", "identifiers": ["9" * 33] * 1000}
    said = errors("health_check.requested", identifiers)
    assert said["message"] == "invalid payload for health_check.requested"
    assert [e["loc"] for e in said["errors"][:-1]] == [["identifiers", i] for i in range(100)]
    assert _more(said["errors"]) == "only the first 100 of 1000 errors are named"
    assert errors("digest.requested", {})["errors"] == [
        {"type": "missing", "loc": ["as_of"], "msg": "Field required"}
    ]
    assert errors("digest.request", {}) == "unknown task_type 'digest.request'"
    [long] = errors("d" * 900_000, {})
    assert (long["type"], long["loc"]) == ("string_too_long", ["body", "task_type"])
    assert made == [1000, 1, 1]


# -- what a person reads -----------------------------------------------------------------------------


def test_an_answer_names_the_first_100_errors_and_says_how_many_there_are(api: TestClient) -> None:
    """A wrong value has an error for each of the five kinds that a fact can be."""
    said = _said(_put(api, {f"k{i}": 1.5 for i in range(20)}))
    assert len(said) == 100 and _more(said) is None
    said = _said(_put(api, {f"k{i}": 1.5 for i in range(21)}))
    assert len(said) == 101 and _more(said) == "only the first 100 of 105 errors are named"
    assert {e["loc"][2] for e in said[:-1]} == {f"k{i}" for i in range(20)}


def test_every_wrong_fact_is_named(api: TestClient) -> None:
    said = _said(_put(api, {"trade": 1.5, "state": "Karnataka", "Sector": "steel", "address": {"pin": 1}}))
    assert {e["loc"][2] for e in said} == {"trade", "Sector", "address"}
    assert "String should match pattern '^[a-z][a-z0-9_]*$'" in {
        e["msg"] for e in said if "Sector" in e["loc"]
    }
    assert _more(said) is None  # every fact was looked at


def test_of_a_list_in_a_profile_the_first_wrong_item_is_named_and_the_answer_says_so(
    api: TestClient,
) -> None:
    said = _said(_put(api, {"trade": 1.5, "places": ["Mysuru", "Hassan", 1.5, "Hubli", 2.5]}))
    assert _more(said) == ONE_LIST
    of_texts = {e["loc"][4] for e in said[:-1] if "constrained-str" in e["loc"] and len(e["loc"]) == 6}
    assert of_texts == {2}
    lodged = {"rule_id": "in.gst.gstr3b", "period": "2026-10-01/2026-10-31"}
    wrong = lodged | {"period": "2026-13-01/2026-13-31"}
    said = _said(_put(api, {"lodged": [lodged, wrong, lodged, wrong]}))
    of_objects = [(e["loc"][4:], e["msg"]) for e in said[:-1] if "list[LodgedItem]" in e["loc"]]
    assert of_objects == [([1, "period"], "Value error, month must be in 1..12")]
    assert _more(said) == ONE_LIST


def test_every_wrong_figure_is_named(api: TestClient, partner: dict[str, str]) -> None:
    """At most 100 can be sent, so that list is looked through to its end."""
    right = {"field": "3.1(a).cess", "amount": "1.00", "note": "As per books"}
    figures = [right, right | {"amount": "1,000.00"}, right, right | {"amount": "1.5"}, right | {"notes": ""}]
    r = api.patch("/api/returns/unknown", headers=partner, json={"version": "0" * 64, "figures": figures})
    said = _said(r)
    assert [e["loc"] for e in said] == [
        ["body", "figures", 1, "amount"],
        ["body", "figures", 3, "amount"],
        ["body", "figures", 4, "notes"],
    ]


@pytest.mark.parametrize(
    ("body", "kind"),
    [
        (b'{"profile": {"places": ["Mysuru", "', "json_invalid"),
        (rb'{"profile": {"places": ["Mysuru", "a\u0000", 1.5]}}', "text_with_nul"),
    ],
)
def test_a_body_that_cannot_be_read_or_kept_has_one_error(api: TestClient, body: bytes, kind: str) -> None:
    [said] = _said(api.put(PROFILE, content=body, headers=A | JSON))
    assert said["type"] == kind
    assert said["msg"].endswith("; the rest of the body was not checked")


@pytest.mark.parametrize(
    "period",
    [
        "२०२६-११-०१/२०२६-११-३०",
        "2026-11-01/2026-11-３０",
        "٢٠٢٦-11-01/2026-11-30",
    ],
)
def test_the_dates_of_a_period_have_the_digits_0_to_9(api: TestClient, period: str) -> None:
    """``\\d`` takes the digits of every script. Python then said "Invalid isoformat string" and repeated the text."""
    r = _put(api, {"lodged": [{"rule_id": "in.gst.gstr3b", "period": period}]})
    said = _said(r)
    assert ["body", "profile", "lodged", "list[LodgedItem]", 0, "period"] in [e["loc"] for e in said]
    assert [c for c in period if not c.isascii() and c in r.text] == []


# -- what is accepted, and what is done --------------------------------------------------------------


def test_the_largest_profile_is_still_accepted(
    api: TestClient, factory: sessionmaker[Session], made: list[int]
) -> None:
    """As many facts, items and characters of a name as the profile's own rules allow."""
    profile: dict[str, Any] = {"n" * 62 + f"{i:02}": [i, "x", None, True] * 250 for i in range(99)}
    profile["lodged"] = [{"rule_id": "r" * 128, "period": "2026-10-01/2026-10-31"}] * 1000
    r = _put(api, profile)
    assert r.status_code == 200, r.text[:300]
    with factory() as s:
        row = s.get(ClientProfile, "a-client")
        assert row is not None and row.facts == profile
    assert made == []


def test_an_invalid_body_does_nothing(api: TestClient, factory: sessionmaker[Session]) -> None:
    def kept() -> list[int]:
        with factory() as s:
            return [
                s.scalar(select(func.count()).select_from(t)) or 0 for t in (AuditEvent, ClientProfile, Task)
            ]

    before = kept()
    for profile in ({"a": [1.5]}, {f"k{i}": 1 for i in range(101)}, {"n" * 101: 1}):
        assert _put(api, profile).status_code == 422
    body = {"task_type": "digest.requested", "payload": VALID_PAYLOADS["digest.requested"] | {"n" * 101: 1}}
    assert api.post("/api/tasks", headers=A, json=body).status_code == 422
    assert kept() == before


# -- a route that is added ---------------------------------------------------------------------------


class _Added(BaseModel):
    numbers: list[int] = []
    first: Annotated[list[int], Field(fail_fast=True)] = []
    kind: str = ""

    @field_validator("kind")
    @classmethod
    def _known(cls, kind: str) -> str:
        if kind:
            raise ValueError(f"there is no kind {kind}")
        return kind


def test_a_route_that_is_added_is_limited_too(settings: Settings, made: list[int]) -> None:
    """Without a word in its model: how much its answer says, and what can multiply the errors of an object. A list
    that stops at its first wrong item is seen in the model, also one inside of a list."""
    app = create_app(settings)

    @app.post("/api/added")
    def added(body: _Added) -> None:
        raise AssertionError(body)

    @app.post("/api/added-too")
    def added_too(body: list[_Added]) -> None:
        raise AssertionError(body)

    client = TestClient(app, raise_server_exceptions=False)

    def said(body: Any, url: str = "/api/added") -> list[dict[str, Any]]:
        r = client.post(url, json=body)
        assert len(r.content) < MOST_SAID
        return _said(r)

    assert (
        _more(said({"numbers": ["x"] * 5000})) == f"only the first 100 of 5000 errors are named; {ONE_LIST}"
    )
    assert [e["loc"] for e in said({"first": [1, "x", "y"]})] == [["body", "first", 1], ["body"]]
    assert _more(said([{}, {"first": ["x", "y"]}], "/api/added-too")) == ONE_LIST
    [kind] = said({"kind": "x" * 100_000})
    assert kind["msg"].startswith("Value error, there is no kind xxx") and len(kind["msg"]) == 501
    assert [e["type"] for e in said({f"k{i}": 1 for i in range(101)})] == ["too_many_keys"]
    assert [e["type"] for e in said([{"n" * 101: 1}], "/api/added-too")] == ["key_too_long"]
    assert made == [5000, 1, 1, 1, 1, 1]
