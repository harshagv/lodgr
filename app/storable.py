"""What no text or number of ours can be is refused in one place, for every route (ISS-0067, ISS-0070).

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
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, replace
from typing import Any, cast
from urllib.parse import quote

from fastapi import Depends, Request, Response
from fastapi.dependencies.utils import get_parameterless_sub_dependant
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from starlette.responses import JSONResponse
from starlette.types import Scope

MAX_DEPTH = 100  # of lists and objects in each other; the deepest body that a route accepts has four
_IN_NO_ID = "\ufffd"  # the replacement character; app.models.new_id and the seeded ids are ASCII


@dataclass(frozen=True)
class Unfit:
    """One thing that cannot be: its kind, in words, and where it is (keys and positions, outermost first)."""

    kind: str
    why: str
    where: tuple[str | int, ...] = ()

    def refusal(self) -> RequestValidationError:
        """The 422, in the form of every other invalid body."""
        return RequestValidationError([{"type": self.kind, "loc": ("body", *self.where), "msg": self.why}])


_TOO_DEEP = Unfit("nested_too_deep", f"lists and objects are nested more than {MAX_DEPTH} deep")
_NOT_A_NUMBER = Unfit("number_not_in_json", "the number is NaN, infinite or too large to read")
_NOT_UNICODE = "holds half of a character, such as an emoji that was cut in two"


def unfit(value: Any, depth: int = 0) -> Unfit | None:
    """The first thing in ``value`` (JSON as Python reads it) that cannot be, or None."""
    if isinstance(value, str):
        return _unfit_text(value, "the text")
    if isinstance(value, float):
        return None if math.isfinite(value) else _NOT_A_NUMBER
    if not isinstance(value, (dict, list)):
        return None
    if depth == MAX_DEPTH:
        return _TOO_DEEP
    if isinstance(value, dict):
        for key in value:
            if found := _unfit_text(key, "the name of a key"):
                return found
    for name, item in value.items() if isinstance(value, dict) else enumerate(value):
        if found := unfit(item, depth + 1):
            # Of what is too deep only the outermost name is said: the rest is what was refused.
            return replace(found, where=(name,) if found.kind == _TOO_DEEP.kind else (name, *found.where))
    return None


def _unfit_text(text: str, what: str) -> Unfit | None:
    if "\x00" in text:
        return Unfit("text_with_nul", f"{what} holds a NUL character, which cannot be stored")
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
    of the largest size can take 50 ms, in which the server's loop goes on."""
    if found := request.unreadable or unfit(request.sent):
        raise found.refusal()


class Route(APIRoute):
    """A route that gets no text and no number that cannot be (module docstring)."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if self.body_field is not None:
            last = get_parameterless_sub_dependant(depends=Depends(_refuse_unfit_body), path=self.path_format)
            self.dependant.dependencies.append(last)

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handle = super().get_route_handler()

        async def handler(request: Request) -> Response:
            return await handle(_Request(_without_nul(request.scope), request.receive))

        return handler


def _without_nul(scope: Scope) -> Scope:
    path = {
        name: value.replace("\x00", _IN_NO_ID) if isinstance(value, str) else value
        for name, value in scope["path_params"].items()
    }
    query = scope["query_string"].replace(b"%00", quote(_IN_NO_ID).encode())
    return {**scope, "path_params": path, "query_string": query}


async def refused(_request: Request, exc: Exception) -> JSONResponse:
    """The answer to an invalid request: 422, where it is wrong and why, without what was sent (FastAPI's own
    handler puts that in, and fails where JSON cannot carry it)."""
    errors = cast(RequestValidationError, exc).errors()
    said = [{"type": e["type"], "loc": e["loc"], "msg": e["msg"]} for e in errors]
    return JSONResponse({"detail": said}, status_code=422)
