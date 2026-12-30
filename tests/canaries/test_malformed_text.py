"""What no text or number of ours can be is refused in words, on every route (ISS-0067, ISS-0070).

Sources: ISS-0067 and ISS-0070; CLAUDE.md non-negotiable 5 (never guess what was meant). RFC 8259 (JSON), section 6: "Numeric
values that cannot be represented in the grammar below (such as Infinity and NaN) are not permitted", and section 8.2 on
unpaired surrogates (https://www.rfc-editor.org/rfc/rfc8259). PostgreSQL, "Character Types": the character with code zero
cannot be stored (https://www.postgresql.org/docs/17/datatype-character.html). Golden: in-gstr3b-2026-09.

The rule:

1. **A body that holds one of these is 422,** like any other invalid body, and nothing is stored, audited or queued:
   - half of a character (a lone surrogate, such as what is left of an emoji cut in two);
   - a number that JSON does not have (NaN, Infinity, or one too large to read);
   - a NUL character;
   - lists or objects some thousands deep.
   That holds on every route that takes a body, for every text in it, for the name of a key, and for the filename of an
   upload. The answer is JSON; where one text of the body is wrong, ``detail`` names its field.
2. **In an address** (the path, or ``?client_id=``) a NUL makes an id that nothing has: the answer is the one that any
   unknown id gets.
3. **The same on SQLite and PostgreSQL.** Only PostgreSQL cannot store a NUL. SQLite can, and so can a text kept as JSON (the
   note of a figure, a client's profile). It is refused there too: nobody types one, and a firm that moves its database would
   find out then.
4. Who may ask is checked as before: without a valid token the answer is 401, whatever the body.

The routes are read from the API's own description, so one that is added later cannot be forgotten.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import chain
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from tests.acceptance_support import Harness
from tests.m3_support import (
    UNKNOWN_ID,
    Firm,
    audit_rows,
    draft_payload,
    get_return,
    india_draft,
)

HALF = r'"a\ud83d"'  # the first half of an emoji
NUL = r'"a\u0000b"'
NO_NUMBERS = ("NaN", "Infinity", "-Infinity", "1e999")
SEPTEMBER = ("2026-09-01", "2026-09-30")
GSTIN = "29ZZZCS1001A1ZG"  # synthetic, as in golden in-reco-2026q2
DEEP = "[" * 5000 + "]" * 5000
HERE = "@here@"  # where the text goes
UPLOAD = ("POST", "/api/clients/{client_id}/documents")  # the one route whose body is a file


@dataclass(frozen=True)
class Api:
    """The API as a server gives it (an error is a 500, not an exception), for one firm with a draft."""

    client: TestClient
    firm: Firm
    ids: dict[str, str]  # an id that exists for each parameter of an address, where there is one
    bodies: dict[tuple[str, str], list[dict[str, Any]]]  # what each route that takes JSON accepts

    def send(
        self, route: tuple[str, str], body: str | None, ids: dict[str, str] | None = None
    ) -> httpx.Response:
        method, path = route
        json_type = {} if body is None else {"Content-Type": "application/json"}
        content = None if body is None else body.encode()
        url = path.format(**self.ids | (ids or {}))
        return self.client.request(method, url, content=content, headers=self.firm.partner.auth | json_type)

    def ask(self, route: tuple[str, str], parameter: dict[str, Any], value: str) -> tuple[int, str]:
        """The answer to a request that is right but for one id in its address."""
        method, path = route
        name = parameter["name"]
        if parameter["in"] == "query":
            path += f"?{name}={value}"
        if route == UPLOAD:
            url, file = path.format(client_id=value), {"file": ("a.csv", b"a,b")}
            r = self.client.post(url, files=file, headers=self.firm.partner.auth)
        else:
            body = json.dumps(self.bodies[route][0]) if route in self.bodies else None
            r = self.send((method, path), body, {name: value})
        return r.status_code, r.text

    def upload(self, disposition: bytes) -> httpx.Response:
        body = b"--X\r\nContent-Disposition: form-data; " + disposition + b"\r\n\r\na,b\r\n--X--\r\n"
        kind = {"Content-Type": "multipart/form-data; boundary=X"}
        url = UPLOAD[1].format(client_id=self.firm.client_id)
        return self.client.post(url, content=body, headers=self.firm.partner.auth | kind)


@pytest.fixture
def api(harness: Harness) -> Api:
    firm, return_id = india_draft(harness)
    version = get_return(harness, firm.partner, return_id)["version"]
    unknown = dict.fromkeys(("task_id", "export_id", "token_id"), UNKNOWN_ID)
    ids = unknown | {
        "client_id": firm.client_id,
        "document_id": next(iter(firm.files)),
        "return_id": return_id,
        "user_id": firm.article.user_id,
    }
    client = {"role": "client", "client_id": firm.client_id}
    manager = {"role": "manager", "membership_body": "ICAI", "membership_number": "990077"}
    file = {"source": "portal", "filename": "a.csv", "content_type": "text/csv", "sha256": "0" * 64}
    figure = {"field": "3.1(a).cess", "amount": "1.00", "note": "As per books"}
    lodged = [{"rule_id": "in.gst.gstr3b", "period": "2026-08-01/2026-08-31"}]
    returns = "/api/returns/{return_id}"
    bodies: dict[tuple[str, str], list[dict[str, Any]]] = {
        ("POST", "/api/tasks"): [
            {"task_type": "return.draft_requested", "payload": draft_payload(firm, "GSTR-3B", *SEPTEMBER)},
            {"task_type": "document.received", "payload": file | {"client_id": firm.client_id}},
            {
                "task_type": "health_check.requested",
                "payload": {"jurisdiction": "in", "identifiers": [GSTIN]},
            },
        ],
        ("POST", "/api/users"): [{"name": "Desk"} | client, {"name": "Desk"} | manager],
        ("PATCH", "/api/users/{user_id}"): [manager, client],
        ("POST", "/api/users/{user_id}/tokens"): [{"label": "laptop"}],
        ("PUT", "/api/clients/{client_id}/profile"): [
            {"profile": {"trade": "hardware", "places": ["Mysuru"], "lodged": lodged}}
        ],
        ("POST", "/api/clients/{client_id}/documents/{document_id}/withdraw"): [{"reason": "Wrong client"}],
        ("PATCH", returns): [{"version": version, "figures": [figure]}],
        ("POST", f"{returns}/dry-run"): [{"version": version}],
        ("POST", f"{returns}/request-review"): [{"version": version, "dry_run_id": UNKNOWN_ID}],
        ("POST", f"{returns}/approve"): [{"version": version, "acknowledged_flags": ["3.1(a).cess"]}],
        ("POST", f"{returns}/reopen"): [{"reason": "Source corrected"}],
        ("POST", f"{returns}/exports"): [{"version": version, "dry_run_id": UNKNOWN_ID, "format": "json"}],
    }
    return Api(TestClient(harness.api.app, raise_server_exceptions=False), firm, ids, bodies)


def _routes(h: Harness) -> dict[tuple[str, str], dict[str, Any]]:
    """Every route in the API's own description."""
    paths = h.api.get("/api/openapi.json").json()["paths"]
    return {(method.upper(), path): spec for path, item in paths.items() for method, spec in item.items()}


def _places(value: Any, name: str = "") -> Iterator[tuple[str, Any]]:
    """For every text in ``value``: the name of its field, and ``value`` with ``HERE`` in its place."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield from ((n, value | {key: changed}) for n, changed in _places(item, key))
    elif isinstance(value, list):
        for i, item in enumerate(value):
            yield from ((n, [*value[:i], changed, *value[i + 1 :]]) for n, changed in _places(item, name))
    else:
        yield name, HERE


def _wrong(answer: httpx.Response, field: str = "") -> str | None:
    """What is wrong with the answer to a body that cannot be; None if it is refused in words."""
    if answer.status_code != 422:
        return f"{answer.status_code} {answer.text[:60]}"
    detail = json.dumps(answer.json()["detail"])
    return (
        None
        if detail not in ('""', "[]", "null") and field in detail
        else f"422 without {field}: {detail[:200]}"
    )


def _sweep(h: Harness, api: Api, *texts: str) -> dict[str, str]:
    """Each of ``texts`` (JSON) in place of every text of every body: what was answered wrongly."""
    takes_json = {
        route
        for route, spec in _routes(h).items()
        if "application/json" in spec.get("requestBody", {}).get("content", {})
    }
    assert takes_json == api.bodies.keys(), "say in api() what a new route accepts"
    log, found = audit_rows(h), {}
    for route, bodies in api.bodies.items():
        for field, body in chain.from_iterable(map(_places, bodies)):
            for text in texts:
                sent = json.dumps(body).replace(json.dumps(HERE), text)
                if wrong := _wrong(api.send(route, sent), field):
                    found[f"{' '.join(route)} {field}={text[:20]}"] = wrong
    assert found or audit_rows(h) == log
    assert found or h.drain() == []
    return found


def _with_a_key(value: Any) -> Iterator[Any]:
    """For every object in ``value``: ``value`` with a key ``HERE`` in it that nothing asks for."""
    if isinstance(value, dict):
        yield value | {HERE: 1}
        for key, item in value.items():
            yield from (value | {key: changed} for changed in _with_a_key(item))
    elif isinstance(value, list):
        for i, item in enumerate(value):
            yield from ([*value[:i], changed, *value[i + 1 :]] for changed in _with_a_key(item))


def _as_key(api: Api, key: str) -> dict[str, str]:
    """``key`` (JSON) as the name of a key in every object of every body: what was answered wrongly."""
    found = {}
    for route, bodies in api.bodies.items():
        for body in chain.from_iterable(map(_with_a_key, bodies)):
            sent = json.dumps(body).replace(json.dumps(HERE), key)
            if wrong := _wrong(api.send(route, sent)):
                found[f"{' '.join(route)} {sent[:80]}"] = wrong
    return found


def test_the_bodies_of_these_tests_are_valid(harness: Harness, api: Api) -> None:
    """Golden: in-gstr3b-2026-09. Source: rule 1: what the cases below refuse is refused for the one text that is wrong. As
    they are, no body is 422. Without a token the answer is 401, also for a body that cannot be (rule 4)."""
    nobody = {"Authorization": "Bearer lodgr_made-up", "Content-Type": "application/json"}
    for (method, path), bodies in api.bodies.items():
        url = path.format(**api.ids)
        r = api.client.request(method, url, content=f'{{"a": {HALF}}}', headers=nobody)
        assert r.status_code == 401, f"{method} {path}: {r.status_code}"
        for body in bodies:
            r = api.send((method, path), json.dumps(body))
            assert r.status_code in (200, 201, 202, 403, 409), (
                f"{method} {path}: {r.status_code} {r.text[:200]}"
            )


def test_text_that_is_not_valid_unicode_is_422(harness: Harness, api: Api) -> None:
    """Golden: in-gstr3b-2026-09. Source: ISS-0067; RFC 8259 section 8.2. Half of a character in place of every text, as the
    name of a key, and as the whole body. A whole emoji is a text like any other."""
    assert _sweep(harness, api, HALF) == {}
    assert _as_key(api, HALF) == {}
    assert [w for route in api.bodies if (w := _wrong(api.send(route, HALF)))] == []
    label = api.send(("POST", "/api/users/{user_id}/tokens"), r'{"label": "laptop \ud83d\ude00"}')
    assert label.status_code == 201


def test_number_that_json_does_not_have_is_422(harness: Harness, api: Api) -> None:
    """Golden: in-gstr3b-2026-09. Source: ISS-0067; RFC 8259 section 6. NaN, both infinities and a number that is read as
    one, in place of every text and as the whole body."""
    assert _sweep(harness, api, *NO_NUMBERS) == {}
    assert [w for route in api.bodies for x in NO_NUMBERS if (w := _wrong(api.send(route, x)))] == []


def test_a_body_nested_thousands_deep_is_422(api: Api) -> None:
    """Golden: in-gstr3b-2026-09. Source: ISS-0067. 5,000 lists in each other, as the whole body, in a key that no body has
    and in place of the first text."""
    found = {}
    for route, bodies in api.bodies.items():
        _, first = next(_places(bodies[0]))
        for body in (DEEP, f'{{"a": {DEEP}}}', json.dumps(first).replace(json.dumps(HERE), DEEP)):
            if wrong := _wrong(api.send(route, body)):
                found[f"{' '.join(route)} {body[:20]}"] = wrong
    assert found == {}


def _nul_in_addresses(h: Harness, api: Api) -> dict[str, tuple[int, str]]:
    """A NUL in each id of every address, alone and in the middle, and in ``?client_id=``: what is not answered as an id
    that nothing has."""
    found, asked = {}, 0
    for route, spec in _routes(h).items():
        for parameter in spec.get("parameters", []):
            if parameter["in"] == "header" or not parameter["name"].endswith("_id"):
                continue
            asked += 1
            unknown = api.ask(route, parameter, UNKNOWN_ID)
            assert unknown[0] == 404, f"{route} {parameter['name']}: {unknown}"
            for value in ("%00", "a%00b"):
                if (got := api.ask(route, parameter, value)) != unknown:
                    found[f"{' '.join(route)} {parameter['name']}={value}"] = got
    assert asked >= 20
    return found


def test_text_the_database_cannot_store_is_refused_in_words(harness: Harness, api: Api) -> None:
    """Golden: in-gstr3b-2026-09. Source: ISS-0070; PostgreSQL "Character Types"; rules 1 to 3. A NUL in every text of every
    body, as the name of a key, and in the filename or the kind of an uploaded file is 422, and no document is stored. In an
    id of any address it is 404, word for word as for an unknown id. One case, so that it says the same on both databases:
    today SQLite takes the text, and PostgreSQL answers 500 to both."""
    addresses = _nul_in_addresses(harness, api)
    bodies, keys = _sweep(harness, api, NUL), _as_key(api, NUL)
    log = audit_rows(harness)
    parts = (
        b'name="file"; filename="a\x00b.csv"\r\nContent-Type: text/csv',
        b'name="file"; filename="a.csv"\r\nContent-Type: text/\x00csv',
    )
    uploads = [wrong for part in parts if (wrong := _wrong(api.upload(part)))]
    assert (addresses, bodies, keys, uploads) == ({}, {}, {}, [])
    assert audit_rows(harness) == log and harness.drain() == []
