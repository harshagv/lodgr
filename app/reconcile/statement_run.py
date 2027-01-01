"""One continuous run of bank statement lines out of a client's uploaded statements (ISS-0056, ISS-0058,
ISS-0059, ISS-0061, ISS-0090, ISS-0091, ISS-0093, ISS-0108, ISS-0109, ISS-0110, ISS-0111).

The contract is tests/scenarios/au/test_ledger_vs_feed_au.py, "The bank statements": put the lines in
the bank's order, count a line that two statements share once, and check that every stated balance
follows from the stated balance before it. This module is pure: no I/O, no text for the user.

1. **Direction** (:func:`line_orders`). Each statement is read oldest first. Its dates show its direction;
   where they cannot (all one day, or in neither order) its balances do, or the caller says that it is
   oldest first (app/reconcile/balance_rows.py). When the balances run on both ways the statement is kept
   as *undirected* and step 3 looks for evidence around it.
2. **Overlaps** (:func:`_assemble`). Two statements share lines when one lies whole inside the other,
   or the end of one is the start of the other, compared as sequences of (date, amount); a blank balance
   says nothing. A shared line that both state proves it (:func:`_relate`), but not where the account
   came back to a balance it had: if one statement may as well go on where the other ends, directly or
   with lines of other statements of that day between them (:func:`_room`), they share lines only if
   those net to nil, so that no total depends on it. Where no shared line is stated on both, the other
   stated balances decide, if they leave room for one count only: the shared lines once, or one
   statement after the other, directly or with others between them. What is settled is joined into one
   block, in which each line has the balance that any copy states. The rest stays apart, and the lines
   in doubt are unsettled (:func:`_unsettled`). A statement joins a block at one place only, so two of
   its own lines are never merged.
3. **Order** (:func:`_arrange`). Blocks follow each other by date. Several blocks of one day are put in
   the order in which their balances run on (:func:`_group`). Those that state none stand wherever the
   balances allow, each once and whole: one, or several together, between two others whose gap they close
   (:func:`_closed`), and each of the rest before all others or after them. What the blocks before and
   after rule out is dropped (:func:`_narrow`), but not by a block that may share lines with another, nor
   by an order of a day for which not every one was tried. If more than one order is left, no figure that
   depends on it is given. If in all of them some that state none stand between two others of the day, or
   some before the others and some after, they are there only because they fit (:meth:`_Group.fitted`).
4. **Checks** (:func:`build_run`), on the lines of the period and what they are measured against. A
   doubt just outside the period hides no missing statement: where none of the balances it leaves at
   that edge runs on, the break is named (:func:`_breaks`). Of a usable run the lines of the statements that
   stand where they do only because they fit are named too, as a missing one of that day would not show; but
   not those of a day between two with a stated balance, where it would show as a break.
   Where the blocks of a day do not run on, step 3 has one order of many. So the breaks named are those of the
   orders that leave the fewest, in the days and between them (:func:`_fewest`). Nothing else is taken from
   these: not the outcome, a balance or a line, and in a usable run the days of the period stay as they are.

Nothing depends on the upload order except which copy of a shared line is kept: the first uploaded.

Cost, for N lines on S statements: O(N log N) for sorting, and for each two statements with a line in common
(:func:`_near`) a look at where one may begin in the other. The balances of a statement run on, so all of them
imply the same balance before its first line: if both state one, that leaves one place or a few, however often
lines repeat, and whether one of them fits is one comparison. Else each place with a line like the first one is
tried, by a linear scan of the days both cover (the Z algorithm) if they are many. Only where balances do not run
on is each way checked line by line. More than MAX_WAYS ways to choose from, or MAX_LINKS and then MAX_AGAIN steps
to look for other statements in between, are not tried: what they would settle is then unsettled.

Those three hold for two statements. MAX_STEPS holds for all pairs of a run together, so that no number or
length of files keeps the worker busy for minutes (:class:`_Steps`). It counts what is looked at, never the time.
A search that would go past it is given up, and nothing is taken from that: the two are left open, and no
figure of the run is given (:func:`build_run`). A single place that the balances leave costs no step, so a
statement with every balance settles what it covers also when the files beside it use up all the steps.
What still grows with the files is to look at each two with a line in common, and to join many into one long day.
Nothing is kept for two that have none, and what stays open between two is kept by block (:class:`_Open`): a run
of thousands of statements takes some hundred megabytes, not gigabytes.

The orders of a day have limits too (MAX_READINGS, MAX_PLACES, MAX_CLOSED, MAX_ORDERS). Past one of them the
balances before and after that day are not settled, and a break there has ORDER beside it. The search for the
orders with the fewest breaks has what the pairs left of MAX_STEPS. Given up, it changes nothing.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict, deque
from collections.abc import Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal
from functools import cached_property
from heapq import heappop, heappush
from itertools import accumulate, combinations, count, groupby, islice, pairwise, product
from weakref import WeakKeyDictionary

from app.reconcile.ledger_vs_feed_sources import StatementLine

BREAK = "balances_do_not_run_on"
UNSETTLED = "repeat_not_settled"
EMPTY = "no_line_in_period"
REPEATED = "repeated_lines"
UNCHECKED = "balance_not_stated"
ORDER = "line_order_not_settled"
PLACED = "placed_by_fit"

ZERO = Decimal(0)
MAX_READINGS = 8
MAX_COMPARED = 16
MAX_PLACES = 256  # ways to pick some of a day's statements without balances: every one for eight of them
MAX_CLOSED = 64  # ways to close the gaps of one day
MAX_ORDERS = 16384  # orders of one day, each with some of those statements before it and the rest after it
MAX_WAYS = 64  # for one pair of statements
MAX_LINKS = 256  # steps to look for others between two of them
MAX_AGAIN = 4096  # the same, if each could be used again and again
# For all pairs of a run together. A step is about the work of looking at one line, so these are some ten seconds.
# 1,000 statements of 20 lines of one day that overlap take fewer, a year of statements mostly none.
MAX_STEPS = 30_000_000
FEW = 32  # places up to which two statements are compared at each; comparing so many lines at once is a step
LINK = 5  # steps to see whether one statement goes on from another
Copy = tuple[int, StatementLine]  # upload position of the statement, and the line on it


@dataclass(frozen=True)
class Finding:
    name: str
    lines: tuple[StatementLine, ...] = ()
    # BREAK only: the balance after the first line, and what the second one implies it was.
    balances: tuple[Decimal, Decimal] | None = None


@dataclass(frozen=True)
class StatementRun:
    """The period's lines, each once, in the bank's order. When not ``usable`` they are not the bank's
    record of the period and ``findings`` holds only why. ``opening_settled`` (``closing_settled``) is
    False when the first (last) line depends on an order nothing settles. ``rests_on`` has the documents without
    a line in the period that it rests on all the same (app/reconcile/settled_by.py)."""

    lines: tuple[StatementLine, ...]
    findings: tuple[Finding, ...]
    usable: bool
    opening_settled: bool = True
    closing_settled: bool = True
    rests_on: tuple[str, ...] = ()
    steps_left: int = field(default=0, compare=False)  # of those it might take


@dataclass(eq=False)
class _Block:
    """Consecutive lines, oldest first. ``ids[i]`` stands for the i-th line's (date, amount, balance)
    and ``keys[i]`` for its (date, amount); ``copies[i]`` holds that line on every statement that has
    it, and ``balances[i]`` is the balance any of them states. Only ``doubted`` changes once it is made."""

    ids: list[int]
    keys: list[int]
    balances: list[Decimal | None]
    copies: list[list[Copy]]
    dates: list[date]
    directed: bool  # False: read the other way round (within each day) it would do as well
    aside: list[Copy] = field(default_factory=list)  # copies of lines of this block, of which is open
    doubted: set[int] = field(default_factory=set)  # ids once in dispute between it and another block
    indexed: dict[date, defaultdict[tuple[int, Decimal | None], list[int]]] = field(
        init=False, default_factory=dict
    )
    # What ``_begins`` found for others, as it is asked for the same two again and again.
    begun: WeakKeyDictionary[_Block, list[int]] = field(init=False, default_factory=WeakKeyDictionary)

    @cached_property
    def lines(self) -> list[StatementLine]:
        """Each line as the first uploaded statement has it, with the balance any statement gives."""
        first = [min(copies, key=lambda c: c[0])[1] for copies in self.copies]
        return [
            line if line.balance == balance else replace(line, balance=balance)
            for line, balance in zip(first, self.balances, strict=True)
        ]

    @cached_property
    def moved(self) -> list[Decimal]:
        """The movement before each line, and after the last."""
        return list(accumulate((copies[0][1].amount for copies in self.copies), initial=ZERO))

    def places(self, key: int, day: date, moved: Decimal | None) -> list[int]:
        """Where a line of this date and amount stands, after this movement unless that is None."""
        if day not in self.indexed:
            index = self.indexed[day] = defaultdict(list)
            for i in range(bisect_left(self.dates, day), bisect_right(self.dates, day)):
                index[self.keys[i], None].append(i)
                index[self.keys[i], self.moved[i]].append(i)
        return self.indexed[day].get((key, moved), [])

    @cached_property
    def statements(self) -> frozenset[int]:
        """The upload positions of the statements that the block is made of."""
        return frozenset(n for copies in (*self.copies, self.aside) for n, _ in copies)

    @cached_property
    def stated(self) -> list[int]:
        """Where a balance is stated."""
        return [i for i, balance in enumerate(self.balances) if balance is not None]

    @cached_property
    def stated_ids(self) -> frozenset[int]:
        return frozenset(self.ids[i] for i in self.stated)

    @cached_property
    def kinds(self) -> frozenset[int]:
        """Each date and amount it has, by ``keys``."""
        return frozenset(self.keys)

    @cached_property
    def blank_kinds(self) -> frozenset[int]:
        return frozenset(key for key, b in zip(self.keys, self.balances, strict=True) if b is None)

    @cached_property
    def openings(self) -> list[Decimal]:
        """For each stated balance, what it makes the balance before the first line. They are all the
        same where the balances run on."""
        return [b - self.moved[i + 1] for i, b in enumerate(self.balances) if b is not None]

    @cached_property
    def steady(self) -> bool:
        return len(set(self.openings)) < 2

    @cached_property
    def anchored(self) -> bool:
        """Whether its balances say what the balance before its first line is."""
        return bool(self.stated) and self.steady

    @cached_property
    def levels(self) -> frozenset[Decimal]:
        """The balances before, between and after its lines, if it is anchored."""
        return frozenset(self.openings[0] + moved for moved in self.moved)

    @cached_property
    def reached(self) -> frozenset[Decimal]:
        """Its ``levels``, whichever way it is read."""
        return frozenset().union(*(x.levels for x in self.readings))

    @cached_property
    def turned(self) -> _Block | None:
        """Its other reading, when it is undirected and that is a different one."""
        return None if self.directed or (other := self.flipped()).ids == self.ids else other

    @property
    def readings(self) -> list[_Block]:
        return [self, self.turned] if self.turned else [self]

    def flipped(self) -> _Block:
        order = sorted(reversed(range(len(self.ids))), key=self.dates.__getitem__)
        return _Block(
            [self.ids[i] for i in order],
            [self.keys[i] for i in order],
            [self.balances[i] for i in order],
            [self.copies[i] for i in order],
            self.dates,
            self.directed,
            self.aside,
            self.doubted,
        )


# -- 1. Direction ----------------------------------------------------------------------------------


def _runs_on(lines: Iterable[StatementLine]) -> bool:
    expected: Decimal | None = None
    for line in lines:
        if expected is not None:
            expected += line.amount
        if line.balance is not None:
            if expected is not None and expected != line.balance:
                return False
            expected = line.balance
    return True


def line_orders(lines: Sequence[StatementLine]) -> list[list[StatementLine]]:
    """The orders, oldest first, in which a statement may list these lines: the one that its dates show, or
    those of as listed and from the bottom (within each day) in which its balances run on."""
    dates = [line.date for line in lines]
    oldest_first = sorted(lines, key=_date)
    newest_first = sorted(reversed(lines), key=_date)
    if dates[0] != dates[-1]:
        if dates == sorted(dates):
            return [oldest_first]
        if dates == sorted(dates, reverse=True):
            return [newest_first]
    return [way for way in (oldest_first, newest_first) if _runs_on(way)]


def _read(lines: Sequence[StatementLine]) -> tuple[list[StatementLine], bool]:
    """The statement's lines oldest first, and whether that direction is shown (else it is as listed)."""
    orders = line_orders(lines) or [sorted(lines, key=_date)]
    return orders[0], len(orders) == 1


# -- 2. Overlaps -----------------------------------------------------------------------------------


def _blocks(statements: Sequence[Sequence[StatementLine]], ordered: Collection[int]) -> list[_Block]:
    """One block per distinct statement; statements whose lines are all the same share one, and what shows the
    direction of one of them shows it of all."""
    read = [
        (n, *((lines, True) if n in ordered else _read(lines))) for n, lines in enumerate(statements) if lines
    ]
    cells = {(s.date, s.amount, s.balance) for _, lines, _ in read for s in lines}
    # Numbered by content, not by upload, so that sorting by id is the same whatever came first. Of
    # one date and amount the blank one has the highest number.
    ranked = sorted(cells, key=lambda k: (k[0], k[1], k[2] is None, k[2] or ZERO))
    number = {cell: i for i, cell in enumerate(ranked)}
    kinds = {kind: i for i, kind in enumerate(dict.fromkeys((day, amount) for day, amount, _ in ranked))}
    blocks: dict[tuple[int, ...], _Block] = {}
    for n, lines, directed in read:
        ids = [number[(s.date, s.amount, s.balance)] for s in lines]
        same = blocks.get(tuple(ids))
        if same is not None:
            for copies, line in zip(same.copies, lines, strict=True):
                copies.append((n, line))
            same.directed = same.directed or directed
            continue
        blocks[tuple(ids)] = _Block(
            ids,
            [kinds[(s.date, s.amount)] for s in lines],
            [s.balance for s in lines],
            [[(n, line)] for line in lines],
            [s.date for s in lines],
            directed,
        )
    return list(blocks.values())


class _GivenUp(Exception):
    """The run has no steps left for this, so what was asked is not known."""


class _Steps:
    """What is left of MAX_STEPS. The pairs draw on it in an order that their lines give, never the upload
    order: the same statements always give the same result."""

    def __init__(self, left: int | None = None) -> None:
        self.left = MAX_STEPS if left is None else left
        self.untried: tuple[_Block, _Block] | None = None  # the first two whose search was given up

    def take(self, steps: int) -> None:
        """Asked before the work is done. What would take too many leaves them to the others."""
        if steps > self.left:
            raise _GivenUp
        self.left -= steps

    def give_up(self, a: _Block, b: _Block) -> None:
        self.untried = self.untried or (a, b)


def _agreeing(pattern: list[int], text: list[int]) -> list[int]:
    """For each place in ``text``, how many items from there on are the first ones of ``pattern``
    (the Z algorithm: linear, however often the items repeat)."""
    both = [*pattern, -1, *text]
    length = [0] * len(both)
    left = right = 0
    for i in range(1, len(both)):
        k = min(right - i, length[i - left]) if i < right else 0
        while i + k < len(both) and both[k] == both[i + k]:
            k += 1
        if i + k > right:
            left, right = i, i + k
        length[i] = k
    return length[len(pattern) + 1 :]


@dataclass(frozen=True)
class _Way:
    """``inner`` laid over ``outer`` from position ``at``: from there on they agree until one ends."""

    outer: _Block
    inner: _Block
    at: int
    exact: bool = False  # agree in every Balance cell too, at least one of them stated
    placed: bool = True  # False: ``inner`` lies whole inside at several places, which give other balances

    @property
    def shared(self) -> int:
        return min(len(self.outer.ids) - self.at, len(self.inner.ids))

    @property
    def whole(self) -> bool:
        return self.at + len(self.inner.ids) <= len(self.outer.ids)

    @property
    def net(self) -> Decimal:
        """The movement of the shared lines."""
        return self.inner.moved[self.shared]

    @property
    def keys(self) -> list[int]:
        """The lines that are left, by date and amount."""
        return self.outer.keys + self.inner.keys[self.shared :]

    def both_state(self) -> bool:
        """Whether a shared line has a balance on both."""
        low, high = (bisect_left(self.outer.stated, i) for i in (self.at, self.at + self.shared))
        both = (self.inner.balances[i - self.at] is not None for i in self.outer.stated[low:high])
        return bool(self.inner.stated) and any(both)

    def fits(self) -> bool:
        """Whether no balance speaks against it: a shared line has no two balances, and unless one has
        the same balance on both, the stated ones in and next to the shared part run on."""
        outer, inner, at = self.outer, self.inner, self.at
        if outer.steady and inner.steady:
            if not outer.stated or not inner.stated:
                return True
            return inner.openings[0] == outer.openings[0] + outer.moved[at]
        theirs = outer.balances[at : at + self.shared]
        pairs = [
            (a, b) for a, b in zip(theirs, inner.balances, strict=False) if a is not None and b is not None
        ]
        if pairs:
            return all(a == b for a, b in pairs)
        return len({*self._around(outer, 0, at), *self._around(inner, at, 0)}) < 2

    def _around(self, block: _Block, shift: int, start: int) -> list[Decimal]:
        """What the balances ``block`` states in the shared part, and the nearest on either side of it,
        make the balance before ``outer``'s first line."""
        low = bisect_left(block.stated, start)
        high = bisect_left(block.stated, start + self.shared)
        return [o - self.outer.moved[shift] for o in block.openings[max(low - 1, 0) : high + 1]]

    def opening(self) -> Decimal | None:
        """The balance before ``outer``'s first line, if either states a balance."""
        if self.outer.stated:
            return self.outer.openings[0]
        return self.inner.openings[0] - self.outer.moved[self.at] if self.inner.stated else None

    def checked(self) -> bool:
        """Whether a balance is stated on a copy of a shared line, or both before and after them."""
        before = on = after = False
        for block, start in ((self.outer, self.at), (self.inner, 0)):
            low, high = (bisect_left(block.stated, i) for i in (start, start + self.shared))
            before, on, after = before or low > 0, on or low < high, after or high < len(block.stated)
        return on or (before and after)

    def merged(self) -> _Block:
        outer, inner, at, shared = self.outer, self.inner, self.at, self.shared
        if not self.placed:
            aside = [copy for copies in inner.copies for copy in copies]
            return replace(outer, aside=outer.aside + inner.aside + aside)
        middle = range(shared)
        block = _Block(
            # Of two ids of one date and amount the lower one states a balance if either does.
            outer.ids[:at]
            + [min(outer.ids[at + i], inner.ids[i]) for i in middle]
            + (outer.ids[at + shared :] or inner.ids[shared:]),
            self.keys,
            outer.balances[:at]
            + [
                b if (a := outer.balances[at + i]) is None else a
                for i, b in zip(middle, inner.balances, strict=False)
            ]
            + (outer.balances[at + shared :] or inner.balances[shared:]),
            outer.copies[:at]
            + [outer.copies[at + i] + inner.copies[i] for i in middle]
            + (outer.copies[at + shared :] or inner.copies[shared:]),
            outer.dates + inner.dates[shared:],
            outer.directed or inner.directed,
            outer.aside + inner.aside,
            outer.doubted | inner.doubted,
        )
        if not block.directed:
            block.directed = not _runs_on(block.flipped().lines)
        return block


def _begins(outer: _Block, inner: _Block, steps: _Steps, free: int = 0) -> list[int]:
    """Where in ``outer`` the lines of ``inner`` may begin: from there on they agree in date and amount until one
    of the two ends. If the balances of both run on, only where they allow it. Not where ``inner`` begins with
    the whole of ``outer`` and goes on: that is ``outer`` lying whole inside ``inner``. No step is taken to look
    at up to ``free`` places."""
    end, size = len(outer.keys), len(inner.keys)
    moved = inner.openings[0] - outer.openings[0] if outer.anchored and inner.anchored else None
    places = outer.places(inner.keys[0], inner.dates[0], moved)
    if size > end and places and places[0] == 0:
        places = places[1:]
    if len(places) <= FEW:
        if len(places) > free:
            steps.take(len(places) * min(end, size) // FEW)
        return [at for at in places if outer.keys[at : at + size] == inner.keys[: end - at]]
    text = outer.keys[places[0] : bisect_right(outer.dates, inner.dates[-1])]
    pattern = inner.keys[: bisect_right(inner.dates, outer.dates[-1])]
    steps.take(len(pattern) + len(text))
    agreeing = _agreeing(pattern, text)
    return [at for at in places if agreeing[at - places[0]] >= min(end - at, size)]


def _overlays(outer: _Block, inner: _Block, steps: _Steps) -> Iterator[_Way]:
    """The ways to lay ``inner`` over ``outer`` there, with the most lines shared first. A single place costs less
    than reading the lines did. So statements with every balance are compared also when no steps are left."""
    for at in _begins(outer, inner, steps, free=1):
        shared = min(len(outer.ids) - at, len(inner.ids))
        # Where every cell is the same, a balance that one states is stated on both.
        exact = bisect_left(outer.stated, at) < bisect_left(outer.stated, at + shared)
        yield _Way(outer, inner, at, exact and outer.ids[at : at + shared] == inner.ids[:shared])


def _ways(a: _Block, b: _Block, steps: _Steps) -> list[_Way] | None:
    """The ways to lay one of the blocks over the other that fit; None when there are too many to try.
    If neither states a balance they are never joined, so whether there is a way is enough: the first one.
    One in which a block lies whole inside the other with the same Balance cells is taken at once, but
    not if either has a blank and nothing shows its direction: then its other reading counts as much.
    One that agrees in every cell is taken before any with fewer lines shared."""
    shown = all(block.directed or len(block.stated) == len(block.ids) for block in (a, b))
    found: list[_Way] = []
    tried = 0
    for x, y in product(a.readings, b.readings):
        for outer, inner in ((x, y), (y, x)):
            partial = 0
            for way in _overlays(outer, inner, steps):
                if (way.exact and way.whole and shown) or not (a.stated or b.stated):
                    return [way]
                if not way.exact:
                    steady = outer.steady and inner.steady
                    if not steady:  # else it takes one comparison
                        steps.take(way.shared)
                    fits = way.fits()
                    tried += fits or not steady
                    if tried > MAX_WAYS:
                        return None
                    if not fits:
                        continue
                found.append(way)
                partial += not way.whole
                if way.exact or partial > 1:  # two of these leave a different number of lines
                    break
    return found


def _may_follow(a: _Block, b: _Block) -> bool:
    """Whether one of the two may go on where the other ends: by the dates, and by the balances unless
    one of them states none."""
    for first, second in ((a, b), (b, a)):
        if first.dates[-1] > second.dates[0]:
            continue
        for x, y in product(first.readings, second.readings):
            if not x.stated or not y.stated or x.openings[-1] + x.moved[-1] == y.openings[0]:
                return True
    return False


def _places(x: _Block, y: _Block, steps: _Steps, *, inside: bool) -> Iterator[int]:
    """Where in ``x`` the lines of ``y`` may begin, so that it begins and ends later than ``x``, or
    (``inside``) lies whole inside it."""
    steps.take(LINK)
    if y not in x.begun:
        x.begun[y] = _begins(x, y, steps)
    for at in x.begun[y]:
        if (at + len(y.ids) <= len(x.ids)) is inside:
            steps.take(LINK)
            yield at
    if not inside and x.dates[-1] <= y.dates[0]:
        yield len(x.ids)


def _room(a: _Block, b: _Block, others: Collection[_Block], steps: _Steps) -> bool:
    """Whether one of the two, which both state balances, may come after the other, directly or with lines
    of ``others`` between them, all of one day. True as well where the search for that gives up."""
    for first, second in ((a, b), (b, a)):
        day = first.dates[-1]
        if day != second.dates[0]:
            continue
        steps.take(len(others))
        both = a.statements | b.statements
        between = [c for c in others if c.dates[0] <= day <= c.dates[-1] and both.isdisjoint(c.statements)]
        links = [(x, c.statements) for c in between for x in c.readings]
        if not _leads(first, second, links, MAX_LINKS, steps):
            continue
        # With many it may only have given up. If all of them state balances, it is soon told whether they
        # would lead there if each could be used again and again. Mostly not even then.
        again = [(x, frozenset[int]()) for x, _ in links if x.stated]
        if len(again) < len(links) or _leads(first, second, again, MAX_AGAIN, steps):
            return True
    return False


def _meets(x: _Block, y: _Block) -> bool:
    """Whether the balances leave ``y`` a place to begin in ``x``, or where it ends."""
    return not (x.anchored and y.anchored) or y.openings[0] in x.levels


def _leads(
    first: _Block, second: _Block, links: list[tuple[_Block, frozenset[int]]], limit: int, steps: _Steps
) -> bool:
    """Whether a chain of ``links`` leads from ``first`` to ``second``: each overlaps the one before or goes
    on where it ends. They come with their statements, and no two of a chain have one in common: each is
    there only once, read in one direction. A charge and its reversal, read first the one way and then the
    other, would fill any gap. True as well after ``limit`` steps."""
    end = len(first.ids)
    # A block, where it begins counted from the first line of ``first`` (at most ``end``: how far past it
    # makes no difference), the balance there, and the statements between the two so far.
    chain: list[tuple[_Block, int, Decimal, frozenset[int]]] = []
    for x in first.readings:
        chain.append((x, 0, x.openings[-1], frozenset()))
        steps.take(len(links))
        for y, own in links:
            if not _meets(y, x):
                continue
            chain += [(y, -at, x.openings[-1] - y.moved[at], own) for at in _places(y, x, steps, inside=True)]
    seen = set()
    for x, start, opening, used in chain:
        if (x, start, opening, used) in seen or (x.stated and opening not in x.openings):
            continue
        seen.add((x, start, opening, used))
        if len(seen) * len(links) > limit:
            return True
        for y in second.readings:
            for at in (*_places(x, y, steps, inside=True), *_places(x, y, steps, inside=False)):
                if start + at >= end and opening + x.moved[at] == y.openings[0]:
                    return True
        steps.take(len(links))
        for y, own in links:
            if used.isdisjoint(own) and _meets(x, y):
                places = _places(x, y, steps, inside=False)
                chain += [(y, min(start + at, end), opening + x.moved[at], used | own) for at in places]
    return False


@dataclass(frozen=True)
class _Relation:
    """How two blocks lie to each other. ``way``: the one way to count the lines they share once, if
    that is settled; ``proven`` if a balance stated on both settles it. ``open``: they may share lines,
    but nothing settles whether or which. ``disputed``: ids stated alike on both that belong to that
    doubt."""

    way: _Way | None = None
    proven: bool = False
    open: bool = False
    disputed: frozenset[int] = frozenset()


APART = _Relation()


def _near(block: _Block, others: dict[int, _Block]) -> list[int]:
    """Those of ``others`` that may share lines with the block: both have a line of the same date and amount and,
    if the balances of both run on, a balance in common as well. All the rest are apart from it, of thousands of
    statements nearly all: nothing more is done for them, and nothing is kept."""
    kinds = block.kinds
    # The balances are not looked at for a few long ones: that would be more work than to compare these.
    reached = block.reached if block.anchored and len(block.ids) < len(others) else None
    return [
        n
        for n, other in others.items()
        if not kinds.isdisjoint(other.kinds)
        and (reached is None or not other.anchored or not reached.isdisjoint(other.reached))
    ]


def _relate(a: _Block, b: _Block, uploaded: list[_Block], steps: _Steps) -> _Relation:
    """How two that are near lie to each other; ``uploaded`` are the blocks of all statements, as uploaded."""
    try:
        ways = _ways(a, b, steps)
        if ways is None:
            return _doubtful(a, b)
        if not ways:
            return APART
        proof = next((way for way in ways if way.exact or way.both_state()), None)
        # A balance that both state proves nothing where the account came back to it and one block may as well
        # follow the other, directly or with others between them. Then the total depends on it, unless the
        # shared lines net to nil.
        if not _same_lines(ways, steps) or (proof and proof.net and _room(a, b, uploaded, steps)):
            return _doubtful(a, b)
    except _GivenUp:
        relation = _doubtful(a, b)
        if relation.open:
            steps.give_up(a, b)
        return relation
    if proof:
        return _Relation(proof, proven=True)
    # No shared line is stated on both. They are one set if the balances leave room for one only: not
    # when nothing is stated on or around them, and not when one block may as well follow the other.
    if _may_follow(a, b) or not any(way.checked() for way in ways):
        return _Relation(open=True)
    if len({way.opening() for way in ways if way.whole}) > 1:
        return _Relation(replace(ways[0], placed=False))
    return _Relation(ways[0])


def _doubtful(a: _Block, b: _Block) -> _Relation:
    """The two may share lines, as not every way was tried: unless no line of the one can be a line of the
    other. Then there is no doubt that would show, and none must hide a break."""
    disputed = a.stated_ids & b.stated_ids
    if disputed or not (a.blank_kinds.isdisjoint(b.kinds) and b.blank_kinds.isdisjoint(a.kinds)):
        return _Relation(open=True, disputed=disputed)
    return APART


def _same_lines(ways: list[_Way], steps: _Steps) -> bool:
    """Whether all these ways leave the same lines, in the same order or exactly the other way round. Of
    partial ones the balances must be the same too: where a block that lies whole inside the other
    belongs is asked later."""
    if len(ways) < 2:
        return True
    count = {len(way.outer.ids) + len(way.inner.ids) - way.shared for way in ways}
    if len(count) > 1:
        return False
    steps.take(3 * len(ways) * max(count))
    first = ways[0].merged()
    either = (first, first.flipped())
    if all(way.whole for way in ways):
        outers = {id(way.outer): way for way in ways}.values()
        return all(way.keys in [block.keys for block in either] for way in outers)
    ends = [(block.keys, block.openings[:1], block.openings[-1:]) for block in either]
    left = (way.merged() for way in ways[1:])
    return all((block.keys, block.openings[:1], block.openings[-1:]) in ends for block in left)


class _Open:
    """What is open between blocks: two of them may share lines, but nothing settles whether or which. It is kept
    for each block, not for each two: thousands of statements with a line in common are millions of pairs."""

    def __init__(self) -> None:
        self.loose: set[_Block] = set()  # those that may share lines with another
        self.crowded: set[date] = set()  # the days within which two such lie
        self.every: defaultdict[_Block, set[int]] = defaultdict(set)  # kinds of which all lines are in doubt
        self.blank: defaultdict[_Block, set[int]] = defaultdict(set)  # of which those without a balance are
        self.stated: defaultdict[_Block, set[int]] = defaultdict(set)  # ids

    def add(self, a: _Block, b: _Block, disputed: Collection[int] = ()) -> None:
        """These two may share lines. ``disputed``: ids stated alike on both that belong to that doubt."""
        self.loose |= {a, b}
        if a.dates[0] == a.dates[-1] == b.dates[0] == b.dates[-1]:
            self.crowded.add(a.dates[0])
        for one, other in ((a, b), (b, a)):
            self.stated[one].update(disputed)
            if kinds := one.blank_kinds & other.kinds:
                self.blank[one] |= kinds
                self.every[other] |= kinds

    def lines(self) -> set[StatementLine]:
        """The lines that are in doubt."""
        return {
            line
            for block in self.every.keys() | self.blank.keys() | self.stated.keys()
            for key, i, line in zip(block.keys, block.ids, block.lines, strict=True)
            if key in self.every[block]
            or i in self.stated[block]
            or (line.balance is None and key in self.blank[block])
        }


def _assemble(
    blocks: list[_Block], steps: _Steps
) -> tuple[list[_Block], _Open, tuple[_Block, _Block] | None]:
    """Join every two blocks that share lines, until none do, and say what is open between those left.
    A shared line that both state joins at once; what only the balances around settle waits until
    then, so that the longest blocks decide. Undirected blocks come last, so that they meet those that
    can show their direction. A dispute between two blocks ends only when both are in one.
    Returned last: the first two whose search was given up, if any."""
    blocks = sorted(blocks, key=lambda b: (not b.directed, b.dates[0], b.dates[-1], b.ids))
    todo = deque(blocks)
    placed: dict[int, _Block] = {}  # by when they were placed: nothing depends on the upload order
    ways: dict[tuple[int, int], _Way] = {}
    maybe: defaultdict[int, list[int]] = defaultdict(list)  # those before each that may share its lines
    waiting: list[tuple[int, int]] = []
    held: list[tuple[int, int]] = []  # not settled as things stand; the next joint may settle them
    number = count()
    while todo or waiting:
        if not todo:
            i, j = heappop(waiting)
            if i not in placed or j not in placed:
                continue
            try:
                settled = not _room(placed[i], placed[j], placed.values(), steps)
            except _GivenUp:
                steps.give_up(placed[i], placed[j])
                settled = False
            if not settled:
                held.append((i, j))
                continue
            del placed[i], placed[j]
            todo.append(ways[i, j].merged())
            for joint in held:
                heappush(waiting, joint)
            held.clear()
            continue
        block, n = todo.popleft(), next(number)
        found = []
        for i in _near(block, placed):
            other = placed[i]
            if not other.stated and not block.stated:  # joins nothing: asked below, if both are left then
                continue
            relation = _relate(other, block, blocks, steps)
            other.doubted |= relation.disputed
            block.doubted |= relation.disputed
            if relation.way is not None and relation.proven:
                del placed[i]
                todo.appendleft(relation.way.merged())
                break
            found.append((i, relation))
        else:
            for i, relation in found:
                if relation.way is not None:
                    ways[i, n] = relation.way
                    heappush(waiting, (i, n))
                elif relation.open and not relation.disputed:
                    maybe[n].append(i)
            placed[n] = block
    for i, j in held:
        maybe[j].append(i)
    still, left = _Open(), list(placed.items())
    for at, (j, b) in enumerate(left):
        known = placed.keys() & maybe[j]
        for i in known:
            still.add(placed[i], b)
        # Once one of two in dispute is joined to a third, they may no longer fit over each other. That
        # proves nothing: if they are one, the third belongs somewhere else.
        for i, a in left[:at] if b.doubted else ():
            if i not in known and (disputed := a.doubted & b.doubted):
                still.add(a, b, disputed)
    blank = {n: block for n, block in placed.items() if not block.stated}
    for n, block in list(blank.items()):
        del blank[n]
        for i in _near(block, blank):
            if _relate(block, blank[i], blocks, steps).open:
                still.add(block, blank[i])
    return [b for _, b in left], still, steps.untried


# -- 3. Order --------------------------------------------------------------------------------------


Ends = dict[_Block, tuple[Decimal, Decimal]]  # the balances before and after each block


@dataclass(frozen=True)
class _Option:
    """One way to order a group, with the balances before and after it."""

    opening: Decimal
    closing: Decimal
    order: tuple[_Block, ...]  # begun at ``turn``, for a circuit that may begin at any balance
    ends: Ends  # of each of these
    gaps: int  # between them
    turn: int = 0
    before: tuple[_Block, ...] = ()  # those without a balance that go before all these; the rest go after

    def side(self, way: int) -> Decimal:
        """The balance on the side one comes from when going forward (1) or back (-1)."""
        return self.opening if way == 1 else self.closing

    def around(self) -> tuple[Decimal, Decimal]:
        """What the blocks without a balance move that stand before all in ``order``, and those after them."""
        first, last = self.order[self.turn], self.order[self.turn - 1]
        return self.ends[first][0] - self.opening, self.closing - self.ends[last][1]


@dataclass
class _Group:
    """The blocks that lie within one and the same day, whose order their dates do not show; or one
    block of several days."""

    blank: tuple[_Block, ...]  # those that state no balance
    net: Decimal  # what all of them move
    options: list[_Option]  # orders of those that state one; empty when there are none
    every: tuple[_Option, ...] = ()  # with those that the days around rule out; of a circuit only one
    untried: bool = False  # there may be more orders than ``options`` lists
    loose: bool = False  # one of them may share lines with another block: they may not all follow

    @property
    def undecided(self) -> bool:
        return self.untried or len(self.options) > 1

    def blocks(self, option: _Option | None) -> tuple[_Block, ...]:
        """All of them, in this order."""
        blocks: tuple[_Block, ...] = ()
        if option:
            blocks = option.before + option.order[option.turn :] + option.order[: option.turn]
        return blocks + _others(self.blank, blocks)

    def lines(self, option: _Option | None) -> list[StatementLine]:
        return [line for block in self.blocks(option) for line in block.lines]

    def fitted(self, ended: bool, begun: bool) -> bool:
        """Whether in every order left some without a balance stand between two others of the day, or some
        before the others and some after. One of the others is also a block of several days that states a
        balance and has ``ended`` on this day, or ``begun``."""

        def mixed(option: _Option) -> bool:
            stated = [bool(block.stated) for block in self.blocks(option)]
            return len(list(groupby([True] * ended + stated + [True] * begun))) > 2

        return all(mixed(option) for option in self.options)


def _others(blank: tuple[_Block, ...], order: tuple[_Block, ...]) -> tuple[_Block, ...]:
    """Those without a balance that have no place in ``order``."""
    placed = set(order)
    return tuple(b for b in blank if b not in placed)


def _net(blocks: Iterable[_Block]) -> Decimal:
    return sum((b.moved[-1] for b in blocks), ZERO)


def _stated(lines: Iterable[StatementLine]) -> list[tuple[int, Decimal]]:
    """The position and balance of each line that states one."""
    return [(i, line.balance) for i, line in enumerate(lines) if line.balance is not None]


def _date(line: StatementLine) -> date:
    return line.date


def _ends(block: _Block) -> tuple[Decimal, Decimal]:
    """The balances before and after a block that states one, from its first and last stated balance."""
    return block.openings[0], block.openings[-1] + block.moved[-1]


def _chain(ends: Ends, start: Decimal) -> tuple[_Block, ...]:
    """The blocks in an order in which each opens where the one before closed, from ``start`` (an
    Eulerian walk, Hierholzer). Those that cannot be reached that way follow, and will show a break."""
    leaving: defaultdict[Decimal, list[_Block]] = defaultdict(list)
    arrivals = Counter(closing for _, closing in ends.values())
    for block in reversed(ends):
        leaving[ends[block][0]].append(block)
    sources = sorted(v for v, blocks in leaving.items() if len(blocks) > arrivals[v])
    order: list[_Block] = []
    for source in [start, *sources, *sorted(leaving)]:
        while leaving.get(source):
            path: list[tuple[Decimal, _Block | None]] = [(source, None)]
            walk: list[_Block] = []
            while path:
                here = leaving.get(path[-1][0])
                if here:
                    block = here.pop()
                    path.append((ends[block][1], block))
                elif (done := path.pop()[1]) is not None:
                    walk.append(done)
            order += reversed(walk)
    return tuple(order)


def _picks(blank: tuple[_Block, ...]) -> Iterator[tuple[_Block, ...]]:
    """One or several of these, the fewest first."""
    return (some for n in range(1, len(blank) + 1) for some in combinations(blank, n))


def _closed(ends: Ends, picks: Sequence[tuple[_Block, ...]]) -> Iterator[Ends]:
    """``ends`` with one or more of the ``picks`` as well, each where its blocks, which state no balance, close
    a gap one after the other: from the balance at which a block that states one ends to that at which
    another begins. No block is there twice."""
    openings = {opening for block, (opening, _) in ends.items() if block.stated}
    closings = sorted({closing for block, (_, closing) in ends.items() if block.stated})
    for i, some in enumerate(picks):
        net = _net(some)
        for balance in closings:
            if balance + net in openings:
                more, at = dict(ends), balance
                for block in some:
                    more[block] = (at, at + block.moved[-1])
                    at += block.moved[-1]
                yield more
                yield from _closed(more, [p for p in picks[i + 1 :] if more.keys().isdisjoint(p)])


def _gaps(order: Sequence[_Block], ends: Ends) -> int:
    return sum(ends[x][1] != ends[y][0] for x, y in pairwise(order))


def _orders(ends: Ends) -> list[_Option]:
    """The orders in which these blocks run on, or one that does not."""
    surplus = Counter(opening for opening, _ in ends.values())
    surplus.subtract(closing for _, closing in ends.values())
    start = min((v for v, n in surplus.items() if n > 0), default=None)
    walk = _chain(ends, min(surplus) if start is None else start)
    gaps = _gaps(walk, ends)
    if start is not None or gaps:
        return [_Option(ends[walk[0]][0], ends[walk[-1]][1], walk, ends, gaps)]
    # They come back to the balance they began at, so any balance on the way may be the first.
    turns: dict[Decimal, int] = {}
    for i, block in enumerate(walk):
        turns.setdefault(ends[block][0], i)
    return [_Option(v, v, walk, ends, 0, turn) for v, turn in turns.items()]


def _group(blocks: list[_Block]) -> _Group:
    """The orders of the blocks that their own balances allow: those with the fewest gaps. Those without
    balances stand where they close a gap, one or several together, and each of the rest before all others
    or after them."""
    blank = tuple(b for b in blocks if not b.stated)
    stated = [b for b in blocks if b.stated]
    if not stated:
        return _Group(blank, _net(blocks), [])
    # Each way to read the undirected ones; only the first MAX_READINGS, as they double with each.
    ways = list(islice(product(*(b.readings for b in stated)), MAX_READINGS + 1))
    read = [{b: _ends(b) for b in way} for way in ways[:MAX_READINGS]]
    picks = list(islice(_picks(blank), MAX_PLACES + 1))
    some = picks[:MAX_PLACES]
    closed = list(islice((more for ends in read for more in _closed(ends, some)), MAX_CLOSED + 1))
    tried = [o for ends in (*read, *closed[:MAX_CLOSED]) for o in _orders(ends)]
    fewest = min(o.gaps for o in tried)
    found = [(o, _others(blank, o.order)) for o in tried if o.gaps == fewest]
    # None of the rest before the others, which is the one shown beside a break; then all, then some.
    divided = list(islice(product(((), blank, *some), enumerate(found)), MAX_ORDERS + 1))
    options: dict[object, _Option] = {}
    for pick, (n, (o, rest)) in divided[:MAX_ORDERS]:
        before = tuple(b for b in pick if b in rest)
        opening = o.opening - _net(before)
        closing = o.closing + _net(rest) - _net(before)
        # Of the ways to divide the rest around one order, one is enough of those that leave the same
        # balances before and after it, and a first and last line that both state one or do not.
        alike = (n, opening, bool(before), len(before) < len(rest))
        options.setdefault(alike, replace(o, opening=opening, closing=closing, before=before))
    untried = (
        len(ways) > MAX_READINGS
        or len(picks) > MAX_PLACES
        or len(closed) > MAX_CLOSED
        or len(divided) > MAX_ORDERS
    )
    every = tuple(o for o in options.values() if not o.turn)
    return _Group(blank, _net(blocks), list(options.values()), every, untried)


def _narrow(groups: list[_Group], way: int) -> None:
    """Drop the orders of each group that do not go on from one still possible before it (``way`` 1), or
    after it (-1). A loose group settles nothing for those around it, as its blocks may overlap: there,
    orders that go on from it are merely put first. So does one with orders that were not tried, but for
    what holds in every order: it moves the balance by the same amount."""
    known: set[Decimal] = set()  # the balances possible here
    likely: set[Decimal] = set()  # the same, if nothing were loose
    for group in groups[::way]:
        through = {v + way * group.net for v in known}
        if not group.options:
            likely = {v + way * group.net for v in likely}
        else:
            group.options = [o for o in group.options if o.side(way) in known] or group.options
            group.options.sort(key=lambda o: o.side(way) not in likely)
            likely = {o.side(-way) for o in group.options}
            through = through if group.untried else likely
        known = set() if group.loose else through


Run = list[tuple[_Group, _Option | None]]  # each group and the order used for it
Undecided = list[tuple[_Group, _Option]]
Others = tuple[tuple[int, _Option], ...]  # other orders for some groups of a run, by their place in it


def _arrange(blocks: list[_Block], loose: set[_Block]) -> tuple[Run, set[StatementLine]]:
    """All blocks in run order; and the lines of those without a balance that stand where they do only because
    they fit."""
    days: list[list[_Block]] = []
    for block in sorted(blocks, key=lambda b: (b.dates[0], b.dates[-1], b.ids)):
        if days and days[-1][0].dates[0] == days[-1][0].dates[-1] == block.dates[-1]:
            days[-1].append(block)
        else:
            days.append([block])
    groups = [replace(_group(day), loose=not loose.isdisjoint(day)) for day in days]
    # Keep the orders that follow from one still possible before, then those that lead to one after.
    _narrow(groups, 1)
    _narrow(groups, -1)

    several = [b for b in blocks if b.stated and b.dates[0] < b.dates[-1]]
    ended, begun = {b.dates[-1] for b in several}, {b.dates[0] for b in several}
    run: Run = []
    by_fit: set[StatementLine] = set()
    current: Decimal | None = None
    for group in groups:
        if not group.options:
            current = None if current is None else current + group.net
            run.append((group, None))
            continue
        used = next((o for o in group.options if o.opening == current), group.options[0])
        current = used.closing
        run.append((group, used))
        day = group.blocks(used)[-1].dates[-1]
        if group.fitted(day in ended, day in begun):
            by_fit.update(line for block in group.blank for line in block.lines)
    return run, by_fit


def _lines(run: Run) -> list[StatementLine]:
    """All lines in run order. Blocks that cover the same days without sharing their lines are interleaved by
    date."""
    return sorted((line for group, used in run for line in group.lines(used)), key=_date)


UNKNOWN = Decimal("-Infinity")  # the balance before the first stated one
NOWHERE = Decimal("Infinity")  # one that no block has


def _fit(option: _Option, before: Decimal, after: Decimal) -> _Option:
    """The same blocks in the order with the fewest breaks between them, to the balance ``before`` them and to
    the one ``after`` them."""
    early, late = option.around()
    # All other days lead from the balance after this one back to the one before it. With a block from NOWHERE
    # to each balance at which more blocks open than close, and the other way round, all are one circuit, or
    # several that have no balance in common.
    others = _Block([], [], [], [], [], directed=True)
    ends = {others: (after - late, before + early), **option.ends}
    opened = Counter(opening for opening, _ in ends.values())
    closed = Counter(closing for _, closing in ends.values())
    missing = [(NOWHERE, balance) for balance in (opened - closed).elements()]
    missing += [(balance, NOWHERE) for balance in (closed - opened).elements()]
    ends |= {_Block([], [], [], [], [], directed=True): way for way in missing}
    circuits = _chain(ends, NOWHERE)
    at = circuits.index(others)
    order = tuple(b for b in (*circuits[at + 1 :], *circuits[:at]) if b in option.ends)
    opening, closing = option.ends[order[0]][0] - early, option.ends[order[-1]][1] + late
    gaps = _gaps(order, option.ends)
    return replace(option, opening=opening, closing=closing, order=order, gaps=gaps)


@dataclass(frozen=True)
class _Part:
    """Lines that stand together in the run: the blocks of one day, or a longer block up to the next group."""

    group: int
    used: _Option  # of what stays as it is only the balances before and after it
    every: tuple[_Option, ...]  # empty for what stays as it is
    since: Decimal  # what lines move that stand between the part before and this one, and state no balance

    def openings(self) -> set[Decimal]:
        """What the balance after the part before may be, for this one to go on from there."""
        found = {self.used.opening}
        for option in self.every:
            early, _ = option.around()
            found |= {option.ends[block][0] - early for block in option.order}
        return {opening - self.since for opening in found}


def _parts(run: Run, kept: tuple[date, date] | None) -> list[_Part]:
    """``run`` in parts. Only a day that is not one of those ``kept`` has other orders to try."""
    numbered = ((line, n) for n, (group, used) in enumerate(run) for line in group.lines(used))
    parts: list[_Part] = []
    since = ZERO
    for n, part in groupby(sorted(numbered, key=lambda x: x[0].date), key=lambda x: x[1]):
        lines = [line for line, _ in part]
        group, used = run[n]
        moved = list(accumulate((line.amount for line in lines), initial=ZERO))
        if not (stated := _stated(lines)) or used is None:
            since += moved[-1]
            continue
        first = group.blocks(used)[0]
        every = group.every
        if first.dates[0] < first.dates[-1] or (kept and kept[0] <= first.dates[0] <= kept[1]):
            (i, opening), (j, closing) = stated[0], stated[-1]
            used = _Option(opening - moved[i + 1], closing + moved[-1] - moved[j + 1], (), {}, 0)
            every = ()
        parts.append(_Part(n, used, every, since))
        since = ZERO
    return parts


def _fewest(run: Run, kept: tuple[date, date] | None, steps: int) -> Run:
    """``run`` with the blocks of its days in the orders that leave the fewest breaks, in the days and between
    them. A day keeps its order if no other leaves fewer, and always if it is one of those ``kept``. ``run`` as it
    is if this takes more than so many ``steps``."""
    parts = _parts(run, kept)
    # For each balance that one part may leave for the next: the fewest breaks up to there, and the other orders
    # that this takes.
    ways: dict[Decimal, tuple[int, Others]] = {UNKNOWN: (0, ())}
    for part, after in zip(parts, [*(part.openings() for part in parts[1:]), set()], strict=True):
        found: dict[Decimal, tuple[int, Others]] = {}
        for balance, (breaks, others) in ways.items():
            before = balance + part.since
            tries = [part.used]
            for option in part.every:
                _, late = option.around()
                goals = after & {option.ends[block][1] + late for block in option.order}
                for goal in (NOWHERE, *sorted(goals)):
                    steps -= FEW * len(option.order)
                    if steps < 0:
                        return run
                    tries.append(_fit(option, before, goal))
            for option in tries:
                count = breaks + option.gaps + (before not in (UNKNOWN, option.opening))
                changed = others if option is part.used else (*others, (part.group, option))
                end = option.closing if option.closing in after else NOWHERE
                if end not in found or (count, len(changed)) < (found[end][0], len(found[end][1])):
                    found[end] = count, changed
        ways = found
    better = list(run)
    for _, others in ways.values():
        for n, option in others:
            better[n] = run[n][0], option
    return better


# -- 4. Checks -------------------------------------------------------------------------------------


def _unsettled(
    blocks: list[_Block], still: _Open, run: list[StatementLine], start: date, end: date
) -> set[StatementLine]:
    """The lines that may be a line of another block too: same date and amount, and a blank balance on
    either (or an overlap in dispute), unless the balances show that they are two. Outside the period
    only those that may well be one: they prove no break, but where neither count fits there is one."""
    asked = {
        key
        for block in blocks
        for key, day, balance in zip(block.keys, block.dates, block.balances, strict=True)
        if balance is None and start <= day <= end
    }
    having: defaultdict[int, list[_Block]] = defaultdict(list)
    for block in blocks:
        for key in block.kinds & asked:
            having[key].append(block)
    apart, more = _Apart(run), _Open()
    for key, those in having.items():
        if len(those) > 1:
            blank = [block for block in those if key in block.blank_kinds]
            for block in apart.unproven(those, blank):
                more.every[block].add(key)
            for block in apart.unproven(blank, those):
                more.blank[block].add(key)
    return still.lines() | more.lines()


class _Apart:
    """Whether the balances show that of two blocks one comes after the other: in the run it does, and
    from a stated balance of the one to one of the other they run on."""

    def __init__(self, run: list[StatementLine]) -> None:
        self.place = {(line.document_id, line.line): i for i, line in enumerate(run)}
        stated = _stated(run)
        moved = list(accumulate((line.amount for line in run), initial=ZERO))
        self.stated = [i for i, _ in stated]
        steps = ((b - a) != moved[j + 1] - moved[i + 1] for (i, a), (j, b) in pairwise(stated))
        self.broken = list(accumulate(steps, initial=0))
        self.spans: dict[_Block, tuple[int, int, int, int]] = {}

    def _span(self, block: _Block) -> tuple[int, int, int, int]:
        """Where the block begins and ends in the run, and how many breaks there are before its first stated
        balance and before its last one."""
        if block not in self.spans:
            places = [self.place[s.document_id, s.line] for s in block.lines]
            broken = [self.broken[bisect_left(self.stated, places[k])] for k in block.stated]
            self.spans[block] = (min(places), max(places), min(broken), max(broken))
        return self.spans[block]

    def unproven(self, blocks: list[_Block], others: list[_Block]) -> list[_Block]:
        """Those of ``blocks`` that are not shown to be apart from every one of ``others`` (itself left out). Each
        is held against all of them at once, as there may be thousands."""
        among = set(others)
        spans = [self._span(block) for block in others if block.stated]
        if len(spans) < len(others):  # one that states no balance may stand anywhere
            return [block for block in blocks if among != {block}]
        starts, ends = sorted(span[0] for span in spans), sorted(span[1] for span in spans)
        first, last = max(span[2] for span in spans), min(span[3] for span in spans)

        def shown(block: _Block) -> bool:
            start, end, low, high = self._span(block)
            clear = bisect_left(ends, start) + len(starts) - bisect_right(starts, end)
            return clear == len(others) - (block in among) and low <= last and first <= high

        return [block for block in blocks if not (block.stated and shown(block))]


class _Beside:
    """What the balance may be at the end or start of a day next to an edge of the period."""

    def __init__(self, blocks: list[_Block], loose: set[_Block], undecided: Undecided) -> None:
        self.blocks = blocks
        self.loose = loose
        self.undecided = undecided

    def in_doubt(self, day: date, way: int) -> set[Decimal] | None:
        """The balances at the end of ``day`` (``way`` 1) or at its start (-1), whichever of its lines are
        one; None if that cannot be told. The last line of a day is the last one there of some statement
        (the first one, the first), so they are the balances that the statements have at that place."""
        here = [b for b in self.blocks if b.dates[0] <= day <= b.dates[-1]]
        found = set()
        for x in (x for b in here if b.stated for x in b.readings):
            at = bisect_right(x.dates, day) if way == 1 else bisect_left(x.dates, day)
            k = bisect_left(x.stated, at)  # of the stated balances the next one; k - 1 is the one before
            k = max(k - 1, 0) if way == 1 else min(k, len(x.stated) - 1)
            found.add(x.openings[k] + x.moved[at])
        for b in here:
            if not b.stated:  # it comes before those or after them; anywhere, if it may share lines
                if b in self.loose or len(found) > MAX_LINKS:
                    return None
                net = b.moved[bisect_right(b.dates, day)] - b.moved[bisect_left(b.dates, day)]
                found |= {balance + way * net for balance in found}
        return found

    def settled(self, line: StatementLine, way: int) -> set[Decimal] | None:
        """How far that balance may be from the one in the run, for the day of a line that is not in doubt:
        not at all, unless its lines run on in several orders. None if not all of those are known."""
        for group, used in self.undecided:
            if line in group.lines(used):
                moved = {o.side(-way) - used.side(-way) for o in group.options}
                return None if group.untried else {ZERO, *moved}
        return {ZERO}


def _breaks(
    lines: list[StatementLine], low: int, high: int, unsettled: set[StatementLine], beside: _Beside
) -> list[Finding]:
    """Each stated balance that does not follow from the one before it, with a line of the period
    (``lines[low:high]``) at either end or between them. Not across an unsettled line of the period: one
    that may be there twice proves nothing about the balances around it. Across those outside it only if
    the balances do not run on whichever of them are one: then a statement is missing all the same."""
    moved = list(accumulate((line.amount for line in lines), initial=ZERO))
    doubts = list(accumulate((line in unsettled for line in lines), initial=0))

    def openings(i: int, balance: Decimal, way: int) -> set[Decimal] | None:
        """What the balance stated on line ``i``, the nearest to an edge, may make the one before
        ``lines[0]``; None if that cannot be told."""
        day = lines[i].date
        doubtful = [s for s in (lines[i:low] if way == 1 else lines[high : i + 1]) if s in unsettled]
        if not doubtful:
            others = beside.settled(lines[i], way)
            return None if others is None else {balance - moved[i + 1] + other for other in others}
        if any(s.date != day for s in doubtful):  # on a day for which no balance is stated
            return None
        at = bisect_right(lines, day, key=_date) if way == 1 else bisect_left(lines, day, key=_date)
        possible = beside.in_doubt(day, way)
        return None if possible is None else {there - moved[at] for there in possible}

    found = []
    for (i, balance), (j, later) in pairwise(_stated(lines)):
        implied = later - (moved[j + 1] - moved[i + 1])
        if implied == balance or i >= high or j < low:
            continue
        if doubts[j + 1] > doubts[i]:
            if doubts[min(high, j + 1)] > doubts[max(low, i)]:
                continue
            before, after = openings(i, balance, 1), openings(j, later, -1)
            if before is None or after is None or not before.isdisjoint(after):
                continue
        found.append(Finding(BREAK, (lines[i], lines[j]), (balance, implied)))
    return found


@dataclass
class _Doubt:
    """What the orders left open leave open: the balance before the period, after it, and the lines."""

    opening: bool = False
    closing: bool = False
    lines: list[StatementLine] = field(default_factory=list)


def _doubt(undecided: Undecided, period: list[StatementLine], breaks: list[Finding], usable: bool) -> _Doubt:
    """Whether another order would give another opening or closing balance, or another break.
    A run that is not ``usable`` has no opening or closing balance to doubt."""
    doubt = _Doubt()
    first, last = period[0], period[-1]
    broken = {line for f in breaks for line in f.lines}
    for group, used in undecided:
        lines = group.lines(used)
        days = {s.date for s in lines if s in broken}
        if not usable:
            doubt.lines += [s for s in lines if s.date in days]
            continue
        others = (group.lines(o) for o in group.options if o is not used)
        ways = [
            [s for s in way if first.date <= s.date <= last.date]
            for way in (lines, *islice(others, MAX_COMPARED))
        ]
        openings = {None if s.balance is None else s.balance - s.amount for way in ways for s in way[:1]}
        closings = {s.balance for way in ways for s in way[-1:]}
        unseen = group.untried or len(group.options) > len(ways)
        if ways[0][:1] == [first] and (unseen or len(openings) > 1):
            doubt.opening = True
            days.add(first.date)
        if ways[0][-1:] == [last] and (unseen or len(closings) > 1):
            doubt.closing = True
            days.add(last.date)
        doubt.lines += [s for s in lines if s.date in days]
    return doubt


def _set_aside(blocks: list[_Block]) -> list[StatementLine]:
    """Every copy that is not the one kept, in upload order."""
    copies = [c for b in blocks for same in b.copies for c in sorted(same, key=lambda c: c[0])[1:]]
    copies += [c for b in blocks for c in b.aside]
    return [line for _, line in sorted(copies, key=lambda c: (c[0], c[1].line))]


def build_run(
    statements: Sequence[Sequence[StatementLine]],
    start: date,
    end: date,
    ordered: Collection[int] = (),
    steps: int | None = None,
) -> StatementRun:
    """The run of the period ``start`` to ``end`` that ``statements`` (each a statement's lines as it
    lists them, in upload order) form, and what is to be said about it. Those whose positions are in
    ``ordered`` are known to be oldest first, by more than their lines. It may take MAX_STEPS, or what another
    run left of them (``steps``); what breaks such a run names is not looked into, as it is made for its lines."""
    taken = _Steps(steps)
    blocks, still, untried = _assemble(_blocks(statements, ordered), taken)
    run, by_fit = _arrange(blocks, still.loose)
    lines = _lines(run)
    low = bisect_left(lines, start, key=_date)
    high = bisect_right(lines, end, key=_date)
    period = lines[low:high]
    if not period:
        return StatementRun((), (Finding(EMPTY),), usable=False, steps_left=taken.left)

    unsettled = _unsettled(blocks, still, lines, start, end)
    # Two blocks in doubt are both in the run. If they lie within one day, that alone makes gaps there.
    unproven = unsettled | {s for s in period if s.date in still.crowded}

    def broken(run: Run) -> tuple[Undecided, list[Finding], list[Finding]]:
        """Each group for which more than one order is left, with the one used; the breaks; and those of them
        between two lines of the period."""
        undecided = [(group, used) for group, used in run if used and group.undecided]
        breaks = _breaks(_lines(run), low, high, unproven, _Beside(blocks, still.loose, undecided))
        return undecided, breaks, [f for f in breaks if all(start <= s.date <= end for s in f.lines)]

    undecided, breaks, inside = broken(run)
    in_doubt = [s for s in period if s in unsettled]
    if untried and not in_doubt:
        # Which statements are joined first may decide what the others show. So nothing is known of any run in
        # which a search was given up, also if no line of the period is in doubt. Then those of the two are named.
        a, b = untried
        both = _Open()
        both.add(a, b, a.stated_ids & b.stated_ids)
        unsettled = both.lines()
        in_doubt = [s for s in (*a.lines, *b.lines) if s in unsettled]
    usable = not (inside or in_doubt)
    if steps is None and (breaks if usable else inside):
        named = broken(_fewest(run, (start, end) if usable else None, taken.left))
        if usable or in_doubt or named[2]:  # an unknown run always says why it is that
            undecided, breaks, inside = named
    breaks = breaks if usable else inside  # when unknown, only what makes it so
    doubt = _doubt(undecided, period, breaks, usable)
    stated = [i for i, _ in _stated(lines)] or [high]
    unchecked = [s for i, s in enumerate(period, low) if s.balance is None and not stated[0] < i < stated[-1]]
    repeated = [s for s in _set_aside(blocks) if start <= s.date <= end]
    # Between two days with a stated balance the lines have to add up: there a missing statement shows as a break.
    days = [s.date for s in lines if s.balance is not None]
    by_fit = {s for s in by_fit if not days[0] < s.date < days[-1]}.difference(unchecked)
    placed = [s for s in period if s in by_fit]
    if usable:
        others = [(REPEATED, repeated), (UNCHECKED, unchecked), (ORDER, doubt.lines), (PLACED, placed)]
    else:
        others = [(UNSETTLED, in_doubt), (ORDER, doubt.lines)]
    findings = [*breaks, *(Finding(name, tuple(found)) for name, found in others if found)]
    return StatementRun(
        tuple(period),
        tuple(findings),
        usable,
        opening_settled=not doubt.opening,
        closing_settled=not doubt.closing,
        steps_left=taken.left,
    )
