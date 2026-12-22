"""One continuous run of bank statement lines out of a client's uploaded statements (ISS-0056).

The contract is tests/scenarios/au/test_ledger_vs_feed_au.py, "The bank statements": put the lines in
the bank's order, count a line that two statements share once, and check that every stated balance
follows from the stated balance before it. This module is pure: no I/O, no text for the user.

1. **Direction** (:func:`_read`). Each statement is read oldest first. Its dates show its direction;
   where they cannot (all one day, or in neither order) its balances do. When the balances run on both
   ways the statement is kept as *undirected* and step 3 looks for evidence around it.
2. **Overlaps** (:func:`_assemble`). Statements that share lines are joined into one block: one whole
   inside the other, or the end of one being the start of the other, compared as sequences of (date,
   amount, balance) with at least one balance stated in the shared part; or two whole statements that
   are the same, balances or not. A statement joins a block at one place only, so two of its own lines
   are never merged. Where partial overlaps contradict each other, or leave a line that may be a repeat
   without a balance to tell, the statements are not joined and the shared lines are unsettled.
3. **Order** (:func:`_arrange`). Blocks follow each other by date. Several blocks of one day are put in
   the order in which their balances run on. What the blocks before and after rule out is dropped; if
   more than one order is left, no figure that depends on it is given.
4. **Checks** (:func:`build_run`), on the lines of the period and what they are measured against.

Nothing depends on the upload order except which copy of a shared line is kept: the first uploaded.

Cost, for N lines on S statements: O(N log N) for sorting, and per pair of statements that share a
stated line a linear scan (Knuth-Morris-Pratt) of the days both cover, however often lines repeat. So
one more upload costs at most a scan of what is there; pairs with no day in common cost a comparison.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal
from itertools import accumulate, islice, pairwise, product

from app.reconcile.ledger_vs_feed_sources import StatementLine

BREAK = "balances_do_not_run_on"
UNSETTLED = "repeat_not_settled"
EMPTY = "no_line_in_period"
REPEATED = "repeated_lines"
UNCHECKED = "balance_not_stated"
ORDER = "line_order_not_settled"  # Lodgr's own: the contract leaves this case unruled

ZERO = Decimal(0)
MAX_READINGS = 8
MAX_COMPARED = 16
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
    False when the first (last) line depends on an order nothing settles."""

    lines: tuple[StatementLine, ...]
    findings: tuple[Finding, ...]
    usable: bool
    opening_settled: bool = True
    closing_settled: bool = True


@dataclass(eq=False)
class _Block:
    """Consecutive lines, oldest first. ``ids[i]`` stands for the i-th line's (date, amount, balance)
    and ``copies[i]`` holds that line on every statement that has it."""

    ids: list[int]
    copies: list[list[Copy]]
    dates: list[date]
    stated: set[int]  # the ids that state a balance
    directed: bool  # False: read the other way round (within each day) it would do as well

    @property
    def lines(self) -> list[StatementLine]:
        return [min(copies, key=lambda c: c[0])[1] for copies in self.copies]

    def flipped(self) -> _Block:
        order = sorted(reversed(range(len(self.ids))), key=self.dates.__getitem__)
        ids, copies = [self.ids[i] for i in order], [self.copies[i] for i in order]
        return _Block(ids, copies, self.dates, self.stated, self.directed)

    def readings(self) -> list[_Block]:
        """The block, and its other reading when it is undirected and that is a different one."""
        if self.directed or (other := self.flipped()).ids == self.ids:
            return [self]
        return [self, other]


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


def _read(lines: Sequence[StatementLine]) -> tuple[list[StatementLine], bool]:
    """The statement's lines oldest first, and whether that direction is shown (else it is as listed)."""
    dates = [line.date for line in lines]
    oldest_first = sorted(lines, key=lambda s: s.date)
    newest_first = sorted(reversed(lines), key=lambda s: s.date)
    if dates[0] != dates[-1]:
        if dates == sorted(dates):
            return oldest_first, True
        if dates == sorted(dates, reverse=True):
            return newest_first, True
    forward, backward = _runs_on(oldest_first), _runs_on(newest_first)
    if backward and not forward:
        return newest_first, True
    return oldest_first, not backward


# -- 2. Overlaps -----------------------------------------------------------------------------------


def _blocks(statements: Sequence[Sequence[StatementLine]]) -> list[_Block]:
    """One block per distinct statement; statements whose lines are all the same share one."""
    read = [(n, *_read(lines)) for n, lines in enumerate(statements) if lines]
    keys = {(s.date, s.amount, s.balance) for _, lines, _ in read for s in lines}
    # Numbered by content, not by upload, so that sorting by id is the same whatever came first.
    ranked = sorted(keys, key=lambda k: (k[0], k[1], k[2] is None, k[2] or ZERO))
    number = {key: i for i, key in enumerate(ranked)}
    blocks: dict[tuple[int, ...], _Block] = {}
    for n, lines, directed in read:
        ids = [number[(s.date, s.amount, s.balance)] for s in lines]
        same = blocks.get(tuple(ids))
        if same is not None:
            for copies, line in zip(same.copies, lines, strict=True):
                copies.append((n, line))
            continue
        stated = {i for i, s in zip(ids, lines, strict=True) if s.balance is not None}
        copies_of = [[(n, line)] for line in lines]
        blocks[tuple(ids)] = _Block(ids, copies_of, [s.date for s in lines], stated, directed)
    return list(blocks.values())


def _start_in(outer: _Block, inner: _Block) -> int | None:
    """Where ``inner`` starts in ``outer`` if from there on the two agree until one of them ends, with
    a stated balance in the shared part: ``inner`` whole if possible, else the longest shared end."""
    if inner.dates[0] < outer.dates[0]:
        return None
    low = bisect_left(outer.dates, inner.dates[0])
    high = bisect_right(outer.dates, inner.dates[-1])
    text = outer.ids[low:high]
    pattern = inner.ids[: bisect_right(inner.dates, outer.dates[-1])]
    whole = len(pattern) == len(inner.ids)

    back = [0] * len(pattern)  # Knuth-Morris-Pratt: how much of a match survives a mismatch
    k = 0
    for i in range(1, len(pattern)):
        while k and pattern[i] != pattern[k]:
            k = back[k - 1]
        k += pattern[i] == pattern[k]
        back[i] = k
    k = 0
    for i, x in enumerate(text):
        if k == len(pattern):
            k = back[k - 1]
        while k and pattern[k] != x:
            k = back[k - 1]
        k += pattern[k] == x
        if whole and k == len(pattern):
            return low + i + 1 - k
    if high < len(outer.ids) or outer.stated.isdisjoint(pattern[:k]):
        return None
    return high - k


def _merge(outer: _Block, inner: _Block, at: int) -> _Block:
    """``outer`` with ``inner`` laid over it from position ``at``, and what sticks out appended.
    ``outer`` itself is changed; neither block is used on its own after this."""
    shared = min(len(outer.ids) - at, len(inner.ids))
    for i in range(shared):
        outer.copies[at + i] += inner.copies[i]
    outer.ids += inner.ids[shared:]
    outer.copies += inner.copies[shared:]
    outer.dates += inner.dates[shared:]
    outer.stated |= inner.stated
    outer.directed = outer.directed or inner.directed
    return outer


def _twins(outer: _Block, inner: _Block, at: int) -> bool:
    """Whether the parts the two do not share have a line of one date and amount, blank on either."""
    shared = len(outer.ids) - at
    here: defaultdict[tuple[date, Decimal], set[bool]] = defaultdict(set)
    for copies in outer.copies[:at]:
        line = copies[0][1]
        here[(line.date, line.amount)].add(line.balance is None)
    rest = (copies[0][1] for copies in inner.copies[shared:])
    return any(
        (blank := here.get((line.date, line.amount))) and (line.balance is None or True in blank)
        for line in rest
    )


def _join(a: _Block, b: _Block, disputed: set[int]) -> _Block | None:
    """The two blocks as one if they share lines. None if they do not, or if they could be laid over
    each other in two ways that leave different lines, or one that leaves a possible repeat: the ids
    they share are then ``disputed``."""
    if a.dates[-1] < b.dates[0] or b.dates[-1] < a.dates[0] or a.stated.isdisjoint(b.stated):
        return None
    pairs = [(a, other) for other in b.readings()]
    if len(pairs) == 1:
        pairs = [(other, b) for other in a.readings()]
    partial: list[tuple[_Block, _Block, int]] = []
    for x, y in pairs:
        for outer, inner in ((x, y), (y, x)):
            at = _start_in(outer, inner)
            if at is None:
                continue
            if at + len(inner.ids) <= len(outer.ids):
                return _merge(outer, inner, at)
            partial.append((outer, inner, at))
    # An overlap must leave no possible repeat on either side of it: [p blank, q 100.00] may go on
    # backwards from [p 90.00, q 100.00], or be its last two lines with a balance left out.
    if len(partial) == 1 and not _twins(*partial[0]):
        return _merge(*partial[0])
    if partial:
        disputed |= a.stated & b.stated
    return None


def _assemble(blocks: list[_Block]) -> tuple[list[_Block], set[int]]:
    """Join every two blocks that share lines, until none do; and the ids in dispute. Undirected
    blocks come last, so that they meet those that can show their direction."""
    joined: list[_Block] = []
    disputed: set[int] = set()
    for block in sorted(blocks, key=lambda b: (not b.directed, b.dates[0], b.dates[-1], b.ids)):
        current, i = block, 0
        while i < len(joined):
            merged = _join(joined[i], current, disputed)
            if merged is None:
                i += 1
            else:  # it may now reach a block it did not reach before
                del joined[i]
                current, i = merged, 0
        joined.append(current)
    return joined, disputed


# -- 3. Order --------------------------------------------------------------------------------------


Ends = dict[_Block, tuple[Decimal, Decimal]]  # the balances before and after each block


@dataclass(frozen=True)
class _Option:
    """One way to order a group, with the balances before and after it."""

    opening: Decimal
    closing: Decimal
    stated: tuple[_Block, ...]  # begun at ``turn``, for a circuit that may begin at any balance
    turn: int = 0
    blanks_first: bool = False


@dataclass
class _Group:
    """The blocks that lie within one and the same day, whose order their dates do not show; or one
    block of several days."""

    blank: tuple[_Block, ...]  # those that state no balance
    options: list[_Option]  # orders of those that do; empty when there are none
    untried: bool = False  # there may be more orders than ``options`` lists

    @property
    def undecided(self) -> bool:
        return self.untried or len(self.options) > 1

    def lines(self, option: _Option | None) -> list[StatementLine]:
        blocks = option.stated[option.turn :] + option.stated[: option.turn] if option else ()
        blocks = self.blank + blocks if option and option.blanks_first else blocks + self.blank
        return [line for block in blocks for line in block.lines]


def _net(blocks: Iterable[_Block]) -> Decimal:
    return sum((copies[0][1].amount for b in blocks for copies in b.copies), ZERO)


def _stated(lines: Iterable[StatementLine]) -> list[tuple[int, Decimal]]:
    """The position and balance of each line that states one."""
    return [(i, line.balance) for i, line in enumerate(lines) if line.balance is not None]


def _ends(block: _Block) -> tuple[Decimal, Decimal]:
    """The balances before and after a block that states one, from its first and last stated balance."""
    lines = [copies[0][1] for copies in block.copies]
    stated = _stated(lines)
    (first, opening), (last, closing) = stated[0], stated[-1]
    before = sum((s.amount for s in lines[: first + 1]), ZERO)
    after = sum((s.amount for s in lines[last + 1 :]), ZERO)
    return opening - before, closing + after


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


def _orders(blocks: tuple[_Block, ...]) -> tuple[bool, list[_Option]]:
    """The orders in which these blocks, each read as given, run on, and True; or one that does not."""
    ends = {b: _ends(b) for b in blocks}
    surplus = Counter(opening for opening, _ in ends.values())
    surplus.subtract(closing for _, closing in ends.values())
    start = min((v for v, n in surplus.items() if n > 0), default=None)
    walk = _chain(ends, min(surplus) if start is None else start)
    runs_on = all(ends[x][1] == ends[y][0] for x, y in pairwise(walk))
    if start is not None or not runs_on:
        return runs_on, [_Option(ends[walk[0]][0], ends[walk[-1]][1], walk)]
    # They come back to the balance they began at, so any balance on the way may be the first.
    turns: dict[Decimal, int] = {}
    for i, block in enumerate(walk):
        turns.setdefault(ends[block][0], i)
    return True, [_Option(v, v, walk, turn) for v, turn in turns.items()]


def _group(blocks: list[_Block]) -> _Group:
    """The orders of the blocks that their own balances allow."""
    blank = tuple(b for b in blocks if not b.stated)
    stated = [b for b in blocks if b.stated]
    if not stated:
        return _Group(blank, [])
    # Each way to read the undirected ones; only the first MAX_READINGS, as they double with each.
    ways = list(islice(product(*(b.readings() for b in stated)), MAX_READINGS + 1))
    tried = [_orders(way) for way in ways[:MAX_READINGS]]
    good = any(runs_on for runs_on, _ in tried)
    options = [o for runs_on, found in tried if runs_on is good for o in found]
    if blank:
        net = _net(blank)
        first = [replace(o, opening=o.opening - net, blanks_first=True) for o in options]
        options = [replace(o, closing=o.closing + net) for o in options] + first
    return _Group(blank, options, untried=len(ways) > MAX_READINGS)


def _arrange(blocks: list[_Block]) -> tuple[list[StatementLine], list[tuple[_Group, _Option]]]:
    """All lines in run order, and each group for which more than one order is left, with the one used."""
    groups: list[_Group] = []
    same_day: list[_Block] = []
    for block in sorted(blocks, key=lambda b: (b.dates[0], b.dates[-1], b.ids)):
        if same_day and not (same_day[0].dates[0] == same_day[0].dates[-1] == block.dates[-1]):
            groups.append(_group(same_day))
            same_day = []
        same_day.append(block)
    if same_day:
        groups.append(_group(same_day))

    # Keep the orders that follow from one still possible before, then those that lead to one after.
    known: set[Decimal] = set()
    for group in groups:
        if group.options:
            group.options = [o for o in group.options if o.opening in known] or group.options
            known = {o.closing for o in group.options}
        else:
            known = {v + _net(group.blank) for v in known}
    known = set()
    for group in reversed(groups):
        if group.options:
            group.options = [o for o in group.options if o.closing in known] or group.options
            known = {o.opening for o in group.options}
        else:
            known = {v - _net(group.blank) for v in known}

    lines: list[StatementLine] = []
    undecided: list[tuple[_Group, _Option]] = []
    current: Decimal | None = None
    for group in groups:
        if not group.options:
            current = None if current is None else current + _net(group.blank)
            lines += group.lines(None)
            continue
        used = next((o for o in group.options if o.opening == current), group.options[0])
        current = used.closing
        lines += group.lines(used)
        if group.undecided:
            undecided.append((group, used))
    # Blocks that cover the same days without sharing their lines are interleaved by date.
    return sorted(lines, key=lambda s: s.date), undecided


# -- 4. Checks -------------------------------------------------------------------------------------


def _unsettled(blocks: list[_Block], disputed: set[int], start: date, end: date) -> set[StatementLine]:
    """The period's lines that may be a line of another block too: same date and amount, and a blank
    balance on either (or an overlap in dispute), so that no balance tells whether they are one."""
    alike: defaultdict[tuple[date, Decimal], list[tuple[int, int, StatementLine]]] = defaultdict(list)
    for n, block in enumerate(blocks):
        for i, line in zip(block.ids, block.lines, strict=True):
            if start <= line.date <= end:
                alike[(line.date, line.amount)].append((n, i, line))
    found: set[StatementLine] = set()
    for lines in alike.values():
        everywhere = {n for n, _, _ in lines}
        if len(everywhere) == 1:
            continue
        blank_in = {n for n, _, line in lines if line.balance is None}
        in_blocks = Counter(i for i, _ in {(i, n) for n, i, _ in lines})
        for n, i, line in lines:
            blank_elsewhere = len(blank_in) > (n in blank_in)
            if line.balance is None or blank_elsewhere or (i in disputed and in_blocks[i] > 1):
                found.add(line)
    return found


def _breaks(lines: list[StatementLine], low: int, high: int, unsettled: set[StatementLine]) -> list[Finding]:
    """Each stated balance that does not follow from the one before it, with a line of the period
    (``lines[low:high]``) at either end or between them. Not across an unsettled line: one that may be
    there twice proves nothing about the balances around it."""
    moved = list(accumulate((line.amount for line in lines), initial=ZERO))
    doubts = list(accumulate((line in unsettled for line in lines), initial=0))
    found = []
    for (i, balance), (j, later) in pairwise(_stated(lines)):
        implied = later - (moved[j + 1] - moved[i + 1])
        if implied != balance and i < high and j >= low and doubts[j + 1] == doubts[i]:
            found.append(Finding(BREAK, (lines[i], lines[j]), (balance, implied)))
    return found


@dataclass
class _Doubt:
    """What the orders left open leave open: the balance before the period, after it, and the lines."""

    opening: bool = False
    closing: bool = False
    lines: list[StatementLine] = field(default_factory=list)


def _doubt(
    undecided: list[tuple[_Group, _Option]], period: list[StatementLine], breaks: list[Finding], usable: bool
) -> _Doubt:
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
        # Two orders of a circuit never give one balance, so a few of them stand for all.
        others = (group.lines(o) for o in group.options if o is not used)
        ways = [
            [s for s in way if first.date <= s.date <= last.date]
            for way in (lines, *islice(others, MAX_COMPARED))
        ]
        openings = {None if s.balance is None else s.balance - s.amount for way in ways for s in way[:1]}
        closings = {s.balance for way in ways for s in way[-1:]}
        if ways[0][:1] == [first] and (group.untried or len(openings) > 1):
            doubt.opening = True
            days.add(first.date)
        if ways[0][-1:] == [last] and (group.untried or len(closings) > 1):
            doubt.closing = True
            days.add(last.date)
        doubt.lines += [s for s in lines if s.date in days]
    return doubt


def _set_aside(blocks: list[_Block]) -> list[StatementLine]:
    """Every copy that is not the one kept, in upload order."""
    copies = (c for b in blocks for same in b.copies for c in sorted(same, key=lambda c: c[0])[1:])
    return [line for _, line in sorted(copies, key=lambda c: (c[0], c[1].line))]


def build_run(statements: Sequence[Sequence[StatementLine]], start: date, end: date) -> StatementRun:
    """The run of the period ``start`` to ``end`` that ``statements`` (each a statement's lines as it
    lists them, in upload order) form, and what is to be said about it."""
    blocks, disputed = _assemble(_blocks(statements))
    lines, undecided = _arrange(blocks)
    low = bisect_left(lines, start, key=lambda s: s.date)
    high = bisect_right(lines, end, key=lambda s: s.date)
    period = lines[low:high]
    if not period:
        return StatementRun((), (Finding(EMPTY),), usable=False)

    unsettled = _unsettled(blocks, disputed, start, end)
    breaks = _breaks(lines, low, high, unsettled)
    inside = [f for f in breaks if all(start <= s.date <= end for s in f.lines)]
    usable = not (inside or unsettled)
    breaks = breaks if usable else inside  # when unknown, only what makes it so
    doubt = _doubt(undecided, period, breaks, usable)
    stated = [i for i, _ in _stated(lines)] or [high]
    unchecked = [s for i, s in enumerate(period, low) if s.balance is None and not stated[0] < i < stated[-1]]
    repeated = [s for s in _set_aside(blocks) if start <= s.date <= end]
    if usable:
        others = [(REPEATED, repeated), (UNCHECKED, unchecked), (ORDER, doubt.lines)]
    else:
        others = [(UNSETTLED, [s for s in period if s in unsettled]), (ORDER, doubt.lines)]
    findings = [*breaks, *(Finding(name, tuple(found)) for name, found in others if found)]
    return StatementRun(tuple(period), tuple(findings), usable, not doubt.opening, not doubt.closing)
