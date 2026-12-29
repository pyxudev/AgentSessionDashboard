import io
import json
import os
from contextlib import redirect_stderr, redirect_stdout
from unittest import TestCase, mock

from agent_dashboard import cli, render
from agent_dashboard.status_store import STATUSES, StatusError, parse_status
from tests.helpers import FakeHomeTest, assistant


class CliTest(FakeHomeTest):
    def setUp(self):
        super().setUp()
        env = {
            "CLAUDE_CONFIG_DIR": str(self.claude),
            "ASD_DESKTOP_DIR": str(self.desktop),
            "ASD_DATA_DIR": str(self.root / "data"),
            "COLUMNS": "120",
        }
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.write_transcript("s1", "/w/alpha", [assistant(5)])
        self.write_transcript("s2", "/w/beta", [assistant(5)])

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def names(self, *args):
        return {p["name"] for p in json.loads(self.run_cli("list", "--json", *args)[1])}

    def test_every_status_can_be_set_and_is_saved(self):
        for key, name in STATUSES.items():
            with self.subTest(key):
                self.assertEqual(self.run_cli("status", "alpha", name)[0], 0)
                self.assertIn(name, self.run_cli("status", "alpha")[1])

    def test_return_to_automatic_status(self):
        for word in ("自動", "auto", "未設定", "unset"):
            with self.subTest(word):
                self.run_cli("status", "alpha", "保守中")
                self.assertNotIn("自動", self.run_cli("status", "alpha")[1])
                self.assertIn("保守中 → 保留中・自動", self.run_cli("status", "alpha", word)[1])
        self.run_cli("status", "alpha", "保守中")
        self.assertEqual(self.names("--status", "自動"), {"beta"})

    def test_filters(self):
        self.run_cli("status", "alpha", "maintenance")
        self.assertEqual(self.names("--status", "保守中"), {"alpha"})
        self.assertEqual(self.names("--status", "保留中"), {"beta"})
        self.assertEqual(self.names("--active"), set())
        self.write_live("s2", os.getpid(), cwd="/w/beta")
        self.assertEqual(self.names("--active"), {"beta"})

    def test_archived_is_hidden_without_all(self):
        self.write_desktop("s3", "/w/gamma", isArchived=True)
        self.assertNotIn("gamma", self.names())
        self.assertIn("gamma", self.names("--all"))

    def test_options_without_command_mean_list(self):
        self.assertIn("alpha", self.run_cli("--all")[1])
        self.assertIn("alpha", self.run_cli()[1])

    def test_errors(self):
        self.assertEqual(self.run_cli("status", "alpha", "謎")[0], 1)
        self.assertEqual(self.run_cli("show", "存在しない")[0], 1)
        code, _, err = self.run_cli("show", "a")
        self.assertEqual(code, 1)
        self.assertIn("複数", err)

    def test_broken_store_is_reported_and_kept(self):
        path = self.root / "data" / "project-status.json"
        path.parent.mkdir()
        path.write_text("{broken")
        self.assertEqual(self.run_cli("status", "alpha", "保守中")[0], 1)
        self.assertEqual(path.read_text(), "{broken")

    def test_folder_without_sessions_can_have_status(self):
        folder = self.root / "fresh"
        folder.mkdir()
        self.assertEqual(self.run_cli("status", str(folder), "コンサル中")[0], 0)
        self.assertIn("fresh", self.names())

    def test_show(self):
        self.assertIn("s1", self.run_cli("show", "alpha")[1])
        self.assertEqual(json.loads(self.run_cli("show", "alpha", "--json")[1])["name"], "alpha")

    def test_watch_repeats_until_interrupted(self):
        with mock.patch("agent_dashboard.cli.time.sleep", side_effect=[None, KeyboardInterrupt]):
            code, out, _ = self.run_cli("watch", "-n", "1")
        self.assertEqual((code, out.count("Agent Session Dashboard")), (0, 2))

    def test_rows_fit_terminal(self):
        self.write_desktop("s1", "/w/alpha", title="長い題名" * 50)
        self.write_desktop("s9", "/w/" + "long/" * 40 + "x")
        for columns in ("80", "120"):
            with self.subTest(columns), mock.patch.dict(os.environ, COLUMNS=columns):
                rows = [r for r in self.run_cli()[1].splitlines() if r[:3].strip(" ") and r.lstrip()[0] in "●■"]
                self.assertTrue(all(render.text_width(r) <= int(columns) for r in rows))


class TextTest(TestCase):
    def test_terminal_controls_are_removed(self):
        self.assertEqual(render.clean("a\x1b]0;x\x07\nb\u202e"), "a]0;x b")

    def test_fit_counts_wide_characters(self):
        self.assertEqual(render.fit("日本語", 5), "日本…")
        self.assertEqual(render.fit("日本", 5), "日本 ")

    def test_status_aliases(self):
        self.assertEqual(parse_status("改修"), "modification")
        self.assertEqual(parse_status("ON-HOLD"), "on-hold")
        self.assertRaises(StatusError, parse_status, "")
