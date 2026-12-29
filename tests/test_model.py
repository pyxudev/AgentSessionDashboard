import json
import os
from unittest import TestCase, mock

from agent_dashboard import model
from agent_dashboard.model import Dashboard
from tests.helpers import FakeHomeTest, assistant

ITEMS = {"items": [{"content": "a", "status": "in_progress"}, {"content": "b"}]}


class DashboardTest(FakeHomeTest):
    def projects(self, statuses=None):
        self.board = Dashboard(self.claude, self.desktop)
        return {p.path: p for p in self.board.projects(statuses or {})}

    def session(self, path="/w/p"):
        (session,) = self.projects()[path].sessions
        return session

    def summary(self, category, **extra):
        body = {"status_category": category, "needs_action": "答える"}
        return {"postTurnSummary": body, "postTurnSummaryFor": "u", "lastAssistantUuid": "u", **extra}

    def test_cli_session_without_process_is_stopped(self):
        self.write_transcript("s", "/w/p", [assistant(250_000, [("mcp__ccd_turn__update_plan", ITEMS)])])
        session = self.session()
        self.assertEqual((session.state, session.source), (model.STOPPED, "cli"))
        self.assertEqual((session.plan_done, session.current_step), (0, "a"))
        self.assertEqual(session.context_ratio, 0.25)

    def test_live_status_decides_state(self):
        for status, expected in (
            ("busy", model.WORKING),
            ("waiting", model.NEEDS_INPUT),
            ("idle", model.IDLE),
            ("未知", model.IDLE),
        ):
            with self.subTest(status):
                self.write_live("s", os.getpid(), cwd="/w/p", status=status)
                self.assertEqual(self.session().state, expected)

    def test_desktop_summary_decides_state(self):
        for category, expected in (
            ("blocked", model.NEEDS_INPUT),
            ("review_ready", model.REVIEW),
            ("completed", model.DONE),
            ("未知", model.STOPPED),
        ):
            with self.subTest(category):
                self.write_desktop("s", "/w/p", **self.summary(category))
                self.assertEqual(self.session().state, expected)

    def test_old_summary_is_ignored(self):
        row = self.summary("blocked", lastAssistantUuid="newer")
        self.write_desktop("s", "/w/p", **row)
        session = self.session()
        self.assertEqual((session.state, session.needs_action), (model.STOPPED, ""))

    def test_working_session_hides_previous_request(self):
        self.write_desktop("s", "/w/p", **self.summary("blocked"))
        self.write_live("s", os.getpid(), cwd="/w/p")
        session = self.session()
        self.assertEqual((session.state, session.needs_action), (model.WORKING, ""))

    def test_three_sources_merge_into_one_session(self):
        self.write_transcript("s", "/w/p", [assistant(5)])
        self.write_desktop("s", "/w/p", title="題名")
        self.write_live("s", os.getpid(), cwd="/w/p")
        self.assertEqual(self.session().title, "題名")

    def test_superseded_transcript_is_not_counted_twice(self):
        self.write_transcript("old", "/w/p", [assistant(5)])
        self.write_transcript("new", "/w/p", [assistant(6)])
        self.write_desktop("new", "/w/p", priorCliSessionIds=["old"])
        self.assertEqual(self.session().id, "new")

    def test_worktree_belongs_to_original_project(self):
        self.write_transcript("s", "/w/p/.claude/worktrees/x", [])
        self.assertEqual(list(self.projects()), ["/w/p"])

    def test_project_with_status_is_kept_without_sessions(self):
        project = self.projects({"/w/q": "on-hold"})["/w/q"]
        self.assertEqual((project.status, project.sessions), ("on-hold", []))

    def test_unfinished_subagents_count_only_while_working(self):
        path = self.write_transcript("s", "/w/p", [])
        folder = path.with_suffix("") / "subagents"
        folder.mkdir(parents=True)
        for name, finished in (("1", True), ("2", False)):
            meta = {"agentType": "t", "finished": finished}
            (folder / f"agent-{name}.meta.json").write_text(json.dumps(meta))
        session = self.session()
        self.assertEqual((len(session.subagents), session.active_subagents), (2, 0))
        self.write_live("s", os.getpid(), cwd="/w/p")
        self.assertEqual(self.session().active_subagents, 1)

    def test_missing_home_is_reported(self):
        board = Dashboard(self.root / "none", self.desktop)
        self.assertEqual(board.projects({}), [])
        self.assertEqual(len(board.warnings), 1)


class HelperTest(TestCase):
    def test_duplicate_names_get_parent(self):
        names = model.display_names(["/a/x", "/b/x", "/b/y"])
        self.assertEqual(list(names.values()), ["a/x", "b/x", "y"])

    def test_context_window(self):
        self.assertEqual(model.context_window("claude-haiku-5-5"), 200_000)
        with mock.patch.dict(os.environ, ASD_CONTEXT_WINDOW="300000"):
            self.assertEqual(model.context_window("x"), 300_000)
        with mock.patch.dict(os.environ, ASD_CONTEXT_WINDOW="0"):
            self.assertRaises(model.ConfigError, model.context_window, "x")
