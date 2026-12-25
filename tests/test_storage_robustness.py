"""What is stored, and what happens when storing or reading it goes wrong.

A damaged file, a full disk, a value of the wrong type, a provider that is no
longer in the catalogue: each of them once took down more than itself.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "dnsmith/hub"))
sys.path.insert(0, str(ROOT / "tests"))

# See test_hub.py for why this skips instead of failing.
try:
    import httpx  # noqa: F401
    import pydantic  # noqa: F401
    import starlette  # noqa: F401
except ImportError as _missing:  # pragma: no cover
    raise unittest.SkipTest(
        f"Abhängigkeit fehlt ({_missing.name}); siehe tests/README.md"
    ) from _missing

import test_api  # noqa: E402
import test_hub  # noqa: E402

from dnsmith_hub import app as hub_app  # noqa: E402
from dnsmith_hub.redact import mask_url, url_secrets  # noqa: E402
from dnsmith_hub.registry import ValidationProblem  # noqa: E402
from dnsmith_hub.secrets import SecretsUnreadable, SecretStore  # noqa: E402
from dnsmith_hub.store import ConfigStore, ConfigUnreadable  # noqa: E402


class TestAProviderThatIsNotInTheCatalogue(test_api.APITestCase):
    """A configuration from a newer version names one this version lacks."""

    def setUp(self):
        super().setUp()
        self.kept = self.create_generic().json()["id"]
        self.orphan = self.create_duckdns().json()["id"]
        self.settle(2)
        del self.registry._providers["duckdns"]  # noqa: SLF001

    def test_the_overview_still_shows_everything(self):
        for path in ("status", "records"):
            with self.subTest(path=path):
                answer = self.client.get(f"/api/v1/{path}")
                self.assertEqual(answer.status_code, 200)
                by_id = {item["id"]: item for item in answer.json()["records"]}
                self.assertTrue(by_id[self.orphan]["provider_missing"])
                self.assertEqual(by_id[self.orphan]["provider_name"], "duckdns")
                self.assertFalse(by_id[self.kept]["provider_missing"])

    def test_it_can_be_opened_paused_and_deleted(self):
        path = f"/api/v1/records/{self.orphan}"
        self.assertEqual(self.client.get(path).json()["secrets"], {"token": {"set": True}})
        self.assertEqual(self.client.patch(path, json={"enabled": False}).status_code, 200)
        refused = self.client.patch(path, json={"values": {"token": "another-token"}})
        self.assertEqual(refused.status_code, 409)
        self.assertEqual(self.client.delete(path).status_code, 204)

    def test_an_update_says_what_is_wrong(self):
        with self.assertNoLogs("dnsmith.hub", level="ERROR"):
            status = self.scheduler.update(self.orphan)
        self.assertEqual(status.error["code"], "config")
        self.assertIn("duckdns", status.error["summary"])


class TestAKeyInTheUpdateURL(test_hub.HubTestCase):
    URL = "https://ddns.example.org/update?key=Zx81-abcdef&action=update"

    def setUp(self):
        super().setUp()
        self.record = self.service.create_record({
            "provider_id": "custom_http", "domain": "home.example.com", "owner": "@",
            "ip_version": "ipv4", "values": {"url": self.URL},
        })

    def test_it_is_not_in_the_export_without_credentials(self):
        text = json.dumps(self.store.export())
        self.assertNotIn("Zx81-abcdef", text)
        self.assertIn("https://ddns.example.org/update?key=", text)

    def test_the_export_does_not_touch_the_record(self):
        self.store.export()
        self.assertEqual(self.store.record(self.record.id).fields["url"], self.URL)
        self.assertIn(self.URL, json.dumps(self.store.export(include_secrets=True)))

    def test_it_is_blacked_out_in_messages_but_ordinary_words_are_not(self):
        self.assertEqual(self.service.redactor.redact("update with Zx81-abcdef failed"),
                         "update with <redacted> failed")

    def test_what_counts(self):
        self.assertEqual(url_secrets("https://x.org/u?token=a%2Fb"), {"a%2Fb", "a/b"})
        self.assertEqual(url_secrets("https://x.org/u?abc123def456ghi"), {"abc123def456ghi"})
        self.assertEqual(url_secrets("https://x.org/u?host=home1.example.com&v=2"), set())
        self.assertEqual(
            url_secrets("https://x.org/u?author=martina&hostname=meinrechner123"), set())
        self.assertEqual(url_secrets("https://x.org/u?pw=short1"), {"short1"})
        self.assertEqual(url_secrets("not a url?token=abc"), set())
        self.assertEqual(mask_url("https://x.org/u?a=1&b&c="),
                         "https://x.org/u?a=<redacted>&<redacted>&c=<redacted>")

    def test_a_key_in_the_path(self):
        for url, key in (
            ("https://x.org/update/3fA9c1D7e5B2a8F4/", "3fA9c1D7e5B2a8F4"),
            ("https://x.org/u/6f1e0c1a-3b7d-4c55-9a51-0d2f6b8c7e11?ip={ip}",
             "6f1e0c1a-3b7d-4c55-9a51-0d2f6b8c7e11"),
            ("https://x.org/u/a1b2c3d4e5%2Ff6g7h8", "a1b2c3d4e5%2Ff6g7h8"),
            ("https://x.org/username/3fA9c1D7e5B2a8F4", "3fA9c1D7e5B2a8F4"),
            ("https://x.org/u/eyJhbGciOi.eyJzdWIiOiIx.c2lnbmF0dXJl",
             "eyJhbGciOi.eyJzdWIiOiIx.c2lnbmF0dXJl"),
            ("https://x.org/u?key=ab#cd123456", "ab#cd123456"),
        ):
            with self.subTest(url=url):
                self.assertNotIn(key, mask_url(url))
                self.assertTrue(mask_url(url).startswith("https://x.org/"))
                self.assertIn(key, url_secrets(url))
        for url in ("https://x.org/nic/update", "https://x.org/api/v2/dynamic-dns-update",
                    "https://x.org/u/{hostname}/{ipv4}", "https://home12345678901234/u",
                    "https://x.org/u/home1.example.com"):
            with self.subTest(url=url):
                self.assertEqual(mask_url(url), url)
                self.assertEqual(url_secrets(url), set())

    def test_the_export_masks_what_may_be_a_key(self):
        for path, masked in (("/update/abcdefghijklmnop1", "/update/<redacted>"),
                             ("/update/a1B2c3D4e5F6", "/update/<redacted>"),
                             ("/token/geheimwort/set", "/token/<redacted>/set"),
                             ("/token/abc123/set", "/token/<redacted>/set"),
                             ("/host/meinrechner123456", "/host/<redacted>"),
                             ("/u?a=b#cd12", "/u?a=<redacted>#<redacted>")):
            with self.subTest(path=path):
                self.assertEqual(mask_url("https://x.org" + path), "https://x.org" + masked)

    def test_the_log_keeps_words_names_and_addresses(self):
        for rest in ("?authtype=digest", "?design=default", "?hash=sha256",
                     "?auth_domain=home.example.com", "?zone=homeserver2024",
                     "?host=MeinRechner2024", "?h=srv1.home2.example3.com",
                     "?ip=2001:db8:1::1234", "?net=2001:db8:1b2c:3d4e::/64",
                     "/record/raspberrypi-wohnzimmer-01/update", "/key/update",
                     "?token={password}", "/auth/dyndns2/update", "?bypass=enabled",
                     "/key/home2.example.com/update", "/token/203.0.113.77/update",
                     "?host=web01-fra02-prod", "?h=srv1a.fra2b.example3c.com", "?myip=[2001:db8:1a2b:3c4d::1]"):
            with self.subTest(rest=rest):
                self.assertEqual(url_secrets("https://x.org" + rest), set())

    def test_other_text_stays_as_it_is(self):
        for unchanged in ("https://x.org/u", "good?bad=1", "https://x.org/u?"):
            self.assertEqual(mask_url(unchanged), unchanged)


class TestDamagedCredentials(unittest.TestCase):
    """secrets.json cannot be read. The rest has to keep standing."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        base = Path(self.directory.name)
        self.path = base / "secrets.json"
        registry = test_hub.load_registry()
        store = ConfigStore(base / "config.json", SecretStore(self.path), registry)
        self.record = store.create_record(
            "duckdns", "home.duckdns.org", "@", "ipv4", {"token": "a-duckdns-token"})
        environment = mock.patch.dict(os.environ, {
            "DNSMITH_DATA_DIR": str(base),
            "DNSMITH_PROVIDERS_DIR": str(test_hub.PROVIDERS),
            "DNSMITH_FRONTEND_DIR": str(ROOT / "dnsmith/frontend"),
        })
        environment.start()
        self.addCleanup(environment.stop)

    def start(self, content):
        self.path.write_text(content, encoding="utf-8")
        with mock.patch.object(hub_app, "install_everywhere"), \
                mock.patch.object(hub_app, "install"), \
                self.assertLogs("dnsmith.hub", level="ERROR"):
            return hub_app.build_service()

    def test_the_hub_comes_up_and_leaves_the_file_alone(self):
        for content in ('{"secrets": {', '[]', '{"secrets": []}'):
            with self.subTest(content=content):
                service = self.start(content)
                self.assertIn("Zugangsdaten", service.store.load_error)
                self.assertEqual(len(service.store.records()), 1)
                with self.assertRaises(ConfigUnreadable):
                    service.update_record(self.record.id, {"values": {"token": "new-token"}})
                with self.assertRaises(ConfigUnreadable):
                    service.delete_record(self.record.id)
                self.assertEqual(service.store.prune_orphaned_secrets(), [])
                self.assertEqual(self.path.read_text(encoding="utf-8"), content)
                with self.assertRaises(SecretsUnreadable):
                    service.secrets.set_many("abc", {"token": "new-token"})

    def test_nothing_is_sent_without_credentials(self):
        service = self.start("{")
        caller = test_hub.StubCaller()
        service.scheduler.native = test_hub.native.NativeAdapter(caller=caller)
        service.scheduler.sources = test_hub.StubSources()
        status = service.scheduler.update(self.record.id)
        self.assertEqual(caller.calls, [])
        self.assertIn("Zugangsdaten", status.error["summary"])

    def test_the_reason_does_not_quote_the_file(self):
        service = self.start('{"secrets": {"x": {"token": "a-duckdns-token"}')
        self.assertNotIn("a-duckdns-token", service.store.load_error)


class TestWrongTypes(test_api.APITestCase):
    def reload(self):
        store = ConfigStore(self.service.store._path, self.service.secrets, self.registry)  # noqa: SLF001
        store.load()
        return store.load_error

    def test_a_change_is_refused_and_the_file_stays_readable(self):
        record = self.create_generic().json()["id"]
        for body in ({"label": 123}, {"enabled": "x"}, {"values": []}, {"auth_variant": 1},
                     {"values": {"server": "https://dyndns.example.org/u", "username": ["u"]}}):
            with self.subTest(body=body):
                answer = self.client.patch(f"/api/v1/records/{record}", json=body)
                self.assertEqual(answer.status_code, 422)
                self.assertTrue(answer.json()["error"]["fields"])
        self.assertIsNone(self.reload())

    def test_a_new_record_is_refused(self):
        good = {"provider_id": "duckdns", "domain": "home.duckdns.org", "owner": "@",
                "ip_version": "ipv4", "values": {"token": "a-duckdns-token"}}
        for key, wrong in (("label", 5), ("domain", 5), ("owner", []), ("provider_id", {}),
                           ("ip_version", 4), ("enabled", 1), ("ipv6_suffix", 7)):
            with self.subTest(key=key):
                answer = self.client.post("/api/v1/records", json={**good, key: wrong})
                self.assertEqual(answer.status_code, 422)
                self.assertIn(key, answer.json()["error"]["fields"])
        self.assertEqual(self.service.store.records(), [])

    def test_null_means_left_out(self):
        record = self.create_generic().json()["id"]
        answer = self.client.patch(
            f"/api/v1/records/{record}", json={"label": None, "enabled": None, "values": None})
        self.assertEqual(answer.status_code, 200)


    def test_a_probe_without_a_provider_is_a_bad_request(self):
        for body in ({"provider_id": None}, {}):
            with self.subTest(body=body):
                self.assertEqual(self.client.post("/api/v1/test", json=body).status_code, 400)


class TestNames(test_hub.HubTestCase):
    def create(self, domain, owner):
        return self.service.create_record({
            "provider_id": "cloudflare", "domain": domain, "owner": owner, "ip_version": "ipv4",
            "values": {"zone_identifier": "0123456789abcdef0123456789abcdef", "token": "x" * 40},
            "auth_variant": "api_token",
        })

    def test_the_root_dot_is_dropped(self):
        record = self.create("example.com.", "home.")
        self.assertEqual((record.domain, record.owner, record.fqdn),
                         ("example.com", "home", "home.example.com"))
        self.assertEqual(record.id, self.store._identity(  # noqa: SLF001
            self.registry.get("cloudflare"), "example.com.", "home.", "ipv4", None))

    def test_it_is_dropped_from_a_stored_record_and_in_a_probe(self):
        self.create("example.com", "home")
        raw = json.loads(self.store._path.read_text(encoding="utf-8"))  # noqa: SLF001
        raw["records"][0].update(domain="example.com.", owner="home.")
        self.store._path.write_text(json.dumps(raw), encoding="utf-8")  # noqa: SLF001
        self.store.load()
        self.assertEqual(self.store.records()[0].fqdn, "home.example.com")

        with mock.patch.object(self.service.native, "probe") as probe:
            self.service.probe({
                "provider_id": "duckdns", "domain": "example.com.", "owner": "home.",
                "values": {"token": "a-duckdns-token"}}, "live")
        self.assertEqual(probe.call_args.args[0]["context"]["hostname"], "home.example.com")

    def test_a_wildcard_is_a_subdomain_but_not_a_domain(self):
        self.assertEqual(self.create("example.com", "*").fqdn, "*.example.com")
        with self.assertRaises(ValidationProblem) as caught:
            self.create("*", "@")
        self.assertIn("domain", caught.exception.problems)

    def test_a_lone_dot_is_not_the_domain_itself(self):
        with self.assertRaises(ValidationProblem):
            self.create("example.com", ".")


class TestAModeThatNeedsASubdomain(test_hub.HubTestCase):
    """Dynu's alias mode without a subdomain would update the domain itself."""

    def payload(self, owner, mode="alias"):
        return {"provider_id": "dynu", "domain": "example.ddnsgeek.com", "owner": owner,
                "ip_version": "ipv4",
                "values": {"mode": mode, "username": "user", "password": "secret-password"}}

    def test_it_is_refused_on_saving_and_on_checking(self):
        for owner in ("", "@", "*", "*.lab"):
            for call in (self.service.create_record,
                         lambda payload: self.service.probe(payload, "dry_run")):
                with self.subTest(owner=owner), self.assertRaises(ValidationProblem) as caught:
                    call(self.payload(owner))
                self.assertEqual(set(caught.exception.problems), {"mode"})
        self.assertEqual(self.store.records(), [])

    def test_switching_an_existing_record_is_refused_too(self):
        record = self.service.create_record(self.payload("@", "domain"))
        with self.assertRaises(ValidationProblem):
            self.service.update_record(record.id, {"values": {"mode": "alias", "username": "user"}})
        self.assertEqual(self.store.record(record.id).fields["mode"], "domain")

    def test_a_named_subdomain_may_use_it(self):
        record = self.service.create_record(self.payload("nas"))
        self.assertEqual(record.fields["mode"], "alias")


class TestAFailedSaveChangesNothing(test_hub.HubTestCase):
    """The disk is full. What was reported as an error must not have happened."""

    def full_disk(self, *stores):
        for store in stores:
            patcher = mock.patch.object(store, "save", side_effect=OSError("No space left"))
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_creating(self):
        for stores in ((self.store,), (self.secrets,), (self.store, self.secrets)):
            with self.subTest(stores=len(stores)):
                self.full_disk(*stores)
                with self.assertRaises(OSError):
                    self.add_duckdns()
                self.assertEqual(self.store.records(), [])
                self.assertEqual(self.secrets.all_values(), set())
                mock.patch.stopall()

    def test_changing(self):
        record = self.add_duckdns(token="the-first-token")
        self.full_disk(self.store)
        with self.assertRaises(OSError):
            self.service.update_record(
                record.id, {"label": "new", "values": {"token": "the-second-token"}})
        self.assertEqual(self.store.record(record.id).label, "")
        self.assertEqual(self.secrets.get(record.id, "token"), "the-first-token")

    def test_deleting(self):
        record = self.add_duckdns()
        self.full_disk(self.store)
        with self.assertRaises(OSError):
            self.service.delete_record(record.id)
        self.assertEqual([item.id for item in self.store.records()], [record.id])
        self.assertTrue(self.secrets.has(record.id, "token"))

    def test_deleting_succeeds_when_only_the_credentials_remain(self):
        record = self.add_duckdns()
        self.full_disk(self.secrets)
        with self.assertLogs("dnsmith.hub", level="WARNING"):
            self.service.delete_record(record.id)
        self.assertEqual(self.store.records(), [])

    def test_the_settings(self):
        self.full_disk(self.store)
        with self.assertRaises(OSError):
            self.service.update_settings({"poll_interval": "1h"})
        self.assertEqual(self.store.config.settings.poll_interval, "5m")


if __name__ == "__main__":
    unittest.main()
