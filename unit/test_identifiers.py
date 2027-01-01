from __future__ import annotations

import pytest

from app.identifiers import (
    abn_is_valid,
    acn_is_valid,
    gstin_check_char,
    gstin_is_valid,
    normalize_abn,
    normalize_gstin,
)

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


def test_a_gstin_does_not_begin_with_00() -> None:
    """No State has that code (ISS-0083). Fifteen zeros, which some programs write for no GSTIN, have the right check
    character all the same."""
    numbers = {code: f"{code}ZZZCH2101A1Z" for code in ("00", "01", "07", "10", "29")}
    valid = [code for code, body in numbers.items() if gstin_is_valid(body + gstin_check_char(body))]
    assert valid == ["01", "07", "10", "29"]
    assert gstin_check_char("0" * 14) == "0" and not gstin_is_valid("0" * 15)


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


@pytest.mark.parametrize(
    ("nine", "fit"),
    [("900000022", [0, 89]), ("900000031", [2, 91]), ("900000011", [36]), ("900000026", [13])],
)
def test_an_abn_does_not_begin_with_zero(nine: str, fit: list[int]) -> None:
    """Nor does it have to: of the pairs of check digits that fit ``nine`` by the sum, one is always 10 to 99. One in nine
    numbers has another with a 0 in front (ISS-0083)."""
    weights = (10, 1, 3, 5, 7, 9, 11, 13, 15, 17, 19)
    sums = [sum(w * int(d) for w, d in zip(weights, f"{pair:02}{nine}", strict=True)) for pair in range(100)]
    assert [pair for pair in range(100) if sums[pair] % 89 == 10] == fit  # one less in the first place
    assert [pair for pair in range(100) if abn_is_valid(f" {pair:02} {nine}")] == fit[-1:]


@pytest.mark.parametrize("acn", ["876543001", "876 543 190", "000000019", "900000008"])
def test_valid_acns(acn: str) -> None:
    """The weighted sum of 000000019 is 1, so its ninth digit is 9; that of 876543190 is 210, so it is 0."""
    assert acn_is_valid(acn)
    wrong = [acn[:-1] + digit for digit in "0123456789" if digit != acn[-1]]
    assert not any(acn_is_valid(other) for other in wrong)


@pytest.mark.parametrize("acn", ["87654300", "8765430010", "87654300A", "876-543-001", ""])
def test_invalid_acns(acn: str) -> None:
    assert not acn_is_valid(acn)
