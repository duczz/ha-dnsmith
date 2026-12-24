"""What is sent, when, and what is made of the answer — the awkward cases.

Each class here covers one way an update used to go wrong without anybody
noticing: a request that was subtly wrong, a record searched for on the first
page only, a family written again and again because the other one failed.

Nothing here reaches the network.
"""

from __future__ import annotations

import ipaddress
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "dnsmith/hub"))
sys.path.insert(0, str(ROOT / "tests"))

# See test_hub.py for why this skips instead of failing.
try:
    import httpx
    import pydantic  # noqa: F401
    import starlette  # noqa: F401
    import yaml
except ImportError as _missing:  # pragma: no cover
    raise unittest.SkipTest(
        f"Abhängigkeit fehlt ({_missing.name}); siehe tests/README.md"
    ) from _missing

import test_hub  # noqa: E402
import test_provider_modules  # noqa: E402

from dnsmith_hub import ssrf  # noqa: E402
from dnsmith_hub.adapters import native  # noqa: E402
from dnsmith_hub.adapters.base import AdapterError, PublicIP  # noqa: E402
from dnsmith_hub.registry import apply_defaults  # noqa: E402
from dnsmith_hub.scheduler import BAN_SECONDS  # noqa: E402

PROVIDERS = ROOT / "dnsmith/providers"


def manifest(identifier: str) -> dict:
    return yaml.safe_load((PROVIDERS / f"{identifier}.yaml").read_text(encoding="utf-8"))


class Script:
    """A caller that answers from a list and remembers what was asked."""

    def __init__(self, *answers) -> None:
        self.answers = list(answers)
        self.calls: list[dict] = []

    def call(self, url, **kwargs):
        self.calls.append({"url": url, **kwargs})
        answer = self.answers.pop(0) if self.answers else {}
        return (200, answer if isinstance(answer, str) else json.dumps(answer))


def send(identifier: str, values: dict, caller, **override):
    data = manifest(identifier)
    context = {"ipv4": "203.0.113.7", "hostname": "home.example.com",
               "domain": "example.com", "owner": "home", **override}
    return native.NativeAdapter(caller=caller).update_declarative(
        data["request"], values, lookup=data.get("lookup"), create=data.get("create"),
        bindings=data.get("bindings"), **context)


# ---------------------------------------------------------------------------
# The request
# ---------------------------------------------------------------------------


class TestAnEmptyOptionalFieldStaysOutOfTheBody(unittest.TestCase):
    """An empty TTL is no TTL. As "" it is an invalid number."""

    def whole_placeholders(self, body, key=None):
        if isinstance(body, dict):
            for name, item in body.items():
                yield from self.whole_placeholders(item, name)
        elif isinstance(body, list):
            for item in body:
                yield from self.whole_placeholders(item, key)
        elif isinstance(body, str) and native.WHOLE_PLACEHOLDER.match(body):
            yield key, body[1:-1]

    def test_every_manifest_names_its_optional_fields(self):
        checked = 0
        for path in sorted(PROVIDERS.glob("*.yaml")):
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            optional = {field["id"] for field in data["fields"]
                        if not field.get("required") and "default" not in field
                        and field["type"] == "integer"}
            for owner in (data, *(data.get("modes") or {}).values()):
                for section in ("request", "create"):
                    block = owner.get(section) or {}
                    if block.get("body_type") != "json":
                        continue
                    for key, name in self.whole_placeholders(block.get("body")):
                        if name in optional:
                            checked += 1
                            with self.subTest(provider=path.stem, section=section):
                                self.assertIn(key, block.get("omit_if_empty") or [])
        self.assertGreaterEqual(checked, 9)

    def test_it_is_dropped_inside_a_list_too(self):
        caller = Script({})
        send("hostinger", {"token": "t", "ttl": ""}, caller)
        self.assertNotIn("ttl", caller.calls[-1]["json_body"]["zone"][0])

        caller = Script({})
        send("scaleway", {"secret_key": "t", "ttl": ""}, caller)
        record = caller.calls[-1]["json_body"]["changes"][0]["set"]["records"][0]
        self.assertEqual(record, {"data": "203.0.113.7", "name": "home"})

    def test_scaleway_gets_a_ttl_when_the_field_is_left_empty(self):
        """A user reports HTTP 400 without one, and every example has one."""
        values = apply_defaults(test_hub.load_registry().get("scaleway"), {"secret_key": "t", "ttl": ""})
        caller = Script({})
        send("scaleway", values, caller)
        record = caller.calls[-1]["json_body"]["changes"][0]["set"]["records"][0]
        self.assertEqual(record["ttl"], 3600)

    def test_a_ttl_that_was_given_is_sent_as_a_number(self):
        caller = Script({})
        send("spaceship", {"api_key": "k", "api_secret": "s", "ttl": 300}, caller)
        self.assertEqual(caller.calls[-1]["json_body"]["items"][0]["ttl"], 300)

    def test_an_empty_name_is_still_sent(self):
        """Servercow means the domain itself by it."""
        caller = Script({})
        send("servercow", {"username": "u", "password": "p", "ttl": ""}, caller,
             owner="@", hostname="example.com")
        self.assertEqual(caller.calls[-1]["json_body"],
                         {"type": "A", "name": "", "content": "203.0.113.7"})


class TestALookupReadsEveryPage(unittest.TestCase):
    """Not on the first page is not the same as not there.

    Taken for missing, the record was created a second time.
    """

    OTHER = {"id": "1", "name": "www", "host": "www", "type": "A"}
    WANTED = {"id": "77", "name": "home", "host": "home", "type": "A"}

    def test_the_record_on_the_second_page_is_updated(self):
        cases = {
            "vercel": ({"token": "t"}, [
                {"records": [self.OTHER], "pagination": {"next": 1540095775951}},
                {"records": [self.WANTED], "pagination": {"next": None}},
            ], ("until", "1540095775951")),
            "vultr": ({"apikey": "t"}, [
                {"records": [self.OTHER], "meta": {"links": {"next": "bmV4dA=="}}},
                {"records": [self.WANTED], "meta": {"links": {"next": ""}}},
            ], ("cursor", "bmV4dA==")),
            "name.com": ({"username": "u", "token": "t"}, [
                {"records": [self.OTHER], "nextPage": 2, "lastPage": 2},
                {"records": [self.WANTED]},
            ], ("page", "2")),
        }
        for identifier, (values, pages, (param, value)) in cases.items():
            with self.subTest(provider=identifier):
                caller = Script(*pages, {})
                send(identifier, values, caller)

                self.assertNotIn(param, caller.calls[0]["params"] or {})
                self.assertEqual(caller.calls[1]["params"][param], value)
                self.assertTrue(caller.calls[2]["url"].endswith("/77"), caller.calls[2]["url"])
                self.assertIn(caller.calls[2]["method"], ("PATCH", "PUT"))

    def test_linode_counts_its_pages(self):
        caller = Script(
            {"data": [{"id": 5, "domain": "example.com"}]},
            {"data": [self.OTHER], "page": 1, "pages": 2},
            {"data": [self.WANTED], "page": 2, "pages": 2}, {},
        )
        send("linode", {"token": "t"}, caller)
        self.assertEqual(caller.calls[1]["params"], {"page_size": "500"})
        self.assertEqual(caller.calls[2]["params"], {"page_size": "500", "page": "2"})
        self.assertTrue(caller.calls[3]["url"].endswith("/domains/5/records/77"))

    def test_a_record_on_no_page_is_created_once(self):
        caller = Script(
            {"records": [self.OTHER], "pagination": {"next": 10}},
            {"records": [], "pagination": {"next": None}}, {},
        )
        send("vercel", {"token": "t"}, caller)
        self.assertEqual([call["method"] for call in caller.calls], ["GET", "GET", "POST"])

    def test_a_list_that_repeats_itself_ends(self):
        caller = Script(*[{"records": [], "pagination": {"next": 10}}] * 2, {})
        send("vercel", {"token": "t"}, caller)
        self.assertEqual(len(caller.calls), 3)

    def test_a_list_without_end_is_an_error_and_not_a_new_record(self):
        caller = Script(*[{"records": [], "pagination": {"next": number + 1}}
                          for number in range(500)])
        with self.assertRaises(AdapterError) as caught:
            send("vercel", {"token": "t"}, caller)
        self.assertEqual(caught.exception.code, "provider_response")
        self.assertEqual({call["method"] for call in caller.calls}, {"GET"})

    def test_aliyun(self):
        def listing(*names):
            return json.dumps({"TotalCount": 501, "DomainRecords": {"Record": [
                {"RecordId": name, "RR": name, "Type": "A", "Value": "198.51.100.1"}
                for name in names]}})

        caller = test_provider_modules.Scripted(listing("home-office"), listing("HOME"), "{}")
        test_provider_modules.TestAliyun("send").send(caller)

        self.assertEqual([call["params"].get("PageNumber") for call in caller.calls],
                         ["1", "2", None])
        self.assertEqual(caller.calls[0]["params"]["PageSize"], "500")
        self.assertEqual(caller.calls[2]["params"]["RecordId"], "HOME")


class TestTheOutboundCall(unittest.TestCase):
    def call(self, url, answer=b"good", **kwargs):
        seen = []

        def handler(request):
            seen.append(request)
            return httpx.Response(200, content=answer)

        guarded = ssrf.GuardedURL(url=url, scheme="https", host="ddns.example.org", port=443,
                                  pinned_addresses=(ipaddress.ip_address("203.0.113.10"),))
        with mock.patch.object(ssrf, "check_url", return_value=guarded):
            result = native.HTTPCaller(transport=httpx.MockTransport(handler)).call(url, **kwargs)
        return result, str(seen[0].url)

    def test_the_query_of_the_update_url_survives(self):
        _, sent = self.call("https://ddns.example.org/update?key=ab%2Bc&flag",
                            params={"myip": "203.0.113.7", "x": "ä b"})
        self.assertEqual(
            sent, "https://ddns.example.org/update?key=ab%2Bc&flag&myip=203.0.113.7&x=%C3%A4+b")

    def test_a_name_in_both_is_sent_once_with_the_current_value(self):
        _, sent = self.call("https://ddns.example.org/update?myip=1.2.3.4&key=k",
                            params={"myip": "203.0.113.7"})
        self.assertEqual(sent, "https://ddns.example.org/update?key=k&myip=203.0.113.7")

    def test_the_other_calls_are_byte_for_byte_what_httpx_makes_of_them(self):
        """Aliyun, Route 53 and OVH sign theirs."""
        for url, params in (
            ("https://ddns.example.org/endpoint.php?JSON", None),
            ("https://ddns.example.org/x", {"a": "b c", "sig": "+/="}),
        ):
            with self.subTest(url=url):
                _, sent = self.call(url, params=params)
                self.assertEqual(sent, str(httpx.Request("GET", url, params=params).url))

    def test_a_large_zone_arrives_whole(self):
        zone = json.dumps({"records": [{"name": f"host{n}", "id": n} for n in range(5000)]})
        self.assertGreater(len(zone), 64 * 1024)
        (_, body), _ = self.call("https://ddns.example.org/records", answer=zone.encode())
        self.assertEqual(len(json.loads(body)["records"]), 5000)

    def test_an_absurd_answer_is_refused_by_name(self):
        with mock.patch.object(native, "MAX_RESPONSE_BYTES", 100), \
                self.assertRaises(AdapterError) as caught:
            self.call("https://ddns.example.org/records", answer=b"x" * 101)
        self.assertEqual(caught.exception.code, "provider_response")
        self.assertIn("größer", caught.exception.message)


class TestGuardDetails(unittest.TestCase):
    def test_the_address_is_pinned_whatever_the_case_of_the_scheme(self):
        guarded = ssrf.check_url(
            "HTTPS://ddns.example.org/x",
            resolver=lambda *a, **k: [(0, 0, 0, "", ("93.184.216.34", 443))])
        self.assertEqual(native._url_with_address(guarded.url, guarded),  # noqa: SLF001
                         "HTTPS://93.184.216.34:443/x")

    def test_a_url_that_cannot_be_pinned_is_not_sent(self):
        guarded = ssrf.GuardedURL(url="x", scheme="https", host="h", port=443,
                                  pinned_addresses=(ipaddress.ip_address("93.184.216.34"),))
        with self.assertRaises(AdapterError):
            native._url_with_address("ftp://h/x", guarded)  # noqa: SLF001

    def test_site_local_addresses_are_not_public(self):
        self.assertFalse(ssrf.is_public_address(ipaddress.ip_address("fec0::1")))
        self.assertTrue(ssrf.is_public_address(ipaddress.ip_address("2606:4700::1111")))


# ---------------------------------------------------------------------------
# When
# ---------------------------------------------------------------------------


class ClockedHub(test_hub.HubTestCase):
    def setUp(self):
        super().setUp()
        self.now = [1000.0]
        self.scheduler._clock = lambda: self.now[0]  # noqa: SLF001

    def address(self, ipv4=None, ipv6=None):
        self.sources.value = PublicIP(ipv4=ipv4, ipv6=ipv6, ipv4_source="stub")

    def later(self, seconds):
        """Let time pass and run the timed pass; what it did, if anything."""
        self.now[0] += seconds
        results = self.scheduler.tick()
        return results[0] if results else None


class TestAnAddressOutage(ClockedHub):
    def test_the_same_address_afterwards_is_not_sent_again(self):
        record = self.add_generic()
        self.scheduler.update(record.id)
        self.address()
        self.assertEqual(self.later(400).error["code"], "ip")

        self.address("203.0.113.9")
        status = self.later(400)

        self.assertEqual(len(self.caller.calls), 1)
        self.assertEqual(status.state.value, "up_to_date")
        self.assertIsNone(status.error)

    def test_a_new_address_afterwards_is(self):
        record = self.add_generic()
        self.scheduler.update(record.id)
        self.address()
        self.later(400)
        self.address("198.51.100.4")
        self.assertEqual(self.later(400).current_ipv4, "198.51.100.4")
        self.assertEqual(len(self.caller.calls), 2)

    def test_a_failure_at_the_provider_is_retried_with_the_same_address(self):
        """A timeout does not say whether the write went through."""
        record = self.add_generic()
        self.scheduler.update(record.id)
        self.address("198.51.100.4")
        self.caller.body = "dnserr"
        self.later(400)
        # Back to the address that was confirmed before the failure.
        self.address("203.0.113.9")
        self.caller.body = "good"
        self.assertEqual(self.later(400).state.value, "success")
        self.assertEqual(len(self.caller.calls), 3)


class PerFamily:
    """A provider that takes one family per call and may refuse one of them."""

    def __init__(self) -> None:
        self.refuse: dict[str, AdapterError] = {}
        self.sent: list[str] = []

    def call(self, url, **kwargs):
        family = "ipv6" if ":" in kwargs["json_body"]["content"] else "ipv4"
        self.sent.append(family)
        if family in self.refuse:
            raise self.refuse[family]
        return 200, "{}"


class OneCallPerFamily(ClockedHub):
    def setUp(self):
        super().setUp()
        self.provider = PerFamily()
        self.scheduler.native = native.NativeAdapter(caller=self.provider)
        self.address("203.0.113.9", "2001:db8::1")
        self.record = self.service.create_record({
            "provider_id": "servercow", "domain": "example.com", "owner": "home",
            "ip_version": "dual_stack", "values": {"username": "u", "password": "p"},
        })

    def refuse(self, family, code="provider_response"):
        self.provider.refuse[family] = AdapterError(code, f"{code} text")


class TestOneFamilyFails(OneCallPerFamily):
    def test_only_the_missing_family_is_sent_again(self):
        self.refuse("ipv6")
        status = self.scheduler.update(self.record.id, force=False)

        self.assertEqual(status.state.value, "fail")
        self.assertEqual(status.current_ipv4, "203.0.113.9")
        self.assertIsNone(status.current_ipv6)
        self.assertEqual(status.error["summary"], "IPv6: provider_response text")

        self.later(400)
        self.assertEqual(self.provider.sent, ["ipv4", "ipv6", "ipv6"])

        self.provider.refuse.clear()
        status = self.later(1000)
        self.assertEqual(self.provider.sent, ["ipv4", "ipv6", "ipv6", "ipv6"])
        self.assertEqual(status.state.value, "success")
        self.assertEqual((status.current_ipv4, status.current_ipv6),
                         ("203.0.113.9", "2001:db8::1"))
        self.assertEqual(status.ip_change_count, 0)

    def test_a_failing_ipv4_does_not_keep_ipv6_from_being_written(self):
        self.refuse("ipv4", "not_found")
        status = self.scheduler.update(self.record.id, force=False)
        self.assertEqual(status.current_ipv6, "2001:db8::1")
        self.assertEqual(status.error["code"], "not_found")

        self.later(400)
        self.assertEqual(self.provider.sent, ["ipv4", "ipv6", "ipv4"])

    def test_refused_credentials_and_bans_end_it_at_once(self):
        for code in ("auth", "banned", "account", "rate_limit"):
            with self.subTest(code=code):
                self.provider.sent.clear()
                self.scheduler.forget(self.record.id)
                self.refuse("ipv4", code)
                self.scheduler.update(self.record.id)
                self.assertEqual(self.provider.sent, ["ipv4"])

    def test_a_ban_during_the_second_call_is_honoured(self):
        self.refuse("ipv6", "banned")
        self.assertIsNotNone(self.scheduler.update(self.record.id).banned_until)
        self.assertIsNone(self.later(BAN_SECONDS - 10))

    def test_an_ipv4_change_still_writes_both_in_order(self):
        """Told about IPv4 alone, some providers clear the other family."""
        self.scheduler.update(self.record.id)
        self.address("198.51.100.4", "2001:db8::1")
        status = self.later(400)
        self.assertEqual(self.provider.sent, ["ipv4", "ipv6"] * 2)
        self.assertEqual(status.previous_ips, ["203.0.113.9"])
        self.assertEqual(status.ip_change_count, 1)

    def test_the_button_sends_both_whatever_is_known(self):
        self.scheduler.update(self.record.id)
        self.scheduler.update(self.record.id)
        self.assertEqual(self.provider.sent, ["ipv4", "ipv6"] * 2)

    def test_a_crash_in_the_second_call_does_not_lose_the_first(self):
        self.provider.refuse["ipv6"] = RuntimeError("nobody thought of this")
        with self.assertLogs("dnsmith.hub", level="ERROR"):
            self.scheduler.update(self.record.id, force=False)
        self.provider.refuse.clear()
        status = self.later(400)
        self.assertEqual(self.provider.sent, ["ipv4", "ipv6", "ipv6"])
        self.assertEqual(status.current_ipv4, "203.0.113.9")

    def test_the_failed_family_going_missing_does_not_reset_its_wait(self):
        self.refuse("ipv6")
        self.scheduler.update(self.record.id, force=False)
        self.address("203.0.113.9", None)
        self.later(400)
        self.assertEqual(self.provider.sent, ["ipv4", "ipv6"])
        self.assertIn(self.record.id, self.scheduler._backoff)  # noqa: SLF001


class TestAFamilyThatWasNotPartOfTheUpdate(OneCallPerFamily):
    """Some providers clear IPv6 when they are told about IPv4 alone."""

    def test_it_is_sent_once_more_when_it_is_back(self):
        self.scheduler.update(self.record.id)
        self.address("198.51.100.4", None)
        self.later(400)
        self.assertEqual(self.provider.sent, ["ipv4", "ipv6", "ipv4"])

        self.address("198.51.100.4", "2001:db8::1")
        self.later(400)
        self.later(400)
        self.assertEqual(self.provider.sent, ["ipv4", "ipv6", "ipv4", "ipv6"])

    def test_an_outage_without_an_update_sends_nothing(self):
        self.scheduler.update(self.record.id)
        self.address("203.0.113.9", None)
        self.later(400)
        self.address("203.0.113.9", "2001:db8::1")
        self.later(400)
        self.assertEqual(self.provider.sent, ["ipv4", "ipv6"])

    def test_a_refused_update_puts_nothing_in_doubt(self):
        self.scheduler.update(self.record.id)
        self.refuse("ipv4", "not_found")
        self.address("198.51.100.4", None)
        self.later(400)
        self.address("198.51.100.4", "2001:db8::1")
        self.later(700)
        self.assertEqual(self.provider.sent, ["ipv4", "ipv6", "ipv4", "ipv4"])

    def test_an_update_that_may_have_arrived_counts_as_one(self):
        """A timeout does not say that nothing was written."""
        for code in ("timeout", "network", "provider_response"):
            with self.subTest(code=code):
                self.address("203.0.113.9", "2001:db8::1")
                self.scheduler.update(self.record.id)
                self.provider.sent.clear()
                self.refuse("ipv4", code)
                self.address("198.51.100.4", None)
                self.later(400)
                self.address(None, "2001:db8::1")
                self.later(700)
                self.assertEqual(self.provider.sent, ["ipv4", "ipv6"])
                self.provider.refuse.clear()

    def test_with_both_known_the_other_one_follows_at_once(self):
        self.scheduler.update(self.record.id)
        self.provider.sent.clear()
        self.refuse("ipv4", "timeout")
        self.address("198.51.100.4", "2001:db8::1")
        self.later(400)
        self.assertEqual(self.provider.sent, ["ipv4", "ipv6"])
        self.address(None, "2001:db8::1")
        self.later(700)
        self.assertEqual(self.provider.sent, ["ipv4", "ipv6"], "it is there already")

    def test_a_crash_is_not_a_refusal(self):
        self.scheduler.update(self.record.id)
        self.provider.sent.clear()
        self.address("198.51.100.4", None)
        with mock.patch.object(self.scheduler, "_perform", side_effect=KeyError("x")), \
                self.assertLogs(level="ERROR"):
            self.later(400)
        self.address(None, "2001:db8::1")
        self.later(700)
        self.assertEqual(self.provider.sent, ["ipv6"])

    def test_ipv4_is_safe_from_an_update_of_its_own_for_ipv6(self):
        self.scheduler.update(self.record.id)
        self.address(None, "2001:db8::2")
        self.later(400)
        self.address("203.0.113.9", "2001:db8::2")
        self.later(400)
        self.assertEqual(self.provider.sent, ["ipv4", "ipv6", "ipv6"])

    def test_a_missing_family_that_waits_is_not_called_up_to_date(self):
        self.service.update_settings({"update_cooldown": "1h"})
        self.scheduler.update(self.record.id)
        self.address("198.51.100.4", None)
        self.later(3700)
        self.address()
        self.later(400)
        self.address("198.51.100.4", "2001:db8::1")
        status = self.later(400)
        self.assertEqual(status.state.value, "waiting")
        self.assertIsNone(status.error)


class TestOneCallForBothFamilies(ClockedHub):
    def test_whichever_was_left_out_is_sent_again(self):
        """A dyndns2 server may clear what the call does not mention."""
        for left_out, alone in (("ipv4", (None, "2001:db8::2")),
                                ("ipv6", ("198.51.100.4", None))):
            with self.subTest(left_out=left_out):
                self.address("203.0.113.9", "2001:db8::1")
                record = self.service.create_record({
                    "provider_id": "dyndns2", "domain": "example.com", "owner": left_out,
                    "ip_version": "dual_stack", "values": {
                        "server": "https://dyn.example.com/nic/update",
                        "username": "u", "password": "p", "ipv6_parameter": "myipv6"}})
                self.caller.calls.clear()
                self.scheduler.update(record.id)
                self.address(*alone)
                self.later(400)
                self.assertEqual(len(self.caller.calls), 2)
                self.address(alone[0] or "203.0.113.9", alone[1] or "2001:db8::1")
                self.later(400)
                self.later(400)
                self.assertEqual(len(self.caller.calls), 3)
                self.service.delete_record(record.id)


class TestTheOtherFamilyDoesNotWaitAlong(OneCallPerFamily):
    """IPv6 refused for good is no reason to leave IPv4 on an old address."""

    def setUp(self):
        super().setUp()
        self.refuse("ipv6", "not_found")
        self.scheduler.update(self.record.id)
        for _ in range(4):
            self.later(7300)
        self.provider.sent.clear()

    def test_a_new_address_goes_out_at_the_normal_interval(self):
        self.address("198.51.100.4", "2001:db8::1")
        status = self.later(310)
        self.assertEqual(self.provider.sent, ["ipv4", "ipv6"])
        self.assertEqual(status.current_ipv4, "198.51.100.4")
        self.assertEqual(status.state.value, "fail")

        self.assertIsNone(self.later(310), "the failed one still waits")

    def test_but_not_more_often_than_that(self):
        self.address("198.51.100.4", "2001:db8::1")
        self.assertIsNone(self.later(200))

    def test_nor_inside_the_cooldown(self):
        self.service.update_settings({"update_cooldown": "1h"})
        self.address("198.51.100.4", "2001:db8::1")
        self.assertIsNone(self.later(400))
        self.assertIsNotNone(self.later(3300))

    def test_the_failed_family_moving_changes_nothing(self):
        self.address("203.0.113.9", "2001:db8::2")
        self.assertIsNone(self.later(400))
        self.assertIsNone(self.later(1600), "a refusal waits longer than an outage")

    def test_a_lost_answer_does_not_make_it_wait_like_a_refused_one(self):
        """IPv4 refused for good, and IPv6 times out once on the way."""
        self.scheduler.forget(self.record.id)
        self.provider.refuse.clear()
        self.address("203.0.113.9", "2001:db8::1")
        self.refuse("ipv4", "not_found")
        for _ in range(4):
            self.scheduler.update(self.record.id)
        self.refuse("ipv6", "timeout")
        self.address("203.0.113.9", "2001:db8::2")
        self.assertIsNotNone(self.later(310))
        del self.provider.refuse["ipv6"]
        self.provider.sent.clear()
        self.assertIsNone(self.later(290))
        self.assertEqual(self.later(20).current_ipv6, "2001:db8::2")
        self.assertIsNone(self.later(310), "the refused one still waits")

    def test_its_own_failures_make_it_wait_longer(self):
        self.refuse("ipv4", "timeout")
        self.address("198.51.100.4", "2001:db8::1")
        self.assertIsNotNone(self.later(310))
        self.assertIsNotNone(self.later(310))
        self.assertIsNone(self.later(310), "ten minutes after the second failure")
        self.assertIsNotNone(self.later(310))

    def test_a_family_seen_for_the_first_time_does_not_wait_either(self):
        self.scheduler.forget(self.record.id)
        self.provider.refuse.clear()
        self.refuse("ipv4", "not_found")
        self.address("203.0.113.9", None)
        for _ in range(4):
            self.scheduler.update(self.record.id)
        self.address("203.0.113.9", "2001:db8::1")
        self.assertEqual(self.later(310).current_ipv6, "2001:db8::1")

    def test_a_family_the_record_does_not_use_wakes_nothing(self):
        record = self.service.create_record({
            "provider_id": "servercow", "domain": "example.com", "owner": "v4",
            "ip_version": "ipv4", "values": {"username": "u", "password": "p"}})
        self.refuse("ipv4", "not_found")
        for _ in range(4):
            self.scheduler.update(record.id)
        self.provider.sent.clear()
        self.now[0] += 400
        self.assertFalse(self.scheduler._due(
            record, PublicIP(ipv4="203.0.113.9", ipv6="2001:db8::5")))

    def test_a_refusal_of_the_account_holds_for_both(self):
        for code in ("auth", "account", "rate_limit", "banned"):
            with self.subTest(code=code):
                self.scheduler.forget(self.record.id)
                self.address("203.0.113.9", "2001:db8::1")
                self.refuse("ipv6", code)
                for _ in range(4):
                    self.scheduler.update(self.record.id)
                self.provider.sent.clear()
                self.address("198.51.100.4", "2001:db8::1")
                self.assertIsNone(self.later(310))
                self.assertEqual(self.provider.sent, [])


class TestTheCooldownCountsPerRecord(OneCallPerFamily):
    """One clock for the record, started when all of it has arrived."""

    def test_a_record_with_a_missing_family_is_not_held_back(self):
        self.service.update_settings({"update_cooldown": "1h"})
        self.refuse("ipv6")
        self.scheduler.update(self.record.id, force=False)
        self.address("198.51.100.4", "2001:db8::1")

        status = self.later(400)

        self.assertEqual(self.provider.sent, ["ipv4", "ipv6"] * 2)
        self.assertEqual(status.state.value, "fail")
        self.assertEqual(status.current_ipv4, "198.51.100.4")

    def test_the_second_family_moving_does_not_get_round_it(self):
        self.service.update_settings({"poll_interval": "1m"})
        self.scheduler.update(self.record.id)
        self.address("203.0.113.9", "2001:db8::2")
        self.later(400)
        before = list(self.provider.sent)

        self.address("198.51.100.4", "2001:db8::2")
        self.later(61)
        self.assertEqual(self.provider.sent, before, "written inside the cooldown")

        self.later(300)
        self.assertEqual(self.provider.sent, [*before, "ipv4", "ipv6"])

    def test_a_family_that_never_arrived_keeps_the_record_failed(self):
        self.service.update_settings({"update_cooldown": "1h"})
        self.address("203.0.113.9", None)
        self.scheduler.update(self.record.id)
        self.address("203.0.113.9", "2001:db8::1")
        self.refuse("ipv6")
        self.scheduler.update(self.record.id)

        status = self.later(400)

        self.assertEqual(status.state.value, "fail")
        self.assertIn("IPv6", status.error["summary"])


class TestSettingsTakeEffect(ClockedHub):
    def test_a_shorter_interval_does_not_wait_for_the_old_one(self):
        self.service.update_settings({"poll_interval": "24h"})
        record = self.add_generic()
        self.scheduler.update(record.id)
        self.service.update_settings({"poll_interval": "5m"})
        self.address("198.51.100.4")
        self.assertEqual(self.later(400).current_ipv4, "198.51.100.4")

    def test_saving_does_not_write_anything_by_itself(self):
        record = self.add_generic()
        self.scheduler.update(record.id)
        self.service.update_settings({"poll_interval": "10m"})
        self.later(1)
        self.assertEqual(len(self.caller.calls), 1)

    def test_a_ban_and_a_wait_after_a_failure_stand(self):
        for body, wait in (("abuse", BAN_SECONDS), ("dnserr", 300)):
            with self.subTest(body=body):
                record = self.add_generic(domain=f"{body}.example.com")
                self.caller.body = body
                self.scheduler.update(record.id)
                self.service.update_settings({"poll_interval": "1m"})
                due = self.scheduler._next_attempt[record.id]  # noqa: SLF001
                self.assertEqual(due - self.now[0], wait)

    def test_a_wait_as_long_as_the_old_interval_is_cut_short(self):
        self.service.update_settings({"poll_interval": "24h"})
        record = self.add_generic()
        self.caller.body = "dnserr"
        self.scheduler.update(record.id)
        self.service.update_settings({"poll_interval": "5m"})
        due = self.scheduler._next_attempt[record.id]  # noqa: SLF001
        self.assertEqual(due - self.now[0], 300)


class TestStatusDuringTheCooldown(ClockedHub):
    def hold_back(self):
        self.service.update_settings({"update_cooldown": "1h"})
        record = self.add_generic()
        self.scheduler.update(record.id)
        return record

    def test_a_failure_keeps_its_reason(self):
        record = self.hold_back()
        self.caller.body = "dnserr"
        self.scheduler.update(record.id)
        self.address("198.51.100.4")
        status = self.later(400)
        self.assertEqual(len(self.caller.calls), 2, "held back by the cooldown")
        self.assertEqual(status.state.value, "fail")
        self.assertEqual(status.error["code"], "provider_response")

    def test_an_address_outage_does_not_replace_the_reason_for_good(self):
        for body, code in (("dnserr", "provider_response"), ("abuse", "banned")):
            with self.subTest(body=body):
                self.service.update_settings({"update_cooldown": "6h"})
                record = self.add_generic(domain=f"{body}.example.com")
                self.caller.body = "good"
                self.scheduler.update(record.id)
                self.caller.body = body
                self.scheduler.update(record.id)
                self.address()
                self.now[0] += BAN_SECONDS + 1
                self.assertEqual(
                    self.scheduler.update(record.id, force=False).error["code"], "ip")
                self.address("203.0.113.9")
                self.now[0] += 400
                status = self.scheduler.update(record.id, force=False)
                self.assertEqual(status.state.value, "fail")
                self.assertEqual(status.error["code"], code)

    def test_a_failure_that_was_put_right_does_not_come_back(self):
        record = self.hold_back()
        self.caller.body = "dnserr"
        self.scheduler.update(record.id)
        self.caller.body = "good"
        self.scheduler.update(record.id)
        self.address()
        self.later(400)
        self.address("198.51.100.4")
        status = self.later(400)
        self.assertEqual(status.state.value, "waiting")
        self.assertIsNone(status.error)

    def test_settings_changed_during_an_outage_are_not_called_up_to_date(self):
        record = self.hold_back()
        self.address()
        self.scheduler.invalidate(record.id)
        self.scheduler.update(record.id)
        self.address("203.0.113.9")
        status = self.later(400)
        self.assertEqual(status.state.value, "waiting")
        self.assertIsNone(status.error)

    def test_an_address_outage_that_is_over_is_no_failure(self):
        self.hold_back()
        self.address()
        self.later(400)
        self.address("198.51.100.4")
        status = self.later(400)
        self.assertEqual(len(self.caller.calls), 1, "held back by the cooldown")
        self.assertEqual(status.state.value, "waiting")
        self.assertIsNone(status.error)

    def test_a_new_address_that_waits_says_so_and_until_when(self):
        record = self.hold_back()
        self.assertIsNone(self.service.record_payload(record)["status"].get("next_attempt"))
        self.address("198.51.100.4")
        self.assertEqual(self.later(400).state.value, "waiting")
        status = self.service.record_payload(record)["status"]
        self.assertEqual(status["state"], "waiting")
        self.assertIsNotNone(status["next_attempt"])
        self.address("203.0.113.9")
        self.assertEqual(self.later(3700).state.value, "up_to_date")
        self.address("198.51.100.4")
        self.assertEqual(self.later(3700).state.value, "success")


class TestEmptyParameterNames(ClockedHub):
    def custom(self, **values):
        return self.service.create_record({
            "provider_id": "custom_http", "domain": "home.example.com", "owner": "@",
            "ip_version": "ipv4", "values": {"url": "https://ddns.example.org/u", **values},
        })

    def test_empty_means_do_not_send_it(self):
        record = self.custom(ipv4_parameter="", hostname_parameter="")
        self.scheduler.update(record.id)
        self.assertEqual(self.caller.calls[0]["params"], {})

    def test_left_out_means_the_default(self):
        record = self.custom()
        self.scheduler.update(record.id)
        self.assertEqual(self.caller.calls[0]["params"],
                         {"myip": "203.0.113.9", "hostname": "home.example.com"})

    def test_other_fields_still_fall_back(self):
        """Cloudflare's empty TTL means automatic, which is a 1."""
        from dnsmith_hub.registry import apply_defaults

        self.assertEqual(apply_defaults(self.registry.get("cloudflare"), {"ttl": ""})["ttl"], 1)


if __name__ == "__main__":
    unittest.main()
