"""What no text or number of ours can be is refused in one place, for every route (ISS-0067, ISS-0070), and so is
a body whose errors would cost more than they say (ISS-0117).

Why. PostgreSQL cannot store a NUL character. Half of a character (a lone surrogate, such as what is left of an
emoji cut in two) and NaN or Infinity cannot even be sent back. Each was a 500 somewhere, and a NUL was stored on
SQLite. The rule is in the docstring of tests/canaries/test_malformed_text.py.

What. ``Route`` is the class of every route of the API (``app.router.route_class``, app.api), so a route that is
added has all of this:

- A JSON body is looked through as it was sent, every text, key and number of it, before it is validated: 422.
  That is the last of the route's dependencies, so who asks, and what they may do where a dependency says that,
  is answered first (401, 403), also when the body cannot be read at all.
- A NUL in an address (the path or the query) reaches the route as a character that no id has. So the route
  answers as for any id that nothing has, in its own words.

An upload is no JSON: its route asks ``unfit`` about the file's name and kind. The answer does not repeat what was
refused (``refused``), and the log has only the line of the request.

What Lodgr reads elsewhere can bring such a text too (ISS-0127). No result of a task is stored that nobody could open
then (``unsendable``, app.queue). A NUL does no harm in a result. But ``missing`` and the summary get into the audit log
for good, and PostgreSQL refuses every query by hand that meets one there. So whoever puts a text from outside into them
sees to that (app.reconcile.gstr2b_documents, app.returns.bas).

What an invalid body may cost (ISS-0117): no more than the largest valid one. pydantic makes every error of a body
before anyone can count them, on the server's one event loop, and each repeats the name of every key it stands under.
800 KB of wrong values were 600,000 errors and an answer of 80 MB, 28 KB under a name of 20,000 characters 121 MB, and
every firm waited. So:

- A body that holds more than any route accepts is refused before pydantic sees it, and is looked through no further
  (``unfit``): too many keys in one object or in all, too many items of lists, a key with a very long name.
- A list that may have many items, each with errors of its own, stops at its first wrong one (``fail_fast``, app.schemas).
  unit/test_error_answers.py counts the errors that a body can make on each route, so one that is added needs that too.
- An answer names at most ``MAX_ERRORS`` errors and says when there are, or may be, more (``named``).
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Coroutine, Sequence
from dataclasses import dataclass, replace
from typing import Any, cast
from urllib.parse import quote

from fastapi import Depends, Request, Response
from fastapi.dependencies.utils import get_parameterless_sub_dependant
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import TypeAdapter
from starlette.responses import JSONResponse
from starlette.types import Scope

MAX_DEPTH = 100  # of lists and objects in each other; the deepest body that a route accepts has four
# The largest body that a route accepts is a client's profile: 100 facts, each a list of 1,000 items, one of them
# ("lodged") of objects with two keys. So it has 100,000 items and 2,101 keys.
MAX_KEYS = 100  # of one object
MAX_KEYS_IN_ALL = 2_500
MAX_ITEMS_IN_ALL = 100_000
MAX_KEY_LENGTH = 100  # characters in the name of a key; the longest that a route accepts has 64
MAX_ERRORS = 100  # that one answer names
MAX_MESSAGE_LENGTH = 500  # characters; no message has as many today
_IN_NO_ID = "\ufffd"  # the replacement character; app.models.new_id and the seeded ids are ASCII


@dataclass(frozen=True)
class Unfit:
    """One thing that cannot be: its kind, in words, and where it is (keys and positions, outermost first)."""

    kind: str
    why: str
    where: tuple[str | int, ...] = ()

    def refusal(self) -> RequestValidationError:
        """The 422, in the form of every other invalid body."""
        why = f"{self.why}; the rest of the body was not checked"
        return RequestValidationError([{"type": self.kind, "loc": ("body", *self.where), "msg": why}])

    def __str__(self) -> str:
        """``data.results.0.status: the text holds ...``, for the error of a task. The name of a key can be any text, so
        it is cut, and has U+FFFD for a NUL, which no text in the database can hold."""
        place = ".".join(_cut(str(name), MAX_KEY_LENGTH) for name in self.where)
        return f"{place}: {self.why}".replace("\x00", "\ufffd")


_TOO_DEEP = Unfit("nested_too_deep", f"lists and objects are nested more than {MAX_DEPTH} deep")
_TOO_MANY_KEYS = Unfit("too_many_keys", f"the object has more than {MAX_KEYS} keys")
_TOO_MANY_KEYS_IN_ALL = Unfit(
    "too_many_keys", f"the body has more than {MAX_KEYS_IN_ALL} keys in all, counted up to here"
)
_TOO_MANY_ITEMS = Unfit(
    "too_many_items",
    f"the lists of the body have more than {MAX_ITEMS_IN_ALL} items in all, counted up to here",
)
_KEY_TOO_LONG = Unfit("key_too_long", f"the name of this key has more than {MAX_KEY_LENGTH} characters")
_NOT_A_NUMBER = Unfit("number_not_in_json", "the number is NaN, infinite or too large to read")
_NOT_UNICODE = "holds half of a character, such as an emoji that was cut in two"


@dataclass
class _SoFar:
    """How much of a body was looked through."""

    keys: int = 0
    items: int = 0


def unfit(value: Any, depth: int = 0, so_far: _SoFar | None = None) -> Unfit | None:
    """The first thing in ``value`` (JSON as Python reads it) that cannot be, or None."""
    if isinstance(value, str):
        return _unfit_text(value, "the text")
    if isinstance(value, float):
        return None if math.isfinite(value) else _NOT_A_NUMBER
    if not isinstance(value, (dict, list)):
        return None
    if depth == MAX_DEPTH:
        return _TOO_DEEP
    so_far = so_far or _SoFar()
    if isinstance(value, list):
        so_far.items += len(value)
        if so_far.items > MAX_ITEMS_IN_ALL:
            return _TOO_MANY_ITEMS
    else:
        so_far.keys += len(value)
        if len(value) > MAX_KEYS:
            return _TOO_MANY_KEYS
        if so_far.keys > MAX_KEYS_IN_ALL:
            return _TOO_MANY_KEYS_IN_ALL
        for key in value:
            if found := _unfit_text(key, "the name of a key"):
                return found
            if len(key) > MAX_KEY_LENGTH:
                return replace(_KEY_TOO_LONG, where=(key,))
    for name, item in value.items() if isinstance(value, dict) else enumerate(value):
        if found := unfit(item, depth + 1, so_far):
            return _inside(name, found)
    return None


def unsendable(value: Any, depth: int = 0) -> Unfit | None:
    """The first thing in ``value`` (a task's result) that no answer can carry, or None. ``unfit`` finds more: in JSON a
    NUL is ``\\u0000``, pydantic makes null of NaN, and a result may be as large as it has to be."""
    if isinstance(value, str):
        return _half_of_a_character(value, "the text")
    if not isinstance(value, (dict, list, tuple)):
        return None
    if depth == MAX_DEPTH:
        return _TOO_DEEP
    for key in value if isinstance(value, dict) else ():
        if isinstance(key, str) and (found := _half_of_a_character(key, "the name of a key")):
            return found
    for name, item in value.items() if isinstance(value, dict) else enumerate(value):
        if found := unsendable(item, depth + 1):
            return _inside(name, found)
    return None


def _inside(name: str | int, found: Unfit) -> Unfit:
    """``found`` as seen from around ``name``. Of what is too deep only the outermost name is said: the rest is what was
    refused."""
    return replace(found, where=(name,) if found.kind == _TOO_DEEP.kind else (name, *found.where))


def _unfit_text(text: str, what: str) -> Unfit | None:
    if "\x00" in text:
        return Unfit("text_with_nul", f"{what} holds a NUL character, which cannot be stored")
    return _half_of_a_character(text, what)


def _half_of_a_character(text: str, what: str) -> Unfit | None:
    try:
        text.encode()
    except UnicodeEncodeError:
        return Unfit("text_not_unicode", f"{what} {_NOT_UNICODE}")
    return None


class _Request(Request):
    """A request whose JSON body is refused only when the route's dependencies are done (``_refuse_unfit_body``)."""

    sent: Any = None
    unreadable: Unfit | None = None

    async def json(self) -> Any:
        try:
            self.sent = await super().json()
        except json.JSONDecodeError as exc:
            self.unreadable = Unfit("json_invalid", f"the body is not JSON: {exc.msg}", (exc.pos,))
        except UnicodeDecodeError:
            self.unreadable = Unfit("text_not_unicode", f"the body {_NOT_UNICODE}, or is not in UTF-8")
        except RecursionError:
            self.unreadable = _TOO_DEEP
        except ValueError:  # Python reads no whole number of more than 4,300 digits
            self.unreadable = _NOT_A_NUMBER
        return self.sent


def _refuse_unfit_body(request: _Request) -> None:
    """The last dependency of a route with a body. It is not async, so FastAPI runs it in a worker thread: a body
    of the largest size can take 10 ms, in which the server's loop goes on."""
    if found := request.unreadable or unfit(request.sent):
        raise found.refusal()


class Route(APIRoute):
    """A route that gets no text and no number that cannot be (module docstring)."""

    stops_early = False  # whether a list in its body stops at its first wrong item, so that there may be more

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if self.body_field is not None:
            last = get_parameterless_sub_dependant(depends=Depends(_refuse_unfit_body), path=self.path_format)
            self.dependant.dependencies.append(last)
            body: Any = self.body_field.field_info.annotation
            self.stops_early = _stops_early(TypeAdapter(body).core_schema)

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handle = super().get_route_handler()

        async def handler(request: Request) -> Response:
            return await handle(_Request(_without_nul(request.scope), request.receive))

        return handler


def _stops_early(schema: Any) -> bool:
    """Whether pydantic's ``schema`` has a list that stops at its first wrong item."""
    if isinstance(schema, dict):
        return schema.get("fail_fast") is True or any(map(_stops_early, schema.values()))
    return isinstance(schema, (list, tuple)) and any(map(_stops_early, schema))


def _without_nul(scope: Scope) -> Scope:
    path = {
        name: value.replace("\x00", _IN_NO_ID) if isinstance(value, str) else value
        for name, value in scope["path_params"].items()
    }
    query = scope["query_string"].replace(b"%00", quote(_IN_NO_ID).encode())
    return {**scope, "path_params": path, "query_string": query}


async def refused(request: Request, exc: Exception) -> JSONResponse:
    """The answer to an invalid request: 422, where it is wrong and why, without what was sent (FastAPI's own
    handler puts that in, and fails where JSON cannot carry it)."""
    error, route = cast(RequestValidationError, exc), request.scope.get("route")
    # An ``Unfit``, which has no body, says itself that the rest was not checked.
    stops_early = isinstance(route, Route) and route.stops_early and error.body is not None
    return JSONResponse({"detail": named(error.errors(), stops_early=stops_early)}, status_code=422)


def named(errors: Sequence[Any], *, stops_early: bool = False) -> list[dict[str, Any]]:
    """What an answer says of pydantic's ``errors``: of each where it is and why, and nothing that was sent but the
    names of keys. It names the first ``MAX_ERRORS``. If there are more, or may be more because a list stopped at its
    first wrong item (``stops_early``), a last entry of the same form says so."""
    said = [
        {
            "type": e["type"],
            "loc": [_cut(part, MAX_KEY_LENGTH) if isinstance(part, str) else part for part in e["loc"]],
            "msg": _cut(e["msg"], MAX_MESSAGE_LENGTH),
        }
        for e in errors[:MAX_ERRORS]
    ]
    more = []
    if len(errors) > MAX_ERRORS:
        more.append(f"only the first {MAX_ERRORS} of {len(errors)} errors are named")
    if stops_early and any(isinstance(part, int) for e in errors for part in e["loc"]):
        more.append("of a list only the first wrong item is named, so there may be more")
    if more:
        said.append({"type": "more_errors", "loc": ["body"], "msg": "; ".join(more)})
    return said


def _cut(text: str, length: int) -> str:
    return text if len(text) <= length else text[:length] + "…"
