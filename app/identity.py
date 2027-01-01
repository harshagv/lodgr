"""Users, roles and API tokens (tests/m3_support.py items 1-3).

Tokens (CLAUDE.md "API tokens", human decision 2026-12-02): ``lodgr_`` plus 256 bits from
``secrets``. Only the unkeyed SHA-256 of a token is stored. It is not keyed with LODGR_SECRET_KEY,
so rotating that key never invalidates tokens; a token is a high-entropy random secret, so a fast
hash is enough and no password KDF is needed. A token is looked up by its hash (unique index) and
the stored digest is compared with ``hmac.compare_digest``. The plaintext exists only in the
``IssuedToken`` handed back once to the caller that created it (kept out of its repr).

The firm of a request comes from its token's row, never from a header.

Client users (CLAUDE.md "Client users", ISS-0032): a ``client``-role user belongs to exactly one
client of their firm (``check_client``) and reaches only that client (``client_scope``).

Memberships (ISS-0035, ISS-0130; CLAUDE.md "Approval policy", 2026-12-04): a membership is its body
and normalised number (``membership_key``), so ICAI 990001, 99-0001, 990 001 and the same digits of
another script are one membership and CPA 990001 another. Within a firm one user holds it: the unique
constraint on ``MembershipHolder`` decides, also between concurrent transactions on PostgreSQL, and a
write it refuses is answered with ``MembershipTaken`` (409) like the early ``check_membership``. The
history ``UserMembership`` keeps every membership a user has held, as entered. The four-eyes rule works
its keys out from what was entered, each time it is asked; those in ``MembershipHolder`` are stored, and
every start puts them right (``backfill_membership_holders``).

Concurrency on PostgreSQL (ISS-0049, ISS-0050; SQLite serialises every transaction with BEGIN
IMMEDIATE). Every request that authenticates takes its user's lock in shared mode
(``pg_advisory_xact_lock_shared``) before it reads its token and user rows, and holds it until it
ends; ``change_role`` and ``revoke_token`` take the lock of the user they change (for a token, its
owner) in exclusive mode (``pg_advisory_xact_lock``) before anything else, then read their row again.
So a role change or a revocation racing a request of that user waits for it to commit, or commits
first and the request, which reads its rows after it, sees the change (401 / 403 as fresh).
PostgreSQL's lock manager queues a new shared request behind a waiting exclusive one, so a change
waits only for the requests already in flight when it was sent: a request sent after it is ordered
after it, however many the user keeps sending (ISS-0050; a row lock, which ISS-0049 used alone, lets
new share lockers overtake a waiting updater). The row locks stay as a second line (FOR SHARE in
``authenticate``, FOR NO KEY UPDATE in ``_lock_for_change``); behind the advisory lock they never
wait for a request of the user being changed.

One lock per user, not one per token as well: a token's requests are all requests of its owner
(``ApiToken.user_id`` never changes), so a revocation waits for them; it also waits for the owner's
requests with their other tokens, which is the price of a request holding one advisory lock only. A
request therefore never waits for an advisory lock while holding one (``authenticate`` runs first in
its transaction), so no request that does not change a user or token can be in a lock cycle.

Key (``_user_lock_key``): the two-int4 advisory key space, (``_PG_USER_LOCK_CLASS``, the first 32
bits of SHA-256 of the user id as a signed int). PostgreSQL keeps that space apart from the bigint
keys (the audit chain's ``audit._PG_LOCK_KEY``, ``db._PG_START_LOCK_KEY``), so they never collide.
Two users whose ids share the 32 bits share a lock: that only serialises their requests and changes
more than needed (and can turn two changes of them into a 409 cycle), never lets one through early.

Two changes that each wait for the other's shared lock (two partners demoting each other, or
revoking each other's tokens, at once, or one user's two requests changing their own row) are a
deadlock PostgreSQL breaks by aborting one (SQLSTATE 40P01, for advisory and row locks alike): that
one is refused with ``ConcurrentChange`` (409), having written nothing, and the other commits. A
change of the requester's own row or token upgrades the shared lock it holds; PostgreSQL grants that
ahead of changes queued behind it, so it waits only for the user's other requests in flight.

A firm keeps a partner (ISS-0036). The role of partner is taken from somebody only while the firm has another one, or
else the change is refused with ``LastPartner`` (409). Two partners who step down at the same moment each lock only
themselves, so such a change locks the firm's row too before it looks for the other one (``_check_partner_left``): the
second waits, and then sees what the first has done. It does so once it has the lock and the row of the user it
changes, and before it writes. So whoever holds the firm's row waits for no user's lock, and FOR NO KEY UPDATE lets the
foreign keys of the firm's new rows pass: nobody it can wait for waits for it. ``bootstrap_partner`` locks that row
first of all (FOR UPDATE), and no user.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
import secrets
import unicodedata
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from functools import partial
from typing import Annotated, Any

from pydantic import AfterValidator, StringConstraints
from pydantic_core import PydanticKnownError
from sqlalchemy import ColumnElement, and_, delete, false, select, text, true
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import QueryableAttribute, Session

from app import audit
from app.db import is_postgres
from app.models import (
    ApiToken,
    AuditEvent,
    Client,
    MembershipHolder,
    Tenant,
    User,
    UserMembership,
    new_id,
    utcnow,
)

log = logging.getLogger("lodgr.identity")

TOKEN_PREFIX = "lodgr_"  # noqa: S105 - a public prefix, not a secret
_TOKEN_BYTES = 32  # 256 bits; token_urlsafe gives 43 characters
_TOKEN_SHAPE = re.compile(rf"^{TOKEN_PREFIX}[A-Za-z0-9_-]{{43}}$")
_MEMBERSHIP_KEY_LENGTH = 96  # what MembershipHolder.membership_key has room for
# backfill_membership_holders waits with it for whoever is changing a row, and until it ends nobody else can.
_PG_HOLDERS_LOCK = text("LOCK TABLE membership_holders IN SHARE ROW EXCLUSIVE MODE")
_PG_DEADLOCK_DETECTED = "40P01"  # SQLSTATE deadlock_detected
# The first key of every user's advisory lock in the two-int4 key space (module docstring); arbitrary,
# fixed. That space is apart from the bigint keys (audit._PG_LOCK_KEY, db._PG_START_LOCK_KEY).
_PG_USER_LOCK_CLASS = 7_316_050
_PG_USER_LOCK_SHARED = text(
    "SELECT pg_advisory_xact_lock_shared(CAST(:class AS integer), CAST(:key AS integer))"
)
_PG_USER_LOCK_EXCLUSIVE = text("SELECT pg_advisory_xact_lock(CAST(:class AS integer), CAST(:key AS integer))")


class Role(StrEnum):
    PARTNER = "partner"  # signs; the only role that manages users
    MANAGER = "manager"  # approves
    PREPARER = "preparer"
    ARTICLE = "article"
    CLIENT = "client"  # uploads and confirms
    VIEWER = "viewer"  # reads only


class MembershipBody(StrEnum):
    ICAI = "ICAI"
    CPA = "CPA"
    TPB = "TPB"


_MEMBERSHIP_NUMBER_LENGTH = 32  # characters, as every column that keeps one


def _fits_as_stored(number: str) -> str:
    """The length that counts is that of the number in capital letters, as it is stored: ß becomes SS (ISS-0098)."""
    if len(number) > _MEMBERSHIP_NUMBER_LENGTH:
        raise PydanticKnownError("string_too_long", {"max_length": _MEMBERSHIP_NUMBER_LENGTH})
    return number


# No format is checked (tests/m3_support.py item 1); case and surrounding spaces do not make a
# second identity.
MembershipNumber = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, to_upper=True, min_length=1, max_length=_MEMBERSHIP_NUMBER_LENGTH
    ),
    AfterValidator(_fits_as_stored),
]
PersonName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]

SIGNING_ROLES = frozenset({Role.PARTNER, Role.MANAGER})  # must record a membership
PREPARING_ROLES = frozenset({Role.PARTNER, Role.MANAGER, Role.PREPARER, Role.ARTICLE})
STAFF_ROLES = frozenset(Role) - {Role.CLIENT}  # the firm's own people: never scoped to a client
# See every user's whole record in GET /api/users (the user's decision of 2026-12-11, ISS-0033). It names the
# roles that do: any other staff role, one added later too, sees user_id, name and role of each user.
USER_RECORD_ROLES = frozenset({Role.PARTNER, Role.MANAGER})


def client_scope(
    user: User | None, client: ColumnElement[Any] | QueryableAttribute[Any]
) -> ColumnElement[bool]:
    """Per-client tenancy inside a firm (ISS-0032), as a WHERE clause on ``client`` (a column or
    expression holding a client id): true for a staff user and for the header path (no user); for a
    client user, ``client`` is their own client, so a row of any other client (or of none: a NULL
    ``client`` never matches) is filtered out exactly like a row that does not exist. A client user
    without a client (which ``check_client`` no longer lets anyone create) reaches nothing."""
    if user is None or user.role != Role.CLIENT:
        return true()
    if user.client_id is None:
        return false()
    return client == user.client_id


def _plain_digit(ch: str) -> str:
    """0 to 9 for a character of that value, of whatever script; any other character as it is."""
    value = unicodedata.numeric(ch, -1)
    return str(int(value)) if value in range(10) else ch


def membership_key(body: str | None, number: str | None) -> tuple[str, str] | None:
    """The form in which two memberships are compared, for the four-eyes rule and for who holds one: the
    body and the number in capital letters, keeping letters and digits only, each in its plain form. So
    case, spaces, punctuation and accents never make a second identity, nor do the digits of another
    script or letters of another form, such as full width (ISS-0130). None when there is no usable
    membership."""
    if body is None or number is None:
        return None
    # Signs go first and are not spelled out: № 990001 is 990001, not NO990001.
    entered = "".join(ch for ch in number.upper() if ch.isalnum())
    spelled = unicodedata.normalize("NFKD", entered).casefold().upper()  # an accent is now a sign of its own
    # A few Arabic letters are nothing but an accent. They stay if there is nothing else, so that no membership
    # stops being usable.
    plain = "".join(_plain_digit(ch) for ch in spelled if ch.isalnum()) or entered
    if len(plain) > _MEMBERSHIP_KEY_LENGTH:  # one character can stand for 15 letters; keys are only compared
        plain = hashlib.sha256(plain.encode("utf-8")).hexdigest()
    key = (body.strip().upper(), plain)
    return key if all(key) else None


def _record_membership(session: Session, user: User) -> None:
    """Add the user's current membership to their history (once)."""
    if user.membership_body is None or user.membership_number is None:
        return
    held = session.scalar(
        select(UserMembership.seq).where(
            UserMembership.user_id == user.id,
            UserMembership.membership_body == user.membership_body,
            UserMembership.membership_number == user.membership_number,
        )
    )
    if held is None:
        session.add(
            UserMembership(
                tenant_id=user.tenant_id,
                user_id=user.id,
                membership_body=user.membership_body,
                membership_number=user.membership_number,
            )
        )
        session.flush()


def _hold_membership(session: Session, user: User) -> None:
    """Make ``user``'s ``MembershipHolder`` row match their current membership (none when they have
    no usable one). The flush raises IntegrityError when another user of the firm holds it."""
    key = membership_key(user.membership_body, user.membership_number)
    row = session.get(MembershipHolder, user.id)
    if key is None:
        if row is not None:
            session.delete(row)
    elif row is None:
        session.add(
            MembershipHolder(
                user_id=user.id, tenant_id=user.tenant_id, membership_body=key[0], membership_key=key[1]
            )
        )
    else:
        row.membership_body, row.membership_key = key
    session.flush()


@contextmanager
def _membership_write(session: Session, recheck: Callable[[], None]) -> Iterator[None]:
    """Run a user write in a savepoint. If the database refuses it (IntegrityError), the savepoint
    is rolled back and ``recheck`` (``check_membership`` again) runs: on PostgreSQL a transaction
    that read before a concurrent one committed the same membership only finds out here, and the
    answer is then MembershipTaken (409), never a 500. Any other refusal is raised unchanged."""
    try:
        with session.begin_nested():
            yield
    except IntegrityError:
        recheck()
        raise


def _holders_to_write(
    session: Session,
) -> tuple[list[str], list[MembershipHolder], list[tuple[str, str, str]]]:
    """For ``backfill_membership_holders``: the users whose row is not the one of their membership, the rows
    to add when those are gone, and the users who get none."""
    usable = {}  # oldest user first
    for user_id, tenant, body, number in session.execute(
        select(User.id, User.tenant_id, User.membership_body, User.membership_number)
        .where(User.membership_number.is_not(None))
        .order_by(User.created_at, User.id)
    ):
        membership = membership_key(body, number)
        if membership is not None:
            usable[user_id] = (tenant, *membership)
    stored = {
        row.user_id: (row.tenant_id, row.membership_body, row.membership_key)
        for row in session.execute(
            select(
                MembershipHolder.user_id,
                MembershipHolder.tenant_id,
                MembershipHolder.membership_body,
                MembershipHolder.membership_key,
            )
        )
    }
    holders = {key: user_id for user_id, key in stored.items() if usable.get(user_id) == key}
    outdated = [user_id for user_id, key in stored.items() if holders.get(key) != user_id]
    missing, twins = [], []
    for user_id, key in usable.items():
        holder = holders.setdefault(key, user_id)
        tenant, body, number = key
        if holder != user_id:
            twins.append((tenant, user_id, holder))
        elif stored.get(user_id) != key:
            missing.append(
                MembershipHolder(
                    user_id=user_id, tenant_id=tenant, membership_body=body, membership_key=number
                )
            )
    return outdated, missing, twins


def backfill_membership_holders(session: Session) -> list[tuple[str, str, str]]:
    """Give every user with a usable membership the ``MembershipHolder`` row that belongs to it: one from before
    ISS-0035 has none, and a row from before ISS-0130 can have a key that ``membership_key`` gives no longer.
    Who has the right row keeps it, then the oldest user comes first.

    A user whose membership another user of the firm holds is not merged or changed: they keep their access and
    their membership as entered, have no row, and are returned and logged as ``(tenant_id, user_id, holder's
    user_id)``, once per startup until a partner gives one of the two another membership (until then changing the
    one without a row answers 409, unless they are given another in it). Safe to run repeatedly, concurrently and
    beside requests; where every row is right it writes and locks nothing."""
    outdated, missing, twins = _holders_to_write(session)
    if is_postgres(session) and (outdated or missing):
        session.execute(_PG_HOLDERS_LOCK)
        outdated, missing, twins = _holders_to_write(session)
    if outdated:
        session.execute(delete(MembershipHolder).where(MembershipHolder.user_id.in_(outdated)))
    session.add_all(missing)
    session.flush()
    for tenant, user_id, holder in twins:
        log.warning(
            "firm %s: user %s holds the same membership (however written) as user %s; nothing was merged, and"
            " neither can approve what the other prepared: a partner should give one of them their own"
            " membership (ISS-0035)",
            tenant,
            user_id,
            holder,
        )
    return twins


def memberships_held(session: Session, tenant_id: str, user_ids: list[str]) -> set[tuple[str, str]]:
    """Every membership (as ``membership_key``) that any of ``user_ids`` holds or has held."""
    if not user_ids:
        return set()
    rows = [
        *session.execute(
            select(UserMembership.membership_body, UserMembership.membership_number).where(
                UserMembership.tenant_id == tenant_id, UserMembership.user_id.in_(user_ids)
            )
        ),
        *session.execute(
            select(User.membership_body, User.membership_number).where(
                User.tenant_id == tenant_id, User.id.in_(user_ids)
            )
        ),
    ]
    return {key for body, number in rows if (key := membership_key(body, number)) is not None}


class MembershipRequired(ValueError):
    """A partner or manager needs a membership body and number (and one is never given alone)."""


class MembershipTaken(ValueError):
    """Another user of the firm already holds this membership (body, number)."""


class ClientIdInvalid(ValueError):
    """``client_id`` is set exactly when the role is client: missing for a client user, or given
    for a staff user."""


class UnknownClient(LookupError):
    """The firm has no such client (another firm's client looks the same)."""


class LastPartner(RuntimeError):
    """The change would leave the firm without a partner, and with nobody who can manage its users."""


class BootstrapRefused(RuntimeError):
    pass


class ConcurrentChange(RuntimeError):
    """PostgreSQL aborted this change to break a lock cycle with another change made at the same
    time (module docstring). Nothing of it is kept; sent again, it gets the answer the state then
    gives."""


@contextmanager
def _deadlock_refused() -> Iterator[None]:
    """Turn PostgreSQL's deadlock abort of the statements inside into ``ConcurrentChange``. The
    caller must then end the transaction (the API's request transaction rolls back)."""
    try:
        yield
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) != _PG_DEADLOCK_DETECTED:
            raise
        raise ConcurrentChange(
            "another change to these users or tokens was made at the same time; nothing was changed,"
            " send the request again"
        ) from exc


def _user_lock_key(user_id: str) -> int:
    """The second key of ``user_id``'s advisory lock: the first 32 bits of SHA-256 of the id, as a
    signed int4 (deterministic across processes, unlike ``hash``)."""
    return int.from_bytes(hashlib.sha256(user_id.encode("utf-8")).digest()[:4], "big", signed=True)


def _lock_user(session: Session, user_id: str, *, exclusive: bool) -> None:
    """PostgreSQL only: take ``user_id``'s advisory lock until this transaction ends, shared for a
    request that authenticated as them, exclusive for a change of them or their tokens."""
    lock = _PG_USER_LOCK_EXCLUSIVE if exclusive else _PG_USER_LOCK_SHARED
    session.execute(lock, {"class": _PG_USER_LOCK_CLASS, "key": _user_lock_key(user_id)})


def _lock_for_change[Row: (User, ApiToken)](session: Session, row: Row) -> Row:
    """PostgreSQL: first the exclusive advisory lock of the user ``row`` is (or, for a token,
    belongs to), which waits for every request of that user already in flight and holds off every
    later one; then ``row`` read again and locked (FOR NO KEY UPDATE), so what the change keeps or
    compares is the row as it is then. SQLite: ``row`` as it is. The caller wraps this in
    ``_deadlock_refused``."""
    if not is_postgres(session):
        return row
    _lock_user(session, row.id if isinstance(row, User) else row.user_id, exclusive=True)
    model = type(row)
    query = (
        select(model)
        .where(model.id == row.id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )
    return session.scalars(query).one()


def new_token() -> str:
    return TOKEN_PREFIX + secrets.token_urlsafe(_TOKEN_BYTES)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class IssuedToken:
    """A newly issued token. ``token`` is the only copy of the secret: show it once, store nothing."""

    token_id: str
    user_id: str
    created_at: datetime
    token: str = field(repr=False)


def authenticate(session: Session, token: str) -> User | None:
    """The user a token belongs to, or None when it is malformed, unknown or revoked (callers must
    not tell these apart). On PostgreSQL the user's advisory lock is held shared, and the token and
    user rows share-locked, until the caller's transaction ends, so the role and the token that
    authorised a request are still the ones held when it commits (module docstring). Call it first
    in the transaction: it may wait for a change of the user, and must hold no row or advisory lock
    then."""
    if not _TOKEN_SHAPE.fullmatch(token):
        return None
    digest = hash_token(token)
    if is_postgres(session):
        # Only to name the lock: a token's owner never changes. The rows are read after the lock is
        # granted, so a change that committed before it is seen.
        owner = session.scalar(select(ApiToken.user_id).where(ApiToken.token_hash == digest))
        if owner is None:
            return None
        _lock_user(session, owner, exclusive=False)
    query = (
        select(ApiToken, User)
        .join(User, and_(User.id == ApiToken.user_id, User.tenant_id == ApiToken.tenant_id))
        .where(ApiToken.token_hash == digest)
        .execution_options(populate_existing=True)
    )
    if is_postgres(session):
        query = query.with_for_update(read=True)
    row = session.execute(query).first()
    if row is None:
        return None
    stored, user = row
    if not hmac.compare_digest(stored.token_hash, digest) or stored.revoked_at is not None:
        return None
    return user


def user_now(session: Session, user: User) -> User | None:
    """``user`` read again inside this transaction (PostgreSQL: share-locked, so a role or membership
    change cannot commit before the caller does): the role that counts for a sign-off or a withdrawal
    is the one held now, not when the token was checked. None if they are gone."""
    query = (
        select(User)
        .where(User.id == user.id, User.tenant_id == user.tenant_id)
        .execution_options(populate_existing=True)
    )
    if is_postgres(session):
        query = query.with_for_update(read=True)
    return session.scalar(query)


def _holder(session: Session, tenant_id: str, body: str, number: str) -> str | None:
    """The user of the firm to whom a membership belongs: the one with its ``MembershipHolder`` row, or else the oldest
    one who has it. Of two users with one membership from an earlier version only one has the row. When that one is given
    another membership, it belongs to the other, whom the next start gives the row (``backfill_membership_holders``)."""
    wanted = membership_key(body, number) or (body, number)  # no letter or digit: compared as entered
    holder = session.scalar(
        select(MembershipHolder.user_id).where(
            MembershipHolder.tenant_id == tenant_id,
            MembershipHolder.membership_body == wanted[0],
            MembershipHolder.membership_key == wanted[1],
        )
    )
    if holder is not None:
        return holder
    users = session.execute(
        select(User.id, User.membership_body, User.membership_number)
        .where(User.tenant_id == tenant_id, User.membership_number.is_not(None))
        .order_by(User.created_at, User.id)
    )
    return next((user for user, *has in users if (membership_key(*has) or tuple(has)) == wanted), None)


def check_membership(
    session: Session,
    tenant_id: str,
    role: Role,
    body: MembershipBody | None,
    number: str | None,
    *,
    user_id: str | None = None,
) -> None:
    """Raise MembershipRequired or MembershipTaken; ``user_id`` is the user being changed, if any.

    An early, friendly answer: between requests side by side the unique constraints decide (``_membership_write``)."""
    if (body is None) != (number is None):
        raise MembershipRequired("membership_body and membership_number go together")
    if role in SIGNING_ROLES and body is None:
        raise MembershipRequired(f"a {role} needs membership_body and membership_number")
    if body is None or number is None:
        return
    holder = _holder(session, tenant_id, body.value, number)
    if holder is not None and holder != user_id:
        raise MembershipTaken(f"this membership number already belongs to user {holder} of the firm")


def check_client(session: Session, tenant_id: str, role: Role, client_id: str | None) -> None:
    """Raise ClientIdInvalid or UnknownClient unless ``client_id`` names a client of the firm for a
    client user and is None for a staff user."""
    if role is not Role.CLIENT:
        if client_id is not None:
            raise ClientIdInvalid(f"a {role} has no client_id; only client users belong to a client")
        return
    if client_id is None:
        raise ClientIdInvalid("a client user needs the client_id of a client of the firm")
    found = session.scalar(select(Client.id).where(Client.id == client_id, Client.tenant_id == tenant_id))
    if found is None:
        raise UnknownClient("unknown client")


def _partner(session: Session, tenant_id: str, *, other_than: str | None = None) -> str | None:
    """A partner of the firm, if it has one (beside ``other_than``)."""
    partners = select(User.id).where(User.tenant_id == tenant_id, User.role == Role.PARTNER.value)
    if other_than is not None:
        partners = partners.where(User.id != other_than)
    return session.scalar(partners.limit(1))


def _check_partner_left(session: Session, user: User) -> None:
    """Raise LastPartner unless the firm has a partner beside ``user``, who is to be none any more. The caller has locked
    ``user`` and written nothing yet; the firm's row stays locked until it ends (module docstring)."""
    if is_postgres(session):
        session.execute(select(Tenant.id).where(Tenant.id == user.tenant_id).with_for_update(key_share=True))
    if _partner(session, user.tenant_id, other_than=user.id) is None:
        raise LastPartner("this is the last partner of the firm: make somebody else a partner first")


# Where an entry of the audit log about a user has the roles they had, by its action.
_ROLES_SAID = {"user.bootstrapped": ("role",), "user.created": ("role",), "user.role_changed": ("from", "to")}


def _had_a_partner(session: Session, tenant_id: str) -> bool:
    """Whether somebody was a partner of the firm once. The audit log knows: every version has recorded there, in the same
    transaction, the role a user begins with and both roles of a change, and nobody can change what it says.

    Somebody with access to the database can. An entry of the firm that cannot be read since may be the one that said so,
    whatever kind of entry it is now, so nobody can say: that is BootstrapRefused (ISS-0163)."""
    own = audit.entries(session).where(AuditEvent.tenant_id == tenant_id).order_by(AuditEvent.seq)
    readable = True
    for _seq, *stored in session.execute(own.execution_options(yield_per=1000)):
        entry = audit.read_entry(stored)
        if entry is None or not isinstance(entry["data"], dict) or not audit.has_canonical_form(entry):
            readable = False
        elif Role.PARTNER in [entry["data"].get(key) for key in _ROLES_SAID.get(entry["action"], ())]:
            return True
    if not readable:
        raise BootstrapRefused(
            f"the audit log of firm {tenant_id!r} has an entry that cannot be read, so nobody can say whether the firm"
            " had a partner before; see GET /api/audit/verify"
        )
    return False


def create_user(
    session: Session,
    *,
    tenant_id: str,
    name: str,
    role: Role,
    membership_body: MembershipBody | None,
    membership_number: str | None,
    client_id: str | None,
    actor: str,
    action: str = "user.created",
) -> User:
    check_client(session, tenant_id, role, client_id)
    check_membership(session, tenant_id, role, membership_body, membership_number)
    user = User(
        id=new_id(),
        tenant_id=tenant_id,
        name=name,
        role=role.value,
        membership_body=membership_body.value if membership_body else None,
        membership_number=membership_number,
        client_id=client_id,
    )
    recheck = partial(check_membership, session, tenant_id, role, membership_body, membership_number)
    with _membership_write(session, recheck):
        session.add(user)
        session.flush()
        _hold_membership(session, user)
    _record_membership(session, user)
    audit.append(
        session,
        tenant_id=tenant_id,
        actor=actor,
        action=action,
        subject=user.id,
        data={
            "role": user.role,
            "membership_body": user.membership_body,
            "membership_number": user.membership_number,
            "client_id": client_id,
        },
    )
    return user


def change_role(
    session: Session,
    user: User,
    *,
    role: Role,
    membership_body: MembershipBody | None,
    membership_number: str | None,
    actor: str,
    client_id: str | None = None,
) -> User:
    """Set ``user``'s role; membership details not given are kept, and so is a client user's
    client when none is given and they stay a client user. A staff role clears the client.
    LastPartner when the firm would be left without a partner; ConcurrentChange when PostgreSQL aborts
    it to break a lock cycle (module docstring)."""
    with _deadlock_refused():
        user = _lock_for_change(session, user)
        if user.role == Role.PARTNER and role is not Role.PARTNER:
            _check_partner_left(session, user)
    if membership_body is None and membership_number is None and user.membership_body is not None:
        membership_body = MembershipBody(user.membership_body)
        membership_number = user.membership_number
    if client_id is None and role is Role.CLIENT and user.role == Role.CLIENT:
        client_id = user.client_id
    check_client(session, user.tenant_id, role, client_id)
    tenant_id, user_id = user.tenant_id, user.id
    check_membership(session, tenant_id, role, membership_body, membership_number, user_id=user_id)
    before = user.role
    recheck = partial(
        check_membership, session, tenant_id, role, membership_body, membership_number, user_id=user_id
    )
    with _deadlock_refused(), _membership_write(session, recheck):
        user.role = role.value
        user.membership_body = membership_body.value if membership_body else None
        user.membership_number = membership_number
        user.client_id = client_id
        session.flush()
        _hold_membership(session, user)
    _record_membership(session, user)
    audit.append(
        session,
        tenant_id=user.tenant_id,
        actor=actor,
        action="user.role_changed",
        subject=user.id,
        data={
            "from": before,
            "to": user.role,
            "membership_body": user.membership_body,
            "membership_number": user.membership_number,
            "client_id": user.client_id,
        },
    )
    return user


def issue_token(session: Session, user: User, *, label: str | None, actor: str) -> IssuedToken:
    token = new_token()
    row = ApiToken(
        id=new_id(), tenant_id=user.tenant_id, user_id=user.id, token_hash=hash_token(token), label=label
    )
    session.add(row)
    session.flush()
    audit.append(
        session,
        tenant_id=user.tenant_id,
        actor=actor,
        action="token.issued",
        subject=row.id,
        data={"user_id": user.id, "label": label},
    )
    return IssuedToken(token_id=row.id, user_id=user.id, created_at=row.created_at, token=token)


def revoke_token(session: Session, row: ApiToken, *, actor: str) -> None:
    """Revoke ``row`` (a no-op if it already is, also when a concurrent revocation committed
    first). ConcurrentChange when PostgreSQL aborts it to break a lock cycle (module docstring)."""
    with _deadlock_refused():
        row = _lock_for_change(session, row)
        if row.revoked_at is not None:
            return
        row.revoked_at = utcnow()
    audit.append(
        session,
        tenant_id=row.tenant_id,
        actor=actor,
        action="token.revoked",
        subject=row.id,
        data={"user_id": row.user_id},
    )


def bootstrap_partner(
    session: Session, *, tenant_id: str, name: str, membership_body: MembershipBody, membership_number: str
) -> tuple[User, IssuedToken]:
    """Create a firm's first partner and their first token (CLI only; there is no HTTP route).

    Refused, creating nothing, when the firm does not exist or has ever had a partner, also if it has none
    now (the user's decision of 2026-12-11, ISS-0036), or when its entries in the audit log cannot tell.
    """
    # Lock the firm row (PostgreSQL) so two concurrent bootstraps cannot both find no partner.
    if session.scalar(select(Tenant).where(Tenant.id == tenant_id).with_for_update()) is None:
        raise BootstrapRefused(f"unknown firm {tenant_id!r}")
    if _partner(session, tenant_id) is not None:
        raise BootstrapRefused(f"firm {tenant_id!r} already has a partner; partners add users over the API")
    if _had_a_partner(session, tenant_id):
        raise BootstrapRefused(
            f"firm {tenant_id!r} had a partner before; this command makes only the first partner of a firm"
        )
    try:
        user = create_user(
            session,
            tenant_id=tenant_id,
            name=name,
            role=Role.PARTNER,
            membership_body=membership_body,
            membership_number=membership_number,
            client_id=None,
            actor="cli:bootstrap-partner",
            action="user.bootstrapped",
        )
    except MembershipTaken as exc:
        raise BootstrapRefused(str(exc)) from exc
    return user, issue_token(session, user, label="bootstrap", actor="cli:bootstrap-partner")
