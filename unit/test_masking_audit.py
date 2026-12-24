from __future__ import annotations

import logging

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DatabaseError
from sqlalchemy.orm import Session, sessionmaker

from app import audit, masking
from app.masking import install_log_masking, is_aadhaar, is_tfn, mask_data, mask_text, verhoeff_valid

PAN = "ZZZPK1234Z"
AADHAAR = "4991 2345 6783"  # synthetic, valid Verhoeff check digit
TFN = "123 456 782"  # the ATO's published example format, valid check digit


def test_check_digit_algorithms() -> None:
    assert verhoeff_valid("2363")  # textbook example: 236 -> check digit 3
    assert not verhoeff_valid("2364")
    assert is_aadhaar(AADHAAR) and not is_aadhaar("4991 2345 6784")
    assert not is_aadhaar("0991 2345 6783")  # Aadhaar never starts with 0 or 1
    assert is_tfn(TFN) and not is_tfn("123 456 789")


def test_verhoeff_tables_follow_from_their_definition() -> None:
    """ISS-0080: two swapped digits in the last row hid one Aadhaar number in five from the masker. ``_D`` is the
    dihedral group of order ten; each row of ``_P`` is the permutation of row 1 taken once more, and the eighth
    time gives row 0 again."""
    group = [
        [(a % 5 + (b if a < 5 else -b)) % 5 + (5 if (a < 5) != (b < 5) else 0) for b in range(10)]
        for a in range(10)
    ]
    assert group == masking._D
    rows = [list(range(10))]
    for _ in range(8):
        rows.append([masking._P[1][digit] for digit in rows[-1]])
    assert rows[:8] == masking._P
    assert rows[8] == rows[0]
    assert masking._P[1] == [1, 5, 7, 6, 2, 8, 3, 0, 9, 4]


@pytest.mark.parametrize(
    ("raw", "secret"),
    [
        (f"PAN {PAN} on Form 16", PAN),
        (f"Aadhaar {AADHAAR}", AADHAAR.replace(" ", "")),
        (f"TFN: {TFN}", TFN.replace(" ", "")),
        ("HDFC A/c No: 50100123456789", "50100123456789"),
        ("BSB 062-000 account number 1234 5678", "12345678"),
    ],
)
def test_identifiers_are_masked(raw: str, secret: str) -> None:
    masked = mask_text(raw)
    assert secret not in masked.replace(" ", "").replace("-", "")
    assert masked != raw


def test_ordinary_figures_survive() -> None:
    text_ = "GSTR-3B for 2026-09: tax 18,240.00 on invoice 123456789; GSTIN 29ZZZCK0001A1ZQ"
    assert mask_text(text_) == text_


def test_mask_data_recurses() -> None:
    masked = mask_data({"a": [PAN, {"b": (TFN,)}], "n": 5})
    assert PAN not in str(masked) and "456 782" not in str(masked) and masked["n"] == 5


def test_logging_filter_masks_args_and_exceptions(caplog: pytest.LogCaptureFixture) -> None:
    logger = logging.getLogger("lodgr.test.masking")
    install_log_masking()
    try:
        raise ValueError(f"bad TFN {TFN}")
    except ValueError:
        logger.exception("client %s failed", PAN)
    assert PAN not in caplog.text
    assert "456 782" not in caplog.text


def test_chain_verifies_and_masks(factory: sessionmaker[Session]) -> None:
    with factory.begin() as s:
        audit.append(s, tenant_id="firm-a", actor="test", action="x", subject="s1", data={"pan": PAN})
        audit.append(s, tenant_id="firm-a", actor="test", action="y", subject="s2")
    with factory() as s:
        report = audit.verify(s)
        assert report.ok and report.events >= 2
        assert PAN not in str(s.execute(text("SELECT data FROM audit_events")).all())


def test_the_chain_verifies_with_entries_an_earlier_masker_wrote(
    factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    """What is stored is never masked again, so an entry keeps the hash it was written with (ISS-0068)."""
    left_readable = {"filename": f"form16_{PAN.lower()}.pdf"}
    with factory.begin() as s, monkeypatch.context() as earlier:
        earlier.setattr(audit, "mask_data", lambda data: data)
        audit.append(s, tenant_id="firm-a", actor="test", action="x", subject="s1", data=left_readable)
    with factory.begin() as s:
        audit.append(s, tenant_id="firm-a", actor="test", action="x", subject="s2", data=left_readable)
    with factory() as s:
        assert audit.verify(s).ok
        stored = s.scalars(text("SELECT data FROM audit_events ORDER BY seq")).all()
    assert PAN.lower() in stored[-2] and PAN.lower() not in stored[-1]


def test_audit_rows_cannot_be_updated_or_deleted(factory: sessionmaker[Session]) -> None:
    with factory.begin() as s:
        audit.append(s, tenant_id="firm-a", actor="test", action="x", subject="s1")
    for stmt in ("UPDATE audit_events SET actor = 'forged'", "DELETE FROM audit_events"):
        with pytest.raises(DatabaseError, match="append-only"), factory.begin() as s:
            s.execute(text(stmt))


@pytest.mark.parametrize(
    ("tamper", "reason"),
    [
        ("UPDATE audit_events SET actor = 'forged' WHERE seq = 1", "content"),
        ("UPDATE audit_events SET prev_hash = '" + "f" * 64 + "' WHERE seq = 2", "prev_hash"),
    ],
)
def test_tampering_is_detected(factory: sessionmaker[Session], tamper: str, reason: str) -> None:
    with factory.begin() as s:
        for i in range(3):
            audit.append(s, tenant_id="firm-a", actor="test", action=f"a{i}", subject="s")
    with factory.begin() as s:  # an attacker with raw DB access drops the guard first
        s.execute(text("DROP TRIGGER audit_events_no_update"))
        s.execute(text(tamper))
    with factory() as s:
        report = audit.verify(s)
    assert not report.ok and report.reason and reason in report.reason
