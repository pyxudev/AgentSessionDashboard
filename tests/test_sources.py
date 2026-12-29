import json
import os
import subprocess
import sys
from unittest import TestCase, skipUnless

from agent_dashboard import sources
from agent_dashboard.sources import Plan, Transcript
from tests.helpers import FakeHomeTest, assistant

UPDATE = "mcp__ccd_turn__update_plan"
WRAP_UP = "mcp__ccd_turn__wrap_up"


class PlanTest(TestCase):
    def setUp(self):
        self.plan = Plan()

    def start_plan(self):
        items = [{"content": c, "status": "pending"} for c in "abc"]
        items[0]["status"] = "in_progress"
        self.plan.apply(UPDATE, {"items": items})

    def statuses(self):
        return [s.status for s in self.plan.steps]

    def test_advance_moves_to_next_step(self):
        self.start_plan()
        self.plan.apply(UPDATE, {"advance": True})
        self.assertEqual(self.statuses(), ["completed", "in_progress", "pending"])
        self.assertEqual((self.plan.done, self.plan.current), (1, "b"))

    def test_done_and_start_are_one_based(self):
        self.start_plan()
        self.plan.apply(UPDATE, {"done": [1, 2, 99, "x"], "start": 3})
        self.assertEqual(self.statuses(), ["completed", "completed", "in_progress"])

    def test_wrap_up_completes_everything(self):
        self.start_plan()
        self.plan.apply(WRAP_UP, {"recap": "r"})
        self.assertEqual((self.plan.done, self.plan.current), (3, ""))

    def test_todo_write_replaces_list(self):
        self.start_plan()
        self.plan.apply("TodoWrite", {"todos": [{"content": "x", "status": "completed"}]})
        self.assertEqual(self.statuses(), ["completed"])

    def test_task_tools(self):
        self.plan.apply("TaskCreate", {"subject": "x"})
        self.plan.apply("TaskCreate", {"subject": "y"})
        self.plan.apply("TaskUpdate", {"taskId": "2", "status": "completed"})
        self.assertEqual(self.statuses(), ["pending", "completed"])

    def test_malformed_arguments_are_ignored(self):
        self.start_plan()
        self.plan.apply(UPDATE, {"items": "bad", "done": None, "start": {}})
        self.assertEqual(len(self.plan.steps), 3)


class TranscriptTest(FakeHomeTest):
    def test_context_title_and_compaction(self):
        path = self.write_transcript(
            "s", "/w/p", [assistant(500), {"type": "custom-title", "customTitle": "T"}]
        )
        transcript = Transcript(path)
        transcript.refresh()
        self.assertEqual((transcript.context_tokens, transcript.title), (500, "T"))
        self.assertGreater(transcript.last_activity, 0)
        with path.open("a") as stream:
            meta = {"postTokens": 40}
            row = {"type": "system", "subtype": "compact_boundary", "compactMetadata": meta}
            stream.write(json.dumps(row) + "\n")
        transcript.refresh()
        self.assertEqual((transcript.context_tokens, transcript.compactions), (40, 1))

    def test_sidechain_and_empty_usage_do_not_change_context(self):
        rows = [assistant(500), assistant(9, isSidechain=True), assistant(0)]
        transcript = Transcript(self.write_transcript("s", "/w/p", rows))
        transcript.refresh()
        self.assertEqual(transcript.context_tokens, 500)

    def test_partial_line_is_read_once_completed(self):
        path = self.write_transcript("s", "/w/p", [])
        line = json.dumps(assistant(700))
        with path.open("a") as stream:
            stream.write(line[:30])
        transcript = Transcript(path)
        transcript.refresh()
        self.assertEqual((transcript.context_tokens, transcript.bad_lines), (0, 0))
        with path.open("a") as stream:
            stream.write(line[30:] + "\n")
        transcript.refresh()
        self.assertEqual(transcript.context_tokens, 700)

    def test_truncated_file_is_read_again(self):
        path = self.write_transcript("s", "/w/p", [assistant(500), assistant(600)])
        transcript = Transcript(path)
        transcript.refresh()
        self.write_transcript("s", "/w/p", [assistant(5)])
        transcript.refresh()
        self.assertEqual(transcript.context_tokens, 5)

    def test_broken_line_is_counted(self):
        path = self.write_transcript("s", "/w/p", [])
        with path.open("a") as stream:
            stream.write("{broken\n")
        transcript = Transcript(path)
        transcript.refresh()
        self.assertEqual(transcript.bad_lines, 1)

    def test_cd_does_not_change_project(self):
        rows = [assistant(5, cwd="/w/p/sub")]
        transcript = Transcript(self.write_transcript("s", "/w/p", rows))
        transcript.refresh()
        self.assertEqual(transcript.cwd, "/w/p")

    def test_relocated_project_uses_new_folder(self):
        rows = [{"type": "relocated", "relocatedCwd": "/w/new_name"}]
        path = self.write_transcript("s", "/w/old", rows, folder_cwd="/w/new_name")
        transcript = Transcript(path)
        transcript.refresh()
        self.assertEqual(transcript.cwd, "/w/new_name")


class LiveProcessTest(FakeHomeTest):
    def read(self):
        self.warnings = []
        return sources.read_live_processes(self.claude, self.warnings)

    def test_running_process_is_listed(self):
        self.write_live("s", os.getpid())
        self.assertTrue(self.read()["s"].verified)

    def test_finished_process_is_dropped(self):
        child = subprocess.Popen([sys.executable, "-c", ""])
        child.wait()
        self.write_live("s", child.pid)
        self.assertEqual(self.read(), {})

    @skipUnless(os.path.exists("/proc/self/stat"), "/proc が必要")
    def test_reused_pid_is_dropped(self):
        self.write_live("s", os.getpid(), procStart="1")
        self.assertEqual(self.read(), {})

    @skipUnless(os.path.exists("/proc/self/ns/pid"), "/proc が必要")
    def test_other_namespace_is_unverified(self):
        self.write_live("s", os.getpid(), pidDomain="linux:x:pid:[1]")
        self.assertFalse(self.read()["s"].verified)

    def test_key_files_are_never_read(self):
        (self.claude / "sessions" / "1.abc.key").write_text("{broken")
        self.assertEqual((self.read(), self.warnings), ({}, []))

    def test_broken_json_becomes_warning(self):
        (self.claude / "sessions" / "1.json").write_text("{broken")
        self.assertEqual(self.read(), {})
        self.assertEqual(len(self.warnings), 1)
