"""Masking of what the server and the worker write (ISS-0068): what tests/canaries/test_server_log.py,
which runs both, does not show. All identifiers are synthetic."""

from __future__ import annotations

import io
import logging
import logging.config
import os
import random
import subprocess
import sys
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from uvicorn.config import LOGGING_CONFIG

from app import masking
from app.config import ROOT
from app.db import make_engine
from app.masking import install_log_masking, is_aadhaar, is_tfn, mask_text

PAN = "ZZZPA2001Q"
AADHAAR = "2345 6789 0130"
TFN = "876 543 202"
TOKEN = "lodgr_" + "a" * 40 + "123"


# -- which numbers, however written ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "masked"),
    [
        ("zzzpa2001q or ZzzPa2001Q", "••••••001q or ••••••001Q"),
        ("form16_ZZZPA2001Q_v2.pdf", "form16_••••••001Q_v2.pdf"),
        ("tfn_876543202.csv", "tfn_••••••202.csv"),
        # quoted data: the letter before the number belongs to the escape
        (
            repr(f"PAN\n{PAN}\t{AADHAAR}\xa0{TFN}\u2028{PAN}"),
            r"'PAN\n••••••001Q\t••••••••0130\xa0••••••202\u2028••••••001Q'",
        ),
        (repr(repr("PAN\n" + PAN)), repr(repr("PAN\n••••••001Q"))),
        (r"{'note': 'bank\nA/c No. 001234567801'}", r"{'note': 'bank\nA/c No. ••••••••7801'}"),
        # percent-encoded: the rest of the address stays as it came, also where it is not UTF-8 or no encoding
        ("/a%0Ab%20%5a%5AzPA2001Q/%zz%ff%c3%A9%?x=1+2", "/a%0Ab%20••••••001Q/%zz%ff%c3%A9%?x=1+2"),
        ("/a?q=2345%206789%200130&r=%3A876543202", "/a?q=••••••••0130&r=%3A••••••202"),
        ("/a?q=876+543+202&r=1+2", "/a?q=••••••202&r=1+2"),
        ("/a?q=PAN%253A%255AZZPA2001Q%2520x", "/a?q=PAN%253A••••••001Q%2520x"),
        ("/a?q=A%2Fc%20No.%20001234567801%0A", "/a?q=A%2Fc%20No.%20••••••••7801%0A"),
        (f"/a?t={TOKEN.replace('_', '%5F')}&x", "/a?t=lodgr_[token]&x"),
        ("Form%2016%20ZZZPA2001Q.pdf", "Form%2016%20••••••001Q.pdf"),
        # a "%" that is a sign, typed as it is or encoded
        ("no match for %876543202%", "no match for %••••••202%"),
        ("/a?q=%25876543202%25", "/a?q=%25••••••202%25"),
        ("/a?q=876543202%41&r=%41ZZZPA2001Q", "/a?q=••••••202%41&r=%41••••••001Q"),
        # after digits that would make up a number with its first ones, and after a bullet
        ("404 876 543 202", "404 ••••••202"),
        ("2026 2345 6789 0130", "2026 ••••••••0130"),
        (f"•{PAN}•{TFN} ••••••{PAN}", "•••••••001Q•••••••202 ••••••••••••001Q"),
        ("••••••876543202, ••••••876 543 202", "••••••••••••202, ••••••••••••202"),
        ("•••••• 2345 6789 0130, ••••••2345 6789 0130", "•••••• ••••••••0130, ••••••••••••••0130"),
        # digits that two TFNs share (ISS-0077): 100 006 876 and 876 543 202, then 100 006 876 and 006 876 543
        ("100 006 876 543 202", "••••••••••••202"),
        ("100 006 876 543 203", "•••••••••543 203"),
        ("A/c No. 1234 5678 9012 3456 78901234 5", "A/c No. " + "•" * 24 + " 5"),
        ("?876 543 202+876+543+202", "?•••••••••••••••202"),  # 543 202 876 is one too
        (f"{TOKEN}_old.txt", "lodgr_[token].txt"),
    ],
)
def test_a_number_is_masked_however_it_is_written(raw: str, masked: str) -> None:
    assert mask_text(raw) == masked
    assert mask_text(masked) == masked


def test_nothing_that_stands_beside_a_number_hides_it() -> None:
    """No character is a sign of the masker's own: U+E000 (in icon fonts and text copied from a PDF) was."""
    rand = random.Random(68)  # noqa: S311 - a sample, the same each time
    odd = ["\ue000", "\0", "•", "••••••", "\xa0", "\u200b", "é", "%", "_", "\ufffd"]
    numbers = [
        (PAN, "••••••001Q"),
        (PAN.lower(), "••••••001q"),
        ("%5AZZPA2001Q", "••••••001Q"),
        (TFN, "••••••202"),
        ("876543202", "••••••202"),
        ("876%20543%2520202", "••••••202"),
        (AADHAAR, "••••••••0130"),
        ("%32345%2D6789%2D0130", "••••••••0130"),
        ("A/c No. 001234567801", "A/c No. ••••••••7801"),
    ]
    for _ in range(5000):
        before, after = ("".join(rand.choices(odd, k=rand.randrange(4))) for _ in range(2))
        number, masked = rand.choice(numbers)
        address = rand.choice(["", "/a?q="])
        if before.endswith("%") and number[:2].isdigit() and (address or "%" in number):
            continue  # in an address, or beside encoded text, "%87" is read as an encoding
        assert mask_text(address + before + number + after) == address + before + masked + after


@pytest.mark.parametrize(
    "raw",
    [
        "/api/returns/f876543229c04e6c9d3f1a2b3c4d5e6f?after=0d2c876543202abcde1234f000000000",
        "task_f876543229c04e6c9d3f1a2b3c4d5e6f_v2",
        "gstr2b_29ZZZCK0001A1ZQ_092026.json",
        "/a?q=GSTIN%3A29ZZZCK0001A1ZQ%20092026",
        "tax 1,87,65,43,202.00 or 876,543,202.00 on 2026-12-23 16:53:28,578",
        "sum: 876+543+202",
        "/a?q=ravi%209876543212",  # %20 and a phone number: twelve digits, a valid Aadhaar
        "/a?q=INV%201234508",  # %20 and an invoice number: nine digits, a valid TFN
        "/a%0Ab%zz/%ff?x=%&y=1+2%2B3",
    ],
)
def test_what_is_no_identifier_stays_as_it_came(raw: str) -> None:
    assert is_aadhaar("209876543212") and is_tfn("201234508") and is_tfn("876543202")
    assert mask_text(raw) == raw


def test_an_abn_stays_readable_also_when_its_last_nine_digits_would_pass_for_a_tfn() -> None:
    assert is_tfn("004 085 004")
    assert mask_text("ABN 20 004 085 004, 20004085004") == "ABN 20 004 085 004, 20004085004"
    assert mask_text("/a?abn=20+004+085+004") == "/a?abn=20+004+085+004"
    assert mask_text(f"level 12 {TFN}") == "level 12 ••••••202"  # two digits before a TFN are no ABN


def test_ids_are_left_alone_and_masking_twice_changes_nothing() -> None:
    rand = random.Random(68)  # noqa: S311 - a sample, the same each time
    pieces = [PAN, PAN.lower(), AADHAAR, TFN, TOKEN, "20 004 085 004", "account ", "A/c No. ", "12345678"]
    pieces += [
        "876+543+202",
        "100 006 ",
        "••••••",
        "\ue000",
        *"•_ -+?/%\nn7",
        "%20",
        "%2520",
        "%5A",
        "%zz",
        r"\n",
        r"\xa0",
    ]
    for _ in range(5000):
        hex_id = uuid.UUID(int=rand.getrandbits(128)).hex
        ids = f"/api/tasks/{hex_id}?x=%20{hex_id} _{hex_id}"
        assert mask_text(ids) == ids
        once = mask_text("".join(rand.choices(pieces, k=rand.randrange(1, 9))))
        assert mask_text(once) == once


def test_no_address_takes_long_to_mask() -> None:
    """Anyone who reaches the port chooses the address; uvicorn accepts 65535 bytes of it. A pattern
    whose work grows with the square of the length, as one did, takes some fifteen seconds for that."""
    for bad in (
        "+",
        "account+",
        "%20",
        "%25",
        "%",
        "25",
        "123+",
        "1234%20",
        "a/c%20",
        "lodgr_",
        r"\n",
        "ZZZPA",
    ):
        for address in ("/?account" + bad * (65000 // len(bad)), "/%" + bad * (65000 // len(bad)) + "z"):
            start = time.perf_counter()
            mask_text(address)
            assert time.perf_counter() - start < 2, f"{address[:20]}..."


# -- a record and its line -------------------------------------------------------------------------


log = logging.getLogger("lodgr.unit")


@contextmanager
def writing(stream: io.TextIOBase | None = None) -> Iterator[Callable[[], str]]:
    """What a handler of ``log`` has written: it stands for any handler of the process. (Set up inside the
    test: before it, pytest would add handlers of its own to a logger that does not propagate.)"""
    handler = logging.StreamHandler(stream or io.StringIO())
    handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    log.addHandler(handler)
    log.propagate = False
    install_log_masking()
    try:
        yield lambda: str(handler.stream.getvalue())
    finally:
        log.removeHandler(handler)
        log.propagate = True


def test_the_lines_of_the_server_keep_their_form(monkeypatch: pytest.MonkeyPatch) -> None:
    """With uvicorn's own configuration, which has handlers that no other logger's records reach."""
    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)
    loggers = [logging.getLogger(name) for name in ("uvicorn", "uvicorn.error", "uvicorn.access")]
    before = [(logger, logger.handlers[:], logger.propagate, logger.level) for logger in loggers]
    logging.config.dictConfig(LOGGING_CONFIG)
    install_log_masking()
    try:
        line = '%s - "%s %s HTTP/%s" %d'
        for caller, path in (("127.0.0.1:5000", "/healthz?a=%zz"), (f"{PAN}:0", f"/a?q=x%20{PAN}&b=1")):
            logging.getLogger("uvicorn.access").info(line, caller, "GET", path, "1.1", 404)
        logging.getLogger("uvicorn.error").info('%s - "WebSocket %s" [accepted]', "127.0.0.1:5000", f"/{PAN}")
    finally:
        for logger, handlers, propagate, level in before:
            logger.handlers, logger.propagate, logger.level = handlers, propagate, level
    assert out.getvalue().splitlines() == [
        'INFO:     127.0.0.1:5000 - "GET /healthz?a=%zz HTTP/1.1" 404 Not Found',
        'INFO:     ••••••001Q:0 - "GET /a?q=x%20••••••001Q&b=1 HTTP/1.1" 404 Not Found',
    ]
    assert err.getvalue() == 'INFO:     127.0.0.1:5000 - "WebSocket /••••••001Q" [accepted]\n'


def test_installing_again_changes_nothing() -> None:
    with writing() as said:
        (handler,) = log.handlers
        root = logging.getLogger().handlers
        before = handler.formatter, handler.handleError, sys.excepthook, len(root)
        install_log_masking()
        assert (handler.formatter, handler.handleError, sys.excepthook, len(root)) == before
        log.warning("once")
        assert said() == "WARNING once\n"


def test_what_a_program_put_in_place_of_pythons_own_stays(monkeypatch: pytest.MonkeyPatch) -> None:
    hooks = [(sys, "excepthook"), (sys, "unraisablehook")]
    for module, name in hooks:
        monkeypatch.setattr(module, name, print)
    install_log_masking()
    assert [getattr(module, name) for module, name in hooks] == [print, print]


class _Unprintable:
    def __str__(self) -> str:
        raise RuntimeError(f"no text for {PAN}")


class _UnprintableError(Exception):
    def __str__(self) -> str:
        raise RuntimeError(f"no text for {PAN}")


@pytest.mark.parametrize(
    ("args", "options", "expected"),
    [
        (("%s and %r", PAN, [PAN]), {}, "WARNING ••••••001Q and ['••••••001Q']"),
        (("%(who)s", {"who": PAN}), {}, "WARNING ••••••001Q"),
        ((ValueError(PAN),), {}, "WARNING ••••••001Q"),
        (("account number %d", 1234567801), {}, "WARNING account number ••••••7801"),  # word and number apart
        ((f"100% of {PAN}",), {}, "WARNING 100% of ••••••001Q"),
        (("%s", PAN), {"stack_info": True}, "WARNING ••••••001Q\nStack (most recent call last):"),
        ((PAN,), {"exc_info": True}, "WARNING ••••••001Q\nTraceback (most recent call last):"),
        (("x",), {"exc_info": _UnprintableError(PAN)}, "_UnprintableError: <exception str() failed>"),
        # what cannot be formatted: a line on stderr that says so, where, and about which error
        ((f"100% of {PAN}", PAN), {"exc_info": True}, "TypeError while it was made, logged at"),
        (("%s %s", PAN), {}, "TypeError while it was made, logged at"),
        (("%s", _Unprintable()), {"exc_info": True}, "RuntimeError while it was made, logged at"),
    ],
)
def test_odd_records_are_logged_masked(
    capsys: pytest.CaptureFixture[str], args: tuple[object, ...], options: dict[str, object], expected: str
) -> None:
    with writing() as said:
        try:
            raise KeyError(PAN)
        except KeyError:
            log.warning(*args, **options)  # type: ignore[arg-type]
        output = said() + capsys.readouterr().err
    assert expected in output
    assert PAN not in output and "Logging error" not in output


@pytest.mark.parametrize("exc_info", [True, (KeyError,), (KeyError, KeyError(PAN), "no traceback")])
def test_a_record_made_by_hand_never_makes_logging_fail(
    capsys: pytest.CaptureFixture[str], exc_info: object
) -> None:
    with writing() as said:
        log.handle(
            logging.makeLogRecord(
                {"name": "x", "levelno": 40, "levelname": "ERROR", "msg": PAN, "exc_info": exc_info}
            )
        )
        output = said() + capsys.readouterr().err
    assert output.startswith("ERROR x log line withheld: ") and output.count("\n") == 1
    assert PAN not in output


def test_if_masking_fails_the_text_does_not_come_out(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(_: str) -> str:
        raise ZeroDivisionError

    with writing() as said:
        monkeypatch.setattr(masking, "mask_text", broken)
        try:
            raise KeyError(PAN)
        except KeyError:
            log.exception("could not read %s", PAN)
        assert said() == ""
    error = capsys.readouterr().err
    assert error.startswith("ERROR lodgr.unit log line withheld: ZeroDivisionError while it was made")
    assert "about KeyError raised at" in error and error.count("\n") == 1 and PAN not in error


def test_a_line_that_cannot_be_written_goes_to_stderr(capsys: pytest.CaptureFixture[str]) -> None:
    """A stream that has no "•" for the mask, as stdout under some locales."""
    with writing(io.TextIOWrapper(io.BytesIO(), encoding="ascii")):
        log.warning("could not read %s", PAN)
    assert capsys.readouterr().err == "WARNING could not read ••••••001Q\n"


def test_a_handler_with_an_error_handling_of_its_own_keeps_it(caplog: pytest.LogCaptureFixture) -> None:
    install_log_masking()
    with pytest.raises(TypeError):  # pytest's own: a bad log call fails the test that makes it
        logging.getLogger("lodgr.other").warning("%s %s", 1)
    assert caplog.records


# -- what Python would print by itself -------------------------------------------------------------

_FAILS = """
import asyncio, gc, os, sys, threading, warnings
from app.masking import install_log_masking

install_log_masking()
pan = os.environ["PAN"]

def fail(kind):
    raise kind(f"could not read {pan}")

class Dropped:
    def __del__(self):
        fail(LookupError)

async def loop():
    task = asyncio.create_task(asyncio.to_thread(fail, BufferError))
    await asyncio.wait([task])

warnings.warn(f"odd value {pan}")
for target in (lambda: fail(ArithmeticError), sys.exit):
    thread = threading.Thread(target=target, name=f"reader of {pan}")
    thread.start()
    thread.join()
Dropped()
asyncio.run(loop())
gc.collect()
try:
    fail(KeyError)
except KeyError:
    fail(EOFError)
"""


def test_errors_nothing_caught_are_logged_masked() -> None:
    """In a thread, in ``__del__``, in a task nobody awaits, and at the end of the process."""
    done = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [sys.executable, "-c", _FAILS],
        cwd=ROOT,
        env=os.environ | {"PAN": PAN},
        capture_output=True,
        text=True,
    )
    assert done.returncode == 1 and done.stdout == ""
    kinds = ["UserWarning", "ArithmeticError", "LookupError", "BufferError", "KeyError", "EOFError"]
    assert [k for k in kinds if f"{k}: could not read ••••••001Q" not in done.stderr] == [
        "UserWarning",
        "KeyError",
    ]
    assert "UserWarning: odd value ••••••001Q" in done.stderr
    assert "KeyError: 'could not read ••••••001Q'" in done.stderr
    assert done.stderr.count(" ERROR ") == 3 and done.stderr.count(" CRITICAL ") == 1  # none for sys.exit
    assert PAN not in done.stderr


# -- databases -------------------------------------------------------------------------------------


def _log_of_a_refused_row(url: str) -> str:
    """The log of a real error: a second row with the same PAN."""
    engine = make_engine(url)
    row = {"pan": PAN, "name": "Asha Synthetic"}
    try:
        with writing() as said, engine.connect() as conn:
            conn.execute(text("CREATE TEMPORARY TABLE people (pan TEXT UNIQUE, name TEXT)"))
            conn.execute(text("INSERT INTO people VALUES (:pan, :name)"), row)
            try:
                conn.execute(text("INSERT INTO people VALUES (:pan, :name)"), row)
            except IntegrityError:
                log.exception("not stored")
            output = said()
    finally:
        engine.dispose()
    assert "IntegrityError" in output and "INSERT INTO people" in output
    return output


def test_the_values_of_a_statement_stay_out_of_the_log() -> None:
    output = _log_of_a_refused_row("sqlite://")
    assert "001Q" not in output and "Asha" not in output


@pytest.mark.postgres
def test_the_detail_postgresql_adds_is_masked(pg_url: str) -> None:
    """It repeats the value whatever ``hide_parameters`` says."""
    output = _log_of_a_refused_row(pg_url)
    assert "Key (pan)=(••••••001Q) already exists" in output
    assert PAN not in output and "Asha" not in output
