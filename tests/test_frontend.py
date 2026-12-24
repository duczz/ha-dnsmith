"""The interface's navigation, run in Node against the real app.js.

Every view fetches before it draws, so an answer can arrive after the user has
moved on. What must not happen then is that it draws over the page they are
on: a half-filled form was gone, and with it what had been typed.

Needs `node` and nothing else; without it the suite skips itself.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "dnsmith/frontend/assets"
NODE = shutil.which("node")


@unittest.skipUnless(NODE, "node fehlt; siehe tests/README.md")
class TestNavigation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as directory:
            # A copy, because Node needs to be told these are modules.
            (Path(directory) / "package.json").write_text('{"type": "module"}', encoding="utf-8")
            for name in ("app.js", "api.js", "forms.js"):
                shutil.copy(ASSETS / name, directory)
            run = subprocess.run(
                [NODE, str(ROOT / "tests/frontend/navigation.mjs"), directory],
                capture_output=True, text=True, encoding="utf-8", timeout=60, check=False,
            )
        if run.returncode or not run.stdout.strip():
            raise AssertionError(f"navigation.mjs brach ab:\n{run.stderr}")
        cls.seen = json.loads(run.stdout)

    def test_the_dashboard_comes_up(self):
        self.assertEqual(self.seen["start"], "dashboard")

    def test_the_background_refresh_does_not_replace_a_form(self):
        self.assertEqual(self.seen["poll_answer_after_opening_a_form"], "form")

    def test_a_finished_update_does_not_replace_a_form(self):
        self.assertEqual(self.seen["update_finished_while_a_form_is_open"], "form")

        self.assertEqual(self.seen["update_all_finished_while_a_form_is_open"], "form")

    def test_a_late_record_or_settings_page_does_not_replace_the_next_one(self):
        self.assertEqual(self.seen["record_answer_after_leaving"], "settings")
        self.assertEqual(self.seen["settings_answer_after_leaving"], "dashboard")

    def test_an_edit_does_not_empty_a_field_by_accident(self):
        self.assertEqual(self.seen["form_values"], {"open": "myip", "plain": "", "stored": ""})

    def test_a_late_form_does_not_replace_the_settings(self):
        self.assertEqual(self.seen["form_answer_after_leaving"], "settings")

    def test_a_late_search_result_does_not_replace_a_form(self):
        self.assertEqual(self.seen["search_answer_after_choosing"], "form")

    def test_a_waiting_record_says_so_and_until_when(self):
        self.assertIn("wartet auf Abklingzeit", self.seen["waiting"])
        self.assertIn("nächster Versuch", self.seen["waiting"])

    def test_a_double_click_creates_one_record(self):
        self.assertEqual(self.seen["create_requests"], 1)
        self.assertEqual(self.seen["after_create"], "dashboard")

    def test_a_record_without_a_provider_can_be_opened_and_deleted(self):
        self.assertEqual(self.seen["orphan"], "orphan")
        self.assertTrue(self.seen["orphan_deleted"])


if __name__ == "__main__":
    unittest.main()
