import json
import os
from unittest import TestCase, mock

from agent_dashboard import model
from agent_dashboard.model import Dashboard
from agent_dashboard.sources import parse_timestamp
from agent_dashboard.status_store import ManualStatus
from tests.helpers import TIME, FakeHomeTest, assistant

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
        project = self.projects({"/w/q": ManualStatus("on-hold")})["/w/q"]
        self.assertEqual((project.status, project.sessions), ("on-hold", []))

    def status(self, days=0, manual=None, path="/w/p"):
        """最後の活動から days 日後に見たときの (ステータス, 自動か)。"""
        now = parse_timestamp(TIME) + days * 86400
        with mock.patch("agent_dashboard.model.time.time", return_value=now):
            project = self.projects({path: manual} if manual else {})[path]
        return project.status, project.automatic

    def write_edit(self, file_path="/w/p/a.py", session="s", tool="Edit"):
        key = "notebook_path" if tool == "NotebookEdit" else "file_path"
        self.write_transcript(session, "/w/p", [assistant(5, [(tool, {key: file_path})])])

    def test_status_follows_edits(self):
        self.write_transcript("s", "/w/p", [assistant(5, [("Read", {"file_path": "/w/p/a.py"})])])
        self.assertEqual(self.status(), ("consulting", True))
        for tool in ("Edit", "Write", "NotebookEdit"):
            with self.subTest(tool):
                self.write_edit(tool=tool)
                self.assertEqual(self.status(), ("development", True))

    def test_edits_outside_project_do_not_count(self):
        for path in ("/tmp/note.md", "/w/p2/a.py", ""):
            with self.subTest(path):
                self.write_edit(path)
                self.assertEqual(self.status(), ("consulting", True))

    def test_idle_project_is_on_hold_after_seven_days(self):
        self.write_edit()
        self.assertEqual(self.status(days=6.99), ("development", True))
        self.assertEqual(self.status(days=7), ("on-hold", True))

    def test_manual_status_wins(self):
        self.write_edit()
        for status in ("consulting", "maintenance", "on-hold"):
            with self.subTest(status):
                self.assertEqual(self.status(30, ManualStatus(status, 1)), (status, False))

    def test_edit_after_completion_means_modification(self):
        self.write_edit()
        edited = parse_timestamp(TIME)
        before, after = (ManualStatus("completed", edited + n) for n in (-60, 60))
        self.assertEqual(self.status(manual=before), ("modification", True))
        self.assertEqual(self.status(7, before), ("on-hold", True))
        self.assertEqual(self.status(manual=after), ("completed", False))
        self.assertEqual(self.status(manual=ManualStatus("completed")), ("completed", False))

    def test_edits_before_session_switch_count(self):
        self.write_edit(session="old")
        self.write_transcript("new", "/w/p", [])
        self.write_desktop("new", "/w/p", priorCliSessionIds=["old"])
        self.assertEqual(self.status(), ("development", True))

    def plan_rows(self, call_id, recap="", at=TIME):
        def call(name, args, suffix):
            block = {"type": "tool_use", "id": call_id + suffix, "name": name, "input": args}
            return {"type": "assistant", "timestamp": at, "message": {"content": [block]}}

        rows = [call("mcp__ccd_turn__update_plan", {**ITEMS, "intro": call_id}, "")]
        return rows + ([call("mcp__ccd_turn__wrap_up", {"recap": recap}, "w")] if recap else [])

    def works(self):
        return [(w.title, state) for w, state in self.projects()["/w/p"].works]

    def test_works_cover_all_sessions_newest_first(self):
        self.write_transcript("a", "/w/p", self.plan_rows("古い", "結果A", "2026-01-01T00:00:00Z"))
        self.write_transcript("b", "/w/p", self.plan_rows("新しい"))
        self.assertEqual(self.works(), [("新しい", "stopped"), ("古い", "done")])
        self.write_live("b", os.getpid(), cwd="/w/p")
        self.assertEqual(self.works(), [("新しい", "working"), ("古い", "done")])
        self.assertEqual(self.projects()["/w/p"].summary[0], "結果A")

    def test_forked_session_does_not_double_works(self):
        for session in "ab":
            self.write_transcript(session, "/w/p", self.plan_rows("同じ", "結果"))
        self.assertEqual(self.works(), [("同じ", "done")])

    def test_works_before_session_switch_are_kept(self):
        self.write_transcript("old", "/w/p", self.plan_rows("前", "結果"))
        self.write_transcript("new", "/w/p", [])
        self.write_desktop("new", "/w/p", priorCliSessionIds=["old"])
        self.assertEqual(self.works(), [("前", "done")])

    def test_summary_falls_back_to_app_summary(self):
        self.write_transcript("s", "/w/p", [{"type": "assistant", "uuid": "u", "timestamp": TIME}])
        summary = self.summary("completed")
        summary["postTurnSummary"]["status_detail"] = "済んだ"
        self.write_desktop("s", "/w/p", **summary)
        (session,) = self.projects()["/w/p"].sessions
        self.assertEqual((self.projects()["/w/p"].summary[0], session.summary), ("済んだ", "済んだ"))

    def test_finished_work_stays_done_during_next_request(self):
        def tool(call_id, name, args, at):
            block = {"type": "tool_use", "id": call_id, "name": name, "input": args}
            return {"type": "assistant", "timestamp": at, "message": {"content": [block]}}

        request = {"type": "user", "message": {"content": "次の依頼"}}
        first = [
            tool("1", "TaskCreate", {"subject": "a"}, "2026-01-01T00:00:00Z"),
            tool("2", "TaskUpdate", {"taskId": "1", "status": "completed"}, "2026-01-01T00:01:00Z"),
        ]
        self.write_live("s", os.getpid(), cwd="/w/p")
        self.write_transcript("s", "/w/p", first)
        self.assertEqual([state for _, state in self.works()], ["working"])
        self.write_transcript("s", "/w/p", [*first, request])
        self.assertEqual([state for _, state in self.works()], ["done"])

    def test_detailed_recap_is_used_until_next_request(self):
        summary = self.summary("completed")
        summary["postTurnSummary"]["status_detail"] = "短い要約"
        self.write_desktop("s", "/w/p", **summary)
        rows = self.plan_rows("題", "詳しい結果")
        for extra, expected in (
            ([], "詳しい結果"),
            ([{"type": "user", "timestamp": TIME, "message": {"content": "次"}}], "短い要約"),
        ):
            self.write_transcript("s", "/w/p", rows + extra)
            project = self.projects()["/w/p"]
            self.assertEqual(project.summary[0], expected)
            self.assertEqual(project.sessions[0].latest_summary[0], expected)

    def test_newer_app_summary_wins_over_older_recap(self):
        self.write_transcript("old", "/w/p", self.plan_rows("前", "古い", "2026-01-01T00:00:00Z"))
        self.write_transcript("new", "/w/p", [{"type": "assistant", "timestamp": TIME}])
        summary = self.summary("completed")
        summary["postTurnSummary"]["status_detail"] = "新しい"
        self.write_desktop("new", "/w/p", **summary)
        self.assertEqual(self.projects()["/w/p"].summary[0], "新しい")

    def test_unknown_activity_is_not_judged(self):
        self.write_desktop("s", "/w/p")
        self.assertEqual(self.status(), ("unset", True))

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
