"""Deciding when a record gets updated, and remembering how it went.

The interesting part of a DDNS client is not the HTTP call, it is knowing when
NOT to make one.

What was written is remembered per address family, because a dual-stack record
is two entries at most providers: one can arrive while the other fails, and
only the one that is missing may be sent again.

Three rules do most of the work.

An unchanged address is not sent again. Every provider rate-limits, several
ban clients that update needlessly, and a record whose IP has not moved has
nothing to say. This is why `previous_ips` exists.

A failure backs off. A provider that just answered "server error" will not
answer differently two seconds later, and a client that keeps asking is the
kind that gets banned. The delay doubles up to a ceiling and resets on the
first success. How fast it grows depends on what failed: an outage heals by
itself and is asked again soon, a rejected password heals only when someone
changes it and is asked three times, then rarely.

A ban is honoured. When a provider says abuse or badagent, the record stops
until `banned_until` has passed. That is the one state where doing nothing is
the entire correct behaviour.

Status is held in memory and never written to disk, matching the contract in
adapters/base.py: it is rebuilt from what actually happened, and a backup
that carried it would be wrong the moment it was restored.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from dataclasses import replace
from typing import Any

from . import ssrf
from .adapters.base import AdapterError, PublicIP, RecordStatus, UpdateState
from .adapters.native import NativeAdapter
from .models import Record
from .publicip import AddressSources
from .registry import Provider, ProviderNotFound, Registry
from .store import RecordNotFound

logger = logging.getLogger("dnsmith.hub")

DURATION = re.compile(r"^(\d+)(ms|s|m|h)$")
_UNITS = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0}

# Backoff after a failure: five minutes, doubling. Two ceilings, because the
# two kinds of failure end differently.
#
# A transient failure (timeout, no connection, a provider error, an answer
# nobody could read) ends when the provider is back, and the record is stale
# until then. The ceiling is the thirty minutes the DynDNS2 specification
# asks for after a server error: a provider that comes back after a night is
# asked again within half an hour, not within six.
#
# A hard failure (credentials refused, settings rejected, no such host) ends
# when someone edits the record — which resets the backoff at once. Until
# then asking more often only repeats the refusal, so the first HARD_TRIES
# attempts follow the quick curve and every further failure starts again at
# half an hour and doubles up to two hours. The slow tail is not a stop: a
# provider in an outage has been seen to answer "badauth" to credentials that
# were fine, and a record that gave up for good would never recover from that.
BACKOFF_START = 300.0
TRANSIENT_MAX = 1800.0
HARD_TRIES = 3
HARD_SLOW_START = 1800.0
HARD_MAX = 7200.0
# Failure counts stop growing here; 2 ** n never gets large enough to matter.
MAX_FAILURES = 32

# After one of these the second family of the same record is not tried: the
# credentials, the account and the rate limit are the same for both, and the
# answer would be too. Everything else can be about one family only — a host
# of its own, a missing AAAA record, an address the provider does not take.
STOP_CODES = frozenset({"banned", "auth", "account", "rate_limit"})

FAMILY_LABELS = {"ipv4": "IPv4", "ipv6": "IPv6"}

# Answers that say for certain that nothing was written. Anything else — a
# timeout, a dropped connection, an answer nobody understood — may have come
# after the provider had already applied the update.
REFUSED_CODES = STOP_CODES | {
    "allow_http", "config", "dns", "ip", "not_found", "not_implemented", "redirect_refused"}

HARD_CODES = frozenset({"auth", "config", "account", "not_found", "redirect_refused"})


def backoff_delay(hard: bool, failures: int) -> float:
    """How long to wait after the `failures`-th failure in a row (1-based)."""
    if not hard:
        return min(BACKOFF_START * 2 ** (failures - 1), TRANSIENT_MAX)
    if failures < HARD_TRIES:
        return BACKOFF_START * 2 ** (failures - 1)
    return min(HARD_SLOW_START * 2 ** (failures - HARD_TRIES), HARD_MAX)

# How long a record sits out after the provider said "abuse" or "badagent".
BAN_SECONDS = 3600.0


def parse_duration(text: str, fallback: float) -> float:
    match = DURATION.match((text or "").strip())
    if not match:
        return fallback
    return int(match.group(1)) * _UNITS[match.group(2)]


class Scheduler:
    """Runs the updates and holds what is known about each record.

    Deliberately not an asyncio component. `tick()` is a plain synchronous
    call that does one pass, which makes the whole decision table testable
    without a loop, a clock or a task. app.py is what calls it on a timer.
    """

    def __init__(
        self,
        *,
        registry: Registry,
        store,
        secrets,
        native: NativeAdapter | None = None,
        sources: AddressSources | None = None,
        clock=time.monotonic,
    ) -> None:
        self.registry = registry
        self.store = store
        self.secrets = secrets
        self.native = native or NativeAdapter()
        self.sources = sources or AddressSources()
        self._clock = clock
        self._lock = threading.Lock()
        self._statuses: dict[str, RecordStatus] = {}
        self._next_attempt: dict[str, float] = {}
        # (transient, hard) failures since the last success, per record. Two
        # counts that never touch each other: six timeouts do not make a
        # refused password slow, and a provider that alternates between
        # timing out and refusing (as one in an outage has) still climbs both
        # ladders instead of starting over at five minutes every time.
        self._backoff: dict[str, tuple[int, int]] = {}
        # What the provider said last, while it has not been put right. An
        # outage of the address source writes its own reason over the status;
        # once it is over, this is the one that still holds.
        self._provider_error: dict[str, dict[str, Any]] = {}
        # Per record and family: the address the provider confirmed last. A
        # family is dropped before each attempt, so one whose write failed —
        # or may have gone through unnoticed, in a timeout — is sent again,
        # and one that arrived is not. So is one the attempt may have cost
        # its record, see _endangered().
        self._written: dict[str, dict[str, str]] = {}
        # Per record and family: how often its calls have failed in a row, or
        # None once it was refused for good.
        self._failing: dict[str, dict[str, int | None]] = {}
        self._last_write: dict[str, float] = {}
        # When the provider was last asked, whatever came of it.
        self._last_call: dict[str, float] = {}
        self._banned_until: dict[str, float] = {}
        # One lock per record, so the same record is never updated twice at
        # once. Three things can start an update — the timed pass, the button,
        # and the first update after creating or editing — and each runs in
        # its own worker thread. Without this, a record created a moment
        # before a pass was sent to the provider twice in the same second,
        # which is exactly the pattern providers ban for.
        self._record_locks: dict[str, threading.Lock] = {}

    # -- what the API asks for --------------------------------------------

    def statuses(self) -> dict[str, RecordStatus]:
        with self._lock:
            return dict(self._statuses)

    def next_attempt_at(self, record_id: str) -> str | None:
        """When the timed pass will look at this record next, as a UTC stamp.

        Only meaningful for a record that is waiting out a failure; the caller
        decides when to show it. The scheduler's clock is monotonic, so the
        remaining wait is turned into a wall-clock time here.
        """
        with self._lock:
            due = self._next_attempt.get(record_id)
        if due is None:
            return None
        return _stamp(max(due - self._clock(), 0.0))

    def public_ip(self, refresh: bool = False) -> PublicIP:
        return self.sources.get(self.store.config.settings, refresh)

    def forget(self, record_id: str) -> None:
        """Drop everything known about a record that no longer exists."""
        with self._lock:
            self._statuses.pop(record_id, None)
            self._next_attempt.pop(record_id, None)
            self._backoff.pop(record_id, None)
            self._provider_error.pop(record_id, None)
            self._written.pop(record_id, None)
            self._failing.pop(record_id, None)
            self._last_write.pop(record_id, None)
            self._last_call.pop(record_id, None)
            self._banned_until.pop(record_id, None)
            self._record_locks.pop(record_id, None)

    def invalidate(self, record_id: str) -> None:
        """The record's settings changed; decisions made under the old ones
        no longer apply.

        Without this, a user who fixed a wrong password after a failure
        still waited out a backoff of up to two hours for credentials that
        had already been corrected — and a ban the user has meanwhile sorted
        out with the provider kept the record parked for the rest of the
        hour. Saving the record is a deliberate act, the same consent as
        creating it; history (change count, previous addresses) is kept.
        """
        with self._lock:
            self._next_attempt.pop(record_id, None)
            self._backoff.pop(record_id, None)
            self._provider_error.pop(record_id, None)
            self._banned_until.pop(record_id, None)
            self._written.pop(record_id, None)
            self._failing.pop(record_id, None)

    def reschedule(self) -> None:
        """The settings changed; look at every record again soon.

        The next look was planned with the old interval. Going from 24 hours
        to five minutes used to take effect a day later, and so did a new
        address source. Looking again costs nothing at the provider: an
        unchanged address is not sent, and the cooldown is checked anew.

        A ban stands, and so does a wait after a failure. That one is only
        cut to what it would be under the new interval, counted from now.
        """
        interval = parse_duration(self.store.config.settings.poll_interval, 300.0)
        with self._lock:
            now = self._clock()
            for record_id in list(self._next_attempt):
                if self._banned_until.get(record_id, 0.0) > now:
                    continue
                counts = self._backoff.get(record_id)
                if counts is None:
                    del self._next_attempt[record_id]
                    continue
                transient, refused = counts
                delay = max(
                    interval,
                    backoff_delay(False, transient) if transient else 0.0,
                    backoff_delay(True, refused) if refused else 0.0,
                )
                self._next_attempt[record_id] = min(
                    self._next_attempt[record_id], now + delay)

    # -- doing the work ----------------------------------------------------

    def tick(self) -> list[RecordStatus]:
        """One scheduled pass over every record. Skips whatever is not due."""
        address = self._address()
        results = []
        for record in self.store.records():
            if not self._due(record, address):
                continue
            status = self._guarded(record, address, recheck_due=True)
            if status is not None:
                results.append(status)
        return results

    def _record_lock(self, record_id: str) -> threading.Lock:
        with self._lock:
            return self._record_locks.setdefault(record_id, threading.Lock())

    def _guarded(self, record: Record, address: PublicIP, *, force: bool = False,
                 recheck_due: bool = False) -> RecordStatus | None:
        """Run one record under its lock, re-reading it once the lock is held.

        Re-reading matters twice over: an edit made while the record waited
        is what gets sent, and a record deleted meanwhile is not updated —
        nor does it leave a status behind for an ID that no longer exists.
        `recheck_due` is for the timed pass, whose answer to "is it due?"
        may be stale by the time the lock is free: a manual update that ran
        meanwhile has already done the work, or failed and set a backoff the
        pass must not walk straight past.
        """
        with self._record_lock(record.id):
            try:
                record = self.store.record(record.id)
            except RecordNotFound:
                return None
            if recheck_due and not self._due(record, address):
                return None
            return self._run_guarded(record, address, force=force)

    def _run_guarded(self, record: Record, address: PublicIP, *,
                     force: bool = False) -> RecordStatus:
        """Run one record so that its failure stays its own.

        _run raises AdapterError for everything a provider can do wrong, and
        that is handled inside. What is left over is the unexpected: a
        URLRejected from a DNS hiccup (it derives from Exception, not from
        AdapterError), a KeyError from credentials that a restored backup left
        behind, a provider id whose manifest was removed from the catalogue.

        Without this, one such record ends the whole pass. Worse, it never
        reaches _schedule, so it stays due forever and takes down every pass
        after it - silently, while the interface still looks healthy.
        """
        try:
            return self._run(record, address, force=force)
        except Exception as error:  # noqa: BLE001 - deliberately everything
            logger.exception("record %s failed unexpectedly", record.id)
            return self._failed(
                record,
                self._statuses.get(record.id),
                "unknown",
                {
                    "code": "unknown",
                    "summary": "Beim Aktualisieren ist ein unerwarteter Fehler aufgetreten.",
                    "detail": f"{type(error).__name__}: {error}"[:200],
                },
            )

    def update(self, record_id: str, *, force: bool = True) -> RecordStatus:
        """Update one record now, on the user's say-so.

        Force skips the due-check and the unchanged-address check, because a
        user pressing the button has usually done so precisely to overrule
        DNSmith's opinion that nothing needs doing.
        """
        record = self.store.record(record_id)
        status = self._guarded(record, self._address(), force=force)
        if status is None:
            # Deleted while it waited for its lock.
            raise RecordNotFound(record_id)
        return status

    def update_all(self, *, force: bool = True) -> list[RecordStatus]:
        address = self._address()
        results = []
        for record in self.store.records():
            status = self._guarded(record, address, force=force)
            if status is not None:
                results.append(status)
        return results

    # -- the decision table -------------------------------------------------

    def _due(self, record: Record, address: PublicIP) -> bool:
        if not record.enabled:
            return False
        with self._lock:
            if self._clock() >= self._next_attempt.get(record.id, 0.0):
                return True
        return self._moved_while_waiting(record, address)

    def _moved_while_waiting(self, record: Record, address: PublicIP) -> bool:
        """A family has something to send while the other one waits.

        The wait after a failure is kept per record, and IPv6 being refused
        for good used to hold back a new IPv4 address for up to two hours.
        That wait is about the family that was refused, so it does not count
        for the other one. What does count: a refusal that is about the
        account, the interval that would have applied without the failure, the
        cooldown, and the family's own failures.
        """
        with self._lock:
            error = self._provider_error.get(record.id)
            written = self._written.get(record.id, {})
            failing = self._failing.get(record.id, {})
            waits = [
                backoff_delay(False, failures) if failures else 0.0
                for family, new, failures in (
                    ("ipv4", record.ip_version.wants_ipv4 and address.ipv4,
                     failing.get("ipv4", 0)),
                    ("ipv6", record.ip_version.wants_ipv6 and address.ipv6,
                     failing.get("ipv6", 0)))
                if new and written.get(family) != new and failures is not None]
            since = self._clock() - self._last_call.get(record.id, 0.0)
        if error is None or not waits or error.get("code") in STOP_CODES:
            return False
        settings = self.store.config.settings
        return since >= max(min(waits),
                            parse_duration(settings.poll_interval, 300.0),
                            parse_duration(settings.update_cooldown, 0.0))

    def _address(self) -> PublicIP:
        try:
            return self.sources.get(self.store.config.settings)
        except Exception as error:  # noqa: BLE001
            logger.warning("public address unavailable: %s", error)
            return PublicIP()

    def _run(self, record: Record, address: PublicIP, *, force: bool = False) -> RecordStatus:
        if not record.enabled:
            with self._lock:
                self._written.pop(record.id, None)
            return self._remember(RecordStatus(record_id=record.id, state=UpdateState.DISABLED))

        previous = self._statuses.get(record.id)

        # A ban holds against the button as well. "Alle aktualisieren" used to
        # walk straight past it, and a client that keeps calling after
        # "abuse" is the one a provider stops unbanning. Editing the record
        # (invalidate) is the way out before the hour is up.
        banned = self._ban_remaining(record)
        if banned and previous is not None:
            return self._remember(replace(previous, last_attempt=_stamp()))

        ipv4 = address.ipv4 if record.ip_version.wants_ipv4 else None
        ipv6 = address.ipv6 if record.ip_version.wants_ipv6 else None

        if not ipv4 and not ipv6:
            return self._no_address(record, previous, address)

        known = {family: address for family, address in
                 (("ipv4", ipv4), ("ipv6", ipv6)) if address}
        with self._lock:
            written = dict(self._written.get(record.id, {}))

        # What the provider does not have yet. A family this pass could not
        # determine is not in here: the record at the provider still carries
        # the last value written, so that stays its current value. Nor does a
        # pass without any address change what was written before it — an
        # outage of the address source used to have every record sent again
        # unchanged as soon as it was over.
        pending = [family for family, address in known.items()
                   if force or previous is None or written.get(family) != address]

        if not pending:
            # Nothing moved. This is the common case and the whole reason
            # DNSmith is not rate-limited out of its providers.
            if record.id in self._backoff:
                # The family that failed last has no address right now. That
                # is not a success, so its count of failures stands.
                self._defer(record, parse_duration(
                    self.store.config.settings.poll_interval, 300.0))
            else:
                self._schedule(record, ok=True)
            return self._remember(replace(
                self._reached(record, previous, written, wrote=False),
                state=UpdateState.UP_TO_DATE))

        waited = self._cooldown_remaining(record)
        if waited and not force:
            self._defer(record, waited)
            # The address changed, but not long enough ago. Providers ban
            # clients that write on every flap, and an address that moves
            # twice in a minute is a flap: waiting costs a minute of
            # staleness, writing costs the account.
            return self._remember(self._held_back(record, previous))

        fresh: dict[str, str] = {}
        failures: list[tuple[tuple[str, ...], str, dict[str, Any]]] = []
        started = self._clock()
        with self._lock:
            self._last_call[record.id] = started
        for families in self._calls(record, tuple(known)):
            with self._lock:
                confirmed = self._written.setdefault(record.id, {})
                # A family that is already there is left alone — unless the
                # call before this one may have cost it its record. So the
                # order of a full update, IPv4 first and IPv6 last, is kept.
                if all(family in confirmed and family not in pending for family in families):
                    continue
                for family in families:
                    confirmed.pop(family, None)
                spared = {family: confirmed.pop(family)
                          for family in self._endangered(record, families)
                          if family in confirmed}
                # Counted before the call, so that a crash counts as well.
                failing = self._failing.setdefault(record.id, {})
                for family in families:
                    failing[family] = min((failing.get(family) or 0) + 1, MAX_FAILURES)

            failure = self._attempt(
                record, *(known.get(family) if family in families else None
                          for family in ("ipv4", "ipv6")))
            if failure is None:
                with self._lock:
                    for family in families:
                        fresh[family] = known[family]
                        failing.pop(family, None)
                        self._written.setdefault(record.id, {})[family] = known[family]
                continue

            failures.append((families, *failure))
            if failure[0] in HARD_CODES:
                with self._lock:
                    failing.update(dict.fromkeys(families))
            if failure[0] in REFUSED_CODES:
                with self._lock:
                    self._written.setdefault(record.id, {}).update(spared)
            if failure[0] in STOP_CODES:
                break

        with self._lock:
            written = dict(self._written.get(record.id, {}))
        reached = self._reached(record, previous, written, wrote=bool(fresh))
        if failures:
            code, error = _combined_failure(failures, len(known))
            return self._failed(record, reached, code, error,
                                took=self._clock() - started)

        self._schedule(record, ok=True)
        with self._lock:
            # What the cooldown counts from. One clock for the whole record,
            # and only once all of it arrived: a record with a family still
            # missing is retried on the backoff schedule, not held back.
            self._last_write[record.id] = self._clock()
        return self._remember(replace(reached, state=UpdateState.SUCCESS))

    def _endangered(self, record: Record, families: tuple[str, ...]) -> list[str]:
        """Which other family a call may cost its record.

        Some providers clear the family they are not told about. Whether this
        one does is unknown, so the other family counts as unconfirmed from
        the moment the call goes out, and is sent again as soon as it has an
        address. That goes for IPv6 after any IPv4 call; for IPv4 only where
        one call carries both, because otherwise IPv6 going last would never
        have been safe either.
        """
        if families == ("ipv4",):
            return ["ipv6"]
        if families == ("ipv6",) and len(self._calls(record, ("ipv4", "ipv6"))) == 1:
            return ["ipv4"]
        return []

    def _calls(self, record: Record, families: tuple[str, ...]) -> list[tuple[str, ...]]:
        """Which families go out together, in order.

        Some providers cannot be told about both families in one call: the
        address goes in a single "myip", or the record type, or the host
        name, depends on which family is meant. The manifest says so by using
        a family-dependent value — {ip}, {rrtype}, {ipversion}, {v6prefix} —
        and a dual-stack record then simply calls twice. A module always gets
        one family per call: its context carries one record type, not two.
        """
        if len(families) < 2:
            return [families]
        try:
            provider = self.registry.get(record.provider_id)
        except ProviderNotFound:
            # _perform reports it.
            return [families]
        if provider.adapter != "python":
            resolved = provider.resolve(
                {**record.fields, **self.secrets.for_record(record.id)})
            if resolved.request is None or not _one_address_at_a_time({
                "request": resolved.request, "lookup": resolved.lookup,
                "create": resolved.create,
            }):
                return [families]
        return [(family,) for family in families]

    def _attempt(self, record: Record, ipv4: str | None,
                 ipv6: str | None) -> tuple[str, dict[str, Any]] | None:
        """One call to the provider. None when it went through, or what went wrong."""
        try:
            outcome = self._perform(record, ipv4, ipv6)
        except AdapterError as error:
            return error.code, error.as_dict()
        except ssrf.URLRejected as rejected:
            # The guard said no — an address inside the home network, a name
            # that does not resolve. That is a finding about the record's
            # settings or the network, with a message written for the user,
            # not the "unexpected error" with a traceback it used to become.
            code = "dns" if rejected.code == "host_unresolvable" else "config"
            return code, {"code": code, "summary": rejected.message}

        if outcome.ok:
            return None
        return outcome.code, {
            "code": outcome.code, "summary": outcome.message, "detail": outcome.raw or None}

    @staticmethod
    def _reached(record: Record, previous: RecordStatus | None,
                 written: dict[str, str], *, wrote: bool) -> RecordStatus:
        """The record's status, brought up to what the provider confirmed.

        Only a family that had another address before counts as a change and
        enters the history. The first successful write is not one: nothing
        was known before it.
        """
        status = previous or RecordStatus(record_id=record.id)
        gone = [old for old, new in ((status.current_ipv4, written.get("ipv4")),
                                     (status.current_ipv6, written.get("ipv6")))
                if old and new and old != new]
        return replace(
            status,
            current_ipv4=written.get("ipv4", status.current_ipv4),
            current_ipv6=written.get("ipv6", status.current_ipv6),
            last_attempt=_stamp(),
            last_success=_stamp() if wrote else status.last_success,
            banned_until=None,
            ip_change_count=status.ip_change_count + (1 if gone else 0),
            previous_ips=[*status.previous_ips, *gone][-10:],
            error=None,
        )

    def _held_back(self, record: Record, previous: RecordStatus | None) -> RecordStatus:
        """The status of a record that waits out its cooldown.

        A failure at the provider stays visible, with its reason: "failed"
        and no word why is the one thing a status must not say. Without one
        the record is waiting: there is something the provider does not have
        yet, so it is not up to date either.
        """
        status = previous or RecordStatus(record_id=record.id)
        with self._lock:
            reason = self._provider_error.get(record.id)
        return replace(
            status, state=UpdateState.WAITING if reason is None else UpdateState.FAIL,
            last_attempt=_stamp(), banned_until=None, error=reason)

    def _perform(self, record: Record, ipv4: str | None, ipv6: str | None):
        """Hand the record to whatever can update it."""
        provider = self._provider(record)

        if not provider.ported:
            raise AdapterError(
                "not_implemented",
                f"{provider.name} ist in dieser Version noch nicht umgesetzt. "
                f"Bis dahin lässt sich der Anbieter über \"Generisches DynDNS2\" "
                f"oder den eigenen HTTP-Provider einrichten.",
            )

        values: dict[str, Any] = {**record.fields, **self.secrets.for_record(record.id)}

        if provider.adapter == "python":
            # Module kennen keine Modi (manifest_merge.py verlangt
            # adapter: native dafuer).
            return self._perform_module(provider, record, values, ipv4, ipv6)

        # resolve() is what a record's own mode value turns into: the
        # manifest's top-level blocks for a record without one (or with the
        # default), or one of `modes` — never a mix, and never the mistake of
        # asking the executor to run a mode this manifest does not have.
        resolved = provider.resolve(values)

        if resolved.protocol == "dyndns2" and resolved.request is None:
            return self.native.update_dyndns2(
                server=values["server"],
                username=values["username"],
                password=values["password"],
                hostname=record.fqdn,
                ipv4=ipv4,
                ipv6=ipv6,
                ipv4_parameter=values.get("ipv4_parameter", "myip"),
                ipv6_parameter=values.get("ipv6_parameter", "myipv6"),
                hostname_parameter=values.get("hostname_parameter", "hostname"),
            )

        if resolved.protocol == "custom_http":
            return self.native.update_custom_http(
                hostname=record.fqdn, ipv4=ipv4, ipv6=ipv6,
                **{key: value for key, value in values.items() if key != "hostname"},
            )

        return self.native.update_declarative(
            resolved.request or {},
            values,
            lookup=resolved.lookup,
            create=resolved.create,
            bindings=resolved.bindings,
            ipv4=ipv4,
            ipv6=ipv6,
            hostname=record.fqdn,
            domain=record.domain,
            owner=record.owner,
        )

    def _provider(self, record: Record) -> Provider:
        """The record's provider, or the reason nothing can be sent."""
        if self.secrets.load_error:
            # Without the stored credentials every request would go out
            # unauthenticated, and a provider counts those as failed logins.
            raise AdapterError(
                "config", self.secrets.load_error,
                headline="Die gespeicherten Zugangsdaten konnten nicht gelesen werden.",
                checks=["Die Datei reparieren oder aus einer Sicherung zurückholen, "
                        "dann die App neu starten."],
            )
        try:
            return self.registry.get(record.provider_id)
        except ProviderNotFound as error:
            raise AdapterError(
                "config",
                f"Kein Anbieter mit der Kennung „{record.provider_id}“ im Katalog.",
                headline="Diese DNSmith-Version kennt den Anbieter des Eintrags nicht.",
                checks=["Stammt die Konfiguration aus einer neueren DNSmith-Version? "
                        "Dann DNSmith aktualisieren.",
                        "Sonst den Eintrag löschen und mit einem anderen Anbieter neu anlegen."],
            ) from error

    def _perform_module(self, provider, record: Record, values: dict[str, Any],
                        ipv4: str | None, ipv6: str | None):
        """Hand the record to a provider module.

        The module is named by the manifest and nothing else; there is no
        registry to keep in step, and manifest_merge.py already refused a
        manifest whose module has no file. What the module gets is the same
        set of values the declarative path would have templated.
        """
        from .adapters.providers import support

        module = self._module(provider)
        api = support.Api(self.native.caller)
        context = support.Context(
            ip=ipv6 or ipv4 or "",
            ipv4=ipv4,
            ipv6=ipv6,
            rrtype="AAAA" if ipv6 else "A",
            hostname=record.fqdn,
            domain=record.domain,
            owner=record.owner,
            subdomain="" if record.owner in ("@", "") else record.owner,
        )
        return module.update(api, values, context)

    def _module(self, provider):
        import importlib

        try:
            return importlib.import_module(
                f".adapters.providers.{provider.module}", package="dnsmith_hub"
            )
        except ImportError as error:
            raise AdapterError(
                "config",
                f"Für {provider.name} fehlt das Adapter-Modul {provider.module!r}.",
                detail=str(error),
            ) from error

    # -- bookkeeping -------------------------------------------------------

    def _no_address(self, record: Record, previous: RecordStatus | None,
                    address: PublicIP) -> RecordStatus:
        """No address for any family this record wants: leave it alone.

        The provider is not called. Every adapter would have to refuse an
        update without an address on its own, and not all did: the custom
        HTTP provider sent its request anyway, and a provider that falls
        back to the caller's address could have set the record to whatever
        address the request happened to leave from.

        Nor is it the provider's failure, so it does not grow the provider's
        backoff: the next look comes at the normal interval. Before, an hour
        of a dead IP echo service left every record backed off for hours
        after the address was available again.
        """
        reasons = [reason for reason, wanted in (
            (address.ipv4_error, record.ip_version.wants_ipv4),
            (address.ipv6_error, record.ip_version.wants_ipv6),
        ) if reason and wanted]

        interval = parse_duration(self.store.config.settings.poll_interval, 300.0)
        self._defer(record, interval)

        return self._remember(
            RecordStatus(
                record_id=record.id,
                state=UpdateState.FAIL,
                current_ipv4=previous.current_ipv4 if previous else None,
                current_ipv6=previous.current_ipv6 if previous else None,
                last_attempt=_stamp(),
                last_success=previous.last_success if previous else None,
                ip_change_count=previous.ip_change_count if previous else 0,
                previous_ips=previous.previous_ips if previous else [],
                error={
                    "code": "ip",
                    "summary": (
                        "Für diesen Eintrag ist gerade keine öffentliche IP-Adresse "
                        "bekannt. Der Eintrag beim Anbieter bleibt unverändert."
                    ),
                    "detail": " ".join(reasons) or None,
                },
            )
        )

    def _ban_remaining(self, record: Record) -> float:
        with self._lock:
            until = self._banned_until.get(record.id)
        if until is None:
            return 0.0
        return max(until - self._clock(), 0.0)

    def _failed(self, record, previous, code, error, took: float | None = None) -> RecordStatus:
        banned_until = None
        with self._lock:
            self._provider_error[record.id] = error
        if code == "banned":
            # A ban is not a retry problem. Sit out an hour rather than
            # confirming the provider's opinion of this client.
            with self._lock:
                self._next_attempt[record.id] = self._clock() + BAN_SECONDS
                self._banned_until[record.id] = self._clock() + BAN_SECONDS
            banned_until = _stamp(BAN_SECONDS)
        else:
            self._schedule(record, ok=False, code=code)

        # The only trace a failed update leaves outside the interface. Without
        # it a night of failures is invisible in the app log, and why a record
        # was or was not asked again cannot be reconstructed afterwards. The
        # code only, never the provider's text: that may echo a credential.
        # How long the attempt took is there to tell a provider that answers
        # slowly from one that does not answer at all: a timeout alone cannot.
        with self._lock:
            wait = max(self._next_attempt.get(record.id, 0.0) - self._clock(), 0.0)
        after = "" if took is None else f" after {took:.1f} s"
        logger.warning(
            "update of %s (%s) failed%s: %s; next attempt in %d min",
            record.fqdn, record.provider_id, after, code, round(wait / 60),
        )

        return self._remember(
            RecordStatus(
                record_id=record.id,
                state=UpdateState.FAIL,
                current_ipv4=previous.current_ipv4 if previous else None,
                current_ipv6=previous.current_ipv6 if previous else None,
                last_attempt=_stamp(),
                last_success=previous.last_success if previous else None,
                banned_until=banned_until,
                ip_change_count=previous.ip_change_count if previous else 0,
                previous_ips=previous.previous_ips if previous else [],
                error=error,
            )
        )

    def _cooldown_remaining(self, record: Record) -> float:
        """How long this record still has to wait before it may be written.

        Zero when it may go now. The clock starts at the last successful
        write, not at the last attempt: a failed update should be retried on
        the backoff schedule, not held back by a cooldown it never used.
        """
        cooldown = parse_duration(self.store.config.settings.update_cooldown, 0.0)
        if cooldown <= 0:
            return 0.0

        with self._lock:
            last = self._last_write.get(record.id)
        if last is None:
            return 0.0

        remaining = cooldown - (self._clock() - last)
        return max(remaining, 0.0)

    def _schedule(self, record: Record, *, ok: bool, code: str | None = None) -> None:
        interval = parse_duration(self.store.config.settings.poll_interval, 300.0)

        with self._lock:
            if ok:
                self._backoff.pop(record.id, None)
                self._provider_error.pop(record.id, None)
                delay = interval
            else:
                hard = code in HARD_CODES
                transient, refused = self._backoff.get(record.id, (0, 0))
                if hard:
                    refused = min(refused + 1, MAX_FAILURES)
                    failures = refused
                else:
                    transient = min(transient + 1, MAX_FAILURES)
                    failures = transient
                self._backoff[record.id] = (transient, refused)
                # Never back off to less often than the normal interval would
                # have been, and never more often either.
                delay = max(backoff_delay(hard, failures), interval)
            self._next_attempt[record.id] = self._clock() + delay

    def _defer(self, record: Record, seconds: float) -> None:
        """Hold this record back for a while without touching its backoff.

        A cooldown is not a failure. It only delays the next look, so the pass
        does not keep re-evaluating a record it has already decided to leave
        alone - which is what happened while the cooldown branch returned
        without setting a next attempt.
        """
        with self._lock:
            self._next_attempt[record.id] = self._clock() + max(seconds, 1.0)

    def _remember(self, status: RecordStatus) -> RecordStatus:
        with self._lock:
            self._statuses[status.record_id] = status
        return status


def _combined_failure(
    failures: list[tuple[tuple[str, ...], str, dict[str, Any]]], families: int
) -> tuple[str, dict[str, Any]]:
    """One failure out of what each family's call ended with.

    A ban outranks the rest, because it is the one that has to stop the
    record. Otherwise the first one stands for both, and the text says which
    family it is about when it is not about all of them.
    """
    chosen = next((item for item in failures if item[1] == "banned"), failures[0])
    affected, code, error = chosen
    if len(affected) == families or code in STOP_CODES:
        return code, error

    summaries = [(FAMILY_LABELS[part[0]], str(item.get("summary") or ""))
                 for part, _, item in failures]
    if len(summaries) == families and len({text for _, text in summaries}) == 1:
        return code, error
    return code, {**error, "summary": " ".join(f"{name}: {text}" for name, text in summaries)}


def _one_address_at_a_time(request: dict[str, Any]) -> bool:
    from .adapters.native import FAMILY_DEPENDENT

    return bool(FAMILY_DEPENDENT & _placeholder_names(request))


def _placeholder_names(value: Any) -> set[str]:
    from .adapters.native import PLACEHOLDER

    if isinstance(value, str):
        names: set[str] = set()
        for chain in PLACEHOLDER.findall(value):
            names.update(part for part in chain.split("|") if not part.startswith("'"))
        return names
    if isinstance(value, dict):
        return set().union(*(_placeholder_names(item) for item in value.values())) if value else set()
    if isinstance(value, list):
        return set().union(*(_placeholder_names(item) for item in value)) if value else set()
    return set()


def _stamp(offset: float = 0.0) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + offset))
