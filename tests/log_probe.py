"""``python -m app <command>`` as users run it, plus code that fails on purpose (ISS-0068).

``python -m tests.log_probe serve`` adds the routes below to the app that ``app.api.create_app`` builds,
``python -m tests.log_probe worker`` puts ``ProbeIntake`` in the agent registry, and both then run the
``app`` package as ``__main__`` with the same arguments: the command line, the server and its log
configuration are the product's own. A test needs an error nobody expects, and every known way to one
(ISS-0067, ISS-0070) will be closed; these stay.

It relies on two names only: ``app.api.create_app``, which the server calls to build the app in its own
process, and ``app.agents.AGENTS``, where the worker looks its agents up. If either moves, the probes are
gone and tests/canaries/test_server_log.py says so (404 for a route, a task that does not fail).

What an error quotes arrives with the request or the task and is never written in this file: a traceback
prints source lines too. Every error has a class of its own, so that its line can be found in a log.
"""

from __future__ import annotations

import logging
import runpy
import sys
import warnings
from collections.abc import Callable
from typing import Annotated, ClassVar

from fastapi import Body, FastAPI

from app import api
from app.agents import AGENTS, Agent, AgentContext, AgentInfo
from app.agents.base import Access
from app.schemas import AgentResult
from app.task_types import Payload


class QuotedInMessage(Exception): ...


class QuotedInCause(Exception): ...


class RaisedFromCause(Exception): ...


class QuotedInGroup(Exception): ...


class QuotedAsData(Exception): ...


class HeldInLocals(Exception): ...


class QuotedByAgent(Exception): ...


def in_message(text: str) -> None:
    raise QuotedInMessage(f"could not read {text}")


def in_cause(text: str) -> None:
    try:
        raise QuotedInCause(f"could not read {text}")
    except QuotedInCause as exc:
        raise RaisedFromCause("the client's form was not prepared") from exc


def in_group_note(text: str) -> None:
    error = QuotedInGroup("one of the forms could not be read")
    error.add_note(f"it holds {text}")
    raise ExceptionGroup("the client's forms were not prepared", [error])


def in_quoted_data(text: str) -> None:
    raise QuotedAsData(f"unexpected value: { ({'note': text})!r}")


def in_locals(text: str) -> None:
    held = {"note": text}
    raise HeldInLocals(f"a note of {len(held)} field was not stored")


def in_warning(text: str) -> None:
    warnings.warn(f"unexpected value {text}", UserWarning, stacklevel=1)


def in_library_line(text: str) -> None:
    logging.getLogger("somelibrary.parser").warning("skipped a line it could not parse: %s", text)


PROBES: tuple[Callable[[str], None], ...] = (
    in_message,
    in_cause,
    in_group_note,
    in_quoted_data,
    in_locals,
    in_warning,
    in_library_line,
)


class ProbeIntake(Agent):
    """Intake for the worker: fails on every document, quoting its file name."""

    info: ClassVar[AgentInfo] = AgentInfo(
        name="intake",
        title="Intake (log probe)",
        job="Raises an error that quotes the file name.",
        access=Access.MAILBOX_OR_UPLOAD,
        pricing="n/a",
        consumes=("document.received",),
    )

    def handle(self, ctx: AgentContext, payload: Payload) -> AgentResult:
        raise QuotedByAgent(f"could not read {payload.model_dump()['filename']}")


def _add_routes(app: FastAPI) -> FastAPI:
    def route(probe: Callable[[str], None]) -> Callable[[str], None]:
        def endpoint(text: Annotated[str, Body(embed=True)]) -> None:
            probe(text)

        return endpoint

    for probe in PROBES:
        app.post(f"/probe/{probe.__name__}")(route(probe))
    return app


def main() -> None:
    create_app = api.create_app
    api.create_app = lambda *args, **kwargs: _add_routes(create_app(*args, **kwargs))
    AGENTS["intake"] = ProbeIntake()
    sys.argv[0] = "app"
    runpy.run_module("app", run_name="__main__", alter_sys=True)


if __name__ == "__main__":
    main()
