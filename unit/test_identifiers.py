from __future__ import annotations

import pytest

from app.identifiers import abn_is_valid, gstin_check_char, gstin_is_valid, normalize_abn, normalize_gstin

# Synthetic identifiers only (ZZZ PAN prefix, 9000000xx ABN tail).


def test_gstin_check_char() -> None:
    assert gstin_check_char("29ZZZCH2101A1Z") == "O"
    assert gstin_check_char("07ZZZFH2102B1Z") == "L"
    assert gstin_check_char("27ZZZCH2104D1Z") == "J"


@pytest.mark.parametrize(
    "gstin", ["29ZZZCH2101A1ZO", "33ZZZCH2105E1ZN", "29zzzch2101a1zo", " 29ZZZCH2101A1ZO "]
)
def test_valid_gstins(gstin: str) -> None:
    assert gstin_is_valid(gstin)


@pytest.mark.parametrize(
    "gstin",
    [
        "27ZZZCH2104D1ZX",  # wrong check character
        "29ZZZCH2101A1Z",  # too short
        "29ZZZCH2101A1ZOO",  # too long
        "NOT-A-GSTIN",
        "2AZZZCH2101A1ZO",  # state code not numeric
        "29ZZZCH-101A1ZO",
        "",
    ],
)
def test_invalid_gstins(gstin: str) -> None:
    assert not gstin_is_valid(gstin)


def test_every_wrong_check_char_is_rejected() -> None:
    body = "29ZZZCH2101A1Z"
    wrong = [c for c in "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ" if c != gstin_check_char(body)]
    assert len(wrong) == 35
    assert not any(gstin_is_valid(body + c) for c in wrong)


def test_normalizers() -> None:
    assert normalize_gstin(" 29zzzch2101a1zo") == "29ZZZCH2101A1ZO"
    assert normalize_abn("89 900 000 022") == "89900000022"


@pytest.mark.parametrize("abn", ["19900000021", "89 900 000 022", "70900000023", "51900000024"])
def test_valid_abns(abn: str) -> None:
    assert abn_is_valid(abn)


@pytest.mark.parametrize(
    "abn",
    [
        "51900000025",  # bad checksum
        "12 345",  # too short
        "519000000240",  # too long
        "5190000002A",
        "51-900-000-024",  # only spaces are ignored
        "",
    ],
)
def test_invalid_abns(abn: str) -> None:
    assert not abn_is_valid(abn)
