"""RFC 2136: the one provider that talks DNS instead of HTTP.

Every test that sends a packet sends it to a stub name server on 127.0.0.1 that
this file starts itself. It parses the UPDATE with dnspython, checks the TSIG
signature, keeps the zone in a dict and answers the way a real server does -
signed, refused, silent, or not at all. Nothing here talks to real
infrastructure.

The stub lives on loopback, which the module refuses outside tests. The tests
that need it widen the module's address rule for their own duration and
nothing else; the tests that pin the rule itself run against the real one.

unittest rather than pytest, so they run with nothing installed beyond the
hub's own requirements.
"""

from __future__ import annotations

import base64
import ipaddress
import pathlib
import re
import socket
import socketserver
import struct
import sys
import tempfile
import threading
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "dnsmith/hub"))

try:
    import dns.message
    import dns.name
    import dns.rcode
    import dns.rdataclass
    import dns.rdatatype
    import dns.tsig
    import httpx  # noqa: F401
    import pydantic  # noqa: F401
    import starlette  # noqa: F401
except ImportError as _missing:  # pragma: no cover
    raise unittest.SkipTest(
        f"Abhängigkeit fehlt ({_missing.name}); siehe tests/README.md"
    ) from _missing

from dnsmith_hub import ssrf  # noqa: E402
from dnsmith_hub.adapters import native  # noqa: E402
from dnsmith_hub.adapters.base import AdapterError  # noqa: E402
from dnsmith_hub.adapters.providers import rfc2136, support  # noqa: E402
from dnsmith_hub.errors import MESSAGES, explain  # noqa: E402
from dnsmith_hub.scheduler import Scheduler  # noqa: E402
from dnsmith_hub.secrets import SecretStore  # noqa: E402
from dnsmith_hub.service import Service  # noqa: E402
from dnsmith_hub.store import ConfigStore  # noqa: E402

from tests.test_hub import StubCaller, StubSources, load_registry  # noqa: E402

SECRET = base64.b64encode(b"a-test-secret-of-some-length-123").decode()
OTHER_SECRET = base64.b64encode(b"a-completely-different-secret-xx").decode()
KEY_NAME = "dnsmith-key"
ORIGINAL_SERVER_ALLOWED = rfc2136.server_allowed


def _loopback_only(address) -> bool:
    """The module's own rule, plus 127.0.0.0/8 so the stub can be reached."""
    return address in ipaddress.ip_network("127.0.0.0/8") or ORIGINAL_SERVER_ALLOWED(address)


# ---------------------------------------------------------------------------
# The stub server
# ---------------------------------------------------------------------------


class StubServer:
    """A name server that accepts signed dynamic updates for one zone."""

    def __init__(self, transport: str, *, zone: str = "example.com.",
                 secret: str = SECRET, algorithm=dns.tsig.HMAC_SHA256) -> None:
        self.transport = transport
        self.zone = dns.name.from_text(zone)
        self.key = dns.tsig.Key(dns.name.from_text(KEY_NAME), base64.b64decode(secret), algorithm)
        # (name, "A") -> (ttl, [values])
        self.records: dict[tuple[dns.name.Name, str], tuple[int, list[str]]] = {}
        self.requests: list = []
        self.rejected = 0
        # Knobs for the failure tests.
        self.rcode: int | None = None
        self.sign = True
        self.silent = False
        self.sign_with: dns.tsig.Key | None = None

        self._stopped = threading.Event()
        outer = self

        if transport == "tcp":
            class Handler(socketserver.BaseRequestHandler):
                def handle(self):
                    header = self._read(2)
                    if not header:
                        return
                    wire = self._read(struct.unpack("!H", header)[0])
                    reply = outer.respond(wire)
                    if reply is None:
                        outer._stopped.wait(5)
                        return
                    self.request.sendall(struct.pack("!H", len(reply)) + reply)

                def _read(self, count: int) -> bytes:
                    data = b""
                    while len(data) < count:
                        chunk = self.request.recv(count - len(data))
                        if not chunk:
                            break
                        data += chunk
                    return data

            server_class = socketserver.ThreadingTCPServer
        else:
            class Handler(socketserver.BaseRequestHandler):
                def handle(self):
                    wire, sock = self.request
                    reply = outer.respond(wire)
                    if reply is not None:
                        sock.sendto(reply, self.client_address)

            server_class = socketserver.ThreadingUDPServer

        server_class.daemon_threads = True
        self._server = server_class(("127.0.0.1", 0), Handler)
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stopped.set()
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)

    # -- what a name server does ------------------------------------------

    def respond(self, wire: bytes) -> bytes | None:
        try:
            message = dns.message.from_wire(wire, keyring=self.key)
        except Exception:
            # A signature this server cannot verify: NOTAUTH, unsigned.
            self.rejected += 1
            flags = 0x8000 | (5 << 11) | dns.rcode.NOTAUTH
            return wire[:2] + struct.pack("!HHHHH", flags, 0, 0, 0, 0)

        self.requests.append(message)
        if self.silent:
            return None

        response = dns.message.make_response(message)
        if self.rcode is not None:
            response.set_rcode(self.rcode)
        elif message.zone[0].name != self.zone:
            response.set_rcode(dns.rcode.NOTZONE)
        else:
            self._apply(message)

        if not self.sign:
            response.keyring = None
            response.tsig = None
        elif self.sign_with is not None:
            response.use_tsig(self.sign_with, algorithm=self.sign_with.algorithm)
        return response.to_wire()

    def _apply(self, message) -> None:
        for rrset in message.update:
            key = (rrset.name, dns.rdatatype.to_text(rrset.rdtype))
            if rrset.deleting == dns.rdataclass.ANY and rrset.rdtype == dns.rdatatype.ANY:
                # "Delete all RRsets from a name" (RFC 2136 2.5.3): every type goes,
                # so an update that wipes the name cannot pass for one that keeps A.
                for existing in [k for k in self.records if k[0] == rrset.name]:
                    del self.records[existing]
            elif rrset.deleting == dns.rdataclass.ANY:
                self.records.pop(key, None)
            else:
                ttl, values = self.records.setdefault(key, (rrset.ttl, []))
                values.extend(rdata.to_text() for rdata in rrset)
                self.records[key] = (rrset.ttl, values)

    def values(self, name: str, rdtype: str = "A") -> list[str]:
        entry = self.records.get((dns.name.from_text(name), rdtype))
        return list(entry[1]) if entry else []

    def ttl(self, name: str, rdtype: str = "A") -> int | None:
        entry = self.records.get((dns.name.from_text(name), rdtype))
        return entry[0] if entry else None


def context(owner="home", ipv6=False, domain="example.com"):
    hostname = domain if owner == "@" else f"{owner}.{domain}"
    return support.Context(
        ip="2001:db8::1" if ipv6 else "203.0.113.7",
        ipv4=None if ipv6 else "203.0.113.7",
        ipv6="2001:db8::1" if ipv6 else None,
        rrtype="AAAA" if ipv6 else "A",
        hostname=hostname,
        domain=domain,
        owner=owner,
        subdomain="" if owner == "@" else owner,
    )


def values_for(stub: StubServer, **overrides):
    values = {
        "server": "127.0.0.1",
        "port": stub.port,
        "transport": stub.transport,
        "tsig_key_name": KEY_NAME,
        "tsig_algorithm": "hmac-sha256",
        "tsig_secret": SECRET,
        "ttl": 300,
    }
    values.update(overrides)
    return values


def run(values, ctx=None):
    return rfc2136.update(support.Api(None), values, ctx or context())


class StubTestCase(unittest.TestCase):
    """Starts a stub per test and lets the module reach it on loopback."""

    transport = "tcp"

    def setUp(self):
        patch = mock.patch.object(rfc2136, "server_allowed", _loopback_only)
        patch.start()
        self.addCleanup(patch.stop)
        # A silent server must cost two seconds, not ten. 0.5 s was too short:
        # the stub answers from a new thread per connection, and on Windows a
        # thread start alone was measured at up to 460 ms (2026-11-28).
        timeout = mock.patch.object(rfc2136, "TIMEOUT", 2.0)
        timeout.start()
        self.addCleanup(timeout.stop)

        self.server = StubServer(self.transport)
        self.addCleanup(self.server.stop)

    def values(self, **overrides):
        return values_for(self.server, **overrides)

    def refused_with(self, code, values=None, ctx=None) -> AdapterError:
        with self.assertRaises(AdapterError) as caught:
            run(values or self.values(), ctx)
        self.assertEqual(caught.exception.code, code,
                         f"{caught.exception.message} {caught.exception.detail}")
        return caught.exception


# ---------------------------------------------------------------------------
# What an update does
# ---------------------------------------------------------------------------


class UpdateBehaviour:
    """Mixed into one TCP and one UDP case, so both transports are exercised."""

    def test_the_record_is_set(self):
        outcome = run(self.values())

        self.assertTrue(outcome.ok)
        self.assertEqual(self.server.values("home.example.com."), ["203.0.113.7"])
        self.assertEqual(self.server.ttl("home.example.com."), 300)

    def test_an_existing_record_is_replaced_not_added_to(self):
        self.server.records[(dns.name.from_text("home.example.com."), "A")] = (60, ["198.51.100.1"])

        run(self.values())

        self.assertEqual(self.server.values("home.example.com."), ["203.0.113.7"])

    def test_it_is_one_message(self):
        """Delete and add travel together, so the name is never empty in between."""
        run(self.values())

        self.assertEqual(len(self.server.requests), 1)
        update = self.server.requests[0].update
        self.assertEqual([r.deleting for r in update], [dns.rdataclass.ANY, None])

    def test_repeating_the_update_changes_nothing(self):
        run(self.values())
        run(self.values())

        self.assertEqual(self.server.values("home.example.com."), ["203.0.113.7"])

    def test_the_configured_ttl_is_used(self):
        run(self.values(ttl=900))

        self.assertEqual(self.server.ttl("home.example.com."), 900)

    def test_aaaa_leaves_the_a_record_alone(self):
        run(self.values())
        run(self.values(), context(ipv6=True))

        self.assertEqual(self.server.values("home.example.com.", "A"), ["203.0.113.7"])
        self.assertEqual(self.server.values("home.example.com.", "AAAA"), ["2001:db8::1"])

    def test_the_zone_apex(self):
        run(self.values(), context(owner="@"))

        self.assertEqual(self.server.values("example.com."), ["203.0.113.7"])

    def test_the_zone_field_overrides_the_domain(self):
        """A record in dyn.example.com on a server that owns example.com."""
        ctx = context(owner="home", domain="dyn.example.com")

        run(self.values(zone="example.com"), ctx)

        self.assertEqual(self.server.values("home.dyn.example.com."), ["203.0.113.7"])
        self.assertEqual(self.server.requests[0].zone[0].name, dns.name.from_text("example.com."))

    def test_a_name_outside_the_zone_sends_nothing(self):
        error = self.refused_with("config", self.values(zone="other.org"))

        self.assertIn("other.org", error.message)
        self.assertEqual(self.server.requests, [])

    def test_the_secret_may_be_wrapped_like_in_a_key_file(self):
        wrapped = SECRET[:12] + "\n  " + SECRET[12:] + "\n"

        self.assertTrue(run(self.values(tsig_secret=wrapped)).ok)

    def test_the_other_algorithms(self):
        for name, constant in rfc2136.ALGORITHMS.items():
            with self.subTest(algorithm=name):
                server = StubServer(self.transport, algorithm=constant)
                self.addCleanup(server.stop)
                outcome = run(values_for(server, tsig_algorithm=name))
                self.assertTrue(outcome.ok)
                self.assertEqual(server.values("home.example.com."), ["203.0.113.7"])


class TestUpdateOverTCP(UpdateBehaviour, StubTestCase):
    transport = "tcp"


class TestUpdateOverUDP(UpdateBehaviour, StubTestCase):
    transport = "udp"


# ---------------------------------------------------------------------------
# What goes wrong, and what the user is told
# ---------------------------------------------------------------------------


class FailureBehaviour:
    def test_a_wrong_secret_is_an_auth_error(self):
        self.refused_with("auth", self.values(tsig_secret=OTHER_SECRET))

        self.assertEqual(self.server.rejected, 1)
        self.assertEqual(self.server.records, {})

    def test_a_wrong_key_name_is_an_auth_error(self):
        self.refused_with("auth", self.values(tsig_key_name="someone-else"))

        self.assertEqual(self.server.records, {})

    def test_a_wrong_algorithm_is_an_auth_error(self):
        self.refused_with("auth", self.values(tsig_algorithm="hmac-sha512"))

        self.assertEqual(self.server.records, {})

    def test_refused_by_policy(self):
        self.server.rcode = dns.rcode.REFUSED

        error = self.refused_with("auth")
        self.assertIn("REFUSED", error.message)

    def test_notauth(self):
        self.server.rcode = dns.rcode.NOTAUTH

        self.refused_with("auth")

    def test_notzone_points_at_the_zone(self):
        self.server.rcode = dns.rcode.NOTZONE

        error = self.refused_with("config")
        self.assertIn("Zone", error.message)

    def test_servfail(self):
        self.server.rcode = dns.rcode.SERVFAIL

        self.refused_with("provider_response")

    def test_an_unknown_response_code_is_named(self):
        self.server.rcode = dns.rcode.YXDOMAIN

        error = self.refused_with("provider_response")
        self.assertIn("YXDOMAIN", error.message)

    def test_an_unsigned_success_is_not_believed(self):
        """Anything on the path could have sent a bare NOERROR."""
        self.server.sign = False

        self.refused_with("auth")

    def test_an_answer_signed_with_another_key_is_not_believed(self):
        self.server.sign_with = dns.tsig.Key(
            dns.name.from_text("impostor"), base64.b64decode(OTHER_SECRET), dns.tsig.HMAC_SHA256)

        self.refused_with("auth")

    def test_silence_is_a_timeout(self):
        self.server.silent = True

        error = self.refused_with("timeout")

        # The generic timeout offers nothing to check: a slow provider is not
        # the user's to fix. A silent server of their own is.
        explained = explain(error.as_dict())
        self.assertIn("Läuft der DNS-Server, und ist die Adresse richtig?", explained["checks"])

    def test_a_secret_that_is_not_base64(self):
        self.refused_with("config", self.values(tsig_secret="not base64 !!"))
        self.assertEqual(self.server.requests, [])

    def test_missing_credentials(self):
        self.refused_with("auth", self.values(tsig_secret=""))
        self.assertEqual(self.server.requests, [])

    def test_the_secret_never_appears_in_an_error(self):
        for values in (self.values(tsig_secret=OTHER_SECRET), self.values(tsig_secret="bad !!")):
            with self.assertRaises(AdapterError) as caught:
                run(values)
            text = f"{caught.exception.message} {caught.exception.detail}"
            self.assertNotIn(OTHER_SECRET, text)
            self.assertNotIn("bad !!", text)

    def test_an_unreachable_server(self):
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        free_port = probe.getsockname()[1]
        probe.close()

        # A closed port is an immediate refusal on Linux and a wait that runs
        # into the timeout on a Windows TCP connect; either way it is "not
        # reachable", and the record is left alone.
        with self.assertRaises(AdapterError) as caught:
            run(self.values(port=free_port))
        self.assertIn(caught.exception.code, ("network", "timeout"))

        # Not "Ist der Dienst des Anbieters gerade gestört?": the server is the
        # user's own, so the first thing to check is whether it runs.
        explained = explain(caught.exception.as_dict())
        self.assertNotEqual(explained["message"], MESSAGES[caught.exception.code][0])
        self.assertIn("Läuft der DNS-Server, und ist die Adresse richtig?", explained["checks"])

    def test_no_route_to_the_server_says_what_to_check(self):
        """The case the device showed (2026-11-29): Errno 113, not a timeout.

        A closed port above may end either way depending on the system; this
        one is the network branch for certain.
        """
        failure = OSError(113, "No route to host")
        with mock.patch.object(rfc2136, "_send", side_effect=failure):
            error = self.refused_with("network")

        explained = explain(error.as_dict())
        self.assertEqual(explained["message"], "Der DNS-Server war nicht erreichbar.")
        self.assertNotIn("Ist der Dienst des Anbieters gerade gestört?", explained["checks"])
        self.assertIn("Stimmen Port und Transport (TCP oder UDP)?", explained["checks"])

    def test_nonsense_in_the_port_and_transport(self):
        self.refused_with("config", self.values(port="eighty"))
        self.refused_with("config", self.values(port=70000))
        self.refused_with("config", self.values(transport="carrier-pigeon"))


class TestFailuresOverTCP(FailureBehaviour, StubTestCase):
    transport = "tcp"


class TestFailuresOverUDP(FailureBehaviour, StubTestCase):
    transport = "udp"


class TestSeveralAddresses(StubTestCase):
    def test_the_next_address_is_tried_when_one_does_not_answer(self):
        # Nothing listens on 127.0.0.2 for this port, so the first attempt is refused.
        resolved = [ipaddress.ip_address("127.0.0.2"), ipaddress.ip_address("127.0.0.1")]

        with mock.patch.object(rfc2136, "_resolve", return_value=resolved):
            outcome = run(self.values(server="dns.home.example"))

        self.assertTrue(outcome.ok)
        self.assertEqual(self.server.values("home.example.com."), ["203.0.113.7"])

    def test_the_datagram_goes_to_the_approved_address(self):
        """No second lookup between the check and the send (DNS rebinding)."""
        sent_to = []

        def capture(message, address, port, transport):
            sent_to.append(str(address))
            raise rfc2136.dns.exception.Timeout()

        resolved = [ipaddress.ip_address("192.168.1.53")]
        with mock.patch.object(rfc2136, "_resolve", return_value=resolved) as resolve, \
                mock.patch.object(rfc2136, "_send", capture):
            with self.assertRaises(AdapterError):
                run(self.values(server="ns.home.example"))

        self.assertEqual(sent_to, ["192.168.1.53"])
        self.assertEqual(resolve.call_count, 1)


# ---------------------------------------------------------------------------
# Condition 1: the exception is this module's, and only this module's
# ---------------------------------------------------------------------------


class TestTheAddressRule(unittest.TestCase):
    """Runs against the real rule: no stub, no patch."""

    ALLOWED = ["192.168.1.53", "10.0.0.1", "172.16.5.5", "172.31.255.254", "100.64.0.1",
               "fd00::53", "fc00::1", "8.8.8.8", "2606:4700:4700::1111"]
    REFUSED = ["127.0.0.1", "127.1.2.3", "::1", "169.254.1.1", "169.254.169.254",
               "fd00:ec2::254", "fe80::1", "0.0.0.0", "0.1.2.3", "::",
               "224.0.0.1", "ff02::1", "255.255.255.255", "240.0.0.1",
               "::ffff:127.0.0.1", "::ffff:169.254.169.254", "::ffff:224.0.0.1"]

    def test_a_server_may_be_in_the_home_network(self):
        for text in self.ALLOWED:
            with self.subTest(address=text):
                self.assertTrue(rfc2136.server_allowed(ipaddress.ip_address(text)))

    def test_the_rest_stays_refused(self):
        for text in self.REFUSED:
            with self.subTest(address=text):
                self.assertFalse(rfc2136.server_allowed(ipaddress.ip_address(text)))

    def test_a_literal_address_is_judged_directly(self):
        with self.assertRaises(AdapterError) as caught:
            rfc2136.approved_addresses("127.0.0.1", 53, "tcp")
        self.assertEqual(caught.exception.code, "config")

        self.assertEqual(rfc2136.approved_addresses("192.168.1.53", 53, "tcp"),
                         [ipaddress.ip_address("192.168.1.53")])

    def test_every_answer_for_a_name_must_pass(self):
        """One loopback answer among good ones is enough to refuse the name."""
        resolved = [ipaddress.ip_address("192.168.1.53"), ipaddress.ip_address("127.0.0.1")]

        with mock.patch.object(rfc2136, "_resolve", return_value=resolved):
            with self.assertRaises(AdapterError) as caught:
                rfc2136.approved_addresses("ns.home.example", 53, "tcp")

        self.assertIn("127.0.0.1", caught.exception.message)

    def test_an_invalid_hostname_is_a_config_error(self):
        values = {"server": "192.168.1.53", "zone": "example.com",
                  "tsig_key_name": KEY_NAME, "tsig_secret": SECRET}
        with self.assertRaises(AdapterError) as caught:
            rfc2136.probe(values, context(owner="a" * 64))

        self.assertEqual(caught.exception.code, "config")
        self.assertIn("Hostname", caught.exception.message)
        self.assertEqual(explain(caught.exception.as_dict())["message"], rfc2136._BAD_HOSTNAME[0])

    def test_nothing_is_sent_to_a_refused_address(self):
        with mock.patch.object(rfc2136, "_send") as send:
            with self.assertRaises(AdapterError):
                run({"server": "169.254.169.254", "tsig_key_name": KEY_NAME,
                     "tsig_secret": SECRET})
        send.assert_not_called()


class TestTheHTTPGuardIsUntouched(unittest.TestCase):
    """The allowance must not have leaked into the guard every other provider uses."""

    PRIVATE = ["192.168.1.53", "10.0.0.1", "172.16.5.5", "100.64.0.1", "127.0.0.1"]

    def test_ssrf_still_refuses_private_addresses(self):
        for text in self.PRIVATE:
            with self.subTest(address=text):
                self.assertFalse(ssrf.is_public_address(ipaddress.ip_address(text)))
                with self.assertRaises(ssrf.URLRejected):
                    ssrf.check_url(f"https://{text}/update")

    def test_the_http_caller_still_refuses_private_addresses(self):
        for text in self.PRIVATE:
            with self.subTest(address=text):
                with self.assertRaises(ssrf.URLRejected):
                    native.HTTPCaller().call(f"https://{text}/update")

    def test_nothing_but_the_module_knows_about_the_exception(self):
        """The rule has one home. A second reference is how it spreads."""
        hub = ROOT / "dnsmith/hub/dnsmith_hub"
        names = ("rfc2136", "server_allowed")
        offenders = [
            str(path.relative_to(ROOT)) for path in hub.rglob("*.py")
            if path.name != "rfc2136.py" and any(name in path.read_text(encoding="utf-8") for name in names)
        ]
        self.assertEqual(offenders, [])

    def test_no_other_provider_module_uses_it(self):
        directory = ROOT / "dnsmith/hub/dnsmith_hub/adapters/providers"
        for path in directory.glob("*.py"):
            if path.name == "rfc2136.py":
                continue
            self.assertNotIn("dns.query", path.read_text(encoding="utf-8"), path.name)


# ---------------------------------------------------------------------------
# Conditions 2 and 3: what the user is told
# ---------------------------------------------------------------------------


class TestTheUserIsTold(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.registry = load_registry()
        cls.provider = cls.registry.get("rfc2136")

    def test_the_form_says_it_talks_to_the_own_network(self):
        """Condition 2: in the form, not only in a manual."""
        notes = " ".join(self.provider.manifest.get("notes") or [])

        self.assertIn("eigenen Netz", notes)
        self.assertIn("private", notes)

    def test_the_server_field_says_it_too(self):
        field = self.provider.field("server")

        self.assertIn("eigenen Netz", field["help"])

    def test_the_form_carries_the_note_to_the_ui(self):
        from dnsmith_hub.registry import build_form

        form = build_form(self.provider)

        self.assertTrue(any("eigenen Netz" in note for note in form["notes"]))

    def test_the_security_statements_name_the_exception(self):
        """Condition 3: the promise is no longer unconditional, so it says so."""
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        docs = (ROOT / "dnsmith/DOCS.md").read_text(encoding="utf-8")
        changelog = (ROOT / "dnsmith/CHANGELOG.md").read_text(encoding="utf-8")

        security_readme = readme.split("Zugangsdaten und Sicherheit", 1)[1].split("\n---", 1)[0]
        security_docs = docs.split("\n## Sicherheit", 1)[1].split("\n## ", 1)[0]

        for label, text in (("README", security_readme), ("DOCS", security_docs)):
            with self.subTest(file=label):
                self.assertIn("RFC 2136", text)
                self.assertRegex(text, r"(?i)ausnahme")
        self.assertRegex(changelog.split("## [0.1.5]")[0], r"RFC 2136")

    def test_the_form_has_the_fields_a_tsig_update_needs(self):
        fields = {field["id"]: field for field in self.provider.manifest["fields"]}

        for name in ("server", "tsig_key_name", "tsig_secret"):
            self.assertTrue(fields[name]["required"], name)
        self.assertEqual(fields["tsig_secret"]["type"], "multiline_secret")
        self.assertEqual(fields["tsig_algorithm"]["default"], "hmac-sha256")
        self.assertEqual({o["value"] for o in fields["tsig_algorithm"]["options"]},
                         set(rfc2136.ALGORITHMS))


# ---------------------------------------------------------------------------
# Through the scheduler, as a user would reach it
# ---------------------------------------------------------------------------


class TestThroughTheScheduler(unittest.TestCase):
    def setUp(self):
        for target, replacement in ((rfc2136, _loopback_only),):
            patch = mock.patch.object(target, "server_allowed", replacement)
            patch.start()
            self.addCleanup(patch.stop)

        self.server = StubServer("tcp")
        self.addCleanup(self.server.stop)

        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        base = pathlib.Path(self.directory.name)

        self.registry = load_registry()
        self.secrets = SecretStore(base / "secrets.json")
        self.store = ConfigStore(base / "config.json", self.secrets, self.registry)
        self.sources = StubSources(ipv4="203.0.113.9", ipv6="2001:db8::1")
        self.scheduler = Scheduler(
            registry=self.registry, store=self.store, secrets=self.secrets,
            native=native.NativeAdapter(caller=StubCaller()), sources=self.sources,
        )
        self.service = Service(
            registry=self.registry, store=self.store, secrets=self.secrets,
            scheduler=self.scheduler,
        )

    def create(self, ip_version="dual_stack", **values):
        return self.service.create_record({
            "provider_id": "rfc2136",
            "domain": "example.com",
            "owner": "home",
            "ip_version": ip_version,
            "values": {
                "server": "127.0.0.1",
                "port": self.server.port,
                "transport": "tcp",
                "tsig_key_name": KEY_NAME,
                "tsig_secret": SECRET,
                **values,
            },
        })

    def test_a_dual_stack_record_sets_both_families(self):
        record = self.create()

        status = self.scheduler.update(record.id)

        self.assertEqual(status.state.value, "success", status.error)
        self.assertEqual(self.server.values("home.example.com.", "A"), ["203.0.113.9"])
        self.assertEqual(self.server.values("home.example.com.", "AAAA"), ["2001:db8::1"])
        # One message per family: a module is handed one record type at a time.
        self.assertEqual(len(self.server.requests), 2)

    def test_the_secret_is_stored_as_a_secret(self):
        record = self.create()

        stored = (pathlib.Path(self.directory.name) / "config.json").read_text(encoding="utf-8")

        self.assertNotIn(SECRET, stored)
        self.assertEqual(self.secrets.get(record.id, "tsig_secret"), SECRET)

    def test_a_failure_reaches_the_record_status(self):
        record = self.create(tsig_secret=OTHER_SECRET)

        status = self.scheduler.update(record.id)

        self.assertEqual(status.state.value, "fail")
        self.assertEqual(status.error["code"], "auth")
        self.assertNotIn(OTHER_SECRET, str(status.error))
        self.assertEqual(self.server.records, {})

    def test_without_the_exception_a_private_server_is_refused_end_to_end(self):
        """The same record, with the real rule: a loopback server is not reachable."""
        record = self.create()
        with mock.patch.object(rfc2136, "server_allowed", ORIGINAL_SERVER_ALLOWED):
            status = self.scheduler.update(record.id)

        self.assertEqual(status.state.value, "fail")
        self.assertEqual(self.server.requests, [])
        # What the overview shows: the module's own words, from the stored status.
        self.assertEqual(explain(status.error)["message"], rfc2136._NOT_ALLOWED[0])

    # -- the check before saving ---------------------------------------------

    def check(self, mode="live", **values):
        return self.service.probe({
            "provider_id": "rfc2136",
            "domain": "example.com",
            "owner": "home",
            "values": {
                "server": "127.0.0.1",
                "port": self.server.port,
                "transport": "tcp",
                "tsig_key_name": KEY_NAME,
                "tsig_secret": SECRET,
                **values,
            },
        }, mode)

    def test_the_live_check_approves_the_server_and_sends_nothing(self):
        result = self.check()

        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.checked, "settings")
        self.assertIn("127.0.0.1", result.message)
        self.assertEqual(self.server.requests, [])
        self.assertEqual(self.server.records, {})

    def test_the_live_check_refuses_a_loopback_server(self):
        """Before saving, not only at the first update (measured on the device 2026-11-29)."""
        with mock.patch.object(rfc2136, "server_allowed", ORIGINAL_SERVER_ALLOWED):
            result = self.check()

        self.assertFalse(result.ok)
        self.assertEqual(result.error["code"], "config")
        explained = explain(result.error)
        self.assertEqual(explained["message"], rfc2136._NOT_ALLOWED[0])
        self.assertIn("127.0.0.1", explained["technical"])
        self.assertEqual(self.server.requests, [])

    def test_the_live_check_reports_a_name_that_does_not_resolve(self):
        failure = socket.gaierror(socket.EAI_NONAME, "Name or service not known")
        with mock.patch.object(rfc2136.socket, "getaddrinfo", side_effect=failure):
            result = self.check(server="ns.example.invalid")

        self.assertFalse(result.ok)
        self.assertEqual(explain(result.error)["message"], rfc2136._UNRESOLVED[0])

    def test_the_live_check_catches_a_name_outside_the_zone(self):
        result = self.check(zone="example.org")

        self.assertFalse(result.ok)
        self.assertEqual(result.error["code"], "config")
        self.assertEqual(self.server.requests, [])
        explained = explain(result.error)
        self.assertEqual(explained["message"], rfc2136._OUTSIDE_ZONE[0])
        self.assertNotIn("Das fehlende Feld ergänzen und erneut speichern.", explained["checks"])

    def test_the_live_check_answers_an_invalid_zone_name(self):
        """A typo in the zone is a failed check, not an exception (gegenpruefer 2026-11-29)."""
        for zone in ("example..com", "a" * 64 + ".com"):
            with self.subTest(zone=zone):
                result = self.check(zone=zone)

                self.assertFalse(result.ok)
                self.assertEqual(result.error["code"], "config")
                self.assertIn(zone, result.error["summary"])
                # Nothing is missing, so not "das fehlende Feld ergänzen".
                explained = explain(result.error)
                self.assertEqual(explained["message"], rfc2136._BAD_ZONE[0])
                self.assertIn(rfc2136._EMPTY_ZONE_IS_DOMAIN, explained["checks"])

    def test_the_live_check_answers_an_invalid_server_name(self):
        """Python refuses these before any resolver is asked (gegenpruefer 2026-11-29)."""
        for server in ("dns..home", "a" * 64 + ".home"):
            with self.subTest(server=server):
                result = self.check(server=server)

                self.assertFalse(result.ok)
                self.assertEqual(result.error["code"], "config")
                self.assertEqual(explain(result.error)["message"], rfc2136._UNRESOLVED[0])

    def test_the_test_endpoint_answers_an_invalid_server_name(self):
        """Through HTTP, where the gegenpruefer measured a 500 (2026-11-29)."""
        from starlette.testclient import TestClient

        from dnsmith_hub.api import create_app

        client = TestClient(create_app(self.service), raise_server_exceptions=False)
        response = client.post("/api/v1/test", json={
            "provider_id": "rfc2136", "domain": "example.com", "owner": "home", "mode": "live",
            "values": {"server": "dns..home", "port": 53, "transport": "tcp",
                       "tsig_key_name": KEY_NAME, "tsig_secret": SECRET},
        })

        self.assertEqual(response.status_code, 200, response.text[:200])
        self.assertFalse(response.json()["ok"])
        self.assertEqual(response.json()["error"]["message"], rfc2136._UNRESOLVED[0])

    def test_the_update_reports_an_invalid_zone_name_as_config(self):
        record = self.create(zone="example..com")

        status = self.scheduler.update(record.id)

        self.assertEqual(status.state.value, "fail")
        self.assertEqual(status.error["code"], "config")
        self.assertEqual(self.server.requests, [])

    def test_the_live_check_checks_the_form_of_the_key(self):
        result = self.check(tsig_secret="kein base64 !!")

        self.assertFalse(result.ok)
        self.assertEqual(result.error["code"], "config")
        self.assertNotIn("kein base64 !!", str(explain(result.error)))

    def test_the_form_check_does_not_resolve(self):
        """Validate mode runs while the user types; it makes no network request."""
        with mock.patch.object(rfc2136, "_resolve") as resolve:
            result = self.check(mode="validate", server="ns.example.com")

        self.assertTrue(result.ok, result.error)
        resolve.assert_not_called()


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
