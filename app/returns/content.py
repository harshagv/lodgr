"""The return's content, its figures and its version hash (tests/m3_support.py item 6).

``content`` = ``{form, jurisdiction, client_id, registration_id, period, currency, pack_version,
figures, not_prepared}``. Its version is the lower-case hex SHA-256 of its canonical JSON
(``json.dumps(content, sort_keys=True, separators=(",", ":"), ensure_ascii=False)``, UTF-8), so any
change to the content is a new version and the same content is always the same version.

Money is a string with exactly two decimals, made from a ``Decimal`` without rounding; there are no
floats anywhere in a return. A figure's model validator enforces the guardrail "never a silent
number": every non-null ``amount`` equals ``computed_amount`` or carries a flag saying why not.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from typing import Annotated, Any, Self

from pydantic import BaseModel, ConfigDict, StringConstraints, model_validator

CENT = Decimal("0.01")
MONEY_PATTERN = r"^-?\d+\.\d{2}$"
Money = Annotated[str, StringConstraints(pattern=MONEY_PATTERN)]
Text = Annotated[str, StringConstraints(min_length=1, max_length=400)]
Locator = Annotated[str, StringConstraints(min_length=1, max_length=300)]

CURRENCY = {"in": "INR", "au": "AUD"}


class InexactMoney(ValueError):
    """A value that two decimals cannot hold exactly: round it with a pack rule first, explicitly."""


def money(value: Decimal) -> str:
    """``value`` as a money string ("1234.50"). Never rounds: a value with more precision than a
    cent raises InexactMoney, so a rounding step is always a deliberate, rule-backed one."""
    try:
        exact = value.quantize(CENT)
    except InvalidOperation as exc:
        raise InexactMoney(f"{value!r} is not a finite amount") from exc
    if exact != value:
        raise InexactMoney(f"{value} has more precision than a cent")
    return f"{exact:f}" if exact else "0.00"  # never "-0.00"


def canonical_json(value: Any) -> str:
    """The canonical JSON text the version hash is taken over."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def version_of(content: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json(content).encode("utf-8")).hexdigest()


def short_version(version: str) -> str:
    """The first twelve characters of ``version``, as a text or the name of a file shows them: joined to a "v". By themselves,
    :mod:`app.masking` takes those of about one version in 3,500 for an Aadhaar number (ISS-0154)."""
    return f"v{version[:12]}"


class FigureStatus(StrEnum):
    COMPUTED = "computed"  # amount == computed_amount
    EDITED = "edited"  # a user changed a computed figure (ISS-0027)
    PREPARER_ENTERED = "preparer_entered"  # a user typed a figure the computation could not produce
    UNKNOWN = "unknown"  # no amount: a source is missing; the draft's ``missing`` says which


# Figures a user set by hand: their amount is not the computation's (red-flagged).
HAND_SET = frozenset({FigureStatus.EDITED, FigureStatus.PREPARER_ENTERED})


class FlagCode(StrEnum):
    DIFFERS_FROM_COMPUTATION = "differs_from_computation"
    UNTRACED = "untraced"
    GST_CODING_MISMATCH = "gst_coding_mismatch"  # a BAS line coded other than its account's default
    GST_CODING_UNCHECKED = "gst_coding_unchecked"  # a BAS line whose account is not in the chart
    DOCUMENT_NOT_READ = "document_not_read"  # files of the client that Lodgr could not read
    DOCUMENTS_DO_NOT_FIT = "documents_do_not_fit"  # files that contradict each other: a table is empty
    TOTAL_IS_NOT_THE_SUM = "total_is_not_the_sum"  # register lines: perhaps the file was cut short
    DATES_LOOK_WRONG = "dates_look_wrong"  # register lines: perhaps they are of another month
    DRAFTED_WITHOUT_FIGURE = "drafted_without_figure"  # why a table or a BAS had none, if not for files


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RuleRef(_Frozen):
    """A pack rule version a figure used (non-negotiable 3)."""

    id: Annotated[str, StringConstraints(min_length=1, max_length=128)]
    effective_from: date


class DocumentLine(_Frozen):
    document_id: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    locator: Locator


class ConnectorLine(_Frozen):
    connector: Annotated[str, StringConstraints(min_length=1, max_length=32)]
    locator: Locator


class PreparerEntry(_Frozen):
    user_id: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    note: Text


Lineage = DocumentLine | ConnectorLine | PreparerEntry


class Flag(_Frozen):
    """A red flag (model guardrail): what a reviewer must look at, and the lines or files it is about. No figure rests on
    a document because a flag cites it (app.withdrawals)."""

    code: FlagCode
    message: Text
    lineage: tuple[Lineage, ...] = ()


class Credit(_Frozen):
    igst: Money
    cgst: Money
    sgst: Money
    cess: Money
    total: Money


class NotedDocument(_Frozen):
    """A document whose ITC (``credit``) is not in the figures because the books and GSTR-2B have it in different months: one of
    GSTR-2B that the books have in other months (``booked_in``: "2026-08"), or one of the books that is in GSTR-2B for other months
    (``reported_in``). ``document_number`` is masked."""

    gstin: str
    document_type: str
    document_number: str
    booked_in: tuple[str, ...] | None = None
    reported_in: tuple[str, ...] | None = None
    credit: Credit


class Note(_Frozen):
    """What whoever reviews or signs a return should know of how the figures ``fields`` were made, though nothing is
    wrong and none of them depends on it (ISS-0106). It is no part of ``ReturnContent``, so of no version, dry run,
    approval or export, and nobody has to acknowledge it. ``message`` never quotes a document. ``documents`` is of
    ``booked_in_another_month`` (ISS-0116) and ``reported_in_another_month`` (ISS-0149) alone; another note is stored and shown
    without that key."""

    code: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    message: Annotated[str, StringConstraints(min_length=1, max_length=1000)]
    fields: tuple[str, ...]
    lineage: tuple[Lineage, ...]
    documents: tuple[NotedDocument, ...] | None = None


class Figure(_Frozen):
    field: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    label: Text
    amount: Money | None
    computed_amount: Money | None
    exact_amount: Money | None
    status: FigureStatus
    rules: tuple[RuleRef, ...]
    lineage: tuple[Lineage, ...]
    flags: tuple[Flag, ...] = ()

    @model_validator(mode="after")
    def _never_a_silent_number(self) -> Self:
        codes = {f.code for f in self.flags}
        if self.computed_amount is None and self.exact_amount is not None:
            raise ValueError(f"{self.field}: an exact amount without a computed amount")
        if self.amount is None:
            if self.status is not FigureStatus.UNKNOWN or self.computed_amount is not None:
                raise ValueError(f"{self.field}: only an unknown figure has no amount, and no computation")
            return self
        if self.status is FigureStatus.UNKNOWN:
            raise ValueError(f"{self.field}: an unknown figure has no amount")
        if self.status is FigureStatus.COMPUTED and (
            self.computed_amount is None or Decimal(self.amount) != Decimal(self.computed_amount)
        ):
            raise ValueError(f"{self.field}: a computed figure's amount is its computed amount")
        if self.status is FigureStatus.EDITED and (
            self.computed_amount is None or FlagCode.DIFFERS_FROM_COMPUTATION not in codes
        ):
            raise ValueError(f"{self.field}: an edited figure keeps its computation and is flagged")
        if self.status is FigureStatus.PREPARER_ENTERED and (
            self.computed_amount is not None or FlagCode.UNTRACED not in codes
        ):
            raise ValueError(f"{self.field}: a preparer-entered figure has no computation and is flagged")
        return self

    @classmethod
    def computed(
        cls,
        field: str,
        label: str,
        exact: Decimal,
        rules: tuple[RuleRef, ...],
        lineage: tuple[Lineage, ...],
        *,
        amount: Decimal | None = None,
        flags: tuple[Flag, ...] = (),
    ) -> Figure:
        """A figure the deterministic computation produced: ``exact`` before any rounding rule,
        ``amount`` after it (the same when no rounding rule applies)."""
        shown = money(exact if amount is None else amount)
        return cls(
            field=field,
            label=label,
            amount=shown,
            computed_amount=shown,
            exact_amount=money(exact),
            status=FigureStatus.COMPUTED,
            rules=rules,
            lineage=lineage,
            flags=flags,
        )

    @classmethod
    def unknown(cls, field: str, label: str, rules: tuple[RuleRef, ...]) -> Figure:
        """A figure that cannot be computed: no amount, never zero. It still names its rules."""
        return cls(
            field=field,
            label=label,
            amount=None,
            computed_amount=None,
            exact_amount=None,
            status=FigureStatus.UNKNOWN,
            rules=rules,
            lineage=(),
        )

    def flagged(self, *flags: Flag) -> Figure:
        """This figure, known or not, with ``flags`` after its own. So a draft raises what is not about the lines of one
        figure, such as a file that could not be read (ISS-0114: app.returns.red_flags)."""
        return self.model_copy(update={"flags": (*self.flags, *flags)})

    def set_by_hand(self, amount: str, entry: PreparerEntry) -> Figure:
        """This figure with ``amount`` typed by a user (``entry`` = who, and their note), flagged
        as the guardrail requires (ISS-0027):

        - the computation gave an amount and ``amount`` differs: ``edited``, keeping
          ``computed_amount``, its source lines plus ``entry``, flagged ``differs_from_computation``;
        - the computation gave an amount and ``amount`` equals it: ``computed`` again (sources only);
        - the computation gave none (unknown, or entered before): ``preparer_entered``, lineage
          ``entry`` only, flagged ``untraced``.

        Flags the draft raised itself (e.g. ``gst_coding_mismatch``) are kept."""
        shown = money(Decimal(amount))
        sources: tuple[Lineage, ...] = tuple(x for x in self.lineage if not isinstance(x, PreparerEntry))
        flags = self._raised_by_the_draft
        lineage: tuple[Lineage, ...]
        if self.computed_amount is None:
            status, lineage = FigureStatus.PREPARER_ENTERED, (entry,)
            flags += (Flag(code=FlagCode.UNTRACED, message=_UNTRACED, lineage=(entry,)),)
        elif Decimal(shown) == Decimal(self.computed_amount):
            status, lineage = FigureStatus.COMPUTED, sources
        else:
            status, lineage = FigureStatus.EDITED, (*sources, entry)
            message = f"Set by hand; the computation gives {self.computed_amount}."
            flags += (Flag(code=FlagCode.DIFFERS_FROM_COMPUTATION, message=message, lineage=(entry,)),)
        return Figure(
            field=self.field,
            label=self.label,
            amount=shown,
            computed_amount=self.computed_amount,
            exact_amount=self.exact_amount,
            status=status,
            rules=self.rules,
            lineage=lineage,
            flags=flags,
        )

    def cleared(self) -> Figure:
        """This hand-set figure returned to what the computation gave (ISS-0031): an ``edited``
        figure is ``computed`` again (its computed amount, its source lines only); a
        ``preparer_entered`` figure is ``unknown`` again (no amount, never zero; no user lineage).
        The flag for the entry by hand goes; flags the draft raised itself are kept, on an unknown
        figure too. Raises NotHandSet for a figure no user set."""
        if self.status not in HAND_SET:
            raise NotHandSet(
                f"{self.field} is {self.status.value}, not set by hand; there is nothing to clear"
            )
        if self.computed_amount is None:
            return Figure.unknown(self.field, self.label, self.rules).flagged(*self._raised_by_the_draft)
        return Figure(
            field=self.field,
            label=self.label,
            amount=self.computed_amount,
            computed_amount=self.computed_amount,
            exact_amount=self.exact_amount,
            status=FigureStatus.COMPUTED,
            rules=self.rules,
            lineage=tuple(x for x in self.lineage if not isinstance(x, PreparerEntry)),
            flags=self._raised_by_the_draft,
        )

    @property
    def _raised_by_the_draft(self) -> tuple[Flag, ...]:
        """Its flags without the one for an entry by hand. They stay until the next draft, whatever is entered or cleared."""
        return tuple(f for f in self.flags if f.code not in _HAND_SET_FLAGS)


class NotHandSet(ValueError):
    """Only a figure a user set by hand (edited or preparer-entered) can be cleared (ISS-0031)."""


_HAND_SET_FLAGS = frozenset({FlagCode.DIFFERS_FROM_COMPUTATION, FlagCode.UNTRACED})
_UNTRACED = "Entered by hand: no source line and no computation stand behind this amount."


class ReturnContent(_Frozen):
    """The content a version hashes. Built by app.returns.drafting; validated again before it is
    stored (app.returns.service), so a stored version always has this shape."""

    form: Annotated[str, StringConstraints(min_length=1, max_length=32)]
    jurisdiction: Annotated[str, StringConstraints(pattern=r"^(in|au)$")]
    client_id: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    registration_id: str | None
    period: Annotated[str, StringConstraints(pattern=r"^\d{4}-\d{2}-\d{2}/\d{4}-\d{2}-\d{2}$")]
    currency: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
    pack_version: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    figures: tuple[Figure, ...]
    not_prepared: tuple[Annotated[str, StringConstraints(min_length=1, max_length=64)], ...]

    @model_validator(mode="after")
    def _one_figure_per_field(self) -> Self:
        fields = [f.field for f in self.figures]
        if len(fields) != len(set(fields)):
            raise ValueError("a field appears twice in the figures")
        rows = {f.rsplit(".", 1)[0] for f in fields} | set(fields)
        if rows & set(self.not_prepared):
            raise ValueError("a row listed as not prepared has a figure")
        return self

    def as_json(self) -> dict[str, Any]:
        """Plain JSON values (dates and enums as strings), the form that is hashed and stored."""
        return self.model_dump(mode="json")

    @property
    def unknown(self) -> bool:
        return any(f.status is FigureStatus.UNKNOWN for f in self.figures)


def period_text(start: date, end: date) -> str:
    return f"{start.isoformat()}/{end.isoformat()}"
