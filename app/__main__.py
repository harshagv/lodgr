"""Command line: python -m app {serve,worker,dev,check-config,seed,bootstrap-partner}."""

from __future__ import annotations

import argparse
import json
import logging
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from queue import SimpleQueue
from types import FrameType
from typing import TYPE_CHECKING

from app.config import ROOT, ConfigError, Mode, Settings, check, load_settings
from app.documents import MAX_DOCUMENT_BYTES, DocumentKeyError, DocumentStore
from app.identity import MembershipBody
from app.masking import install_log_masking

if TYPE_CHECKING:
    from app.orchestrator import Orchestrator

log = logging.getLogger("lodgr")

# How long a start or a worker that is asked to stop waits for a database that does not answer: less than the
# 10 s that Docker and ``make dev`` give it, and long enough for one that does.
STOP_GRACE_SECONDS = 2.0


def _check_config() -> int:
    try:
        settings = load_settings()
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 1
    problems = check(settings)
    print(f"mode: {settings.mode.value}")
    print(f"database: {settings.database_url.split('@')[-1]}")  # never print credentials
    print(f"listen: {settings.host}:{settings.port}")
    print(f"model provider: {settings.model_provider}")
    print(f"health check budget: {settings.health_check_budget_seconds:g}s")
    print(
        f"database pool: {settings.db_pool_size} connections, checkout timeout"
        f" {settings.db_pool_timeout_seconds:g}s"
    )
    print(
        f"api capacity: {settings.api_threads} worker threads, {settings.api_max_requests} requests at"
        f" once, {settings.api_max_requests_per_user} per user, wait for a turn"
        f" {settings.api_admission_wait_seconds:g}s"
    )
    print(
        f"api admission: {settings.api_max_unidentified_requests} of those for callers not yet identified"
        f" as a user, request body within {settings.api_body_timeout_seconds:g}s"
    )
    print(
        f"api request body: at most {settings.api_max_body_bytes} bytes, except a document upload"
        f" ({MAX_DOCUMENT_BYTES // (1024 * 1024)} MB document)"
    )
    print(f"outbound hosts: {', '.join(settings.outbound_hosts()) or '(none)'}")
    for problem in problems:
        print(f"PROBLEM: {problem}", file=sys.stderr)
    print("config ok" if not problems else f"{len(problems)} problem(s)")
    return 1 if problems else 0


def _until_stopped(work: Callable[[threading.Event], None], busy: Callable[[], bool] = lambda: False) -> bool:
    """Do ``work`` until it ends, or until SIGTERM or Ctrl-C: then tell it to stop, let it finish what it has in its
    hands (``busy``), and return True. With nothing in its hands there is nothing to wait for.

    The work has a thread of its own because Python runs signal handlers in the main thread, between two of its
    steps, and one call to a database that is away can last half a minute (a locked SQLite file) or more (a host
    that does not answer). Without a handler, the first process of a container gets no SIGTERM at all (ISS-0099)."""
    news: SimpleQueue[None] = SimpleQueue()  # a signal, or the work has ended; put() is safe in a handler
    signals: list[int] = []
    failed: list[BaseException] = []
    stop = threading.Event()

    def _work() -> None:
        signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTERM, signal.SIGINT})  # for the main thread
        try:
            work(stop)
        except BaseException as exc:  # noqa: BLE001 - raised again below, in the main thread
            failed.append(exc)
        news.put(None)

    def _signalled(number: int, _frame: FrameType | None) -> None:
        signals.append(number)
        news.put(None)

    handlers = {number: signal.signal(number, _signalled) for number in (signal.SIGTERM, signal.SIGINT)}
    thread = threading.Thread(target=_work, name="work", daemon=True)
    thread.start()
    news.get()
    stop.set()
    thread.join(STOP_GRACE_SECONDS)
    if busy():
        thread.join()
    for number, handler in handlers.items():
        signal.signal(number, handler)
    if failed:
        raise failed[0]
    if thread.is_alive():
        log.warning("stopped while it waited for the database, with no work in its hands")
    return bool(signals)


def _set_up_tables(settings: Settings) -> None:
    """``create_app`` does this too and then finds nothing left to do. But uvicorn only notes a signal until it has the
    app, and a database that is in use can keep that waiting without end (ISS-0099).

    A start that ``create_app`` refuses is left to it, and the database untouched."""
    from app.db import init_db, make_engine

    if check(settings):
        return
    try:
        DocumentStore.open(settings)
    except DocumentKeyError:
        return
    engine = make_engine(settings.database_url)
    try:
        init_db(engine)
    finally:
        engine.dispose()


def _serve(reload: bool) -> int:
    import uvicorn

    settings = load_settings()
    if _until_stopped(lambda _stop: _set_up_tables(settings)):
        return 0
    # By its name: an app built here would put the masking on the log before uvicorn sets that up (ISS-0068).
    uvicorn.run(
        "app.api:create_app",
        factory=True,
        host=settings.host,
        port=settings.port,
        reload=reload,
        reload_dirs=[str(ROOT / "app")] if reload else None,
        proxy_headers=True,
        forwarded_allow_ips="127.0.0.1",
    )
    return 0


def _work_until_stopped(orchestrator: Orchestrator) -> None:
    """Run the worker's loop until SIGTERM or Ctrl-C, then let it finish the task in its hands."""
    _until_stopped(orchestrator.run_forever, busy=lambda: orchestrator.busy)


def _worker() -> int:
    from app.db import init_db, make_engine, make_session_factory
    from app.orchestrator import Orchestrator

    settings = load_settings()
    problems = check(settings)
    if problems:
        print("\n".join(f"PROBLEM: {p}" for p in problems), file=sys.stderr)
        return 1
    engine = make_engine(
        settings.database_url, pool_size=settings.db_pool_size, pool_timeout=settings.db_pool_timeout_seconds
    )
    if _until_stopped(lambda _stop: init_db(engine)):
        return 0
    _work_until_stopped(Orchestrator(make_session_factory(engine), settings))
    return 0


def _seed() -> int:
    from app.db import init_db, make_engine, make_session_factory
    from app.seed import seed_demo

    settings = load_settings()
    if settings.mode is not Mode.DEMO:
        print("seed only runs in demo mode", file=sys.stderr)
        return 1
    engine = make_engine(settings.database_url)
    init_db(engine)
    print(f"seeded {seed_demo(make_session_factory(engine))} client(s)")
    return 0


def _bootstrap_partner(args: argparse.Namespace) -> int:
    """Create a firm's first partner and print ``{tenant_id, user_id, token_id, token}`` once on
    stdout (tests/m3_support.py item 3). The only way to create a first user: there is no HTTP route.
    Runs in any mode, like ``seed``; nothing else ever shows the token again."""
    from pydantic import TypeAdapter, ValidationError

    from app import identity
    from app.db import init_db, make_engine, make_session_factory

    try:
        settings = load_settings()
        name = TypeAdapter(identity.PersonName).validate_python(args.name)
        number = TypeAdapter(identity.MembershipNumber).validate_python(args.membership_number)
    except (ConfigError, ValidationError) as exc:
        print(f"bootstrap-partner refused: {exc}", file=sys.stderr)
        return 1
    engine = make_engine(settings.database_url)
    init_db(engine)
    try:
        with make_session_factory(engine).begin() as session:
            user, issued = identity.bootstrap_partner(
                session,
                tenant_id=args.tenant,
                name=name,
                membership_body=identity.MembershipBody(args.membership_body),
                membership_number=number,
            )
            user_id, tenant_id = user.id, user.tenant_id
    except identity.BootstrapRefused as exc:
        print(f"bootstrap-partner refused: {exc}", file=sys.stderr)
        return 1
    finally:
        engine.dispose()
    out = {"tenant_id": tenant_id, "user_id": user_id, "token_id": issued.token_id, "token": issued.token}
    print(json.dumps(out), flush=True)
    return 0


def _dev() -> int:
    """Demo mode: API on :8000, simulators on :8100, one worker. Ctrl-C stops everything."""
    settings = load_settings()
    if settings.mode is not Mode.DEMO:
        print("make dev runs in demo mode only (unset LODGR_MODE or set it to demo)", file=sys.stderr)
        return 1
    if _check_config() != 0:
        return 1

    def _sigterm(_sig: int, _frame: FrameType | None) -> None:
        raise KeyboardInterrupt  # same clean shutdown as Ctrl-C

    signal.signal(signal.SIGTERM, _sigterm)
    py = sys.executable
    sim_cmd = [py, "-m", "uvicorn", "sim.server:app", "--host", "127.0.0.1", "--port", "8100"]
    procs = [
        subprocess.Popen([*sim_cmd, "--log-level", "warning"], cwd=ROOT),  # noqa: S603
        subprocess.Popen([py, "-m", "app", "serve"], cwd=ROOT),  # noqa: S603
    ]
    time.sleep(1.5)  # let the API create tables before the worker starts polling
    procs.append(subprocess.Popen([py, "-m", "app", "worker"], cwd=ROOT))  # noqa: S603
    print(
        f"\nLodgr demo: http://{settings.host}:{settings.port}/api/docs"
        "   simulators: http://127.0.0.1:8100/docs   (Ctrl-C to stop)\n",
        flush=True,
    )
    try:
        while all(p.poll() is None for p in procs):
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        for p in procs:
            if p.poll() is None:
                p.terminate()
        for p in procs:
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()
    failed = [p.args for p in procs if p.returncode not in (0, -signal.SIGTERM, -signal.SIGINT)]
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    install_log_masking()
    parser = argparse.ArgumentParser(prog="python -m app", description="Lodgr")
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve", help="run the API")
    serve.add_argument("--reload", action="store_true")
    sub.add_parser("worker", help="run the orchestrator worker loop")
    sub.add_parser("dev", help="demo mode: API + simulators + worker")
    sub.add_parser("check-config", help="validate settings without starting")
    sub.add_parser("seed", help="seed the demo firm and clients")
    boot = sub.add_parser(
        "bootstrap-partner", help="create a firm's first partner and print their token once"
    )
    boot.add_argument("--tenant", required=True, help="the firm id")
    boot.add_argument("--name", required=True)
    boot.add_argument("--membership-body", required=True, choices=[b.value for b in MembershipBody])
    boot.add_argument("--membership-number", required=True)
    args = parser.parse_args(argv)
    match args.command:
        case "serve":
            return _serve(args.reload)
        case "worker":
            return _worker()
        case "dev":
            return _dev()
        case "seed":
            return _seed()
        case "bootstrap-partner":
            return _bootstrap_partner(args)
        case _:
            return _check_config()


if __name__ == "__main__":
    raise SystemExit(main())
